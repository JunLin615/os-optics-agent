"""One trial as a report: evidence per team, named checks with three outcomes, and what is still missing.

A check passes, fails or is unknown. An exit code is recorded and proves nothing: a run's status and first stop come only
from the host's own observation record, and are unknown without it.
"""
from __future__ import annotations

import itertools

from . import measure, resources
from .records import FIXTURE_MODEL, MARKER, MAX_INT, TrialError, effective_calls, is_count, is_name, is_token
from .schedule import MIN_ROUNDS

TRIAL_SCHEMA = "os-optics.trial.v1"
#: What the host must enforce for the arm that the manifest names. ``enforced`` and ``observed`` satisfy a control.
CONTROLS = ("manifest_delivery", "arm_policy", "call_limit", "optical_cpu_meter", "exclusive_cores", "run_observer",
            "question_handling", "clean_workspace")
ARM_CONTROLS = {"B0": ("serial_inference",), "B1": ("fixed_posts",), "Full": ("reviewer_isolation",)}
CONTROL_STATES = ("enforced", "observed", "violated", "unsupported", "unknown")
OBSERVATION_KEYS = ("run_id", "status", "first_stop", "stop_spent_us", "spent_us", "wall_us", "coverage", "artifact_refs")
TERMINAL = ("succeeded", "failed", "cancelled", "transient")
#: Two recorders of one run may differ by this much at its start or end.
CLOCK_SLACK_US = 5_000_000
#: First stops that cut work off. After any other one, work that was still going on was given up.
CUTS = ("fatal_fault", "hard_boundary")
#: What a host says of itself when its stream starts, and the control that it thereby does not have.
WITHOUT = {("observer", "absent"): "run_observer", ("numerical", "unmetered"): "optical_cpu_meter",
           ("physical_cores", "not-enforced-here"): "exclusive_cores"}
#: The host that writes its own evidence as it runs its script (rehearsal.py). It has no sessions and no observer.
OWN_HOST = "synthetic-client"
#: What every round holds after the warm-up (schedule.ROUND), and an answer that began and ended in it.
PARTS = ("answer", "long_history", "requested_overlap", "tool_result", "handoff")


def required_controls(arm: str) -> tuple:
    return CONTROLS + ARM_CONTROLS[arm]


# ------------------------------------------------------------------------------------------------- run observation

def receipts(events, run_id: str) -> dict:
    """Optical CPU from cumulative receipts, each execution counted once. A cross-check of the observer's total, not a
    second ledger: counters that went backwards or belong to another run make the total unknown."""
    latest, problems = {}, []
    for event in events:
        if not isinstance(event, dict) or event.get("action") != "receipt":
            continue
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        key = args.get("execution")
        if event.get("run_id") != run_id or args.get("run_id") != run_id:
            problems.append("a receipt of another run")
            continue
        if not is_token(key) or not all(is_count(args.get(k)) for k in ("user_us", "system_us")):
            problems.append("an unreadable receipt")
            continue
        before = latest.get(key)
        if before and any(args[k] < before[k] for k in ("user_us", "system_us")):
            problems.append(f"{key}: a counter went backwards")
            continue
        latest[key] = args
    open_ = sorted(k for k, a in latest.items() if a.get("status") not in TERMINAL or a.get("reconciled") is not True)
    unverified = sorted(k for k, a in latest.items() if a.get("verified") is not True)
    return {"executions": len(latest), "problems": sorted(set(problems)), "unreconciled": open_,
            "unverified": unverified,
            "spent_us": None if problems or unverified or not latest else
            sum(a["user_us"] + a["system_us"] for a in latest.values())}


def advanced(asked_us, readings, started_us, cores: int) -> bool | None:
    """Whether a job that was cancelled had worked on after a question. Its CPU must have grown by more than ``cores`` could
    have spent between the last reading before the question and the question itself. Without readings nobody can say."""
    if asked_us is None or not readings or any(None in r for r in readings):
        return None
    readings = sorted(readings)
    if started_us is not None and started_us >= asked_us:
        return readings[-1][1] > 0
    before = [r for r in readings if r[0] <= asked_us]
    if not before:
        return None
    grown = readings[-1][1] - before[-1][1]
    return False if grown <= 0 else True if grown > cores * (asked_us - before[-1][0]) else None


def timeline(events, run_id: str, cores: int = 1) -> dict:
    """What the event stream says about time, on the run's own clock: numerical work, questions to the user with the
    reply they got, the first judgements that were sealed and who took over from whom. Also what the host says it does not
    enforce, and the calls it allows at once. A value that an event does not give is null."""
    work, asked, sealed, cpu, posts, without, allowed = {}, {}, [], {}, [], set(), None
    for event in events:
        if not isinstance(event, dict) or event.get("run_id") != run_id:
            continue
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        at = event["at_us"] if is_count(event.get("at_us")) else None
        action = event.get("action")
        if action == "receipt" and is_token(args.get("execution")):
            row = work.setdefault(args["execution"], {"started_us": args["started_us"] if is_count(args.get("started_us"))
                                                      else at, "settled": False, "ended_us": None, "cancelled": False})
            spent = [args.get(k) for k in ("user_us", "system_us")]
            cpu.setdefault(args["execution"], []).append((at, sum(spent) if all(map(is_count, spent)) else None))
            if args.get("status") in TERMINAL and not row["settled"]:
                row.update(settled=True, ended_us=at, cancelled=args["status"] == "cancelled")
        elif action == "signal" and args.get("kind") == "request" and args.get("recipient") == "user" and \
                is_name(args.get("logical_id")):
            asked.setdefault(args["logical_id"], {"request_id": args["logical_id"], "asked_us": at, "reply_sender": None})
        elif action == "signal" and args.get("kind") == "reply" and args.get("request_id") in asked and \
                is_name(args.get("sender")):
            row = asked[args["request_id"]]
            # one reply from anybody but the host is enough, also after the host's own
            row["reply_sender"] = args["sender"] if row["reply_sender"] in (None, "host") else row["reply_sender"]
        elif action == "judgment" and args.get("stage") == "initial" and is_name(event.get("actor")):
            sealed.append({"actor": event["actor"], "at_us": at})
        elif action == "assign" and is_name(args.get("instance")):
            posts.append({"previous": args.get("previous"), "instance": args["instance"], "at_us": at})
        elif action == "run-start":
            says = args.get("coverage") if isinstance(args.get("coverage"), dict) else {}
            without |= {control for (key, word), control in WITHOUT.items() if says.get(key) == word}
            limit = args.get("max_calls") if isinstance(args.get("max_calls"), dict) else {}
            allowed = limit["effective"] if is_count(limit.get("effective"), 1) else None
    for row in asked.values():
        row["worked_on"] = {k: advanced(row["asked_us"], cpu[k], w["started_us"], cores) for k, w in work.items()
                            if w["cancelled"]}
    return {"work": [{"execution": k, **v} for k, v in work.items()], "questions": list(asked.values()), "judgments": sealed,
            "assignments": posts, "not_enforced": sorted(without), "host_calls": allowed}


