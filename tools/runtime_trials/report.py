"""One trial as a report: evidence per team, named checks with three outcomes, and what is still missing.

A check passes, fails or is unknown. An exit code is recorded and proves nothing: a run's status and first stop come only
from the host's own observation record, and are unknown without it.
"""
from __future__ import annotations

from . import measure, resources
from .records import MARKER, TrialError, effective_calls, is_count, is_name, is_token
from .schedule import MIN_ROUNDS

TRIAL_SCHEMA = "os-optics.trial.v1"
#: What the host must enforce for the arm that the manifest names. ``enforced`` and ``observed`` satisfy a control.
CONTROLS = ("manifest_delivery", "arm_policy", "call_limit", "optical_cpu_meter", "exclusive_cores", "run_observer",
            "question_handling", "clean_workspace")
ARM_CONTROLS = {"B0": ("serial_inference",), "B1": ("fixed_posts",), "Full": ("reviewer_isolation",)}
CONTROL_STATES = ("enforced", "observed", "violated", "unsupported", "unknown")
OBSERVATION_KEYS = ("run_id", "status", "first_stop", "stop_spent_us", "spent_us", "wall_us", "coverage", "artifact_refs")
TERMINAL = ("succeeded", "failed", "cancelled", "transient")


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
    spent, stop_spent, stop = document.get("spent_us"), document.get("stop_spent_us"), document.get("first_stop")
    if None not in (spent, stop_spent) and stop_spent > spent:
        problems.append("the stop spent more than the run")
    if document.get("status") == "invalid":
        problems.append("the observer calls the run invalid")
    if stop is None and stop_spent is not None:
        problems.append("spend at a stop that was not observed")
    counted = None if events is None else receipts(events, manifest["run_id"])
    if counted:
        problems += counted["problems"]
        if None not in (spent, counted["spent_us"]) and spent != counted["spent_us"]:
            problems.append(f"the observer's {spent} us differ from the receipts' {counted['spent_us']} us")
    return {"present": bool(document), "status": document.get("status") or "unknown", "first_stop": stop or "unknown",
            "stop_spent_us": stop_spent, "spent_us": spent, "wall_us": document.get("wall_us"),
            "coverage": document.get("coverage"), "artifact_refs": document.get("artifact_refs"),
            "receipts": counted, "problems": problems}


# ------------------------------------------------------------------------------------------------- one team

def check_evidence(evidence: dict) -> None:
    """The parts of a team's evidence that an operator may write by hand. A slip in them must not look like a pass."""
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
    rows("withheld", "actor")
    rows("handoffs", "from", "to")
    for row in rows("rounds"):
        if "wall_us" not in row or row["wall_us"] is not None and not is_count(row["wall_us"], 1):
            raise TrialError(f"evidence of {evidence['team']}: a round needs wall_us, a positive integer or null")
    for row in rows("questions", "reply_sender"):
        if not is_count(row.get("calls_after")):
            raise TrialError(f"evidence of {evidence['team']}: a question needs calls_after, the calls made after it")
    controls = evidence.get("controls", {})
    known = {*CONTROLS, *(name for names in ARM_CONTROLS.values() for name in names)}
    if not isinstance(controls, dict) or (unknown := sorted(set(controls) - known)):
        raise TrialError(f"evidence of {evidence['team']}: unknown controls {unknown if isinstance(controls, dict) else ''}")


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


def withheld(calls, rules) -> list[dict]:
    """What an isolated reader must not have been given before its first judgement was sealed. A marker that no call of
    the team ever carried proves nothing: it may be misspelt, or the material was never there to be withheld."""
    out, carried = [], {m for c in calls for m in c.get("markers_visible") or ()}
    for rule in rules:
        rows = [c for c in calls if c.get("actor") == rule["actor"]]
        seen = sorted(set(rule["markers"]) & {m for c in rows for m in c.get("markers_visible") or ()})
        unsure = not rule["markers"] or not set(rule["markers"]) <= carried or not rows or any(c.get("markers_visible") is None for c in rows)
        out.append({**rule, "seen": seen or (None if unsure else [])})
    return out


