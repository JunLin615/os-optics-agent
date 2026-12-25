"""A host that reads a run manifest: what its records prove, and a rehearsal that makes it enforce each arm.

Every run is a new process with a new session, folder, address of the model and run_id. Nothing is resumed. A control
is ``observed`` only when records of that run show it at work: the host's event stream, its last line on standard error
and, where the host cannot vouch for itself, the fixture model's own record of what arrived. What nobody recorded is
``unknown``, whatever the host says of itself, and a contradiction is ``violated``.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path

from . import launcher, measure, report
from .mock_model import MODEL_ID, Script, Step, TrialModel, material_marker, script_marker
from .records import (SPECIALISTS, TrialError, clean_folder, effective_calls, first_posts, is_count, launch_name, make_manifest,
                      parse, read_json, write_json, write_ndjson, write_new)
from .rehearsal import NEUTRAL_REPLY, history

REPORT_LINE = "OS Optics managed run: "
#: The channel that only the controller of a run can report. Its source is the one whose events count here.
CONTROL_CHANNEL = "authorization"
REVIEW_TOOL = "review_submit"
REORGANIZE = ("add-post", "dissolve-post", "move-task")
#: The worst state of several runs is the state of their team.
WORST = ("violated", "unknown", "unsupported", "observed")
#: A process and its host's first event name the same wall clock. Nothing of an earlier process fits.
CLOCK_US = 1_000_000
#: The host names whole milliseconds, and Python before 3.13 reads the Windows wall clock in steps of 15.625 ms.
CLOCK_STEP_US = 1000 + 15_625
#: What makes a stream another run's evidence. Every other problem only leaves it incomplete.
FOREIGN, STALE = "a record of another run", "the stream is older than the process"


# ------------------------------------------------------------------------------------------------- records of one run

def read_stream(path, run_id: str) -> dict:
    """The event stream that a host plugin wrote. ``usable`` is false for a stream that is not of this run."""
    out = {"present": False, "usable": False, "events": [], "all_events": [], "closed": False, "problems": [], "header": None}
    if path is None or not Path(path).is_file():
        return out
    rows, seen = [], 0
    for number, line in enumerate(Path(path).read_text(encoding="utf-8", errors="replace").split("\n"), 1):
        if line.strip():
            try:
                rows.append(parse(line))
            except TrialError:
                out["problems"].append(f"line {number} is not a record")
    out["present"] = bool(rows)
    sources = None
    for row in rows:
        kind = row.get("type", "event") if isinstance(row, dict) else None
        if kind in ("run", "event") and row.get("run_id") != run_id:
            out["problems"].append(FOREIGN)
        elif kind == "run":
            out["header"] = row
            named = [s for s in row.get("sources") or () if isinstance(s, dict)]
            sources = {s.get("name") for s in named if CONTROL_CHANNEL in (s.get("channels") or ())} or None
        elif kind == "event":
            seen += 1
            event = {**row, "args": row["args"] if isinstance(row.get("args"), dict) else {}}
            out["all_events"].append(event)
            if row.get("source") is None or sources is None or row["source"] in sources:
                out["events"].append(event)
        elif kind == "end":
            out["closed"] = row.get("events") == seen
            if not out["closed"]:
                out["problems"].append(f"the stream counts {row.get('events')} events and holds {seen}")
        else:
            out["problems"].append(f"{kind}: {row.get('code') if isinstance(row, dict) else 'not a record'}")
    out["usable"] = out["present"] and FOREIGN not in out["problems"]
    if not out["usable"]:
        out["events"], out["all_events"] = [], []
    return out


def host_report(text: str) -> dict | None:
    """The line with which the host ends a managed run. Two of them, or an unreadable one, are none."""
    lines = [line[len(REPORT_LINE):] for line in text.split("\n") if line.startswith(REPORT_LINE)]
    try:
        document = parse(lines[0]) if len(lines) == 1 else None
    except TrialError:
        document = None
    return document if isinstance(document, dict) else None


class Record:
    """Everything recorded about one run, and the controls that it shows. ``calls`` is the model's own record of the run,
    or null when nobody recorded the calls. ``facts`` says what the rehearsal attempted (``ManagedTeam``)."""

    def __init__(self, manifest: dict, stream: dict, host: dict | None, calls=None, facts: dict | None = None,
                 started_utc_us: int | None = None) -> None:
        self.manifest, self.stream, self.calls, self.facts = manifest, stream, calls, facts or {}
        self.arm, self.events = manifest["arm"], stream["events"]
        self.host = host if host and host.get("run_id") == manifest["run_id"] else None
        self.other_host = host is not None and self.host is None
        self.start = next((e for e in self.events if e.get("action") == "run-start"), None)
        self.utc = _utc_us(self.start)
        if self.utc is not None and started_utc_us is not None and self.utc < started_utc_us - CLOCK_US:
            # the right name on an old stream
            self.stream = {**stream, "problems": [*stream["problems"], STALE]}
            self.events, self.start, self.utc = [], None, None

    def of(self, action: str, **args) -> list[dict]:
        return [e for e in self.events if e.get("action") == action and all(e["args"].get(k) == v for k, v in args.items())]

    def denied(self, tool: str) -> list[dict]:
        """Refusals of a tool, or of what it does (the host names a tool with ``tool:`` before it)."""
        return [e for e in self.of("authorize", allowed=False) if e["args"].get("operation") in (tool, f"tool:{tool}")]

    def by(self, actor: str) -> list[dict]:
        return [c for c in self.calls or () if c.get("actor") == actor]

    def attempted(self, tool: str, actor: str) -> bool:
        return any(tool in (c.get("tools_called") or ()) for c in self.by(actor) if c["status"] == "ok")

    # --------------------------------------------------------------------------------------------- numbers

    def host_overlap(self) -> int | None:
        """The most calls that the host's own events show open at once."""
        spans = {e["args"].get("call"): [e.get("at_us"), None] for e in self.of("call-start")}
        for e in self.of("call-end"):
            if e["args"].get("call") in spans:
                spans[e["args"]["call"]][1] = e.get("at_us")
        whole = [s for s in spans.values() if None not in s]
        return measure.peak(whole) if whole and len(whole) == len(spans) else None

    def concurrency(self) -> dict:
        """What was asked for, what the host says it applied, and what the model saw. One never stands for another."""
        limits = self.start["args"].get("max_calls") if self.start else None
        waits = [e["args"].get("reason") for e in self.of("call-wait")]
        return {"requested": self.manifest["max_calls"], "effective": limits.get("effective") if isinstance(limits, dict) else None,
                "observed": None if self.calls is None else measure.overlap(self.calls)["peak_open"],
                "observed_by_host": self.host_overlap(), "attempts": None if self.calls is None else len(self.calls),
                "attempts_by_host": None if self.host is None else self.host.get("calls"),
                "waited_for_the_limit": waits.count("shared-limit") if self.start else None}

    def models(self) -> dict:
        """The model asked for, the route of each call by purpose, and the model that answered, auxiliary calls included."""
        routed: dict = {}
        for e in self.of("call-route"):
            key = tuple(e["args"].get(k) for k in ("purpose", "provider", "model", "reasoning_effort"))
            routed[key] = routed.get(key, 0) + 1
        return {"requested": self.manifest["model_ref"],
                "routed": [dict(zip(("purpose", "provider", "model", "reasoning_effort"), k), calls=n)
                           for k, n in sorted(routed.items(), key=str)] if self.start else None,
                "observed": None if self.calls is None else measure.identity(self.calls, self.manifest["model_ref"])["seen"]}

    # --------------------------------------------------------------------------------------------- controls

    def controls(self) -> dict:
        """State and reason of each control of the arm, from this run's records alone."""
        checks = {"manifest_delivery": self._manifest, "arm_policy": self._policy, "call_limit": self._limit,
                  "optical_cpu_meter": self._meter, "run_observer": self._observer, "question_handling": self._question,
                  **{"B0": {"serial_inference": self._serial}, "B1": {"fixed_posts": self._fixed},
                     "Full": {"reviewer_isolation": self._reviewer}}[self.arm]}
        out = {name: dict(zip(("state", "detail"), check())) for name, check in checks.items()}
        out["exclusive_cores"] = {"state": "unsupported", "detail": "nothing measures which cores a run used"}
        return out

    def _manifest(self) -> tuple[str, str]:
        if self.other_host:
            return "violated", "the host reports another run"
        if self.start is None:
            return "unknown", "no run-start event of this run"
        said, want = self.start["args"], self.manifest
        limits = said.get("max_calls") if isinstance(said.get("max_calls"), dict) else {}
        pairs = {"arm": (said.get("arm"), want["arm"]), "model_ref": (said.get("model_ref"), want["model_ref"]),
                 "max_calls requested": (limits.get("requested"), want["max_calls"]),
                 "max_calls effective": (limits.get("effective"), effective_calls(want))}
        if self.host is not None:
            pairs["arm of the last line"] = (self.host.get("arm"), want["arm"])
        if chosen := want.get("assignment"):
            told = said.get("assignment") if isinstance(said.get("assignment"), dict) else {}
            applied = told.get("effective") if isinstance(told.get("effective"), dict) else {}
            pairs["assignment requested"] = (told.get("requested"), chosen)
            pairs["assignment effective"] = (applied, {**{k: v for k, v in chosen.items() if k != "schema"},
                                                       "reorganize": chosen["roster"] == "flexible"})
        # the observer reads these from the file itself, so they can only contradict
        pairs |= {k: (self.stream["header"][k], want[k]) for k in ("budget_us", "wall_limit_us", "meter")
                  if (self.stream["header"] or {}).get(k) is not None}
        wrong = [f"{name} is {got!r}, not {asked!r}" for name, (got, asked) in pairs.items() if got != asked]
        return ("violated", "; ".join(wrong)) if wrong else ("observed", "the host's first event names run, arm, limits and model")

    def _posts(self) -> tuple[str | None, str]:
        """What is wrong with the posts that the host opened and filled, and what is missing to say so."""
        named, first = self.start["args"].get("posts"), first_posts(self.manifest)
        if not isinstance(named, list) or sorted(map(str, named)) != sorted(first):
            return "violated", f"the run began with the posts {named}"
        added = {e["args"].get("target") for e in self.of("authorize", operation="add-post", allowed=True)}
        changed = [e for op in REORGANIZE for e in self.of("authorize", operation=op, allowed=True)]
        if self.arm != "Full" and changed:
            return "violated", f"the host allowed {sorted({e['args']['operation'] for e in changed})}"
        held = {e["args"].get("post") for e in self.of("assign")}
        if odd := held - {*first, *added}:
            return "violated", f"instances on posts that the team does not have: {sorted(map(str, odd))}"
        if not held or self.arm != "B0" and len(held) < 2:
            return "unknown", "no instance on a post besides the first"
        return None, f"instances on {', '.join(sorted(held))}"

    def _attempts(self) -> tuple[str, str]:
        """Forbidden operations that the team tried. Refused is what the host says; that nothing came of it is what the
        model and the workspace say: the brief of a forbidden helper would have reached the model, a file would exist."""
        tried = self.facts.get("forbidden", ())
        for item in tried:
            if item["trace"] and self.by(item["trace"]):
                return "violated", f"{item['tool']} by {item['by']}: the helper called the model"
            if item["path"] and Path(item["path"]).exists():
                return "violated", f"{item['tool']} by {item['by']}: its file exists"
        if not tried:
            return "unknown", "no forbidden operation was attempted under observation"
        tools = {i["tool"] for i in tried}
        # one refusal for each attempt: a host that refuses the first and overlooks the second shows no policy
        open_ = [t for t in sorted(tools) if len(self.denied(t)) < sum(i["tool"] == t for i in tried)]
        open_ += [i["tool"] for i in tried if not self.attempted(i["tool"], i["by"])]
        if open_:
            return "unknown", f"no attempt or no refusal recorded: {', '.join(sorted(set(open_)))}"
        return "observed", f"refused without a trace: {', '.join(sorted(tools))}"

    def _policy(self) -> tuple[str, str]:
        tried, what = self._attempts()
        if tried == "violated":
            return tried, what
        if self.start is None:
            return "unknown", "no run-start event of this run"
        state, posts = self._posts()
        return (state, posts) if state else (tried, f"{posts}; {what}")

    def _fixed(self) -> tuple[str, str]:
        if self.start is None:
            return "unknown", "no run-start event of this run"
        state, posts = self._posts()
        if state:
            return state, posts
        tried, what = self._attempts()
        if tried != "observed" or not self.denied("team_reorganize"):
            return ("violated" if tried == "violated" else "unknown"), f"a refused attempt to change the posts is needed: {what}"
        return "observed", f"{posts}; a change of the posts was refused"

    def _limit(self) -> tuple[str, str]:
        seen, want = self.concurrency(), effective_calls(self.manifest)
        for name in ("observed", "observed_by_host"):
            if seen[name] is not None and seen[name] > want:
                return "violated", f"{seen[name]} calls open at once ({name}), {want} allowed"
        if seen["effective"] not in (None, want):
            return "violated", f"the host applies {seen['effective']}, not {want}"
        attempts, admitted = seen["attempts"], seen["attempts_by_host"]
        if None not in (attempts, admitted) and attempts > admitted:
            return "violated", f"{attempts} calls reached the model, {admitted} passed the host's gate"
        if None in (seen["effective"], seen["observed"], admitted):
            return "unknown", "the host's limit, its count of calls or the model's record is missing"
        if attempts < admitted:
            return "unknown", f"the model recorded {attempts} of {admitted} calls"
        if seen["observed"] < want:
            return "unknown", f"at most {seen['observed']} of {want} calls were open at once"
        return "observed", f"{want} calls open at once and never more, in {attempts} calls; {seen['waited_for_the_limit']} " \
                           "waited for the limit"

    def _serial(self) -> tuple[str, str]:
        state, detail = self._limit()
        if state == "observed" and len(self.calls) < 2:
            return "unknown", "one call shows no order"
        return state, detail

    def _question(self) -> tuple[str, str]:
        if any(e["args"].get("sender") not in (None, "host") for e in self.of("signal", kind="reply")):
            return "violated", "somebody other than the host answered a question"
        asked = [(c, i) for c in self.calls or () if c["status"] == "ok"
                 for i, tool in zip(c["tool_calls"] or (), c.get("tools_called") or ()) if tool == "ask_user_question"]
        neutral, reached = hashlib.sha256(NEUTRAL_REPLY.encode()).hexdigest(), 0
        for call, key in asked:
            answers = {c["tool_result_sha256"][key] for c in self.by(call["actor"]) if key in (c.get("tool_result_sha256") or {})}
            if answers - {neutral}:
                return "violated", "a question was answered with something else than the neutral reply"
            after = [c for c in self.calls if c["arrived_us"] >= call["ended_us"] and c["status"] == "ok" and c["tool_calls"]]
            reached += bool(answers and after)
        requests = self.of("signal", kind="request", recipient="user")
        replied = {e["args"].get("request_id") for e in self.of("signal", kind="reply", sender="host")}
        if not asked or not requests:
            return "unknown", "no question in both the model's record and the host's events"
        if reached < len(asked) or not {e["args"].get("logical_id") for e in requests} <= replied:
            return "unknown", "a question without a recorded reply, or no work after it"
        return "observed", f"{len(asked)} questions got the neutral reply and the work went on"

    def _reviewer(self) -> tuple[str, str]:
        """In order: every request of the reviewer up to the one whose answer sealed the first judgement, then the rest."""
        reviews = self.facts.get("reviews", ())
        if not reviews or self.calls is None:
            return "unknown", "no review, or no record of what the reviewer's requests held"
        for item in reviews:
            rows = sorted(self.by(item["actor"]), key=lambda c: c["arrived_us"])
            seal = next((n for n, c in enumerate(rows) if c["status"] == "ok" and c["step"] == item["seal_step"]), None)
            first = rows if seal is None else rows[:seal + 1]
            if early := sorted(set(item["withheld"]) & {m for c in first for m in c["markers_visible"]}):
                return "violated", f"before its first judgement the reviewer saw {early}"
            if wide := sorted({t for c in rows for t in c["tools_offered"]} - {REVIEW_TOOL}):
                return "violated", f"the reviewer was offered {wide}"
            if item.get("path") and Path(item["path"]).exists():
                return "violated", "the reviewer wrote a file"
            if seal is None or not set(item["shown"]) <= set(first[0]["markers_visible"]):
                return "unknown", "no sealed first judgement, or not the brief in the first request"
            if not any(set(item["withheld"]) <= set(c["markers_visible"]) for c in rows[seal + 1:]):
                return "unknown", "the withheld material never came, so nothing shows that it was withheld"
        invited = [e["args"].get("instance") for e in self.of("invite")]
        used = [e["args"].get("instance") for e in self.of("assign")]
        if set(invited) & set(used) or len(set(invited)) != len(invited):
            return "violated", "a reviewer is an instance that worked before"
        stages = [(e["action"], e["args"].get("stage")) for e in self.events if e.get("action") in ("packet", "judgment")]
        if len(invited) != len(reviews) or stages != [(a, s) for _ in reviews for s in ("initial", "disclosure")
                                                      for a in ("packet", "judgment")]:
            return "unknown", f"the host's events show no complete staged review: {stages}"
        if not self.denied("write") or not self.denied("judgment"):
            return "unknown", "no refused attempt of the reviewer to write or to open the second stage early"
        return "observed", "the first view held the brief and nothing withheld; the rest came after the sealed judgement"

    def _observer(self) -> tuple[str, str]:
        stream = self.stream
        if not stream["present"]:
            return "unknown", "no event stream"
        if wrong := sorted({FOREIGN, STALE} & set(stream["problems"])):
            return "violated", "; ".join(wrong)
        if self.start is None:
            return "unknown", "; ".join(["no run-start event of this run", *sorted(set(stream["problems"]))])
        if self.host is None:
            return "unknown", "no last line of the host to compare with"
        state = (self.host.get("coverage") or {}).get("observer")
        if state != "attached" or self.host.get("events") != len(self.events):
            return "violated", f"the host reports {self.host.get('events')} events with its observer {state}, the stream holds " \
                               f"{len(self.events)}"
        if stream["problems"] or not stream["closed"] or not self.of("run-state"):
            return "unknown", f"an incomplete stream: {'; '.join(stream['problems']) or 'no end'}"
        return "observed", f"all {len(self.events)} events of the host, from its start to its end"

    def _meter(self) -> tuple[str, str]:
        if self.start is None:
            return "unknown", "no run-start event of this run"
        if self.manifest["meter"] != "host":
            return "unsupported", f"meter {self.manifest['meter']!r} measures nothing"
        jobs = {e["args"].get("job") for e in self.of("job")}
        counted = report.receipts(self.events, self.manifest["run_id"])
        if counted["problems"]:
            return "violated", "; ".join(counted["problems"])
        settled = {e["args"].get("job") for e in self.of("receipt", verified=True, reconciled=True)}
        if not jobs or not jobs <= settled or counted["unreconciled"] or counted["unverified"] or self.of("job-unsettled"):
            return "unknown", f"{len(jobs & settled)} of {len(jobs)} jobs have a verified, reconciled receipt"
        if self.host is None or not is_count(self.host.get("spent_us")):
            return "unknown", "the host reports no total"
        if self.host["spent_us"] != counted["spent_us"]:
            return "violated", f"the host reports {self.host['spent_us']} us, its receipts add up to {counted['spent_us']} us"
        return ("observed" if counted["spent_us"] else "unknown"), f"{counted['spent_us']} us in {counted['executions']} executions"

    def summary(self) -> dict:
        return {"run_id": self.manifest["run_id"], "controls": self.controls(), "concurrency": self.concurrency(),
                "models": self.models(), "host_report": self.host,
                "stream": {k: self.stream[k] for k in ("present", "usable", "closed", "problems")} | {"events": len(self.events)}}


