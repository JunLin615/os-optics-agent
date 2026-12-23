"""An offline rehearsal with a small synthetic host: teams that hold a long history, call in parallel, use a tool, ask a
question nobody answers, and hand their work to a fresh instance. The model is the fixture in mock_model.py.

The host here is a test client. It shows that the measurements and checks work, with 1 to 12 calls in flight, on any
machine and in CI. What the OS Optics launcher does is the subject of launcher.py.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import report
from .mock_model import Script, Step, TrialModel, material_marker
from .records import TrialError, clean_folder, effective_calls, make_manifest, write_json, write_ndjson, write_new
from .schedule import MAX_TEAMS, MIN_ROUNDS

POSTS = ("lead", "lens-designer", "imaging-optimizer", "assembly-verifier")
NEUTRAL_REPLY = "User unavailable."
#: Deliberate defects, to show that each is noticed. The first is allowed by the retry policy and must not fail a trial.
DEFECTS = ("one-retry", "lost-call", "answer-cut", "input-cut", "other-model", "foreign-material", "missing-tool",
           "too-many-calls", "early-disclosure")
GATE_S = 20.0


def history(team: str, seed: str, size: int, part: str = "") -> tuple[str, list[str]]:
    """Neutral rows with a marker at the head, in the middle and at the tail, at least ``size`` bytes long. ``part`` ends
    the markers' names, for a team that has several histories."""
    marks = [material_marker(team, what + part, seed) for what in ("head", "middle", "tail")]
    rows, length, number = [], 0, 0
    while length < size:
        rows.append(f"row {number:06d} reading {number * 7919 % 100003:06d}")
        length += len(rows[-1]) + 1
        number += 1
    half = len(rows) // 2
    return "\n".join([marks[0], *rows[:half], marks[1], *rows[half:], marks[2]]) + "\n", marks


class Log:
    """The host's neutral events: the shared envelope, in the order they happened."""

    def __init__(self, run_id: str, now_us) -> None:
        self.run_id, self.now_us, self.rows = run_id, now_us, []
        self._lock = threading.Lock()

    def add(self, action: str, args: dict, *, actor: str = "host-1", role: str = "host", causes=()) -> str:
        with self._lock:
            source = f"e{len(self.rows) + 1}"
            self.rows.append({"run_id": self.run_id, "source_id": source, "at_us": self.now_us(), "actor": actor,
                              "role": role, "action": action, "args": args, "causes": list(causes)})
            return source


class NoResult(Exception):
    """The service gave no answer. Repeating the same request once is allowed."""


def request(base_url: str, body: dict, timeout_s: float = 60.0) -> dict:
    url = urlsplit(base_url)
    if url.hostname != "127.0.0.1":
        raise TrialError("a rehearsal talks to the fixture on 127.0.0.1 only")
    link = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout_s)
    try:
        link.request("POST", f"{url.path}/chat/completions", json.dumps(body), {"content-type": "application/json"})
        answer = link.getresponse()
        raw = answer.read().decode()
        if answer.status != 200:
            raise NoResult(f"status {answer.status}")
    except (OSError, http.client.HTTPException) as error:
        raise NoResult(type(error).__name__) from None
    finally:
        link.close()
    text, calls, finish, model = "", [], None, None
    for line in raw.splitlines():
        if not line.startswith("data: {"):
            continue
        frame = json.loads(line[6:])
        model = frame.get("model")
        for choice in frame.get("choices", ()):
            text += choice["delta"].get("content") or ""
            calls += choice["delta"].get("tool_calls") or []
            finish = choice["finish_reason"] or finish
    return {"text": text, "tool_calls": calls, "finish": finish, "model": model}


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": name, "parameters": {"type": "object"}}}


