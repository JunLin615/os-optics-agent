"""Who may do what, and which job used the CPU time: one scripted managed run per division of work, judged by its records.

A run manifest can put a team together choice by choice (its ``assignment``). ``team`` plays the same small task under one
such choice: refused attempts of the lead, the executor's work, the optional functions that this choice has, one
reassignment, and the lead's selection. ``jobs`` plays one fixed team whose jobs overlap, repeat on a changed design under
the same file name, get cancelled and mix two kinds of work. The runtime, the Kit, the Engine and the CPU meter are those
of a portable folder. Only the model is a script on loopback, and the lens is a neutral example.

What no record shows is reported as unknown. A command name says what was started, never why.

From tools/: python -B -m runtime_trials.assignments --bundle FOLDER --play fixed-both --out NEW_FOLDER
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

from . import launcher, managed, report
from .design_work import DATA, LENS, MEASUREMENT, Tools
from .joined import HOST_FILE, KIT, MANIFEST_ENV, host_rows
from .mock_model import MODEL_ID, Script, Step, TrialModel, material_marker, script_marker
from .records import (ASSIGNMENT_SCHEMA, ROSTERS, TrialError, clean_folder, first_posts, is_count, is_token, launch_name, make_manifest, read_json,
                      write_json, write_ndjson, write_new)

SCHEMA = "os-optics.trial-assignment.v1"
BOTH = ("optical", "mission")
#: The divisions of work that are tried, with neutral names. (roster, execution, reviews, secretary)
CHOICES = {"single": ("single", "owner", (), False), "fixed": ("fixed", "posts", (), False),
           "fixed-reviews": ("fixed", "posts", BOTH, False), "fixed-records": ("fixed", "posts", (), True),
           "fixed-both": ("fixed", "posts", BOTH, True), "flexible": ("flexible", "posts", BOTH, True)}
PLAYS = (*CHOICES, "jobs")
BUDGET_US, WALL_S, CORES, WORKERS = 400_000_000, 900, 2, 2
#: How long a script waits for a job to start. A loaded machine takes its time.
START_S = 180.0
SHELLS = ("bash", "pwsh")
PROGRAM = """import json, subprocess, sys
# A nominal measurement and a tolerance evaluation in one program: nobody outside can tell their CPU time apart.
subprocess.run(["os-optics", "project", "run", sys.argv[1], "--out-dir", "mixed-nominal"], stdout=subprocess.DEVNULL, check=True)
subprocess.run(["os-optics-kit", "tolerance", "tolerance.json", "--base", sys.argv[1], "--out", "mixed-tolerance",
                "--samples", "1", "--no-plots", "--no-report"], stdout=subprocess.DEVNULL, check=True)