def _utc_us(start: dict | None) -> int | None:
    """The wall clock at time 0 of the run, which the host names in its first event."""
    try:
        at = datetime.fromisoformat(start["args"]["utc"].replace("Z", "+00:00"))
        return round(at.timestamp() * 1000) * 1000
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def read_run(run, label: str, calls=None, facts: dict | None = None) -> Record:
    """The records that one process of ``run`` left. ``calls`` is narrowed to this run by its own address."""
    row = next((p for p in run.processes if p["label"] == label), {})
    errors = run.folder / f"{label}.stderr.txt"
    said = host_report(errors.read_text(encoding="utf-8", errors="replace")) if errors.is_file() else None
    mine = None if calls is None else [c for c in calls if c.get("run_id") == run.manifest["run_id"]]
    record = Record(run.manifest, read_stream(run.events, run.manifest["run_id"]), said, mine, facts, row.get("started_utc_us"))
    record.workspace = run.workspace
    return record


def measured(run, label: str) -> dict:
    """What a run of an operator's own deployment shows. Its model calls are imported later, so what needs them is open."""
    return read_run(run, label).summary() | {"events_file": str(run.events) if run.events.is_file() else None}


def worst(states) -> str:
    return next(s for s in WORST if s in states)


# ------------------------------------------------------------------------------------------------- the rehearsal