def read_observation(document, manifest: dict, events=None) -> dict:
    """The observer's report ``{run_id, status, first_stop, stop_spent_us, spent_us, wall_us, coverage,
    artifact_refs}``, checked against the manifest and, when given, the receipts in its event stream."""
    if document is None:
        document = {}
    elif not isinstance(document, dict) or document.get("run_id") != manifest["run_id"]:
        raise TrialError(f"the observation is not of run {manifest['run_id']}")
    problems = []
    for key in ("stop_spent_us", "spent_us", "wall_us"):
        if document.get(key) is not None and not is_count(document[key]):
            raise TrialError(f"observation: {key} must be an integer or null")
    for key in ("status", "first_stop"):
        if document.get(key) is not None and not isinstance(document[key], str):
            raise TrialError(f"observation: {key} must be text or null")
    evidence = document.get("stop_evidence")
    stop_at = evidence.get("at_us") if isinstance(evidence, dict) else None
    if stop_at is not None and not is_count(stop_at):
        raise TrialError("observation: the time of the stop must be an integer or null")
    spent, stop_spent, stop = document.get("spent_us"), document.get("stop_spent_us"), document.get("first_stop")
    if None not in (spent, stop_spent) and stop_spent > spent:
        problems.append("the stop spent more than the run")
    if document.get("status") == "invalid":
        problems.append("the observer calls the run invalid")
    if stop is None and stop_spent is not None:
        problems.append("spend at a stop that was not observed")
    human = document["interventions"].get("human_replies") if isinstance(document.get("interventions"), dict) else None
    if human is not None and not is_count(human):
        raise TrialError("observation: human_replies must be an integer or null")
    counted = None if events is None else receipts(events, manifest["run_id"])
    if counted:
        problems += counted["problems"]
        if None not in (spent, counted["spent_us"]) and spent != counted["spent_us"]:
            problems.append(f"the observer's {spent} us differ from the receipts' {counted['spent_us']} us")
    return {"present": bool(document), "status": document.get("status") or "unknown", "first_stop": stop or "unknown",
            "stop_spent_us": stop_spent, "spent_us": spent, "wall_us": document.get("wall_us"),
            # the observer's elapsed time runs to the first stop
            "stop_at_us": None if stop is None else document.get("wall_us") if stop_at is None else stop_at,
            "coverage": document.get("coverage"), "artifact_refs": document.get("artifact_refs"),
            "human_replies": human, "receipts": counted,
            **timeline(events or (), manifest["run_id"], manifest["physical_cores"]), "problems": problems}


# ------------------------------------------------------------------------------------------------- one team

def check_evidence(evidence: dict) -> None:
    """The parts of a team's evidence that an operator may write by hand. A slip in them must not look like a pass."""
    def times(row, field, *keys):
        for key in keys:
            if row.get(key) is not None and not is_count(row[key]):
                raise TrialError(f"evidence of {evidence['team']}: {field}: {key} must be an integer or null")

    def rows(field, *names):
        value = evidence.get(field)
        where = f"evidence of {evidence['team']}: {field}"
        if not isinstance(value or [], list) or not all(isinstance(r, dict) for r in value or []):
            raise TrialError(f"{where} must be a list of objects")
        for row in value or []:
            if bad := [n for n in names if not is_name(row.get(n))]:
                raise TrialError(f"{where}: {bad[0]} must be a name")
            if field in ("expect", "handoffs", "withheld"):
                marks = row.get("markers")
                if not isinstance(marks, list) or not all(isinstance(m, str) and MARKER.fullmatch(m) for m in marks):
                    raise TrialError(f"{where}: markers must be a list of mk:<team>:<name>")
        return value or []

    rows("expect", "actor")
    for row in rows("withheld", "actor"):
        times(row, "withheld", "sealed_us")
    for row in rows("handoffs", "from", "to"):
        times(row, "handoffs", "at_us")
        if row["from"] == row["to"]:
            raise TrialError(f"evidence of {evidence['team']}: a handoff goes from one actor to another")
        if row.get("session_verified") not in (None, True, False):
            raise TrialError(f"evidence of {evidence['team']}: session_verified is true, false or null")
    start = evidence.get("run_start_us")
    if start is not None and (type(start) is not int or abs(start) > MAX_INT):
        raise TrialError(f"evidence of {evidence['team']}: run_start_us must be an integer or null")
    for row in rows("rounds"):
        times(row, "rounds", "started_us")
        if "wall_us" not in row or row["wall_us"] is not None and not is_count(row["wall_us"], 1):
            raise TrialError(f"evidence of {evidence['team']}: a round needs wall_us, a positive integer or null")
    for row in rows("questions", "reply_sender"):
        times(row, "questions", "asked_us")
    known = {*CONTROLS, *(name for names in ARM_CONTROLS.values() for name in names)}
    for controls in (evidence.get("controls", {}), evidence.get("claimed_controls", {})):
        if not isinstance(controls, dict) or (unknown := sorted(set(controls) - known)):
            raise TrialError(f"evidence of {evidence['team']}: unknown controls {unknown if isinstance(controls, dict) else ''}")
        if bad := [state for state in controls.values() if state not in CONTROL_STATES]:
            raise TrialError(f"evidence of {evidence['team']}: unknown state {bad[0]!r} of a control")
    actors = evidence.get("actors") or {}
    if not isinstance(actors, dict) or not all(is_name(n) for pair in actors.items() for n in pair) or \
            len(set(actors.values())) != len(actors):
        raise TrialError(f"evidence of {evidence['team']}: actors gives each instance of the event stream its own actor name")