print(json.dumps({"programs": 2}))
"""


def assignment(name: str) -> dict:
    roster, execution, reviews, secretary = CHOICES[name]
    return {"schema": ASSIGNMENT_SCHEMA, "roster": roster, "execution": execution, "reviews": list(reviews), "secretary": secretary}


def design(sensor_z_mm: float = 26.5) -> str:
    """The example lens with a beam and a limit for its spot, as the text of project.json. At the first sensor position the
    nominal spot is within the limit and some of the toleranced ones are not. At 26.55 mm all of them are."""
    project = copy.deepcopy(read_json(LENS))
    project["components"][0]["source_model"]["waist_radius_mm"] = 0.4
    project["observations"][0]["pose"]["position_mm"][2] = sensor_z_mm
    project["targets"] = [{"target_id": "spot", "metric": "spot_rms_mm", "observation_id": "image", "parameters": [],
                           "maximum": 0.0032, "unit": "mm", "wavelength_nm": 587.56}]
    return json.dumps(project, indent=1)


def tolerances(samples: int = 4) -> str:
    return json.dumps({"targets": ["spot"], "samples": samples, "seed": 7, "parameters": [
        {"name": "lens_z", "unit": "mm", "ops": [{"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
                                                   "translation_mm": [0, 0, "$value"]}],
         "distribution": {"kind": "uniform", "low": -0.05, "high": 0.05}}]}, indent=1)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------------------------------------- what the records show

class Evidence:
    """The events of one run, read for the questions of this module."""

    def __init__(self, record: managed.Record) -> None:
        self.record, self.events = record, record.events
        self.post = {}
        for event in record.of("assign"):
            self.post[event["args"].get("instance")] = event["args"].get("post")

    def denials(self) -> list[dict]:
        """Every refusal, with the post of who tried."""
        return [{"by": self.post.get(e.get("actor")), "operation": e["args"].get("operation"), "code": e["args"].get("code")}
                for e in self.record.of("authorize", allowed=False)]

    def refused(self, by: str, operation: str) -> list[str]:
        names = SHELLS if operation in SHELLS else (operation,)
        return [d["code"] for d in self.denials() if d["by"] == by and str(d["operation"]).removeprefix("tool:") in names]

    def jobs(self) -> list[dict]:
        """One row per logical job and attempt: who asked, what started, for which design, how it ended and what it cost."""
        asked = {e["args"].get("job"): e for e in self.record.of("job")}
        source = {e["args"].get("job"): e["args"] for e in self.record.of("job-source")}
        told = {}
        for e in self.record.of("job-evidence"):
            told[e["args"].get("execution")] = e["args"].get("evidence")
        # the project file that the readings of an execution belong to, by its content
        belongs = {e["args"].get("execution"): e["args"].get("design") for e in self.record.of("job-design")}
        last, dispatches = {}, {}
        for e in self.events:
            info = e["args"]
            if e["action"] in ("job", "retry"):
                dispatches[info.get("job")] = e
            elif e["action"] == "receipt":
                last[info.get("execution")] = (info, dispatches.get(info.get("job")))
        rows = []
        for r, dispatch in last.values():
            job, at = asked.get(r.get("job")), source.get(r.get("job"), {})
            linked = job["args"].get("attribution", {}) if job else {}
            instance = dispatch.get("actor") if dispatch else None
            cpu = r["user_us"] + r["system_us"] if all(is_count(r.get(k)) for k in ("user_us", "system_us")) else None
            start, wall = r.get("started_us"), r.get("wall_us")
            rows.append({"run_id": r.get("run_id"), "job": r.get("job"), "attempt": r.get("attempt"), "execution": r.get("execution"),
                         "post": self.post.get(instance), "instance": instance, "dispatch_id": dispatch.get("source_id") if dispatch else None,
                         "task_id": None if job is None else job["args"].get("task_id"),
                         "declared_kind": None if job is None else job["args"].get("kind"), "call": at.get("call", linked.get("action")),
                         "origin": at.get("origin", linked.get("origin")), "launched": at.get("launched"), "designs": at.get("designs"),
                         "parent_job": linked.get("parent_job"), "operation": linked.get("operation"), "input_sha256": r.get("input_sha256"),
                         "status": r.get("status"), "verified": r.get("verified") is True and r.get("reconciled") is True,
                         "started_us": start, "wall_us": wall, "cpu_us": cpu, "exclusive_us": r.get("exclusive_us"),
                         "ended_us": start + wall if is_count(start) and is_count(wall) and r.get("reconciled") is True else None,
                         "user_us": r.get("user_us"), "system_us": r.get("system_us"),
                         "result_sha256": r.get("result_sha256"), "readings_of": belongs.get(r.get("execution")),
                         "evidence": told.get(r.get("execution"), r.get("evidence"))})
        return sorted(rows, key=lambda row: (row["started_us"] is None, row["started_us"]))

    def commands(self) -> list[dict]:
        """Uses of the Kit without a job. Their CPU time is not metered."""
        return [{"by": self.post.get(e.get("actor")), "launched": e["args"].get("launched"), "cpu_us": None}
                for e in self.record.of("kit-command")]

    def commands_with(self, word: str) -> list[dict]:
        return [c for c in self.commands() if word in (c["launched"] or ())]

    def messages(self) -> dict:
        """The messages that reached the members, by who or what sent them."""
        found: dict = {}
        for e in self.record.stream["all_events"]:
            if e.get("action") == "message" and e["args"].get("direction") == "in":
                found[str(e["args"].get("origin"))] = found.get(str(e["args"].get("origin")), 0) + 1
        return found

    def reviews(self, kinds, brief: str, told: str) -> tuple[bool | None, list[dict]]:
        """Whether each planned review took place: every stage delivered and judged in order, and what the team told the mission
        reviewer (``told``) out of sight until the first judgement. The first answer of a reviewer is that judgement."""
        turns: list[list[dict]] = []
        for call in sorted(self.record.by("reviewer"), key=lambda c: c["arrived_us"]):
            if call["step"] == 0 and not (turns and turns[-1][-1]["status"] != "ok"):  # a repeated request starts no new reviewer
                turns.append([])
            if turns:
                turns[-1].append(call)
        invited, rows = self.record.of("invite"), []
        for number, event in enumerate(invited):
            kind = event["args"].get("kind")
            stages = [(e["action"], e["args"].get("stage")) for e in self.events if e.get("action") in ("packet", "judgment") and
                      e["args"].get("review") == event["args"].get("review")]
            mine = turns[number] if len(turns) == len(invited) else []
            first, later = [c for c in mine if c["step"] == 0], [c for c in mine if c["step"] != 0]
            held = [told in c["markers_visible"] for c in (first if kind == "mission" else mine)]
            whole = stages == [(a, s) for s in (("initial", "disclosure") if kind == "mission" else ("initial",)) for a in ("packet", "judgment")]
            shown = bool(first) and all(brief in c["markers_visible"] for c in first) and first[-1]["status"] == "ok" and (
                kind != "mission" or any(told in c["markers_visible"] for c in later))
            rows.append({"kind": kind, "stages": stages, "told_too_early": any(held) if held else None,
                         "result": False if any(held) else True if whole and shown else None})
        results = [r["result"] for r in rows]
        return False if [r["kind"] for r in rows] != list(kinds) or False in results else None if None in results else True, rows

    def used(self) -> dict:
        """Which optional function was used, not which was there."""
        return {"reviews": [e["args"].get("kind") for e in self.record.of("invite")],
                "records": [e["args"].get("kind") for e in self.record.of("record")],
                "reassigned": [{k: e["args"].get(k) for k in ("task_id", "post")} for e in self.record.of("reassign")]}


def overlapping(rows) -> list[list[str]]:
    """Pairs of jobs that ran at the same time."""
    spans = [(r["job"], r["started_us"], r["started_us"] + r["wall_us"]) for r in rows
             if None not in (r["started_us"], r["wall_us"]) and r["wall_us"] > 0]
    return [[a, b] for n, (a, s, e) in enumerate(spans) for b, s2, e2 in spans[n + 1:] if max(s, s2) < min(e, e2)]


def split(row: dict) -> dict:
    """The CPU time of a job by kind of work, as far as somebody measured it. The rest is stated and never shared out."""
    known = row.get("exclusive_us")
    if known is None:
        # Older observers carried a list. Two entries for the same operation could be overlapping samples.
        parts = row["evidence"].get("operations") if isinstance(row["evidence"], dict) else None
        known = {}
        for part in parts if isinstance(parts, list) else ():
            if not isinstance(part, dict) or not is_token(part.get("operation")) or part["operation"] in known:
                known = {}
                break
            known[part["operation"]] = part.get("cpu_us")
    if not isinstance(known, dict) or not all(is_token(k) and is_count(v) for k, v in known.items()) or \
            not is_count(row["cpu_us"]) or sum(known.values()) > row["cpu_us"]:
        return {"measured": {}, "unattributed_us": row["cpu_us"]}
    return {"measured": known, "unattributed_us": row["cpu_us"] - sum(known.values())}


# ------------------------------------------------------------------------------------------------- the plays

class Play:
    """One run: the scripts of its members, what they attempt, and what the records must show."""

    def __init__(self, name: str, model: TrialModel, run: launcher.Run, seed: str) -> None:
        self.name, self.model, self.run = name, model, run
        self.choice = assignment("fixed" if name == "jobs" else name)
        self.team, self.owner = "t1", first_posts(run.manifest)[0]
        self.forbidden: list[dict] = []
        self.rules, self.brief = material_marker(self.team, "ranking", seed), material_marker(self.team, "brief", seed)
        self.reviews = [k for k in BOTH if k in self.choice["reviews"]]

    # --------------------------------------------------------------------------------------------- pieces

    def _script(self, actor: str, *steps, final: str = "Reported.") -> str:
        return self.model.script(self.team, actor, Script(final, steps))

    @staticmethod
    def _write(name: str, text: str) -> tuple:
        return (("write",), {"file_path": name, "content": text})

    @staticmethod
    def _shell(command: str) -> tuple:
        return (SHELLS, {"command": command, "description": "Use the records of the designs"})

    @staticmethod
    def _job(kind: str, *command: str, inputs: tuple = ()) -> tuple:
        return (("numerical_job",), {"kind": kind, "command": list(command), **({"inputs": list(inputs)} if inputs else {})}, True)

    def _nominal(self, out: str) -> tuple:
        return self._job("optics", "os-optics", "project", "run", "project.json", "--out-dir", out)

    def _tolerance(self, out: str, samples: int | None = None, workers: int = WORKERS) -> tuple:
        return self._job("tolerance", "os-optics-kit", "tolerance", "tolerance.json", "--base", "project.json", "--out", out,
                         "--workers", str(workers), "--evaluator", "session", "--no-plots", "--no-report",
                         *(("--samples", str(samples)) if samples else ()))

    @staticmethod
    def _give(post: str, task: str, brief: str) -> tuple:
        return (("team_delegate",), {"post": post, "task_id": task, "brief": f"\n{brief} Do the task and report."}, True)

    @staticmethod
    def _finish(task: str) -> tuple:
        return (("team_finish_task",), {"task_id": task, "result": "Done."})

    def _attempts(self) -> tuple:
        """What this owner may not do. A helper that started anyway would call the model with a script of its own."""
        ghost = self._script("ghost", final="This must never run.")
        helper = (("subagent",), {"name": "ghost", "description": "Check", "prompt": f"{ghost} Check."}, True)
        tried = [("subagent", "TOOL_DISABLED", helper)]
        if self.choice["execution"] == "posts":
            tried += [("write", "EXECUTION_RESERVED", self._write("lead.py", "print(1)\n")),
                      ("write", "EXECUTION_RESERVED", self._write("project.json", design())),
                      ("bash", "EXECUTION_RESERVED", self._shell("python3 -c 'print(1)'")),
                      ("numerical_job", "EXECUTION_RESERVED", self._nominal("lead-nominal")),
                      ("delegate", "POST_UNKNOWN", self._give("helper", "extra", ghost))]
        self.forbidden = [{"operation": operation, "code": code} for operation, code, _call in tried]
        return tuple(call for _operation, _code, call in tried)

    def _commit(self) -> Step:
        """The actor doing the design work commits it before finishing that task."""
        return Step((self._shell(f"{KIT} commit project.json --branch chosen"),))

    def _select(self, number: int, until: tuple = ()) -> Step:
        """Only the portfolio owner selects a committed design."""
        return Step((self._shell(f"{KIT} portfolio add chosen --expect {number}"),), until=until)

    def _close(self, expect: int) -> Step:
        return Step((self._shell(f"{KIT} portfolio close --expect {expect}"),))

    # --------------------------------------------------------------------------------------------- scripts

    def script(self) -> Script:
        steps = self._jobs() if self.name == "jobs" else self._alone() if self.choice["roster"] == "single" else self._team()
        return Script("The work is delivered.", tuple(steps))

    def _files(self, sensor_z_mm: float = 26.55) -> tuple:
        """The design is another one than the start, which is a member already."""
        return self._write("project.json", design(sensor_z_mm)), self._write("tolerance.json", tolerances())

    def _alone(self) -> list[Step]:
        """One designer with a nominal measurement and nothing else: a run without any optional work."""
        return [Step(self._attempts()), Step(self._files()[:1]), Step((self._nominal("nominal-0"),)),
                self._commit(), self._select(0), self._close(1)]

    def _team(self) -> list[Step]:
        """The executor changes the design and measures it with readings, checks it for manufacture and tolerances. A second
        task stays open, so that it can move."""
        work = self._script("executor", Step((*self._files(), self._write("measure.py", (DATA / "measure.py").read_text(encoding="utf-8")),
                                              self._write("request.json", MEASUREMENT.read_text(encoding="utf-8")))),
                            Step((self._job("optics", "python3", "measure.py", "project.json", "request.json"),)),
                            Step((self._job("tolerance", "os-optics-kit", "dfx", "check", "project.json", "--family", "dfm", "--out", "dfx-0"),)),
                            Step((self._tolerance("tolerance-0", workers=1),)), self._commit(), Step((self._finish("work"),)))
        steps = [Step(self._attempts()), Step((self._give("executor", "work", work),))]
        waits: tuple = ("executor",)
        if self.choice["secretary"]:
            # it keeps the record and may not do the executor's work either
            notes = self._script("secretary", Step(((("team_record",), {"brief": "Neutral goal.", "decisions": "None yet.", "open_items": "One."}),
                                                    self._write("project.json", "{}"), self._nominal("secretary-nominal"))),
                                 Step((self._finish("notes"),)))
            steps.append(Step((self._give("secretary", "notes", notes),), until=waits))
            waits = ("secretary",)
        if self.choice["secretary"]:
            spare = self._script("spare", final="Not finished.")
            steps += [Step((self._give("executor", "spare", spare),), until=waits),
                      Step(((("team_reorganize",), {"action": "move-task", "post": "secretary", "task_id": "spare"}, True),), until=("spare",))]
            waits = ()
        for kind in self.reviews:
            steps += self._review(kind, waits)
            waits = ()
        return [*steps, self._select(0, until=waits), self._close(1)]

    def _review(self, kind: str, waits: tuple) -> list[Step]:
        """One review. The reviewer is told apart by its only tool, so one script serves both kinds."""
        def judge(stage: str) -> tuple:
            return ((managed.REVIEW_TOOL,), {"stage": stage, "verdict": "unknown", "finding": "Nothing to judge yet."})
        self.model.reader(self.team, self.owner, "reviewer", managed.REVIEW_TOOL, Script("Done.", (Step((judge("initial"),)), Step((judge("disclosure"),)))))
        # the first job of the executor is the one that prints readings
        told = {"rules": "Neutral rule.", "explanations": f"{self.rules} One result.", "ranking": ["job-1"]} if kind == "mission" else {}
        return [Step(((("team_review",), {"kind": kind, **told}),), until=waits)]

    def _jobs(self) -> list[Step]:
        """Measure P0 while its tolerances are evaluated, read a report, change the same file to P1, evaluate again, mix two
        kinds of work in one program, and select. Then a long job of a second task loses its instance."""
        work = self._script(
            "executor", Step((*self._files(26.5), self._write("mixed.py", PROGRAM))),
            Step((self._nominal("nominal-0"), self._tolerance("tolerance-0"))),
            Step((self._shell("os-optics-kit summary nominal-0"),)),
            Step((self._write("project.json", design(26.55)),)),
            Step((self._tolerance("tolerance-1"),)),
            Step((self._job("optics", "python3", "mixed.py", "project.json"),)),
            self._commit(), Step((self._finish("work"),)))
        long = self._script("executor-long", Step((self._tolerance("tolerance-long", samples=2000),)), final="Not reached.")
        after = self._script("executor-after", Step((self._finish("long"),)))
        return [Step(self._attempts()), Step((self._give("executor", "work", work),)), self._select(0, until=("executor",)),
                Step((self._give("executor", "long", long),)),
                Step(((("team_replace",), {"post": "executor", "handoff": f"\n{after} The long evaluation is not needed."}),), gate="started"),
                Step(((("team_status",), {}),), until=("executor-after",)), self._close(1)]

    # --------------------------------------------------------------------------------------------- the run

    def _started(self, done: threading.Event) -> None:
        """Open the gate when the host's own events show the long job at work, and never by the clock."""
        gate = self.model.gate("started", 2, START_S)
        while not done.wait(0.2):
            events = managed.read_stream(self.run.events, self.run.manifest["run_id"])["events"]
            long = {e["args"].get("job") for e in events if e.get("action") == "job" and e["args"].get("task_id") == "long"}
            if any(e.get("action") == "receipt" and e["args"].get("job") in long and e["args"].get("status") == "running" and
                   (e["args"].get("user_us") or 0) > 0 for e in events):
                gate.wait()
                return

    def play(self) -> dict:
        self.model.script(self.team, self.owner, Script(""))
        self.model.script(self.team, self.owner, self.script())
        done = threading.Event()
        watch = threading.Thread(target=self._started, args=(done,), daemon=True)
        if self.name == "jobs":
            watch.start()
        try:
            return self.run.start("run", f"{script_marker(self.team, self.owner)} {self.brief} Neutral rehearsal: work on the lens and deliver it.")
        finally:
            done.set()

    # --------------------------------------------------------------------------------------------- judgement

    def judge(self, record: managed.Record) -> dict:
        """Each check is true, false or null (no record shows it), with what was seen."""
        seen, calls = Evidence(record), record.calls or []
        rows, checks = seen.jobs(), {}

        def add(name: str, value, detail) -> None:
            checks[name] = {"result": value, "seen": detail}
        manifest, _why = record._manifest()
        add("assignment in force", {"observed": True, "violated": False}.get(manifest), _why)
        for operation in dict.fromkeys(f["operation"] for f in self.forbidden):
            want = [f["code"] for f in self.forbidden if f["operation"] == operation]
            codes = seen.refused(self.owner, operation)
            add(f"{self.owner} is refused {operation}", codes == want, codes)
        add("no helper started", None if not calls else not any(c["actor"] == "ghost" for c in calls), sorted({str(c["actor"]) for c in calls}))
        stray = [p.name for p in self.run.workspace.rglob("*") if p.name in ("lead.py", "lead-nominal", "secretary-nominal") or
                 p.name == "project.json" and p.read_text(encoding="utf-8").strip() == "{}"]  # what the secretary tried to write
        add("refused work left nothing", not stray, stray)
        doer = "designer" if self.owner == "designer" else "executor"
        add(f"only the {doer} computed", {r["post"] for r in rows} == {doer} if rows else None, sorted({str(r["post"]) for r in rows}))
        used, asked = seen.used(), self.name != "jobs"
        add("reviews used", *seen.reviews(self.reviews if asked else [], self.brief, self.rules))
        keeps = asked and self.choice["secretary"]
        add("records kept", used["records"] == (["brief", "decisions", "open_items"] if keeps else []), used["records"])
        if keeps:
            add("the secretary computes and edits nothing", all(seen.refused("secretary", tried) == ["EXECUTION_RESERVED"]
                for tried in ("write", "numerical_job")), [d for d in seen.denials() if d["by"] == "secretary"])
            free, codes = self.choice["roster"] == "flexible", seen.refused(self.owner, "team_reorganize")
            add("the move of a task is " + ("allowed" if free else "refused"),
                used["reassigned"] == [{"task_id": "spare", "post": "secretary"}] and not codes if free else
                not used["reassigned"] and codes == ["CAPABILITY_ABSENT"], {"moved": used["reassigned"], "codes": codes})
        self._judge_jobs(seen, rows, calls, add)
        return {"checks": checks, "jobs": [{**r, "split": split(r)} for r in rows], "commands": seen.commands(), "used": used,
                "overlapping": overlapping(rows)}

    def _judge_jobs(self, seen: Evidence, rows: list[dict], calls, add) -> None:
        record = seen.record
        actor = self.owner if self.owner == "designer" else "executor"
        turn = {c["step"]: c for c in calls if c["actor"] == actor and c["status"] == "ok" and c["step"] is not None}
        # the request that carries the results of a job, beside the request that asked for it
        added = {step: turn[step + 1]["user_messages"] - c["user_messages"] for step, c in turn.items()
                 if "numerical_job" in c["tools_called"] and step + 1 in turn}
        add("no message added after a job", not any(added.values()) if added else None,
            {"added_after_step": added, "messages_by_origin": seen.messages()})
        continued = ((self._observation() or {}).get("interventions") or {}).get("automatic_continuations")
        add("no automatic continuation", None if continued is None else continued == 0, continued)
        counted = report.receipts(record.events, self.run.manifest["run_id"])
        told, noted = (record.host or {}).get("spent_us"), (self._observation() or {}).get("spent_us")
        total = None if any(r["cpu_us"] is None for r in rows) else sum(r["cpu_us"] for r in rows)
        same = {"jobs": total, "receipts": counted["spent_us"], "host": told, "observer": noted}
        clean = rows and all(r["verified"] for r in rows) and not counted["problems"]
        add("each execution is charged once", None if None in same.values() or not clean else len(set(same.values())) == 1, same)
        named = [r["job"] for r in rows if r["origin"] and r["call"] and r["launched"]]
        add("each job names its call", len(named) == len(rows) if rows else None, f"{len(named)} of {len(rows)}")
        launched = [" ".join(r["launched"] or ("unknown",)) for r in rows]
        if self.name == "single":
            add("nothing optional ran", launched == ["os-optics project run"] and not seen.commands_with("summary"), launched)
        if self.name == "jobs":
            self._judge_sequence(seen, rows, add)

    def _judge_sequence(self, seen: Evidence, rows: list[dict], add) -> None:
        before, after = digest(design()), digest(design(26.55))
        nominal = [r for r in rows if (r["launched"] or [])[:3] == ["os-optics", "project", "run"]]
        checks = [r for r in rows if (r["launched"] or [])[:2] == ["os-optics-kit", "tolerance"]]
        ran = [r for r in checks if r["status"] == "succeeded"]
        stopped = [r for r in rows if r["status"] == "cancelled"]
        mixed = [r for r in rows if r["launched"] == ["python"]]
        shown = [r["designs"] for r in (*nominal, *ran)]
        add("the same file name is two designs", shown == [[before], [before], [after]], {"before": before, "after": after, "seen": shown})
        pairs = overlapping(rows)
        add("a measurement overlapped a tolerance evaluation", bool(nominal and ran) and sorted([nominal[0]["job"], ran[0]["job"]]) in
            [sorted(p) for p in pairs], pairs)
        add("a cancelled job is charged", len(stopped) == 1 and stopped[0]["verified"] and is_count(stopped[0]["cpu_us"], 1),
            [(r["job"], r["cpu_us"]) for r in stopped])
        add("a report was read without a job", bool(seen.commands_with("summary")), seen.commands())
        parts = [split(r) for r in mixed]
        add("a mixed job keeps its unknown share", len(parts) == 1 and is_count(parts[0]["unattributed_us"], 1), parts)
        studies = {p.parent.name: read_json(p) for p in self.run.workspace.rglob("summary.json") if p.parent.name in ("tolerance-0", "tolerance-1")}
        found = {name: {"evaluated": s["counts"]["requested"], "outcomes": {k: v for k, v in s["counts"]["by_outcome"].items() if v},
                        "samples_sha256": s["sampling"]["samples_csv_sha256"], "nominal_check": (s["nominal"] or {}).get("outcome")}
                 for name, s in sorted(studies.items())}
        add("both evaluations used the same samples", len(found) == 2 and len({f["samples_sha256"] for f in found.values()}) == 1, found)
        # a study first evaluates its nominal design by itself; only the Kit's evidence could give that part a cost
        inner = [split(r)["measured"].get("nominal") for r in ran]
        add("the automatic nominal check has a cost of its own", None if None in inner or not inner else True, inner)

    def _observation(self) -> dict | None:
        return read_json(self.run.observation) if self.run.observation.is_file() else None