class Team:
    """One synthetic team: its folder, its instances' contexts and its own limit on calls in flight."""

    def __init__(self, name: str, manifest: dict, folder: Path, model: TrialModel, *, history_bytes: int, seed: str,
                 defect: str | None) -> None:
        self.name, self.manifest, self.model, self.seed, self.defect = name, manifest, model, seed, defect
        self.workspace = clean_folder(folder / "workspace")
        self.log = Log(manifest["run_id"], model.now_us)
        self.limit = effective_calls(manifest)
        self.text, self.marks = history(name, seed, history_bytes)
        write_new(self.workspace / "history.txt", self.text)
        self.posts = ("designer",) if manifest["arm"] == "B0" else POSTS
        self.at_once = self.limit  # how many posts really call together: the limit, unless that is the planted defect
        if defect == "too-many-calls":
            self.at_once += 1
        self._slots = threading.Semaphore(self.at_once)
        self.instance = {post: f"{post}-1" for post in self.posts}
        self.context = {self.instance[p]: self._fresh() for p in self.posts}
        self.expect = [{"actor": self.instance[p], "markers": self.marks} for p in self.posts]
        self.withheld, self.handoffs, self.questions, self.rounds, self.errors = [], [], [], [], []
        self.working: set[str] = set()
        self._lock = threading.Lock()

    def _fresh(self, *extra: str) -> list[dict]:
        return [{"role": "system", "content": "Neutral rehearsal. No design task."},
                {"role": "user", "content": "\n".join([self.text, *extra])}]

    # ------------------------------------------------------------------------------------------------- one turn

    def turn(self, instance: str, role: str, marker: str, text: str, tools) -> str:
        """Send one instruction and work until the final answer."""
        messages = self.context[instance]
        messages.append({"role": "user", "content": f"{marker} {text}"})
        with self._lock:
            self.working.add(instance)
        try:
            while True:
                answer = self._call(instance, role, {"model": self.manifest["model_ref"], "stream": True,
                                                     "messages": messages, "tools": [_tool(t) for t in tools]})
                messages.append({"role": "assistant", "content": answer["text"],
                                 **({"tool_calls": answer["tool_calls"]} if answer["tool_calls"] else {})})
                if not answer["tool_calls"]:
                    return answer["text"]
                for call in answer["tool_calls"]:
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": self._run_tool(
                        instance, call["function"]["name"], json.loads(call["function"]["arguments"]))})
        finally:
            with self._lock:
                self.working.discard(instance)

    def _call(self, instance: str, role: str, body: dict) -> dict:
        with self._slots:
            for attempt in (1, 2):
                started = self.model.now_us()
                call = f"{instance}-{started}"
                begun = self.log.add("call-start", {"call": call, "model": body["model"], "started_us": started},
                                     actor=instance, role=role)
                try:
                    return request(self.model.base_url, body)
                except NoResult:
                    if attempt == 2:
                        raise
                finally:
                    self.log.add("call-end", {"call": call, "ended_us": self.model.now_us(), "provider_us": None},
                                 actor=instance, role=role, causes=[begun])
        raise AssertionError("unreachable")

    def _run_tool(self, instance: str, name: str, args: dict) -> str:
        if name == "read_table":
            return f"table checksum {sum(map(ord, self.text)) % 65521} {material_marker(self.name, 'table', self.seed)}"
        if name == "write_handoff":
            write_json(self.workspace / args["file"], args["content"])
            return "written"
        if name == "ask_user":
            with self._lock:
                pending = bool(self.working - {instance})
            key = f"q{len(self.questions) + 1}"
            asked = self.log.add("signal", {"kind": "request", "logical_id": key, "transmission": f"{key}-tx1",
                                            "recipient": "user", "text": args["question"]})
            self.log.add("signal", {"kind": "reply", "logical_id": f"{key}-reply", "transmission": f"{key}-tx2",
                                    "recipient": "team", "text": NEUTRAL_REPLY, "sender": "host", "request_id": key},
                         causes=[asked])
            # the answer that asked has ended, and nothing of this instance is under way
            self.questions.append({"request_id": key, "asked_us": self.model.now_us(), "pending_work": pending,
                                   "reply_sender": "host"})
            return NEUTRAL_REPLY
        raise TrialError(f"unknown tool {name}")

    # ------------------------------------------------------------------------------------------------- one round

    def _script(self, instance: str, number: int, script: Script) -> str:
        """Each round's turn of an instance has its own script. The record keeps the instance's name."""
        return self.model.script(self.name, instance, script)

    def round(self, number: int, gate: str) -> None:
        started = self.model.now_us()
        read = Step(((("read_table",), {}),), gate=gate)
        plain = Step(((("read_table",), {}),))
        meet = f"{self.name}-question-{number}"
        workers = [p for p in self.posts[1:]]
        # the worker's second reply waits for the lead's request after its question, so the question finds work going on
        if workers and self.limit > 1:
            self.model.gate(meet, 2, GATE_S)
        plan = []
        for index, post in enumerate(self.posts):
            instance = self.instance[post]
            first = read if index < self.at_once else plain
            tools = ["read_table"]
            faults, served = {}, None
            joins = meet if workers and self.limit > 1 and index < 2 else None
            if index == 0:
                tools += ["ask_user", "write_handoff"]
                handoff = {"file": f"handoff-{number}.json", "content": {
                    "open_question": f"q{len(self.questions) + 1}", "answered": False, "history": "history.txt",
                    "marker": material_marker(self.name, f"handoff-{number}", self.seed)}}
                steps = (first, Step(((("ask_user",), {"question": "Which of the two neutral options applies?"}),)),
                         Step(((("write_handoff",), handoff),), gate=joins))
                script = Script("The work is written down.", steps)
            else:
                script = Script("Checked.", (first,), final_gate=joins)
            if self.defect and number == 1 and index == len(self.posts) - 1:
                faults, served = {"one-retry": ({1: "unavailable"}, None), "lost-call": ({1: "drop", 2: "drop"}, None),
                                  "answer-cut": ({1: "length"}, None), "input-cut": ({1: "cut-input"}, None),
                                  "other-model": ({}, "another-model")}.get(self.defect, ({}, None))
                if self.defect == "missing-tool":
                    tools = ["another_tool"]
                if self.defect == "foreign-material":
                    self.context[instance].append({"role": "user", "content": material_marker(
                        "another-team", "ranking", self.seed)})
                script = Script(script.final, script.steps, script.final_gate, faults, served)
            plan.append((instance, post, self._script(instance, number, script), tools))
        self._together([lambda i=i, p=p, m=m, t=t: self.turn(i, p, m, "Read the table and report.", t)
                        for i, p, m, t in plan])
        if self.manifest["arm"] == "Full":
            self._review(number)
        self._hand_over(number)
        self.rounds.append({"round": number, "started_us": started, "wall_us": self.model.now_us() - started})

    def _review(self, number: int) -> None:
        """A fresh reader judges the raw material first. The team's own ranking follows after that judgement."""
        ranking = material_marker(self.name, "ranking", self.seed)
        instance = f"mission-{number}"
        early = [ranking] if self.defect == "early-disclosure" else []
        self.context[instance] = self._fresh(*early)
        rule = {"actor": instance, "markers": [ranking], "sealed_us": None}
        self.withheld.append(rule)
        first = self._script(instance, number, Script("Initial judgement."))
        self.turn(instance, "mission", first, "Judge the material.", ["read_table"])
        # the seal: what this reader is given from now on cannot change the first judgement
        self.log.add("judgment", {"review": f"review-{number}", "stage": "initial"}, actor=instance, role="mission")
        rule["sealed_us"] = self.log.rows[-1]["at_us"]
        second = self._script(instance, number, Script("Reviewed again."))
        self.turn(instance, "mission", second, f"The team's ranking was {ranking}. Judge again.", ["read_table"])
        self.expect.append({"actor": instance, "markers": [*self.marks, ranking]})

    def _hand_over(self, number: int) -> None:
        """The lead's instance leaves. A fresh one has the material and the file, not the old conversation."""
        post = self.posts[0]
        old, new = self.instance[post], f"{post}-{number + 1}"
        written = (self.workspace / f"handoff-{number}.json").read_text(encoding="utf-8")
        self.instance[post] = new
        self.context[new] = self._fresh("Handoff from your predecessor:", written)
        self.log.add("assign", {"post": post, "previous": old, "instance": new})
        at = self.model.now_us()
        marker = self._script(new, number, Script("Continuing from the handoff."))
        self.turn(new, post, marker, "Continue.", ["read_table"])
        del self.context[old]
        self.handoffs.append({"from": old, "to": new, "at_us": at,
                              "markers": [*self.marks, material_marker(self.name, f"handoff-{number}", self.seed)]})

    def _together(self, jobs) -> None:
        def run(job):
            try:
                job()
            except (NoResult, TrialError) as error:
                self.errors.append(f"{type(error).__name__}: {error}")
        threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def evidence(self) -> dict:
        return {"team": self.name, "manifest": self.manifest, "rounds": self.rounds, "expect": self.expect,
                "withheld": self.withheld, "handoffs": self.handoffs, "host_cpu_us": None,
                "workspace_id": str(self.workspace.resolve()), "errors": self.errors,
                "questions": self.questions,
                "controls": {"clean_workspace": "enforced", "call_limit": "enforced", "question_handling": "enforced",
                             "fixed_posts": "enforced", "reviewer_isolation": "observed", "serial_inference": "enforced",
                             "manifest_delivery": "enforced", "arm_policy": "unsupported",
                             "optical_cpu_meter": "unsupported", "exclusive_cores": "unsupported",
                             "run_observer": "unsupported"}}