def team_report(evidence: dict, calls) -> dict:
    manifest = evidence["manifest"]
    mine = [c for c in calls if c.get("team") == evidence["team"]]
    controls = {name: "unknown" for name in required_controls(manifest["arm"])}
    for name, state in evidence.get("controls", {}).items():
        if name not in controls:
            continue
        if state not in CONTROL_STATES:
            raise TrialError(f"control {name}: unknown state {state!r}")
        controls[name] = state
    seen = evidence.get("observation") or read_observation(None, manifest)
    handoffs = [{**h, "recovered": m["visible"], "lost": m["lost"]} for h, m in
                zip(evidence.get("handoffs", ()), material(mine, [
                    {"actor": h["to"], "markers": h["markers"]} for h in evidence.get("handoffs", ())]))]
    meter = {"allowance_us": manifest["budget_us"], "meter": manifest["meter"], "spent_us": seen["spent_us"],
             "reconciled": None if seen["receipts"] is None else
             not (seen["receipts"]["unreconciled"] or seen["receipts"]["problems"])}
    absent = [name for name, there in (
        ("model calls", bool(mine)), ("run observation", seen["present"]), ("settled run", seen["status"] == "settled"),
        ("complete coverage", isinstance(seen["coverage"], dict) and seen["coverage"].get("complete") is True),
        ("first stop", seen["first_stop"] != "unknown"),
        ("the observer's CPU total", seen["spent_us"] is not None),
        ("optical CPU receipts", seen["receipts"] is not None and seen["receipts"]["spent_us"] is not None),
        ("reconciled receipts", meter["reconciled"] is True), ("host CPU", evidence.get("host_cpu_us") is not None),
    ) if not there]
    return {"team": evidence["team"], "run_id": manifest["run_id"], "manifest": manifest,
            "effective_calls": effective_calls(manifest), "calls": measure.summarize(mine, manifest["model_ref"]),
            "rounds": evidence.get("rounds", []), "material": material(mine, evidence.get("expect", ())),
            # a call that names no actor may be anybody's: it leaves open who saw what. The host's own calls have none
            "calls_without_actor": sum(c.get("actor") is None and c.get("purpose") != "auxiliary" for c in mine),
            "withheld": withheld(mine, evidence.get("withheld", ())), "foreign_material": foreign(mine, evidence["team"]),
            "handoffs": handoffs, "questions": evidence.get("questions"), "processes": evidence.get("processes", []),
            # host CPU covers the launcher and its runtime. It is never charged to the optical allowance
            "cpu": {"host_cpu_us": evidence.get("host_cpu_us"), "optical": meter},
            "observation": seen, "controls": controls,
            "audit": {"complete": not absent and not seen["problems"], "missing": absent, "problems": seen["problems"]}}


# ------------------------------------------------------------------------------------------------- the trial

def _verdict(values) -> str:
    values = list(values)
    return "fail" if False in values else "unknown" if None in values or not values else "pass"