def material(calls, expect) -> list[dict]:
    """For each actor that must hold material: was it all visible once, and in every later call of that actor?"""
    out = []
    calls = sorted(calls, key=lambda c: c["arrived_us"])  # an imported file may hold the newest first, or two logs
    for item in expect:
        rows = [c for c in calls if c.get("actor") == item["actor"] and c["status"] == "ok"]
        want = set(item["markers"])
        if not want or not rows or any(c.get("markers_visible") is None for c in rows):
            out.append({**item, "visible": None, "lost": None})
            continue
        first = next((i for i, c in enumerate(rows) if want <= set(c["markers_visible"])), None)
        best = set().union(*(set(c["markers_visible"]) for c in rows)) & want
        later = rows[first:] if first is not None else []
        lost = sorted({m for c in later for m in want - set(c["markers_visible"])} | (want - best))
        out.append({**item, "visible": first is not None and not lost, "lost": lost})
    return out


def foreign(calls, team: str) -> list[str] | None:
    """Markers of another owner that a call of this team carried. Null when none was seen and a call did not say."""
    seen = sorted({m for c in calls for m in c.get("markers_visible") or () if m.split(":")[1] != team})
    return seen or (None if not calls or any(c.get("markers_visible") is None for c in calls) else [])


def right_session(handoff: dict, team: dict) -> bool | None:
    """Whether the recipient really was another session than the giver, or the same one if that was the handoff. The host's
    stream shows it by its assignment, and the driver says so for the processes it started or the records it read. The word of
    somebody who wrote the handoff ``by_hand`` needs one of them. The session ids of the processes can refute anybody."""
    said, same = handoff.get("session_verified"), str(handoff.get("kind") or "").startswith("same session")
    if said is False:
        return False
    for row in team["assignments"]:
        if not same and row["instance"] == handoff["to"] and row["previous"] == handoff["from"]:
            return True
    if said is None:
        return None
    ran = [p for p in team["processes"] if p.get("session_id")]
    if same:
        back = [p["session_id"] == p["resumed"] for p in ran if p.get("resumed")]
        shown = True if back and sum(back) >= team["same_sessions"] else False if False in back else None
    else:
        ids = {p["session_id"] for p in ran}
        shown = False if len(ids) == 1 < len(ran) else True if len(ids) > team["new_sessions"] else None
    return True if shown is None and not handoff.get("by_hand") else shown


def handed_over(calls, handoff: dict, team: dict | None = None) -> dict:
    """Whether the recipient got the material by this handoff: after it, all markers are there and stay, and at least one
    was not there before. A recipient that knew everything already shows no transfer, and one that should have only the files
    fails if its requests hold a marker before any tool gave it something. A session that had to be the same one, or a new
    one, and was not, fails whatever the model saw. ``team`` is what the sessions are checked against, None for a host that
    has no sessions."""
    at, want = handoff.get("at_us"), set(handoff["markers"])
    # a request that got no answer was read as well
    mine = [c for c in calls if c.get("actor") == handoff["to"]]
    out = {**handoff, "recovered": None, "lost": None, "new": None}
    if at is not None and all(c.get("markers_visible") is not None for c in mine):
        held = material([c for c in calls if c["arrived_us"] >= at], [{"actor": handoff["to"], "markers": handoff["markers"]}])[0]
        new = sorted(want - {m for c in mine if c["arrived_us"] < at for m in c["markers_visible"]})
        giver = any(c.get("actor") == handoff["from"] and c["status"] == "ok" and c["ended_us"] <= at for c in calls)
        out |= {"lost": held["lost"], "new": new, "recovered": held["visible"] if not held["visible"] or new and giver else None}
        if "files only" in str(handoff.get("kind") or ""):
            unread = list(itertools.takewhile(lambda c: not c.get("tool_results"), sorted(mine, key=lambda c: c["arrived_us"])))
            if any(want & set(c["markers_visible"]) for c in unread):
                out["recovered"] = None if any(c.get("tool_results") is None for c in unread) else False
    session = handoff.get("session_verified", True) if team is None else right_session(handoff, team)
    if session is not True:
        out["recovered"] = False if session is False or out["recovered"] is False else None
    return out


def withheld(calls, rules, judgments=(), start_us: int | None = 0, stream: bool = True) -> list[dict]:
    """What an isolated reader must not have been given before its first judgement was sealed. Only the reader's first
    ``judgment`` in the event stream proves the seal, and a time in the rule must agree with it. Without any ``stream`` the
    time that the driver took from its own run counts, and one that somebody wrote ``by_hand`` does not. Nothing is proven either without the place of the stream
    on the clock of the calls, without an answer before the seal, or by a marker that no call of the team ever carried: it may
    be misspelt, or the material was never there to be withheld. A reader who judged and has no rule stays open."""
    out, carried = [], {m for c in calls for m in c.get("markers_visible") or ()}
    named = {r["actor"] for r in rules}
    unruled = [{"actor": a, "markers": [], "no_rule": True} for a in dict.fromkeys(j["actor"] for j in judgments) if a not in named]
    for rule in [*rules, *unruled]:
        recorded, given = [j["at_us"] for j in judgments if j["actor"] == rule["actor"]], rule.get("sealed_us")
        if not stream and not rule.get("by_hand"):
            sealed = given
        else:
            sealed = None if not recorded or None in recorded or start_us is None else min(recorded) + start_us
        doubt = sealed is None or given not in (None, sealed)
        rows = [c for c in calls if c.get("actor") == rule["actor"] and (sealed is None or c["arrived_us"] < sealed)]
        seen = sorted(set(rule["markers"]) & {m for c in rows for m in c.get("markers_visible") or ()})
        judged = not doubt and any(c["status"] == "ok" and c["ended_us"] <= sealed for c in rows)
        unsure = not judged or not rule["markers"] or not set(rule["markers"]) <= carried or \
            any(c.get("markers_visible") is None for c in rows)
        # without a seal, what was seen may have been given after it
        out.append({**rule, "sealed_us": sealed, "seen": None if doubt else seen or (None if unsure else [])})
    return out


