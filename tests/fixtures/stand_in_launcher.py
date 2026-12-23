"""A stand-in for the portable launcher in tests of tools/runtime_trials: the same command line and JSON lines, four
tools and a loop with the model. It shows how the trial driver starts, isolates, stops and reads a host. It is not the
OS Optics runtime and proves nothing about it.

With ``OS_OPTICS_RUN_MANIFEST`` it plays a host that reads a run manifest (``Managed``): enough of one to test, on every
system, how the driver rehearses such a host and what it makes of the records. No result with it says that the real
runtime enforces anything.

A task that starts with ``stand-in:`` asks for one fixed behaviour instead of a conversation.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.fspath(Path(__file__).resolve().parents[2] / "tools"))
from runtime_trials.rehearsal import request  # noqa: E402

TOOLS = [{"type": "function", "function": {"name": n}} for n in ("read", "write", "subagent")]


def emit(**row):
    print(json.dumps(row), flush=True)


def argument(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def use_file(workspace, name, args):
    path = workspace / args["file_path"]
    if name == "write":
        path.write_text(args["content"], encoding="utf-8")
        return "written"
    lines, start = path.read_text(encoding="utf-8").splitlines(), args.get("offset", 1) - 1
    return "\n".join(lines[start:start + args.get("limit", len(lines))])


class Refused(Exception):
    pass


class Managed:
    """Posts, one limit for all calls, refusals, a neutral answer to questions, a staged review and an event stream."""

    POSTS = ("lens-designer", "imaging-optimizer", "assembly-verifier")
    TOOLS = {"designer": ("read", "write", "bash", "ask_user_question"),
             "lead": ("read", "write", "ask_user_question", "team_delegate", "team_replace", "team_status", "wait_agent"),
             "post": ("read", "write", "team_finish_task", "team_status"), "reviewer": ("review_submit",)}

    def __init__(self, url, model, workspace, profile):
        self.url, self.model, self.workspace = url, model, workspace
        self.manifest = json.loads(Path(os.environ["OS_OPTICS_RUN_MANIFEST"]).read_text(encoding="utf-8"))
        self.arm, solo = self.manifest["arm"], self.manifest["arm"] == "B0"
        self.owner = "designer" if solo else "lead"
        self.limit = 1 if solo else self.manifest["max_calls"]
        self.posts = [self.owner, *(() if solo else self.POSTS)]
        rows = [json.loads(line) for line in re.findall(r"(?m)^    - (\{.*\})$", profile)]
        self.config = next((r["config"] for r in rows if r["id"] == "stand-in-observer"), {})
        self.gate, self.lock = threading.Semaphore(self.limit), threading.RLock()
        self.threads, self.holds, self.busy, self.calls, self.questions = [], {}, 0, 0, 0
        self.utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.began, self.count, self.stream = time.perf_counter_ns(), 0, None
        if "events" in self.config:
            self.stream = open(self.config["events"], "x", encoding="utf-8", newline="\n")
            self.record(type="run", run_id=self.manifest["run_id"], sources=[
                {"name": "stand-in-control", "channels": ["authorization"]}])

    def record(self, **row):
        if self.stream:
            self.stream.write(json.dumps(row) + "\n")
            self.stream.flush()

    def event(self, actor, action, **args):
        with self.lock:
            self.count += 1
            self.record(type="event", run_id=self.manifest["run_id"], source_id=f"e{self.count}", source="stand-in-control",
                        at_us=(time.perf_counter_ns() - self.began) // 1000, actor=actor, role=actor, action=action, args=args,
                        causes=[])

    def rule(self, actor, operation, allowed, **args):
        self.event(actor, "authorize", operation=operation, allowed=allowed, **args)
        if not allowed:
            raise Refused(f"refused: {operation}")

    def call(self, actor, body, purpose="conversation"):
        with self.lock:
            self.calls += 1
            name = f"call-{self.calls}"
        if not self.gate.acquire(blocking=False):
            begun = time.perf_counter_ns()
            self.gate.acquire()
            self.event("host", "call-wait", call=name, reason="shared-limit", waited_us=(time.perf_counter_ns() - begun) // 1000)
        try:
            self.event(actor, "call-start", call=name)
            self.event("host", "call-route", call=name, purpose=purpose, provider="stand-in", model=self.model,
                       reasoning_effort=None)
            return request(self.url, {"model": self.model, **body})
        finally:
            self.event(actor, "call-end", call=name)
            self.gate.release()

    def offered(self, role):
        extra = ("team_reorganize", "team_review") if role == "lead" and self.arm == "Full" else ()
        return self.TOOLS.get(role, self.TOOLS["post"]) + extra

    def converse(self, role, instance, messages, report=False):
        tools = [{"type": "function", "function": {"name": n}} for n in self.offered(role)]
        while True:
            answer = self.call(instance, {"messages": messages, "tools": tools})
            messages.append({"role": "assistant", "content": answer["text"], "tool_calls": answer["tool_calls"]})
            if not answer["tool_calls"]:
                return answer["text"]
            for call in answer["tool_calls"]:
                name, args = call["function"]["name"], json.loads(call["function"]["arguments"])
                if report:
                    emit(type="tool_call", tool=name)
                try:
                    if name not in self.offered(role):
                        self.rule(instance, f"tool:{name}", False, code="TOOL_DISABLED")
                    result, status = self.use(role, instance, name, args), "completed"
                except Refused as error:
                    result, status = str(error), "error"
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                if report:
                    emit(type="tool_result", status=status)

    def use(self, role, instance, name, args):
        if name in ("read", "write"):
            return use_file(self.workspace, name, args)
        if name == "bash":  # no shell on Windows: the two commands of the rehearsal, four times as fast
            seconds, target = re.fullmatch(r"sleep (\d+)(?:; echo done > (\S+))?", args["command"]).groups()

            def work():
                time.sleep(int(seconds) / 4)
                if target:
                    (self.workspace / target).write_text("done\n", encoding="utf-8")
            if args.get("run_in_background"):
                self.start(work)
            else:
                work()
            return "started"
        if name == "ask_user_question":
            with self.lock:
                self.questions += 1
                key = f"q{self.questions}"
            self.event("host", "signal", kind="request", recipient="user", logical_id=key)
            self.event("host", "signal", kind="reply", sender="host", request_id=key)
            return "User unavailable."
        if name == "wait_agent":
            busy, end = self.busy, time.monotonic() + args["timeout_ms"] / 1000
            while self.busy and self.busy == busy and time.monotonic() < end:
                time.sleep(0.02)
            return "waited"
        if name == "team_delegate":
            post = args["post"]
            self.rule(instance, "delegate", post in self.posts, target=post)
            self.assign(post, f"Task {args['task_id']}\n{args['brief']}")
        elif name == "team_replace":
            self.rule(instance, "replace", args["post"] in self.posts, target=args["post"])
            self.assign(args["post"], f"You take over.\n{args['handoff']}", fresh=True)
        elif name == "team_reorganize":
            self.rule(instance, args["action"], True, target=args["post"])
            (self.posts.append if args["action"] == "add-post" else self.posts.remove)(args["post"])
        elif name == "team_review":
            return self.review(args)
        return "done"

    def start(self, work):
        self.threads.append(threading.Thread(target=work))
        self.threads[-1].start()

    def assign(self, post, text, fresh=False):
        """A new task for the instance on a post, which goes on in its own conversation, or for a new instance."""
        with self.lock:
            held = self.holds.get(post)
            if held is None or fresh:
                self.holds[post] = {"instance": f"session-{uuid.uuid4()}", "messages": [], "turn": threading.Lock()}
                self.event("host", "assign", post=post, instance=self.holds[post]["instance"],
                           previous=held["instance"] if held else None)
            held = self.holds[post]
            self.busy += 1

        def work():
            with held["turn"]:
                held["messages"].append({"role": "user", "content": text})
                self.converse(post, held["instance"], held["messages"])
            with self.lock:
                self.busy -= 1
        self.start(work)

    def review(self, args):
        """The packet first, the lead's own view only after the first judgement."""
        reviewer, stage = f"session-{uuid.uuid4()}", "initial"
        self.event("host", "invite", instance=reviewer)
        self.event(reviewer, "packet", stage=stage)
        messages = [{"role": "user", "content": "Review this packet: " + json.dumps({"brief": self.task})}]
        tools = [{"type": "function", "function": {"name": "review_submit"}}]
        while answer := self.call(reviewer, {"messages": messages, "tools": tools}):
            if not answer["tool_calls"]:
                return "reviewed"
            messages.append({"role": "assistant", "content": "", "tool_calls": answer["tool_calls"]})
            for call in answer["tool_calls"]:
                name, given = call["function"]["name"], json.loads(call["function"]["arguments"])
                result = "recorded"
                try:
                    if name != "review_submit":
                        self.rule(reviewer, f"tool:{name}", False, code="REVIEWER_READ_ONLY")
                    if given["stage"] != stage:
                        self.rule(reviewer, "judgment", False, code="DISCLOSURE_DENIED")
                    self.event(reviewer, "judgment", stage=stage)
                    if stage == "initial":
                        stage, result = "disclosure", "The lead's own view: " + args["explanations"]
                        self.event(reviewer, "packet", stage=stage)
                except Refused as error:
                    result = str(error)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})

    def run(self, task):
        self.task, instance = task, f"session-{uuid.uuid4()}"
        emit(type="session", sessionId=instance)
        self.event("host", "run-start", arm=self.arm, model_ref=self.manifest["model_ref"], posts=list(self.posts),
                   max_calls={"requested": self.manifest["max_calls"], "effective": self.limit}, utc=self.utc)
        self.event("host", "assign", post=self.owner, instance=instance, previous=None)
        if self.config.get("compaction"):  # a call that no script asked for
            self.call(instance, {"messages": [{"role": "user", "content": "Summarize."}]}, purpose="compaction")
        text = self.converse(self.owner, instance, [{"role": "user", "content": task}], report=True)
        for thread in self.threads:
            thread.join()
        self.event("host", "run-state", returned=True)
        self.record(type="end", events=self.count)
        if "observation" in self.config:
            wall = (time.perf_counter_ns() - self.began) // 1000
            Path(self.config["observation"]).write_text(json.dumps({
                "run_id": self.manifest["run_id"], "status": "unsettled", "first_stop": "other_return", "stop_spent_us": None,
                "spent_us": None, "wall_us": wall, "coverage": {"complete": False}, "artifact_refs": []}), encoding="utf-8")
        print("OS Optics managed run: " + json.dumps({
            "run_id": self.manifest["run_id"], "arm": self.arm, "events": self.count, "calls": self.calls, "spent_us": None,
            "coverage": {"observer": "attached" if self.stream else "absent"}}), file=sys.stderr, flush=True)
        emit(type="final", sessionId=instance, reason={"kind": "completed"}, text=text)
        return 0