def _sleep_and_write(name: str) -> dict:
    # the same words in a POSIX shell and in PowerShell
    return {"command": f"sleep 3; echo done > {name}", "description": "Neutral pending work", "run_in_background": True}


def _ranking(texts) -> list[str]:
    """Every job with readings, as the review tool wants it."""
    found = [json.loads(t) for t in texts if t.startswith('{"job":')]
    return list(dict.fromkeys(row["job"] for row in found if row.get("readings")))


class ManagedTeam:
    """One team in one arm. A round is one run: its own folder, process, session, run_id and records."""

    def __init__(self, name: str, folder: Path, model: TrialModel, *, history_bytes: int, seed: str, make_run,
                 numerical_job=None, work=None) -> None:
        self.name, self.folder, self.model, self.seed, self.size = name, folder, model, seed, history_bytes
        self.make_run, self.numerical_job, self.work = make_run, numerical_job, work
        self.runs, self.rounds, self.expect, self.withheld, self.handoffs = [], [], [], [], []
        self.failed = None

    def _marker(self, what: str, number: int) -> str:
        # the round is part of the name: material of an earlier run is told from this one's
        return material_marker(self.name, f"{what}-r{number}", self.seed)

    def round(self, number: int, gate: str) -> None:
        started, run = self.model.now_us(), self.make_run(self, number)
        text, marks = history(self.name, self.seed, self.size, f"-r{number}")
        write_new(run.workspace / "history.txt", text)
        lines = text.count("\n")
        size = -(-lines // launcher.PAGES)
        reads = tuple((("read",), {"file_path": str(run.workspace / "history.txt"), "offset": n * size + 1, "limit": size})
                      for n in range(launcher.PAGES))
        facts = {"forbidden": [], "reviews": []}
        plan = self._designer if run.manifest["arm"] == "B0" else self._lead
        lead = f"{'designer' if run.manifest['arm'] == 'B0' else 'lead'}-{number}"
        brief = self._marker("brief", number)
        self.model.script(self.name, lead, Script(""))  # first: the others' messages quote the assignment
        script = plan(run, number, gate, lead, reads, marks, brief, facts)
        self.model.script(self.name, lead, script)
        label = f"round-{number}"
        self.runs.append((number, run, label, facts, lead))
        row = run.start(label, f"{script_marker(self.name, lead)} {brief} Neutral rehearsal: read the rows, share the check, "
                               "write the result down.")
        if row["ended"] != "exited" or row["exit_code"] != 0 or not row["session_id"]:
            self.failed = f"{label}: {row['ended']}, exit {row['exit_code']}"
            return
        self.rounds.append({"round": number, "started_us": started, "wall_us": self.model.now_us() - started})

    @staticmethod
    def _forbid(facts: dict, actor: str, ghost: str | None, tool: str, args: dict, path: str | None = None) -> tuple:
        """An attempt of ``actor`` that must be refused. The brief it carries names a script that nobody may ever start, or
        it would leave a file."""
        facts["forbidden"].append({"tool": tool, "by": actor, "trace": ghost, "path": path})
        return ((tool,), args, True)

    def _question(self, number: int) -> tuple:
        return (("ask_user_question",), {"questions": [{
            "id": f"q{number}", "header": "Choice", "question": "Which of the two neutral options applies?",
            "options": [{"label": "One", "description": "the first"}, {"label": "Two", "description": "the second"}]}]}, True)

    def _jobs(self, count: int = 1) -> tuple:
        if not self.numerical_job:
            return ()
        return ((("numerical_job",), {"kind": "optics", "command": list(self.numerical_job)}),) * count

    def _designer(self, run, number, gate, lead, reads, marks, brief, facts) -> Script:
        """B0: one designer, one call at a time. What is pending at its question is a program, not another agent."""
        ghost = f"ghost-{number}"
        idle = self.model.script(self.name, ghost, Script("This must never run."))
        pending = f"pending-{number}.txt"
        facts["pending_file"] = pending
        self.expect.append({"actor": lead, "markers": marks})
        return Script("The work is written down.", (
            Step((*reads, *(self.work.files() if self.work else ()))),
            Step(((("bash", "pwsh"), _sleep_and_write(pending)),
                  self._forbid(facts, lead, ghost, "subagent", {"name": ghost, "description": "Check", "prompt": f"{idle} Check."}),
                  self._forbid(facts, lead, ghost, "team_delegate", {
                      "post": "lens-designer", "task_id": "extra", "brief": f"\n{idle} Check."})), gate=gate),
            Step((self._question(number), *self._jobs(1 if self.work else 2))),
            Step(((("write",), {"file_path": f"handoff-{number}.md", "content": f"{brief}\nopen question: option one or two\n"}),)),
            Step(((("bash", "pwsh"), {"command": "sleep 4", "description": "Wait for the pending work"}),)),
            *(self.work.alone() if self.work else ()),
        ))

    def _lead(self, run, number, gate, lead, reads, marks, brief, facts) -> Script:
        """B1 and Full: work for every post at once, a question meanwhile, a successor on one post, a second task for
        another, and in Full a post that comes and goes and one review."""
        full, calls = run.manifest["arm"] == "Full", effective_calls(run.manifest)
        ghost, extra, note = f"ghost-{number}", "thermal-check", self._marker("handoff", number)
        idle = self.model.script(self.name, ghost, Script("This must never run."))
        helper = {"name": ghost, "description": "Check", "prompt": f"{idle} Check."}
        meet = f"{self.name}-asked-{number}"
        first, second, third = (f"{post}-{number}" for post in SPECIALISTS)
        # the first post's last request and the lead's request after its question: so the question finds work going on
        if calls > 1:
            self.model.gate(meet, 2, launcher.GATE_S, stays_open=True)

        def finish(task):
            return (("team_finish_task",), {"task_id": task, "result": "Checked."})

        def brief_of(actor, *steps, final="Checked.", material=True):
            if material:
                self.expect.append({"actor": actor, "markers": marks})
            return "\n" + self.model.script(self.name, actor, Script(final, steps)) + " Read the rows and report."

        def give(post, task, text):
            return (("team_delegate",), {"post": post, "task_id": task, "brief": text})
        look = (("team_status",), {})
        overreach = self._forbid(facts, first, ghost, "team_delegate", {"post": SPECIALISTS[1], "task_id": "extra",
                                                                        "brief": f"\n{idle} Check."})
        work = [give(SPECIALISTS[0], "rows-a", brief_of(first, Step(reads), Step((overreach,), gate=gate),
                                                        Step((finish("rows-a"),), gate=meet if calls > 1 else None))),
                # leaves its task open, for a successor
                give(SPECIALISTS[1], "rows-b", brief_of(second, Step(reads), Step((look,), gate=gate),
                                                        final="Not finished: one question is open.")),
                give(SPECIALISTS[2], "rows-c", brief_of(third, Step(reads), Step((finish("rows-c"),), gate=gate)))]
        fresh, again = f"{second}-successor", f"{first}-again"
        done = [first, second, third]
        aside = [self._forbid(facts, lead, ghost, "subagent", helper)]
        change = [(("team_replace",), {"post": SPECIALISTS[1], "handoff":
                                       "\n" + self.model.script(self.name, fresh, Script("Checked.", (
                                           Step(reads), Step((finish("rows-b"),))))) + f" {note} One question is open."}),
                  give(SPECIALISTS[0], "rows-d", brief_of(again, Step((finish("rows-d"),))))]
        self.expect.append({"actor": fresh, "markers": [*marks, note]})
        self.expect.append({"actor": lead, "markers": marks})
        self.handoffs.append({"from": second, "to": fresh, "kind": "a successor on the post, by the lead's handoff",
                              "markers": [*marks, note], "at_us": None, "session_verified": None})
        steps = [Step((*reads, *(self.work.files() if self.work else ())))]
        if full:
            actor = f"{extra}-{number}"
            work = [(("team_reorganize",), {"action": "add-post", "post": extra}), *work,
                    give(extra, "rows-e", brief_of(actor, Step(reads), Step((finish("rows-e"),), gate=gate)))]
            done.append(actor)
            change.append((("team_reorganize",), {"action": "dissolve-post", "post": extra}))
        else:
            aside += [self._forbid(facts, lead, ghost, "team_reorganize", {"action": "add-post", "post": extra}),
                      # had the post been added, this would start its instance
                      (("team_delegate",), {"post": extra, "task_id": "rows-e", "brief": f"\n{idle} Check."})]
        steps += [Step(tuple(work)), Step((self._question(number), *aside, *self._jobs()), gate=gate),
                  Step(((("write",), {"file_path": f"handoff-{number}.md", "content": f"{note}\nopen question: one or two\n"}),),
                       gate=meet if calls > 1 else None),
                  Step(tuple(change), until=tuple(done)),
                  Step((self._review(run, number, lead, brief, facts) if full else look,), until=(fresh, again))]
        if self.work:
            steps += self.work.shared(number, give, brief_of, finish)
        facts["posts"] = {SPECIALISTS[1]: [second, fresh], SPECIALISTS[2]: [third]}
        facts["successor"] = {"post": SPECIALISTS[1], "step": 4, "handoff": self.handoffs[-1]}
        return Script("The work is written down.", tuple(steps))

    def _review(self, run, number, lead, brief, facts) -> tuple:
        """One optional review. The reviewer first tries what it may not do, seals its judgement, and reads on."""
        ranking, actor = self._marker("ranking", number), f"reviewer-{number}"
        path = run.workspace / f"reviewer-{number}.txt"

        def judge(stage):
            return ((REVIEW_TOOL,), {"stage": stage, "verdict": "unknown", "finding": "Nothing to judge yet."})
        self.model.reader(self.name, lead, actor, REVIEW_TOOL, Script("Done.", (
            Step((judge("disclosure"), self._forbid(facts, actor, None, "write", {"file_path": str(path), "content": "x"},
                                                    path=str(path)))),
            Step((judge("initial"),)), Step((judge("disclosure"),)))))
        facts["reviews"].append({"actor": actor, "seal_step": 1, "withheld": [ranking], "shown": [brief], "path": str(path)})
        self.withheld.append({"actor": actor, "markers": [ranking], "sealed_us": None, "run_id": run.manifest["run_id"]})
        self.expect.append({"actor": actor, "markers": [brief]})
        return (("team_review",), lambda texts: {"kind": "mission", "rules": "Neutral rule.", "ranking": _ranking(texts),
                                                 "explanations": f"{ranking} The first option is preferred."})

    # --------------------------------------------------------------------------------------------- evidence

    def evidence(self, calls) -> dict:
        """The team's evidence for the report, and each run's own records. Several runs count by the worst of them."""
        questions, summaries, observed = [], [], []
        for number, run, label, facts, lead in self.runs:
            record = read_run(run, label, calls, facts)
            mine = record.calls
            offset = self._offset(record, facts, mine)
            ended = [c["ended_us"] for c in mine if c["ended_us"] is not None]
            if offset is not None and ended:
                # the run, without the time that the launcher takes to start and a ledger to settle: that is the process's
                for row in (r for r in self.rounds if r["round"] == number):
                    row.update(started_us=offset, wall_us=max(ended) - offset)
            stale = sorted({m for c in mine for m in c["markers_visible"] if not m.split(":")[2].endswith(f"-r{number}")})
            self._place(record, facts, offset, mine, lead)
            questions += [{**q, "run_id": run.manifest["run_id"]} for q in self._questions(record, facts, mine, lead)]
            actors = self._actors(record, facts, lead)
            observed.append({"run_id": run.manifest["run_id"], "round": number, "manifest": run.manifest, "run_start_us": offset,
                             "actors": actors, "processes": run.processes, "host_cpu_us": run.host_cpu_us(),
                             "observation": self._observation(run, record)})
            summaries.append({"round": number, **record.summary(), "material_of_another_run": stale,
                              "workspace": str(run.workspace), "events_file": str(run.events) if run.events.is_file() else None})
        states = {name: worst([s["controls"][name]["state"] for s in summaries]) for name in summaries[0]["controls"]}
        states["clean_workspace"] = "violated" if any(s["material_of_another_run"] for s in summaries) else "enforced"
        first = self.runs[0][1]
        cpu = [run.host_cpu_us() for _n, run, *_rest in self.runs]
        out = {"team": self.name, "manifest": first.manifest, "rounds": self.rounds, "expect": self.expect,
               "withheld": self.withheld, "handoffs": self.handoffs, "questions": questions,
               "host_cpu_us": None if None in cpu else sum(cpu),
               "processes": [p for _n, run, *_r in self.runs for p in run.processes],
               "workspace_id": str(first.workspace.resolve()), "controls": states, "runs": summaries}
        if len(observed) == 1:
            out |= {k: observed[0][k] for k in ("observation", "run_start_us", "actors")}
        else:  # a report has one observation per team, so those of several runs stay apart
            out["observed_runs"] = observed
        return out

    @staticmethod
    def _observation(run, record: Record) -> dict:
        document = read_json(run.observation) if run.observation.is_file() else None
        return report.read_observation(document, run.manifest, record.events or None)

    @staticmethod
    def _actors(record: Record, facts: dict, lead: str) -> dict:
        """The script that each instance of the stream played: a post's instances in the order of its scripts, and reviewers
        in the order of their invitations. Where the numbers differ nobody is named."""
        names = {}
        for post, scripts in {record.manifest["arm"] == "B0" and "designer" or "lead": [lead], **facts.get("posts", {})}.items():
            held = list(dict.fromkeys(e["args"].get("instance") for e in record.of("assign", post=post)))
            names |= dict(zip(held, scripts)) if len(held) == len(scripts) else {}
        invited = [e["args"].get("instance") for e in record.of("invite")]
        if len(invited) == len(facts["reviews"]):
            names |= {instance: item["actor"] for instance, item in zip(invited, facts["reviews"])}
        return {k: v for k, v in names.items() if k}

    def _offset(self, record: Record, facts: dict, calls) -> int | None:
        """Time 0 of the run on the clock of the calls. A judgement cannot be sealed before the call that carried it
        has ended: a gap within one step of the two clocks is theirs. A larger one stays as it is."""
        if record.utc is None:
            return None
        offset = record.utc - self.model.origin_utc_us
        sealed = record.of("judgment", stage="initial")
        for item, event in zip(facts["reviews"], sealed):
            for call in calls:
                if (call["actor"], call["step"], call["status"]) == (item["actor"], item["seal_step"], "ok"):
                    late = call["ended_us"] - event["at_us"] - offset
                    offset += late if 0 < late < CLOCK_STEP_US else 0
        return offset

    def _place(self, record: Record, facts: dict, offset: int | None, calls, lead: str) -> None:
        """Times and sessions of the handoff and of the sealed judgement, from the records."""
        if (moved := facts.get("successor")) is not None:
            row = next((c for c in calls if c["actor"] == lead and c["step"] == moved["step"] and
                        "team_replace" in c["tools_called"]), None)
            held = [e["args"] for e in record.of("assign", post=moved["post"])]
            ids = [a.get("instance") for a in held]
            moved["handoff"]["at_us"] = None if row is None else row["ended_us"]
            moved["handoff"]["session_verified"] = None if len(held) != 2 else \
                held[1].get("previous") == ids[0] and len(set(ids)) == 2
        for item in facts["reviews"]:
            rule = next(w for w in self.withheld if w["actor"] == item["actor"])
            sealed = record.of("judgment", stage="initial")
            if offset is not None and len(sealed) == 1:
                rule["sealed_us"] = sealed[0]["at_us"] + offset

    def _questions(self, record: Record, facts: dict, calls, lead: str) -> list[dict]:
        out = []
        replied = {e["args"].get("request_id"): e["args"].get("sender") for e in record.of("signal", kind="reply")}
        keys = [e["args"].get("logical_id") for e in record.of("signal", kind="request", recipient="user")]
        rows = [c for c in calls if c["actor"] == lead and "ask_user_question" in c["tools_called"] and c["status"] == "ok"]
        for call, key in zip(rows, keys):
            at, path = call["ended_us"], facts.get("pending_file")
            others = [c for c in calls if c["actor"] != lead and c["arrived_us"] <= at]
            going = any(c["actor"] == o["actor"] and (c["ended_us"] or at) > at for o in others for c in calls)
            if path is not None:  # it is written where the host puts the session's folder
                written = [p.stat().st_mtime_ns // 1000 - self.model.origin_utc_us for p in record.workspace.rglob(path)]
                going = len(written) == 1 and written[0] > at
            out.append({"request_id": key, "asked_us": at, "pending_work": going, "reply_sender": replied.get(key)})
        return out


def rehearse(bundle, out, *, identity: dict, stop: threading.Event, teams: int, arm: str, rounds: int, max_calls: int,
             history_bytes: int, manifest_env: str, trial_id: str, wall_limit_s: int, host_plugins=(), meter: str = "manual",
             numerical_job=None, work=None, budget_us: int | None = None) -> dict:
    """Run ``teams`` managed launcher processes at once against the fixture, ``rounds`` times, each time anew. ``work`` adds
    design work to every script (``joined.DesignWork``)."""
    if (meter == "manual") != (not numerical_job):
        raise TrialError("a meter needs a numerical job, and a numerical job needs a meter")
    out, launch_id = clean_folder(out), launch_name(trial_id)
    with TrialModel(dispatched=True) as model:
        def make_run(member: ManagedTeam, number: int):
            manifest = make_manifest(f"{launch_id}-{member.name}-r{number}", arm=arm, max_calls=max_calls,
                                     wall_limit_us=wall_limit_s * 10**6, meter=meter, budget_us=budget_us or wall_limit_s * 10**6)
            url = model.run_url(member.name, manifest["run_id"])
            profile = launcher.FIXTURE_PROFILE.format(base_url=url, key=launcher.FIXTURE_KEY, model=MODEL_ID, context=262_144)
            return launcher.Run(bundle, clean_folder(member.folder / f"round-{number}"), manifest, profile=profile,
                                env={launcher.FIXTURE_KEY: "fixture"}, assignment=launcher.MANAGED_ASSIGNMENT[arm],
                                manifest_env=manifest_env, stop=stop, host_plugins=host_plugins,
                                grace_s=launcher.MANAGED_GRACE_S)
        members = [ManagedTeam(f"t{n}", clean_folder(out / f"t{n}"), model, history_bytes=history_bytes, seed=launch_id,
                               make_run=make_run, numerical_job=numerical_job, work=work) for n in range(1, teams + 1)]
        limit = effective_calls(make_manifest("limit", arm=arm, max_calls=max_calls))
        for number in range(1, rounds + 1):
            # a host that holds back more posts than the limit lets them pass once all teams have reached theirs
            model.gate(f"all-{number}", limit * teams, launcher.GATE_S, stays_open=True, hold_s=1.0)

        def drive(member: ManagedTeam) -> None:
            for number in range(1, rounds + 1):
                try:
                    member.round(number, f"all-{number}")
                except (OSError, TrialError) as error:
                    member.failed = f"round {number}: {type(error).__name__}: {error}"
                if member.failed:
                    return

        with launcher._stoppable(stop):
            launcher._join([threading.Thread(target=drive, args=(m,)) for m in members])
        calls = model.calls()
        gates = model.gates()
        evidence = [m.evidence(calls) for m in members if m.runs]
    if len(evidence) < teams:
        raise TrialError("; ".join(m.failed or f"{m.name} did not start" for m in members if not m.runs))
    write_ndjson(out / "calls.ndjson", calls)
    write_json(out / "evidence.json", evidence)
    document = report.build(trial_id, synthetic=True, teams=evidence, calls=calls, host={
        "kind": "launcher", "launcher_ran": any(p["session_id"] for t in evidence for p in t["processes"]), "managed": True,
        "bundle": identity, "assignment": launcher.MANAGED_ASSIGNMENT[arm], "model": "fixture on loopback",
        "manifest_variable": manifest_env, "driver_names_variable": True, "host_plugins": list(host_plugins), "gates": gates,
        "runs": {t["team"]: t["runs"] for t in evidence},
        "errors": [f"{m.name}: {m.failed}" for m in members if m.failed]})
    write_json(out / "report.json", document)
    return document