def went_on(question: dict, calls, seen: dict, start_us: int | None = 0, own_host: bool = False) -> bool | None:
    """Whether the team's work went on after a question that nobody answered. Work is an answer that uses a tool, or a
    numerical execution: a job that ends without another call counts, a last text without any work does not. What was
    running at the question must end before the first stop, unless a limit or a fault cut it. A job that was cancelled counts
    if it had worked on after the question. A run that ends waiting for the user was stopped by a question, so without its
    first stop nothing is shown. The question's time is on the run's clock, which starts at ``start_us`` of the calls' one."""
    if question.get("reply_sender") not in (None, "host") or seen.get("human_replies") or \
            seen["first_stop"] == "terminal_request":
        return False
    asked, stop = question.get("asked_us"), seen["stop_at_us"]
    if question.get("reply_sender") is None or asked is None or question.get("in_stream") is False:
        return None
    if any(w["settled"] and w["ended_us"] is None for w in seen["work"]):
        return None  # it ended, and nobody says when
    later = [w for w in seen["work"] if w["ended_us"] is None or w["ended_us"] > asked]
    done = [w for w in later if w["ended_us"] is not None and (stop is None or w["ended_us"] <= stop)]
    if any(w not in done and (w["started_us"] is None or w["started_us"] <= asked) for w in later) and \
            seen["first_stop"] not in CUTS:
        return None if stop is None else False  # work that was running was given up
    worked = [not w["cancelled"] or question.get("worked_on", {}).get(w["execution"]) for w in done]
    after = [c for c in calls if start_us is not None and c.get("purpose") != "auxiliary" and c["status"] == "ok" and
             c["arrived_us"] >= asked + start_us and (stop is None or c["arrived_us"] < stop + start_us)]
    if True in worked or any(c.get("tool_calls") for c in after):
        return True if own_host or seen["first_stop"] != "unknown" else None
    if None in worked or start_us is None and calls:
        return None
    return False if seen["first_stop"] == "other_return" and all(c.get("tool_calls") is not None for c in after) else None


def questions(evidence: dict, seen: dict, start_us: int | None, stream: bool) -> list[dict]:
    """The questions of the event stream. One from anywhere else adds nothing to them, and stays open unless the stream holds
    it with the same reply. Without any stream those that the driver recorded count, and none that was written by hand."""
    start, out, written = start_us, list(seen["questions"]), evidence.get("questions") or []
    for row in written:
        at = None if None in (start, row.get("asked_us")) else row["asked_us"] - start
        if not stream:
            out.append({**row, "asked_us": at, "in_stream": not row.get("by_hand")})
            continue
        same = next((n for n, q in enumerate(out) if q.get("in_stream") is None and q["reply_sender"] == row["reply_sender"] and
                     None not in (at, q["asked_us"]) and abs(q["asked_us"] - at) <= CLOCK_SLACK_US), None)
        if same is None:
            out.append({**row, "asked_us": at, "in_stream": False})
        else:  # what else the driver saw at that question stays beside the stream's own words
            out[same] = {**row, **out[same], "in_stream": True}
    return out


def round_parts(rounds, calls, expect, handoffs, want: int) -> list[dict]:
    """What each round is known to hold: an answer that began and ended in it, an actor's whole long history, as many
    different calls at once as the team may have, a tool result that came back, and a handoff whose recipient went on with
    all of its material. False: the records show that it was missing. Null: they do not show it."""
    out = []
    for r in rounds:
        if None in (r.get("started_us"), r["wall_us"]):
            out.append({"round": r.get("round"), **dict.fromkeys(PARTS)})
            continue
        start, end = r["started_us"], r["started_us"] + r["wall_us"]
        inside = [c for c in calls if start <= c["arrived_us"] <= end]
        held = [(c.get("actor"), set(c["markers_visible"]), c["arrived_us"]) for c in inside if c.get("markers_visible") is not None]
        long = any(e["markers"] and a == e["actor"] and set(e["markers"]) <= m for e in expect for a, m, _at in held)
        given = [h for h in handoffs if h.get("at_us") is not None and start <= h["at_us"] <= end]
        taken = any(h["recovered"] and a == h["to"] and at >= h["at_us"] and set(h["markers"]) <= m
                    for h in given for a, m, at in held)
        out.append({"round": r.get("round"),
                    "answer": any(c["status"] == "ok" and c["ended_us"] <= end and c.get("purpose") != "auxiliary" for c in inside),
                    "long_history": True if long else None if len(held) < len(inside) or not any(
                        e["markers"] for e in expect) else False,
                    "requested_overlap": measure.reached(measure.together(calls, start, end), want),
                    "tool_result": True if measure.tool_returns(inside)["returned"] else None,
                    "handoff": True if taken else False if given and all(h["recovered"] is False for h in given) else None})
    return out


def in_turn(rounds, parts) -> bool | None:
    """Whether the rounds came one after the other and each of them held all its parts. What only some rounds did, the trial
    did not repeat."""
    values = [row[name] for row in parts for name in PARTS]
    if any(r.get("started_us") is None or r["wall_us"] is None for r in rounds):
        return None
    spans = sorted((r["started_us"], r["started_us"] + r["wall_us"]) for r in rounds)
    if False in values or any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        return False
    return None if None in values else True


def of_this_launch(evidence: dict, calls, seen: dict) -> dict:
    """Whether the imported records belong to this start of the launcher. A manifest can be used twice and a file can be left
    from the first time, so the name of the run is not enough. The launcher's session id is new each time: the calls carry
    it, and the event stream assigns the team to it."""
    ran = {p["session_id"] for p in evidence.get("processes") or () if p.get("session_id")}
    own = [False if c.get("run_id") not in (None, evidence["manifest"]["run_id"]) else
           None if c.get("session_id") is None or not ran else c["session_id"] in ran for c in calls]
    named = {a["instance"] for a in seen["assignments"]}
    return {"calls": False if False in own else None if None in own or not own else True,
            "events": None if not named or not ran else bool(named & ran)}