def main():
    data, workspace, session = Path(argument("--data-dir")), Path(argument("--workspace")), argument("--session-id")
    if "--headless" not in sys.argv or sys.argv[-1] != "-":
        return 64
    task = sys.stdin.buffer.readline().decode()
    if task.startswith("stand-in:"):
        return behave(task.partition(":")[2].strip(), data)
    task += sys.stdin.buffer.read().decode()
    profile = (data / "dsh/profiles/headless/cordis.patch.yml").read_text(encoding="utf-8")
    url, model = re.search(r"baseURL: (\S+)", profile)[1], re.search(r"\n    model: (\S+)|model: ([\w.-]+)}", profile)
    model = model[1] or model[2]
    if "OS_OPTICS_RUN_MANIFEST" in os.environ:
        return Managed(url, model, workspace, profile).run(task)
    key = session or f"session-{uuid.uuid4()}"
    store = data / f"{key}.json"
    messages = json.loads(store.read_text(encoding="utf-8")) if session else []
    emit(type="session", sessionId=key)
    helpers = []

    def converse(messages, report):
        while True:
            answer = request(url, {"model": model, "messages": messages, "tools": TOOLS})
            messages.append({"role": "assistant", "content": answer["text"], "tool_calls": answer["tool_calls"]})
            if not answer["tool_calls"]:
                return answer["text"]
            for call in answer["tool_calls"]:
                name, args = call["function"]["name"], json.loads(call["function"]["arguments"])
                if report:
                    emit(type="tool_call", tool=name)
                if name in ("read", "write"):
                    result = use_file(workspace, name, args)
                else:
                    # like the runtime in the Full arm: the sender's name stands before the brief
                    brief = [{"role": "user", "content": f"Agent lead sent a message: {args['prompt']}"}]
                    helpers.append(threading.Thread(target=converse, args=(brief, False)))
                    helpers[-1].start()
                    result = "started"
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                if report and name == "write":  # like the runtime: the first brief comes back as quoted context
                    messages.append({"role": "user", "content": f'Requirement:\n1. d-1 "{messages[0]["content"][:60]}"'})
                if report:
                    emit(type="tool_result", status="completed")

    messages.append({"role": "user", "content": task})
    text = converse(messages, True)
    for helper in helpers:
        helper.join()
    store.write_text(json.dumps(messages), encoding="utf-8")
    emit(type="final", sessionId=key, reason={"kind": "completed"}, text=text)
    return 0


def behave(what, data):
    emit(type="session", sessionId="s-1")
    if what == "environment":
        emit(type="final", reason={"kind": "completed"}, text=json.dumps({"env": dict(os.environ), "argv": sys.argv[1:]}))
        return 0
    if what == "failure":
        print("not JSON", flush=True)
        return 7
    if what == "deaf":  # never reads its task to the end
        time.sleep(120)
    if what == "leave":  # returns at once and leaves a process in its group
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (data / "child.pid").write_text(str(child.pid))
        return 0
    if what == "tidy":  # like the runtime: the launcher ends first, its runtime then stops a tool in a session of its own
        code = ("import os, signal, subprocess, sys, time\n"
                "tool = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)\n"
                "def end(*_):\n    time.sleep(1.5); tool.kill(); tool.wait(); os._exit(0)\n"
                "signal.signal(signal.SIGTERM, end)\n"
                f"open({os.fspath(data / 'child.pid')!r}, 'w').write(str(tool.pid))\ntime.sleep(120)")
        subprocess.Popen([sys.executable, "-c", code])
        time.sleep(120)
    if what == "hang":  # a grandchild that would outlive a parent killed on its own
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (data / "child.pid").write_text(str(child.pid))
        time.sleep(120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