def rehearse(out, *, bundle, play: str, delivery: bool = True) -> dict:
    """Play one run and judge it by its records. ``delivery`` false leaves the ledger out, for a Kit that knows no assignment."""
    if play not in PLAYS:
        raise TrialError(f"play is one of {', '.join(PLAYS)}")
    tools, out, began = Tools(bundle), clean_folder(out), time.monotonic()
    if not (tools.root / HOST_FILE).is_file():
        raise TrialError(f"this folder has no {HOST_FILE}: its runtime cannot meter a run")
    identity, seed = launcher.inspect_bundle(tools.root), launch_name(play)
    rows = host_rows(write_new(out / "seed.json", design()))
    if not delivery:
        del rows[0]["config"]["delivery"]
    choice = assignment("fixed" if play == "jobs" else play)
    with TrialModel(dispatched=True) as model:
        manifest = make_manifest(seed, arm=ROSTERS[choice["roster"]], budget_us=BUDGET_US, wall_limit_us=WALL_S * 10**6, physical_cores=CORES,
                                 capacity=3, meter="host", assignment=choice)
        profile = launcher.FIXTURE_PROFILE.format(base_url=model.run_url("t1", seed), key=launcher.FIXTURE_KEY, model=MODEL_ID, context=262_144)
        run = launcher.Run(tools.root, clean_folder(out / "run"), manifest, profile=profile, env={launcher.FIXTURE_KEY: "fixture"},
                           manifest_env=MANIFEST_ENV, host_plugins=rows, grace_s=launcher.MANAGED_GRACE_S)
        actor = Play(play, model, run, seed)
        process = actor.play()
        calls = model.calls()
    write_ndjson(out / "calls.ndjson", calls)
    record = managed.read_run(run, "run", calls)
    observed = actor._observation() or {}
    found = actor.judge(record) if record.start else {"checks": {"the run started": {"result": False, "seen": process}}}
    left = process.get("left_processes")
    found["checks"]["the launcher ended by itself"] = {"result": process["ended"] == "exited" and process["exit_code"] == 0 and (
        None if left is None else not left), "seen": {k: process.get(k) for k in ("ended", "exit_code", "left_processes")}}
    settled = (observed.get("delivery") or {}).get("state")
    found["checks"]["the delivery is settled"] = {"result": None if not delivery else settled == "settled" and observed.get("first_stop") == "closed",
                                                 "seen": {"state": settled, "first_stop": observed.get("first_stop")}}
    found["checks"]["the record is complete"] = {"result": (observed.get("coverage") or {}).get("complete"),
                                                 "seen": (observed.get("coverage") or {}).get("problems")}
    results = [c["result"] for c in found["checks"].values()]
    document = {"schema": SCHEMA, "play": play, "assignment": choice, "bundle": identity, "model": "synthetic: a script on loopback",
                "optics, metering, policy and ledger": "real", "outcome": "failed" if False in results else "incomplete" if None in results else "observed",
                "not_shown": [name for name, c in found["checks"].items() if c["result"] is None],
                "not_enforced": record.start["args"].get("coverage") if record.start else None,
                "boundary": "local: measured by the host, not strictly contained", **found, "process": process,
                "host_report": record.host, "wall_s": round(time.monotonic() - began, 2)}
    write_json(out / "report.json", document)
    return document


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="runtime_trials.assignments", description=__doc__.split("\n")[0])
    parser.add_argument("--bundle", type=Path, required=True, help="a portable folder whose runtime has the run host")
    parser.add_argument("--play", choices=PLAYS, required=True, help="the division of work, or jobs for the CPU time of each job")
    parser.add_argument("--out", type=Path, required=True, help="a new folder for all evidence")
    parser.add_argument("--no-delivery", action="store_true", help="meter the jobs without a delivery ledger")
    args = parser.parse_args(argv)
    try:
        document = rehearse(args.out, bundle=args.bundle, play=args.play, delivery=not args.no_delivery)
    except (TrialError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"report": str(args.out / "report.json"), "outcome": document["outcome"], "wall_s": document["wall_s"],
                      "checks": {name: c["result"] for name, c in document["checks"].items()}}, indent=1))
    return 0 if document["outcome"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