def durations(evidence: dict, calls, seen: dict, start_us: int | None = 0) -> dict:
    """The observed run against its process, its manifest and its own requests and rounds. All of these happened between its
    start and its first stop, and it was not longer than the one process that ran it or than the limit it was given. Without
    ``start_us`` they can only be too long for it, never shown to lie in it."""
    edges = [t for c in calls for t in (c["arrived_us"], c.get("ended_us")) if t is not None]
    edges += [t for r in evidence.get("rounds") or () if None not in (r.get("started_us"), r["wall_us"])
              for t in (r["started_us"], r["started_us"] + r["wall_us"])]
    wall, active = seen["wall_us"], [min(edges), max(edges)] if edges else None
    ran = [p.get("wall_us") for p in evidence.get("processes") or ()]
    process = ran[0] if len(ran) == 1 and is_count(ran[0]) else None
    outside = None not in (wall, active) and (
        active[1] - active[0] > wall + 2 * CLOCK_SLACK_US if start_us is None else
        active[0] < start_us - CLOCK_SLACK_US or active[1] > start_us + wall + CLOCK_SLACK_US)
    limit = evidence["manifest"]["wall_limit_us"]
    long = wall is not None and any(most is not None and wall > most + CLOCK_SLACK_US for most in (process, limit))
    return {"active_us": active, "observed_us": None if None in (wall, start_us) else [start_us, start_us + wall],
            "observed_wall_us": wall, "process_us": process, "limit_us": limit,
            "agree": False if outside or long else None if None in (wall, active, start_us) else True}


def controls(evidence: dict, seen: dict) -> tuple[dict, dict]:
    """The state of each required control, and the claims that no record supports. A state comes from the driver, which reads
    the host's own records. What the host says it does not enforce is unsupported. What somebody wrote down by hand can only
    take away from that: a claim is no evidence that a control was there."""
    states, claims = {n: "unknown" for n in required_controls(evidence["manifest"]["arm"])}, {}
    states |= {n: s for n, s in evidence.get("controls", {}).items() if n in states}
    states |= {n: "unsupported" for n in seen["not_enforced"] if states.get(n) == "unknown"}
    for name, claim in evidence.get("claimed_controls", {}).items():
        if name not in states or claim in (states[name], "unknown"):
            continue
        if claim in ("violated", "unsupported") and states[name] != "violated":
            states[name] = claim
        elif states[name] not in ("enforced", "observed"):
            claims[name] = claim
    return states, claims


def each_run(evidence: dict, calls, seen: dict, start_us: int | None, own_host: bool) -> tuple[list, list, list]:
    """Questions, first views and assignments of a team whose rounds were runs of their own (``observed_runs``): each run is
    judged by its own records, on its own clock, and never by those of another."""
    asked, hidden, posts = [], [], []
    rows = evidence.get("observed_runs") or [
        {"run_id": None, "observation": seen, "run_start_us": start_us, "actors": evidence.get("actors")}]
    for run in rows:
        def own(items, name=run["run_id"]):
            return [i for i in items or () if name is None or i.get("run_id") == name]
        now, start, alias, mine = run["observation"], run["run_start_us"], run.get("actors") or {}, own(calls)
        stream = now["receipts"] is not None
        # without a stream and a first stop there is only one clock
        zero = 0 if start is None and not stream and now["stop_at_us"] is None else start
        # question times are on the run's own clock
        asked += [{**q, "went_on": went_on(q, mine, now, zero, own_host)}
                  for q in questions({"questions": own(evidence.get("questions"))}, now, zero, stream)]
        hidden += withheld(mine, own(evidence.get("withheld")),
                           [{**j, "actor": alias.get(j["actor"], j["actor"])} for j in now["judgments"]], start, stream)
        posts += [{k: alias.get(a[k], a[k]) for k in ("previous", "instance")} for a in now["assignments"]]
    return asked, hidden, posts


def settled_meter(seen: dict) -> bool | None:
    return None if seen["receipts"] is None else not (seen["receipts"]["unreconciled"] or seen["receipts"]["problems"])


def team_run(evidence: dict, calls, seen: dict, start_us: int | None) -> dict:
    """What one run's own records leave open about its time, its end and its costs."""
    missing = [name for name, there in (
        ("model calls", bool(calls)), ("run observation", seen["present"]), ("settled run", seen["status"] == "settled"),
        ("complete coverage", isinstance(seen["coverage"], dict) and seen["coverage"].get("complete") is True),
        ("first stop", seen["first_stop"] != "unknown"),
        ("the observer's CPU total", seen["spent_us"] is not None),
        ("optical CPU receipts", seen["receipts"] is not None and seen["receipts"]["spent_us"] is not None),
        ("reconciled receipts", settled_meter(seen) is True), ("host CPU", evidence.get("host_cpu_us") is not None),
    ) if not there]
    return {"durations": durations(evidence, calls, seen, start_us), "first_stop": seen["first_stop"], "missing": missing,
            "problems": seen["problems"]}


