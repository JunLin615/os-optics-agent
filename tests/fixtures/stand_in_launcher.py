"""A stand-in for the portable launcher in tests of tools/runtime_trials: the same command line and JSON lines, four
tools and a loop with the model. It shows how the trial driver starts, isolates, stops and reads a host. It is not the
OS Optics runtime and proves nothing about it.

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
from pathlib import Path

sys.path.insert(0, os.fspath(Path(__file__).resolve().parents[2] / "tools"))
from runtime_trials.rehearsal import request  # noqa: E402

TOOLS = [{"type": "function", "function": {"name": n}} for n in ("read", "write", "subagent")]


def emit(**row):
    print(json.dumps(row), flush=True)


def argument(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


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
                if name == "read":
                    lines = Path(args["file_path"]).read_text(encoding="utf-8").splitlines()
                    start = args.get("offset", 1) - 1
                    result = "\n".join(lines[start:start + args.get("limit", len(lines))])
                elif name == "write":
                    (workspace / args["file_path"]).write_text(args["content"], encoding="utf-8")
                    result = "written"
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