def _checks(teams, overall, telemetry, workspaces_apart, launched: bool) -> list[dict]:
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
    peak = overall["teams_peak_open"]
    add("overlap_reached", "behaviour", [None if peak is None else peak >= want],
        f"{peak} of {want} calls of the teams open at once{note}")
    add("call_limit", "behaviour", [None if peaks[t["team"]] is None else peaks[t["team"]] <= t["effective_calls"]
                                    for t in teams] + gap,
        ", ".join(f"{t['team']} {peaks[t['team']]} of at most {t['effective_calls']}" for t in teams) + note)
    lost = {f"{t['team']}.{m['actor']}": m["lost"] for t in teams for m in t["material"] if m["lost"]}
    bare = [t["team"] for t in teams if not t["material"]]
    add("long_history_visible", "behaviour", [m["visible"] for t in teams for m in t["material"]] + who_gap +
        [None] * len(bare), f"lost {lost}" if lost else f"nothing was expected of {bare}" if bare else
        f"every expected marker reached the model and stayed{who_note}" if
        all(m["visible"] for t in teams for m in t["material"]) else
        f"not every actor's requests, or not what they had to hold, are known{who_note}")
    alien = {t["team"]: t["foreign_material"] for t in teams if t["foreign_material"]}
    add("teams_isolated", "behaviour", [workspaces_apart] + [None if t["foreign_material"] is None else
                                                            not t["foreign_material"] for t in teams] + gap,
        f"foreign material {alien}" if alien else f"separate folders: {workspaces_apart}{note}")
    hidden = [w for t in teams for w in t["withheld"]]
    open_ = [t["team"] for t in teams if t["manifest"]["arm"] == "Full" and not t["withheld"]]
    early = sorted({m for w in hidden for m in w["seen"] or ()})
    doubt = sorted({m for w in hidden if w["seen"] is None for m in w["markers"]})
    if hidden or open_:
        add("reviewer_first_view", "behaviour", [None if w["seen"] is None else not w["seen"] for w in hidden] +
            [None] * len(open_) + who_gap,
            f"no first view recorded for {open_}" if open_ else f"seen too early: {early}" if early else
            f"no call shows the withheld markers, or not all calls are known: {doubt}{who_note}" if doubt else
            f"nothing was seen too early{who_note}")
    alone = [t["team"] for t in teams if not t["handoffs"]]
    add("handoff_recovered", "behaviour", [h["recovered"] for t in teams for h in t["handoffs"]] + [None] * len(alone) +
        who_gap,
        f"{sum(h['recovered'] is True for t in teams for h in t['handoffs'])} of "
        f"{sum(len(t['handoffs']) for t in teams)} handoffs{f'; none of {alone}' if alone else ''}{who_note}")
    asked = [q for t in teams for q in t["questions"] or ()]
    unsupported = [t["team"] for t in teams if not t["questions"]]
    add("question_does_not_stop", "behaviour", [None] * len(unsupported) + [
        q["reply_sender"] == "host" and q["calls_after"] > 0 for q in asked],
        f"no question recorded for {unsupported}" if unsupported else f"{len(asked)} questions, neutral host replies")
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
    add("tools_available", "behaviour", [not wanted, None if any(k["unknown"] for k in kit) else True, *gap],
        f"not offered {wanted}" if wanted else f"{sum(k['unknown'] for k in kit)} calls did not say{note}")
    again = overall["calls"]["retries"]
    add("retries_within_policy", "behaviour", [not (again["after_a_result"] or again["calls_with_more_than_one_retry"]),
                                               None if again["attempts_of_unknown_call"] else True, *gap],
        f"{again['repeated_attempts']} repeated attempts, {again['after_a_result']} after a result{note}")
    add("no_lost_call", "behaviour", [not again["calls_without_a_result"] and not overall["calls"]["overlap"]["without_end"],
                                      None if again["failed_attempts_of_unknown_call"] else True, *gap],
        f"{again['calls_without_a_result']} calls without a result, "
        f"{again['failed_attempts_of_unknown_call']} failed attempts of an unknown call{note}")
    ended = [p["ended"] for t in teams for p in t["processes"]]
    if ended or launched:
        idle = [t["team"] for t in teams if launched and not t["processes"]]
        left = sum(bool(p.get("left_processes")) for t in teams for p in t["processes"])
        add("host_processes_ended", "behaviour", [None] * len(idle) + [
            p["ended"] == "exited" and p["exit_code"] == 0 and not p.get("left_processes")
            for t in teams for p in t["processes"]],
            f"{ended}, {left} left others running" + (f"; no process of {idle}" if idle else ""))
    add("rounds_complete", "deployment", [
        False if len(t["rounds"]) < MIN_ROUNDS else None if any(r["wall_us"] is None for r in t["rounds"]) else True
        for t in teams], f"{min(len(t['rounds']) for t in teams)} of at least {MIN_ROUNDS} rounds per team, "
        f"{sum(r['wall_us'] is None for t in teams for r in t['rounds'])} without a time")
    absent = {t["team"]: sorted(n for n, s in t["controls"].items() if s not in ("enforced", "observed")) for t in teams}
    states = [s for t in teams for s in t["controls"].values()]
    add("required_controls", "deployment", [False if s in ("violated", "unsupported") else None if s == "unknown" else True
                                            for s in states],
        f"not established {({k: v for k, v in absent.items() if v})}" if any(absent.values()) else "all established")
    add("audit_complete", "deployment", [t["audit"]["complete"] or (False if t["audit"]["problems"] else None) for t in teams],
        "; ".join(f"{t['team']}: missing {t['audit']['missing']}, problems {t['audit']['problems']}" for t in teams
                  if not t["audit"]["complete"]) or "every record is there")
    stops = {t["team"]: t["observation"]["first_stop"] for t in teams}
    add("no_fatal_fault", "deployment", [None if s == "unknown" else s != "fatal_fault" for s in stops.values()],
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
    rows = [team_report(t, calls) for t in teams]
    folders = [t.get("workspace_id") for t in teams]
    apart = None if None in folders else len(set(folders)) == len(folders)
    walls = {t["team"]: max((r["wall_us"] for r in t["rounds"]), default=None) if
             all(r["wall_us"] is not None for r in t["rounds"]) else None for t in rows}
    names = [t["team"] for t in rows]
    own = [c for c in calls if c.get("team") in names]
    together = measure.window(own, names)
    telemetry = None if samples is None else resources.summarize(samples, devices=devices, limit_us=limit_us,
                                                                    window=together)
    models = {t["manifest"]["model_ref"] for t in rows}
    overall = {"calls": measure.summarize(calls, models.pop() if len(models) == 1 else None),
               "requested_overlap": sum(t["effective_calls"] for t in rows),
               "teams_peak_open": measure.overlap(own)["peak_open"], "unattributed_calls": len(calls) - len(own),
               "unattributed_work_calls": sum(c.get("team") not in names and c.get("purpose") != "auxiliary" for c in calls),
               # the most calls at once in each third of the time in which every team was at work
               "peaks_over_time": measure.peaks(own, *together) if together else None,
               "slowest_team": measure.slowest_team(walls, baseline_cycle_us)}
    checks = _checks(rows, overall, telemetry, apart, host.get("kind") == "launcher")
    behaviour = [c["result"] for c in checks if c["scope"] == "behaviour"]
    return {"schema": TRIAL_SCHEMA, "trial_id": trial_id, "synthetic": synthetic, "deployment": deployment, "host": host,
            "teams": rows, "overall": overall, "resources": telemetry,
            "limit_us": limit_us, "covered_us": together[1] - together[0] if together else None, "checks": checks,
            "behaviour": "failed" if "fail" in behaviour else "incomplete" if "unknown" in behaviour else "passed",
            "qualification": "not judged here: see calibrate"}