def team_report(evidence: dict, calls, own_host: bool = False) -> dict:
    manifest = evidence["manifest"]
    mine = [c for c in calls if c.get("team") == evidence["team"]]
    seen = evidence.get("observation") or read_observation(None, manifest)
    states, claims = controls(evidence, seen)
    # the host of a rehearsal writes on the clock of the calls. Where any other run starts on it has to be said
    start = 0 if own_host else evidence.get("run_start_us")
    asked, hidden, posts = each_run(evidence, mine, seen, start, own_host)
    given, expect, rounds = evidence.get("handoffs", ()), evidence.get("expect", ()), evidence.get("rounds", [])
    # how many handoffs of each sort their processes have to account for
    same = [str(h.get("kind") or "").startswith("same session") for h in given if h.get("session_verified") is True]
    sessions = None if own_host else {
        "processes": evidence.get("processes") or [],
        "assignments": posts,
        "same_sessions": sum(same), "new_sessions": len(same) - sum(same)}
    handoffs = [handed_over(mine, h, sessions) for h in given]
    parts = round_parts(rounds, mine, expect, handoffs, effective_calls(manifest))
    # rounds that were runs of their own: each by its own records and limits, and the worst of them counts
    runs = [team_run({**evidence, **run, "rounds": [r for r in rounds if r["round"] == run["round"]]},
                     [c for c in mine if c.get("run_id") == run["run_id"]], run["observation"], run["run_start_us"])
            for run in evidence.get("observed_runs") or ()]
    whole = runs or [team_run(evidence, mine, seen, start)]
    times = whole[0]["durations"] if not runs else {
        "agree": {"pass": True, "fail": False, "unknown": None}[_verdict(r["durations"]["agree"] for r in runs)],
        "runs": [r["durations"] for r in runs]}
    meter = {"allowance_us": manifest["budget_us"], "meter": manifest["meter"], "spent_us": seen["spent_us"],
             "reconciled": settled_meter(seen)}
    return {"team": evidence["team"], "run_id": manifest["run_id"], "manifest": manifest,
            "effective_calls": effective_calls(manifest),
            # what the manifest asked for, what the arm lets through, what the host says it lets through, and what was seen
            "concurrency": {"requested": manifest["max_calls"], "effective": effective_calls(manifest),
                            "host_effective": seen["host_calls"], "observed": measure.together(mine)["peak"] if mine else None,
                            "observed_unsure": measure.together(mine)["unsure"]},
            "calls": measure.summarize(mine, manifest["model_ref"]),
            "rounds": rounds, "round_parts": parts, "rounds_in_turn": in_turn(rounds, parts),
            "durations": times, "material": material(mine, expect),
            "of_this_launch": of_this_launch(evidence, mine, seen),
            # a call that names no actor may be anybody's: it leaves open who saw what. The host's own calls have none
            "calls_without_actor": sum(c.get("actor") is None and c.get("purpose") != "auxiliary" for c in mine),
            "withheld": hidden, "foreign_material": foreign(mine, evidence["team"]), "handoffs": handoffs, "questions": asked,
            "processes": evidence.get("processes", []),
            # host CPU covers the launcher and its runtime. It is never charged to the optical allowance
            "cpu": {"host_cpu_us": evidence.get("host_cpu_us"), "optical": meter},
            "observation": seen, "first_stops": [r["first_stop"] for r in whole], "controls": states, "claimed_controls": claims,
            "audit": {"complete": all(not r["missing"] and not r["problems"] for r in whole),
                      "missing": list(dict.fromkeys(m for r in whole for m in r["missing"])),
                      "problems": [x for r in whole for x in r["problems"]]}}


# ------------------------------------------------------------------------------------------------- the trial

def _verdict(values) -> str:
    values = list(values)
    return "fail" if False in values else "unknown" if None in values or not values else "pass"