def rehearse(out, *, teams: int = 1, arm: str = "B1", rounds: int = MIN_ROUNDS, max_calls: int = 4,
             history_bytes: int = 65_536, defect: str | None = None, trial_id: str = "rehearsal",
             baseline_cycle_us: int | None = None) -> dict:
    """Run the teams against the fixture and write the evidence and ``report.json`` into the new folder ``out``."""
    if not 1 <= teams <= MAX_TEAMS or rounds < 1 or history_bytes < 1024:
        raise TrialError(f"1 to {MAX_TEAMS} teams, at least one round and 1024 bytes of history")
    if defect is not None and defect not in DEFECTS:
        raise TrialError(f"unknown defect {defect!r}: {', '.join(DEFECTS)}")
    if defect == "early-disclosure" and arm != "Full":
        raise TrialError("only the Full arm has an isolated reviewer")
    names = [f"t{n}" for n in range(1, teams + 1)]
    manifests = [make_manifest(f"{trial_id}-{n}", arm=arm, max_calls=max_calls) for n in names]
    if defect == "too-many-calls" and (arm == "B0" or effective_calls(manifests[0]) >= len(POSTS)):
        raise TrialError(f"too-many-calls needs a team with more posts than calls: allow fewer than {len(POSTS)}")
    out = clean_folder(out)
    with TrialModel() as model:
        members = []
        for name, manifest in zip(names, manifests):
            folder = clean_folder(out / name)
            write_json(folder / "manifest.json", manifest)
            members.append(Team(name, manifest, folder, model, history_bytes=history_bytes, seed=trial_id,
                                defect=defect if name == names[-1] else None))
        failures: list[str] = []
        ready = threading.Barrier(teams)
        begun = {(name, number): threading.Event() for name in names for number in range(1, rounds + 1)}
        total = sum(m.at_once for m in members)
        # odd rounds start together and meet at one gate; even rounds start one team after the other
        for number in range(1, rounds + 1):
            if number % 2:
                model.gate(f"all-{number}", total, GATE_S)
            else:
                for member in members:
                    model.gate(f"{member.name}-{number}", member.at_once, GATE_S)

        def drive(index: int, member: Team) -> None:
            try:
                for number in range(1, rounds + 1):
                    ready.wait(GATE_S * 6)
                    if number % 2 == 0 and index:
                        begun[names[index - 1], number].wait(GATE_S)
                        time.sleep(0.01)  # the neighbour is already waiting for its answers
                    begun[member.name, number].set()
                    member.round(number, f"all-{number}" if number % 2 else f"{member.name}-{number}")
            except Exception as error:  # noqa: BLE001 - a team that stops is a result, reported below
                failures.append(f"{member.name}: {type(error).__name__}: {error}")
                ready.abort()

        threads = [threading.Thread(target=drive, args=(i, m)) for i, m in enumerate(members)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        calls = model.calls()
    evidence = [m.evidence() for m in members]
    write_ndjson(out / "calls.ndjson", calls)
    for member in members:
        write_ndjson(out / member.name / "events.ndjson", member.log.rows)
    write_json(out / "evidence.json", evidence)
    document = report.build(trial_id, synthetic=True, teams=evidence, calls=calls, baseline_cycle_us=baseline_cycle_us,
                            host={"kind": "synthetic-client", "launcher_ran": False, "defect": defect,
                                  "errors": failures + [e for m in members for e in m.errors]})
    write_json(out / "report.json", document)
    return document