def _checks(teams, overall, telemetry, workspaces_apart, launched: bool, live: bool) -> list[dict]:
    rows = []

    def add(name, scope, values, detail):
        rows.append({"name": name, "scope": scope, "result": _verdict(values), "detail": detail})

    want = overall["requested_overlap"]
    # what nobody recorded cannot pass: a team without calls, and calls that name no team of this trial
    silent = [t["team"] for t in teams if not t["calls"]["attempts"]]
    unnamed = overall["unattributed_calls"]
    gap = [None] * (bool(silent) + bool(unnamed))
    note = "".join([f"; no model calls of {silent}" if silent else "",
                    f"; {unnamed} calls name no team of this trial" if unnamed else ""])
    nameless = sum(t["calls_without_actor"] for t in teams) + overall["unattributed_work_calls"]
    who_gap, who_note = [None] * bool(nameless), f"; {nameless} calls name no actor or no team" if nameless else ""
    peaks = {t["team"]: t["calls"]["overlap"]["peak_open"] for t in teams}
    level = overall["concurrency"]
    # a second attempt and a call of the host itself take a place under the limit, but are no work of the team at once
    add("overlap_reached", "behaviour", [None if level["observed"] is None else measure.reached(
        {"peak": level["observed"], "unsure": level["observed_unsure"]}, want)],
        f"{level['observed']} of {want} different work calls of the teams open at once, {level['attempts']} with repeated attempts "
        f"and the host's own calls, {level['observed_unsure']} rows do not say which they were{note}")
    hosts = [t["concurrency"]["host_effective"] for t in teams]
    add("call_limit", "behaviour", [None if peaks[t["team"]] is None else peaks[t["team"]] <= t["effective_calls"]
                                    for t in teams] + [h is None or h == t["effective_calls"] for h, t in zip(hosts, teams)] + gap,
        ", ".join(f"{t['team']} {peaks[t['team']]} of at most {t['effective_calls']}" for t in teams) +
        (f", the host allows {hosts}" if any(hosts) else "") + note)
    lost = {f"{t['team']}.{m['actor']}": m["lost"] for t in teams for m in t["material"] if m["lost"]}
    bare = [t["team"] for t in teams if not t["material"]]
    add("long_history_visible", "behaviour", [m["visible"] for t in teams for m in t["material"]] + who_gap +
        [None] * len(bare), f"lost {lost}" if lost else f"nothing was expected of {bare}" if bare else
        f"every expected marker reached the model and stayed{who_note}" if
        all(m["visible"] for t in teams for m in t["material"]) else
        f"not every actor's requests, or not what they had to hold, are known{who_note}")
    alien = {t["team"]: t["foreign_material"] for t in teams if t["foreign_material"]}
    ran = [{p["session_id"] for p in t["processes"] if p.get("session_id")} for t in teams]
    shared = sorted({s for a, b in itertools.combinations(ran, 2) for s in a & b})
    add("teams_isolated", "behaviour", [workspaces_apart, not shared] + [None if t["foreign_material"] is None else
                                                            not t["foreign_material"] for t in teams] + gap,
        f"foreign material {alien}" if alien else f"teams share the sessions {shared}" if shared else f"separate folders: {workspaces_apart}{note}")
    hidden = [w for t in teams for w in t["withheld"]]
    open_ = [t["team"] for t in teams if t["manifest"]["arm"] == "Full" and not t["withheld"]]
    early = sorted({m for w in hidden for m in w["seen"] or ()})
    doubt = sorted({m for w in hidden if w["seen"] is None for m in w["markers"]})
    bare = [w["actor"] for w in hidden if w.get("no_rule")]
    if hidden or open_:
        add("reviewer_first_view", "behaviour", [None if w["seen"] is None else not w["seen"] for w in hidden] +
            [None] * len(open_) + who_gap,
            f"no first view recorded for {open_}" if open_ else f"seen too early: {early}" if early else
            f"{bare} judged, and nobody said what was withheld from them" if bare else
            f"no first judgement in the event stream, no run_start_us, no call that shows the markers, or not all calls known: {doubt}{who_note}" if doubt else
            f"nothing was seen too early{who_note}")
    alone = [t["team"] for t in teams if not t["handoffs"]]
    add("handoff_recovered", "behaviour", [h["recovered"] for t in teams for h in t["handoffs"]] + [None] * len(alone) +
        who_gap,
        f"{sum(h['recovered'] is True for t in teams for h in t['handoffs'])} of "
        f"{sum(len(t['handoffs']) for t in teams)} handoffs{f'; none of {alone}' if alone else ''}"
        f"{'; no assignment or process shows that the session was the right one' if any(h['recovered'] is None and h['lost'] == [] and h['new'] for t in teams for h in t['handoffs']) else ''}"
        f"{'; another session than the handoff names' if any(h.get('session_verified') is False for t in teams for h in t['handoffs']) else ''}"
        f"{who_note}")
    asked = [q for t in teams for q in t["questions"]]
    unsupported = [t["team"] for t in teams if not t["questions"]]
    add("question_does_not_stop", "behaviour", [None] * len(unsupported) + [q["went_on"] for q in asked],
        f"no question recorded for {unsupported}" if unsupported else
        f"the work went on after {sum(q['went_on'] is True for q in asked)} of {len(asked)} questions")
    cut = overall["calls"]["truncation"]
    add("no_truncation", "behaviour", [not (cut["answers_at_limit"] or cut["inputs_cut"]),
                                       None if cut["finish_unknown"] or cut["input_unknown"] else True, *gap],
        f"{cut['inputs_cut']} inputs cut, {cut['answers_at_limit']} answers at their limit, "
        f"{cut['finish_unknown']} ends and {cut['input_unknown']} inputs unknown{note}")
    who = [t["calls"]["identity"] for t in teams] + [overall["calls"]["identity"]]
    others = sorted({m for w in who for m in w["other_model"]})
    add("one_model", "behaviour", [not others, None if any(w["unknown"] for w in who) else True, *gap],
        f"other models {others}" if others else f"{who[-1]['unknown']} answers without a model name{note}")
    kit = [t["calls"]["tools"] for t in teams]
    wanted = sorted({n for k in kit for n in k["wanted_but_not_offered"]})
    without = [t["team"] for t in teams if not any(t["calls"]["tools"]["offered"].values())]
    add("tools_available", "behaviour", [not wanted, None if without or any(k["unknown"] for k in kit) else True, *gap],
        f"not offered {wanted}" if wanted else f"no tool was offered to {without}{note}" if without else
        f"{sum(k['unknown'] for k in kit)} calls did not say{note}")
    back = {t["team"]: t["calls"]["tools"]["returns"] for t in teams}
    # the launcher's own word on each tool call, where a process gave it
    ends = {t["team"]: [s for p in t["processes"] for s in p.get("tool_results") or ()] for t in teams}
    add("tool_returned", "behaviour", [
        False if ends[n] and "completed" not in ends[n] else True if b["returned"] else None if b["unknown"] or
        not b["asked"] else False for n, b in back.items()] + [None for b in back.values() if b["unknown"]] + gap,
        ", ".join(f"{n} {b['returned']} of {b['asked']}" for n, b in back.items()) +
        f" results came back; {sum(b['unknown'] for b in back.values())} calls did not say; the launcher saw "
        f"{sum(s != 'completed' for n in ends for s in ends[n])} of {sum(map(len, ends.values()))} tool calls fail{note}")
    again = overall["calls"]["retries"]
    add("retries_within_policy", "behaviour", [not (again["after_a_result"] or again["calls_with_more_than_one_retry"] or
                                                    again["before_the_end_of_an_attempt"]),
                                               None if again["attempts_of_unknown_call"] else True, *gap],
        f"{again['repeated_attempts']} repeated attempts, {again['after_a_result']} after a result, "
        f"{again['before_the_end_of_an_attempt']} before the first one ended{note}")
    add("no_lost_call", "behaviour", [not again["calls_without_a_result"] and not overall["calls"]["overlap"]["without_end"],
                                      None if again["failed_attempts_of_unknown_call"] else True, *gap],
        f"{again['calls_without_a_result']} calls without a result, "
        f"{again['failed_attempts_of_unknown_call']} failed attempts of an unknown call{note}")
    ended = [p["ended"] for t in teams for p in t["processes"]]
    if ended or launched:
        idle = [t["team"] for t in teams if launched and not t["processes"]]
        left = [p.get("left_processes") for t in teams for p in t["processes"]]
        add("host_processes_ended", "behaviour", [None] * len(idle) + [
            p["ended"] == "exited" and p["exit_code"] == 0 for t in teams for p in t["processes"]] +
            [None if x is None else not x for x in left],
            f"{ended}, {sum(x is True for x in left)} left others running, nobody looked after {left.count(None)}" +
            (f"; no process of {idle}" if idle else ""))
    gaps = [f"{t['team']} round {r['round']}: {'no' if r[n] is False else 'unknown'} {n}"
            for t in teams for r in t["round_parts"] for n in PARTS if r[n] is not True]
    mixed = [t["team"] for t in teams if t["rounds_in_turn"] is False and
             not any(r[n] is False for r in t["round_parts"] for n in PARTS)]
    add("rounds_complete", "deployment", [
        False if len(t["rounds"]) < MIN_ROUNDS else t["rounds_in_turn"] for t in teams],
        f"{min(len(t['rounds']) for t in teams)} of at least {MIN_ROUNDS} rounds per team, one after the other. Parts not shown "
        f"or missing: {gaps or 'nothing'}" + (f"; the rounds of {mixed} overlap in time" if mixed else ""))
    add("durations_agree", "deployment", [t["durations"]["agree"] for t in teams], "; ".join(
        f"{t['team']}: active {d['active_us']}, observed {d['observed_us']}, process {d['process_us']}, limit {d['limit_us']} us"
        for t in teams for d in t["durations"].get("runs", [t["durations"]])) +
        " (run_start_us places the run on the clock of the calls)")
    if not live:
        whose = {t["team"]: t["of_this_launch"] for t in teams}
        add("records_of_this_launch", "deployment", [v for w in whose.values() for v in w.values()] + gap,
            f"{whose}: the session_id of the calls and of the first assignment is that of the launcher's process, and a run_id "
            f"is that of the manifest{note}")
    absent = {t["team"]: sorted(n for n, s in t["controls"].items() if s not in ("enforced", "observed")) for t in teams}
    states = [s for t in teams for s in t["controls"].values()]
    add("required_controls", "deployment", [False if s in ("violated", "unsupported") else None if s == "unknown" else True
                                            for s in states],
        f"not established {({k: v for k, v in absent.items() if v})}" + "".join(
            f"; {t['team']} only claims {t['claimed_controls']}" for t in teams if t["claimed_controls"])
        if any(absent.values()) else "all established")
    add("audit_complete", "deployment", [t["audit"]["complete"] or (False if t["audit"]["problems"] else None) for t in teams],
        "; ".join(f"{t['team']}: missing {t['audit']['missing']}, problems {t['audit']['problems']}" for t in teams
                  if not t["audit"]["complete"]) or "every record is there")
    stops = {t["team"]: t["first_stops"] for t in teams}
    add("no_fatal_fault", "deployment", [None if s == "unknown" else s != "fatal_fault" for team in stops.values() for s in team],
        f"first stops {stops}")
    if telemetry is None:
        add("deployment_resources", "deployment", [None], "no resource record")
    else:
        events = telemetry["events"]
        cards = {d: v["kv"]["exhausts_before_limit"] for d, v in telemetry["devices"].items() if d != "host"}
        growth = list(cards.values())
        unsure = [f"{d}.kv growth during the trial" for d, g in cards.items() if g is None]
        fatal = [None if events[n] is None else events[n] == 0 for n in resources.FATAL]
        add("deployment_resources", "deployment", fatal + [None if g is None else not g for g in growth] +
            ([None] if telemetry["unknown"] else []),
            f"events {({k: v for k, v in events.items() if v})}, unknown {telemetry['unknown'] + unsure}, "
            f"KV cache full before the limit {[d for d, g in cards.items() if g]}")
    return rows


def build(trial_id: str, *, synthetic: bool, host: dict, teams, calls, deployment: str | None = None, samples=None,
          devices=(), limit_us: int | None = None, baseline_cycle_us: int | None = None) -> dict:
    """``teams``: the evidence of each team (see the hosts in rehearsal.py and launcher.py)."""
    if not is_token(trial_id) or not teams:
        raise TrialError("a trial has a short name and at least one team")
    if len({t["team"] for t in teams}) != len(teams) or len({t["manifest"]["run_id"] for t in teams}) != len(teams):
        raise TrialError("every team needs its own name and run_id")
    for team in teams:
        check_evidence(team)
    own_host = host.get("kind") == OWN_HOST
    rows = [team_report(t, calls, own_host) for t in teams]
    folders = [t.get("workspace_id") for t in teams]
    apart = None if None in folders else len(set(folders)) == len(folders)
    walls = {t["team"]: max((r["wall_us"] for r in t["rounds"]), default=None) if
             all(r["wall_us"] is not None for r in t["rounds"]) else None for t in rows}
    names = [t["team"] for t in rows]
    own = [c for c in calls if c.get("team") in names]
    together, level = measure.window(own, names), measure.together(own)
    telemetry = None if samples is None else resources.summarize(samples, devices=devices, limit_us=limit_us,
                                                                    window=together)
    models = {t["manifest"]["model_ref"] for t in rows}
    # calls that the fixture answered stay a rehearsal, whoever imports them and whatever the trial says of itself
    fixture = sum(c.get("synthetic") is True or c.get("served_model") == FIXTURE_MODEL for c in calls)
    overall = {"calls": measure.summarize(calls, models.pop() if len(models) == 1 else None),
               "requested_overlap": sum(t["effective_calls"] for t in rows),
               # four different things: what the manifests asked for, what the arms let through, what was open at once as
               # different work, and what the service had open with repeated attempts and auxiliary calls
               "concurrency": {"requested": sum(t["manifest"]["max_calls"] for t in rows),
                               "effective": sum(t["effective_calls"] for t in rows),
                               "observed": level["peak"] if own else None, "observed_unsure": level["unsure"],
                               "attempts": measure.overlap(own)["peak_open"], "in_service": measure.overlap(own)["peak_in_service"]},
               "unattributed_calls": len(calls) - len(own),
               "unattributed_work_calls": sum(c.get("team") not in names and c.get("purpose") != "auxiliary" for c in calls),
               # the most different work calls at once in each third of the time in which every team was at work
               "peaks_over_time": measure.peaks(own, *together) if together else None,
               # how much of that time each team had a request open
               "busy_us": {n: measure.busy([c for c in own if c["team"] == n], *together) for n in names} if together else None,
               "synthetic_calls": fixture, "slowest_team": measure.slowest_team(walls, baseline_cycle_us)}
    # a rehearsal's driver takes the calls from its own fixture. What anybody imported has to say where it belongs
    checks = _checks(rows, overall, telemetry, apart, host.get("kind") == "launcher", synthetic or own_host)
    behaviour = [c["result"] for c in checks if c["scope"] == "behaviour"]
    return {"schema": TRIAL_SCHEMA, "trial_id": trial_id, "synthetic": synthetic or fixture > 0, "deployment": deployment, "host": host,
            "teams": rows, "overall": overall, "resources": telemetry,
            "limit_us": limit_us, "covered_us": together[1] - together[0] if together else None, "checks": checks,
            "behaviour": "failed" if "fail" in behaviour else "incomplete" if "unknown" in behaviour else "passed",
            "qualification": "not judged here: see calibrate"}
