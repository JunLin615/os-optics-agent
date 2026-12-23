"""tools/runtime_trials: the schedule, and when trials and cycles qualify a deployment."""
from __future__ import annotations

import copy
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import cli, deployment, rehearsal, report, schedule  # noqa: E402
from runtime_trials.records import TrialError, make_manifest, read_json, write_json, write_ndjson  # noqa: E402

HOUR = deployment.HOUR_US
BLOCK, MIN = HOUR // 2, HOUR // 60
MARK = "mk:t{}:head:0123abcd"
NOTE = "mk:t{}:handoff:0123abcd"
NOTES = [NOTE, "mk:t{}:handoff-2:0123abcd", "mk:t{}:handoff-3:0123abcd"]
NODE = {"environment": "node"}


def call(name, n, start, end, last_result=None, *marks, **extra):
    return {"call_id": f"{name}-{n}", "logical_id": f"{name}-{n}", "team": name, "actor": f"a{n % 4}", "purpose": "work",
            "requested_model": "m", "served_model": "m", "arrived_us": start, "admitted_us": start,
            "first_output_us": start + 1, "ended_us": end, "status": "ok", "finish_reason": "tool_calls", "input_cut": False,
            "tools_offered": ["read"], "tools_missing": [], "tool_calls": [f"{name}-{n}-read"],
            "tool_results": [last_result] if last_result else [], "markers_visible": list(marks),
            "run_id": f"run-{name[1:]}", "session_id": f"s-{name[1:]}", **extra}


def stream(t, hours):
    """Three posts change hands, and a numerical job that runs while the team asks its question ends, reconciled, before the
    stop."""
    def event(at, action, **args):
        return {"run_id": f"run-{t}", "at_us": at, "actor": "host-1", "action": action, "args": args}
    job = {"run_id": f"run-{t}", "execution": "e", "verified": True, "started_us": 5 * MIN}
    chain, block = [None, f"s-{t}", "a1", "a2", "a3"], hours * BLOCK // 3
    return [event(n and (2 * n - 1) * block - MIN // 2, "assign", post="lead", previous=chain[n], instance=chain[n + 1])
            for n in range(4)] + [
            event(6 * MIN, "receipt", **job, status="running", user_us=1, system_us=0),
            event(40 * MIN, "signal", kind="request", recipient="user", logical_id="q1"),
            event(40 * MIN + 1, "signal", kind="reply", recipient="team", sender="host", request_id="q1"),
            event(50 * MIN, "receipt", **job, status="succeeded", reconciled=True, user_us=HOUR // 2, system_us=HOUR // 10)]


def trial(teams=2, *, hours=3, trial_id=None, synthetic=False, change=None):
    """A complete record of ``teams`` teams that covers ``hours``; ``change(evidence, calls)`` spoils it."""
    evidence, calls, end, block = [], [], hours * HOUR, hours * BLOCK // 3
    for t in range(1, teams + 1):
        manifest = make_manifest(f"run-{t}", model_ref="m", budget_us=8 * HOUR, wall_limit_us=3 * HOUR, meter="host",
                                 physical_cores=4)
        name = f"t{t}"
        # four at once, six times (half an hour each in three hours) with a minute between them, so that each round holds
        # answers and tool results. In the middle of each round the next actor gets a handoff note, and keeps it
        for n in range(24):
            start = n // 4 * block
            calls.append(call(name, n, start, start + block - (MIN if start + block < end else 0),
                              f"{name}-{n - 4}-read" if n > 3 else None, MARK.format(t),
                              *([NOTES[n % 4 - 1].format(t)] if n % 4 and n // 4 >= 2 * (n % 4) - 1 else [])))
        spent = HOUR // 2 + HOUR // 10
        seen = report.read_observation({"run_id": f"run-{t}", "status": "settled", "first_stop": "authority_ended",
                                        "stop_spent_us": spent, "spent_us": spent, "wall_us": end,
                                        "coverage": {"complete": True}}, manifest, stream(t, hours))
        evidence.append({"team": name, "manifest": manifest, "workspace_id": name, "host_cpu_us": 7,
                         "rounds": [{"round": r, "started_us": r * end // 3, "wall_us": end // 3 - (4 - t) * MIN}
                                    for r in range(3)],
                         "expect": [{"actor": f"a{n}", "markers": [MARK.format(t)]} for n in range(4)],
                         "handoffs": [{"from": f"a{r}", "to": f"a{r + 1}", "markers": [MARK.format(t), NOTES[r].format(t)],
                                       "at_us": (2 * r + 1) * block - MIN // 2} for r in range(3)],
                         "processes": [{"ended": "exited", "exit_code": 0, "wall_us": end + MIN, "left_processes": False,
                                        "session_id": f"s-{t}"}],
                         "observation": seen, "run_start_us": 0, "actors": {f"s-{t}": "a0"},
                         "controls": dict.fromkeys(report.required_controls("B1"), "enforced")})
    samples = [{"at_us": at * HOUR // 2, "device": d, "memory_used_bytes": 60, "memory_total_bytes": 80,
                "kv_used_bytes": 10 + at % 2, "kv_total_bytes": 40, "events": dict.fromkeys(
                    ("out_of_memory", "service_restarts", "kv_evictions", "kv_recomputes", "lost_tasks",
                     "model_fallbacks"), 0)} for at in range(2 * hours + 1) for d in ("gpu-0", "gpu-1")]
    if change:
        change(evidence, calls, samples)
    return report.build(trial_id or f"trial-{teams}", synthetic=synthetic, host={"kind": "launcher"}, teams=evidence,
                        calls=calls, deployment="cluster", samples=samples, devices=["gpu-0", "gpu-1"], limit_us=3 * HOUR)


def test_the_fixture_of_these_tests_is_itself_complete():
    document = trial(2)
    assert [c["name"] for c in document["checks"] if c["result"] != "pass"] == []
    assert document["overall"]["peaks_over_time"] == [8, 8, 8] and document["covered_us"] == 3 * HOUR


def cycles(teams, *, core=1.5, wall=0.7, synthetic=False):
    return [{"environment": "node", "deployment": "cluster", "task": task, "cycle": n, "core_us": int(core * HOUR), "wall_us": int(wall * HOUR),
             "concurrent_teams": k, "synthetic": synthetic}
            for k in range(1, teams + 1) for n, task in enumerate(("W", "C", "T"), 10 * k)]


def judge(reports, rows, **options):
    return deployment.calibrate("cluster", reports, **{"run_limit_h": 3, "budget_core_h": 8, "cycles": rows, "repeats": 5,
                                                         **NODE}
                                | options)


def test_two_complete_tiers_with_reference_cycles_qualify():
    done = judge([trial(1), trial(2)], cycles(2))
    assert [t["status"] for t in done["tiers"]] == ["passed", "passed", "untested"], done
    assert done["result"] == "qualified" and done["stable_teams"] == 2
    assert done["net_days"] == 2.875  # 45 runs in 23 batches of 3 hours


@pytest.mark.parametrize("reports, rows, status, reason", [
    ([trial(1, hours=1)], cycles(1), "screened", "does not cover the run limit"),
    ([trial(1)], [], "screened", "reference cycles not measured"),
    ([trial(1)], cycles(1, synthetic=True), "screened", "reference cycles not measured"),
    ([trial(1)], cycles(1, wall=0.81), "failed", "20% reserve"),
    ([trial(1, synthetic=True)], cycles(1), "untested", "synthetic"),
    ([trial(1)], cycles(1)[:1], "screened", "node/C"),
    ([trial(1)], [{**cycles(1)[0], "core_us": None}, *cycles(1)[1:]], "screened", "node/W"),
    ([trial(1)], [cycles(1, wall=0.81)[0]], "failed", "20% reserve"),
])
def test_screening_is_not_qualification(reports, rows, status, reason):
    done = judge(reports, rows)
    assert done["tiers"][0]["status"] == status and done["stable_teams"] is None and done["net_days"] is None
    assert any(reason in r for r in done["tiers"][0]["trials"][0]["reasons"])


RANKING = "mk:t1:ranking:0123abcd"


def as_full(evidence, calls):
    """The same record in the Full arm: a3 seals its judgement after its first answer, and gets the ranking an hour in."""
    evidence[0]["manifest"].update(arm="Full")
    evidence[0]["controls"].update(reviewer_isolation="enforced")
    evidence[0]["withheld"] = [{"actor": "a3", "markers": [RANKING], "sealed_us": BLOCK - MIN // 2}]
    evidence[0]["observation"]["judgments"] = [{"actor": "a3", "at_us": BLOCK - MIN // 2}]
    for c in calls:
        if c["team"] == "t1" and c["actor"] == "a3" and c["arrived_us"] >= 2 * BLOCK:
            c["markers_visible"].append(RANKING)


def between():
    """Ten microseconds in the minute in which no other call is open."""
    at = BLOCK - MIN + 20
    return {"arrived_us": at, "admitted_us": at, "first_output_us": at, "ended_us": at + 10}


def altered(teams, **fields):
    def change(evidence, calls, samples):
        for team in evidence:
            team["manifest"].update(fields)
        if fields.get("max_calls") == 1 or fields.get("arm") == "B0":
            for team in evidence:
                team["controls"]["serial_inference"] = "enforced"
            del calls[:]
            calls += [row for t in range(1, teams + 1) for row in serial(t)]
    return trial(teams, change=change)


def serial(team):
    rows = []
    trial(team, change=lambda e, c, s: rows.extend(c))
    part = (BLOCK - MIN) // 4  # the four of a block one after the other
    return [{**r, "arrived_us": at, "admitted_us": at, "first_output_us": at, "ended_us": at + part}
            for n, r in enumerate(r for r in rows if r["team"] == f"t{team}") for at in [n // 4 * BLOCK + n % 4 * part]]


def early_end(evidence, calls, samples):
    """The second team does all its work in the first three minutes."""
    for row in [c for c in calls if c["team"] == "t2"] + evidence[1]["rounds"] + evidence[1]["handoffs"]:
        row.update({k: v // 60 for k, v in row.items() if k.endswith("_us")})


def idle_middle(evidence, calls, samples):
    """In the second hour the teams go on with one request each."""
    calls[:] = [c for c in calls if not HOUR <= c["arrived_us"] < 2 * HOUR or c["actor"] == "a1"]


def light_load(evidence, calls, samples):
    """Three minutes of requests in every seven and a half: no pause is long, and the service rests most of the time."""
    calls[:] = [{**c, "call_id": f"{c['call_id']}-{k}", "logical_id": f"{c['call_id']}-{k}", "arrived_us": at,
                 "admitted_us": at, "first_output_us": at, "ended_us": at + 3 * MIN}
                for c in calls for k in range(4) for at in [c["arrived_us"] + k * BLOCK // 4]]


def one_long_pause(evidence, calls, samples):
    for c in calls:
        if c["arrived_us"] == 3 * BLOCK:
            c.update(dict.fromkeys(("arrived_us", "admitted_us", "first_output_us"), 3 * BLOCK + 10 * MIN))


def monitor_shifted(by):
    def change(evidence, calls, samples):
        for s in samples:
            s["at_us"] += by
    return change


def monitor_ends_early(evidence, calls, samples):
    samples[:] = [s for s in samples if s["at_us"] <= 5 * HOUR // 2]


def short_monitor(evidence, calls, samples):
    for n, s in enumerate(samples):
        if s["device"] == "gpu-1":
            s["at_us"] = n


@pytest.mark.parametrize("document, reason", [
    (altered(2, arm="B0"), "asked for 2 calls at once, the tier needs 8"),
    (altered(2, max_calls=1), "asked for 2 calls at once, the tier needs 8"),
    (altered(2, physical_cores=1), "fewer than 4 physical cores"),
    (altered(2, meter="synthetic"), "synthetic meter"),
    ({**trial(2), "overall": {**trial(2)["overall"], "peaks_over_time": [8, 2, 8]}}, "each third"),
    (trial(2, change=light_load), "no request was open for more than half"),
    (trial(2, change=one_long_pause), "does not cover the run limit"),
    (trial(2, change=short_monitor), "every device"),
    (trial(2, change=monitor_shifted(HOUR)), "every device"),
    (trial(2, change=monitor_ends_early), "every device"),
    ({**trial(2), "limit_us": HOUR}, "--run-limit-h"),
])
def test_a_trial_that_is_smaller_than_its_tier_is_only_screened(document, reason):
    tier = judge([trial(1), document], cycles(2))["tiers"][1]
    assert tier["status"] == "screened", tier
    assert any(reason in r for r in tier["trials"][0]["reasons"]), tier


@pytest.mark.parametrize("change", [early_end, monitor_shifted(5 * HOUR)])
def test_without_samples_while_all_teams_worked_memory_growth_is_unknown(change):
    document = trial(2, change=change)
    tier = judge([trial(1), document], cycles(2))["tiers"][1]
    assert tier["status"] == "incomplete" and "gpu-0.kv growth" in tier["trials"][0]["reasons"][0], tier
    assert change is not early_end or document["covered_us"] < BLOCK  # one team alone does not extend the trial


def spoil(name):
    def change(evidence, calls, samples):
        if name == "overlap_reached":
            for i, c in enumerate(calls):
                c.update(arrived_us=i * 20, admitted_us=i * 20, first_output_us=i * 20, ended_us=i * 20 + 10)
        elif name == "call_limit":
            evidence[0]["manifest"]["max_calls"] = 2
        elif name == "teams_isolated":
            calls[0]["markers_visible"].append(MARK.format(9))
        elif name == "long_history_visible":
            calls[11]["markers_visible"].clear()
        elif name == "one_model":
            calls[1]["served_model"] = "smaller"
        elif name == "no_truncation":
            calls[2]["finish_reason"] = "length"
        elif name == "required_controls":
            evidence[0]["controls"]["arm_policy"] = "unsupported"
        elif name == "deployment_resources":
            samples[-1]["events"]["out_of_memory"] = 1
        elif name == "host_processes_ended":
            evidence[0]["processes"][0]["ended"] = "wall limit"
        elif name == "question_does_not_stop":
            evidence[0]["observation"]["first_stop"] = "terminal_request"
        elif name == "rounds_complete":
            evidence[0]["rounds"].pop()
        elif name == "tool_returned":
            for c in calls:
                c["tool_results"] = []
        elif name == "durations_agree":
            evidence[0]["observation"]["wall_us"] = 9
        elif name == "handoff_recovered":
            evidence[0]["handoffs"][0]["session_verified"] = False
    return change


@pytest.mark.parametrize("name", ["overlap_reached", "call_limit", "teams_isolated", "long_history_visible", "one_model",
                                  "no_truncation", "required_controls", "deployment_resources", "host_processes_ended",
                                  "question_does_not_stop", "rounds_complete", "tool_returned", "durations_agree",
                                  "handoff_recovered"])
def test_each_defect_fails_its_own_check_and_the_tier(name):
    document = trial(1, change=spoil(name))
    assert name in [c["name"] for c in document["checks"] if c["result"] == "fail"]
    assert judge([document], cycles(1))["tiers"][0]["status"] == "failed"


@pytest.mark.parametrize("change, name", [
    (lambda e, c, s: e[0].update(observation=None), "audit_complete"),
    (lambda e, c, s: e[0]["observation"].update(status="running"), "audit_complete"),
    (lambda e, c, s: e[0]["observation"].update(coverage={"complete": False}), "audit_complete"),
    (lambda e, c, s: e[0]["observation"].update(coverage=None), "audit_complete"),
    (lambda e, c, s: e[0]["controls"].pop("exclusive_cores"), "required_controls"),
    (lambda e, c, s: [row.pop("kv_used_bytes") for row in s], "deployment_resources"),
    (lambda e, c, s: [row.update(served_model=None) for row in c], "one_model"),
    (lambda e, c, s: e[0]["observation"].update(questions=[]), "question_does_not_stop"),
    (lambda e, c, s: e[0]["observation"].update(spent_us=None), "audit_complete"),
    (lambda e, c, s: e[0].update(expect=[]), "long_history_visible"),
    (lambda e, c, s: e[0].update(handoffs=[]), "handoff_recovered"),
    (lambda e, c, s: e[0]["observation"]["questions"][0].update(reply_sender=None), "question_does_not_stop"),
    (lambda e, c, s: e[0]["observation"].update(wall_us=None), "durations_agree"),
    (lambda e, c, s: e[0]["rounds"][2].update(started_us=None), "rounds_complete"),
    (lambda e, c, s: [row.update(tools_offered=[]) for row in c], "tools_available"),
    (lambda e, c, s: [row.update(tool_calls=[], tool_results=[]) for row in c], "tool_returned"),
    (lambda e, c, s: e[0]["handoffs"][0].update(at_us=None), "handoff_recovered"),
    (lambda e, c, s: e[0]["observation"].update(assignments=[]), "handoff_recovered"),
    (lambda e, c, s: e[0].update(actors=None), "handoff_recovered"),
    (lambda e, c, s: e[0]["handoffs"].pop(), "rounds_complete"),  # two of three rounds handed over
    (lambda e, c, s: e[0]["observation"].update(first_stop="unknown"), "question_does_not_stop"),
    (lambda e, c, s: e[0].update(run_start_us=None), "durations_agree"),
    (lambda e, c, s: e[0]["processes"][0].update(left_processes=None), "host_processes_ended"),
    (lambda e, c, s: [row.update(purpose=None) for row in c], "overlap_reached"),
    (lambda e, c, s: [row.update(session_id=None) for row in c], "records_of_this_launch"),
    (lambda e, c, s: e[0].update(processes=[]), "host_processes_ended"),
    (lambda e, c, s: e[0]["rounds"][1].update(wall_us=None), "rounds_complete"),
    (lambda e, c, s: [m.update(markers=[]) for m in e[0]["expect"]], "long_history_visible"),
    (lambda e, c, s: [h.update(markers=[]) for h in e[0]["handoffs"]], "handoff_recovered"),
    (lambda e, c, s: (e[0]["manifest"].update(arm="Full"), e[0]["controls"].update(reviewer_isolation="enforced")),
     "reviewer_first_view"),
    (lambda e, c, s: c[0].update(markers_visible=None), "teams_isolated"),
    (lambda e, c, s: c.append({**c[0], "call_id": "x", "logical_id": "x", "team": None}), "call_limit"),
    (lambda e, c, s: c.append({**c[0], "call_id": "x", "logical_id": "x", "team": None}), "long_history_visible"),
    (lambda e, c, s: c.append({**c[0], "call_id": "x", "logical_id": "x", "team": "t7"}), "teams_isolated"),
    (lambda e, c, s: c.append({**c[0], "call_id": "x", "logical_id": None, "status": "dropped",
                               **between(), "first_output_us": None}), "no_lost_call"),
    (lambda e, c, s: [row.update(tools_missing=None) for row in c], "tools_available"),
    (lambda e, c, s: c[0].update(finish_reason="weird"), "no_truncation"),
])
def test_missing_evidence_is_incomplete_never_passed(change, name):
    document = trial(1, change=change)
    assert {c["name"]: c["result"] for c in document["checks"]}[name] == "unknown"
    assert judge([document], cycles(1))["tiers"][0]["status"] == "incomplete"


def test_without_model_calls_nothing_about_them_passes():
    seen = {c["name"]: c["result"] for c in trial(1, change=lambda e, c, s: c.clear())["checks"]}
    assert {seen[n] for n in ("overlap_reached", "call_limit", "no_truncation", "one_model", "tools_available",
                              "retries_within_policy", "no_lost_call", "teams_isolated")} == {"unknown"}
    half = trial(2, change=lambda e, c, s: c.__setitem__(slice(None), [r for r in c if r["team"] == "t1"]))
    assert {c["name"]: c["result"] for c in half["checks"]}["one_model"] == "unknown" and half["covered_us"] is None


@pytest.mark.parametrize("order", [lambda c: c.reverse(), lambda c: c.__setitem__(slice(None), c[6:] + c[:6])])
def test_the_order_of_the_imported_rows_changes_nothing(order):
    def lost(evidence, calls, samples):
        spoil("long_history_visible")(evidence, calls, samples)
        order(calls)
    document = trial(1, change=lost)
    assert {c["name"]: c["result"] for c in document["checks"]}["long_history_visible"] == "fail"
    assert judge([document], cycles(1))["tiers"][0]["status"] == "failed"
    whole = trial(1, change=lambda e, c, s: (order(c), s.reverse()))
    plain = trial(1)
    assert whole["checks"] == plain["checks"] and whole["covered_us"] == plain["covered_us"]
    assert judge([whole], cycles(1))["tiers"][0]["status"] == "passed"


#: Fields that one row may lack: those that only the statistics use, and a name that other fields already give.
STATISTICS = {"admitted_us", "first_output_us", "purpose", "requested_model", "run_id"}


@pytest.mark.parametrize("arm", ["B1", "Full"])
def test_a_field_missing_in_one_row_never_leaves_everything_passed(arm):
    def full(evidence, calls):
        if arm == "Full":
            as_full(evidence, calls)
    keys = []
    whole = trial(1, change=lambda e, c, s: (full(e, c), keys.extend(c[0])))
    assert {c["result"] for c in whole["checks"]} == {"pass"}
    for key in set(keys) - {"call_id", "arrived_us", "status", "ended_us"} - STATISTICS:
        document = trial(1, change=lambda e, c, s, key=key: (full(e, c), c[-1].update({key: None})))
        assert "unknown" in {c["result"] for c in document["checks"]}, key
        assert judge([document], cycles(1))["tiers"][0]["status"] == "incomplete", key


@pytest.mark.parametrize("marks, name", [([], "long_history_visible"), ([], "handoff_recovered"),
                                         ([RANKING, MARK.format(1)], "reviewer_first_view")])
def test_a_call_without_an_actor_cannot_hide_what_it_saw(marks, name):
    def change(evidence, calls, samples):
        as_full(evidence, calls)
        calls.append({**calls[0], "call_id": "x", "logical_id": "x", "actor": None, "purpose": purpose,
                      **between(), "markers_visible": marks})
    purpose = "work"
    document = trial(1, change=change)
    assert {c["name"]: c["result"] for c in document["checks"]}[name] == "unknown"
    assert "name no actor or no team" in {c["name"]: c["detail"] for c in document["checks"]}[name]
    purpose = "auxiliary"  # a title or a compaction of the host has no actor
    assert {c["result"] for c in trial(1, change=change)["checks"]} == {"pass"}


@pytest.mark.parametrize("marker, early, result", [
    (RANKING, False, "pass"), (RANKING, True, "fail"), ("mk:t1:ranking", True, "unknown"),
    ("mk:t1:rankng:0123abcd", True, "unknown")])
def test_a_misspelt_withheld_marker_proves_no_isolation(marker, early, result):
    def change(evidence, calls, samples):
        as_full(evidence, calls)
        evidence[0]["withheld"][0]["markers"] = [marker]
        if early:
            next(c for c in calls if c["actor"] == "a3")["markers_visible"].append(RANKING)
    document = trial(1, change=change)
    assert {c["name"]: c["result"] for c in document["checks"]}["reviewer_first_view"] == result
    assert judge([document], cycles(1))["tiers"][0]["status"] == {"pass": "passed", "fail": "failed"}.get(result, "incomplete")


def test_a_counter_that_goes_backwards_leaves_the_events_unknown():
    document = trial(1, change=lambda e, c, s: [r["events"].update(kv_evictions=50) for r in s[:4]])
    assert {c["name"]: c["result"] for c in document["checks"]}["deployment_resources"] == "unknown"
    assert "gpu-0.kv_evictions went backwards" in document["resources"]["unknown"]


@pytest.mark.parametrize("field, value", [
    ("withheld", [{"actor": "a3", "markers": "mk:t1:ranking"}]), ("withheld", [{"actor": "a3", "markers": ["ranking"]}]),
    ("withheld", [{"actor": "", "markers": ["mk:t1:ranking"]}]), ("withheld", [{"markers": ["mk:t1:ranking"]}]),
    ("withheld", {"actor": "a3", "markers": ["mk:t1:ranking"]}), ("expect", [{"actor": "a0", "markers": "mk:t1:head"}]),
    ("handoffs", [{"from": "a0", "to": "a1 ", "markers": ["mk:t1:head"]}]), ("rounds", [{"round": 1, "wall_us": 0}] * 3), ("rounds", [{"round": 1}] * 3),
    ("claimed_controls", {"arm_policy": "yes"}), ("actors", {"s-1": "a0", "s-2": "a0"}),
    ("handoffs", [{"from": "a0", "to": "a0", "markers": ["mk:t1:head"]}]), ("run_start_us", "0"),
    ("handoffs", [{"from": "a0", "to": "a1", "markers": ["mk:t1:head"], "at_us": -1}]),
    ("withheld", [{"actor": "a3", "markers": ["mk:t1:ranking"], "sealed_us": "early"}]),
    ("questions", [{"asked_us": 1}]), ("questions", [{"reply_sender": "host", "asked_us": 0.5}]), ("questions", ["q1"]), ("controls", {"arm_polices": "enforced"}),
    ("controls", ["arm_policy"])])
def test_a_slip_in_hand_written_evidence_is_refused(field, value):
    with pytest.raises(TrialError, match="evidence of t1"):
        trial(1, change=lambda e, c, s: e[0].update({field: value}))


def test_a_fatal_fault_fails_the_tier():
    document = trial(1, change=lambda e, c, s: e[0]["observation"].update(first_stop="fatal_fault"))
    assert {c["name"]: c["result"] for c in document["checks"]}["no_fatal_fault"] == "fail"
    assert judge([document], cycles(1))["tiers"][0]["status"] == "failed"


def test_one_team_with_a_question_does_not_answer_for_the_other():
    document = trial(2, change=lambda e, c, s: e[1]["observation"].update(questions=[]))
    assert {c["name"]: c["result"] for c in document["checks"]}["question_does_not_stop"] == "unknown"


def test_a_monitor_that_started_before_the_calls_covers_them():
    window, rows = (100, 400), [{"at_us": at} for at in (50, 150, 250, 350, 450)]
    assert report.resources._missed([r["at_us"] for r in rows], window) == 50
    assert report.resources._missed([1, 200, 210, 390], window) is None  # nothing in the first third
    assert report.resources._missed([1, 190, 250, 390], window) == 90  # an old sample does not hide the gap
    assert report.resources._missed([150, 250, 350], window) == 50
    assert report.resources._missed([150, 160, 350], window) is None and report.resources._missed([], window) is None


def test_memory_growth_is_projected_from_the_trial_and_not_from_the_monitor():
    rows = [{"at_us": n, "device": "gpu-0", "kv_used_bytes": k, "kv_total_bytes": 40} for n, k in
            enumerate([0, 0, 0, 0, 0, 0, 10, 12, 14, 16, 18, 20])]
    assert report.resources.summarize(rows, devices=["gpu-0"], limit_us=30, window=(6, 11))["devices"]["gpu-0"]["kv"][
        "exhausts_before_limit"] is True
    assert report.resources.summarize(rows, devices=["gpu-0"], limit_us=8, window=(6, 11))["devices"]["gpu-0"]["kv"][
        "exhausts_before_limit"] is False


def test_durations_that_contradict_each_other_never_qualify():
    """A run of nine microseconds, three rounds at once and ten microseconds of requests at three moments of three hours."""
    def contradictory(evidence, calls, samples):
        for team in evidence:
            team["observation"].update(wall_us=9, stop_at_us=9)
            team["rounds"] = [{"round": r, "started_us": r, "wall_us": 101} for r in range(3)]
        for n, c in enumerate(calls):
            at = c["arrived_us"] and (3 * HOUR // 2 if c["arrived_us"] < 5 * BLOCK else 3 * HOUR - 10)
            c.update(arrived_us=at, admitted_us=at, first_output_us=at + 1, ended_us=at + 10)
    document = trial(2, change=contradictory)
    failed = {c["name"] for c in document["checks"] if c["result"] == "fail"}
    assert {"durations_agree", "rounds_complete"} <= failed and document["covered_us"] <= 10
    done = judge([trial(1), document], cycles(2))
    assert done["tiers"][1]["status"] == "failed" and done["result"] == "limited"


@pytest.mark.parametrize("change, result", [
    (lambda e: e["observation"].update(wall_us=2 * HOUR), "fail"),  # shorter than its own requests
    (lambda e: e["processes"][0].update(wall_us=2 * HOUR), "fail"),  # longer than the process that ran it
    (lambda e: e["observation"].update(wall_us=3 * HOUR - 10**6), "pass"),  # two recorders, one second
    (lambda e: e["processes"][0].pop("wall_us"), "pass"),
    (lambda e: e.update(run_start_us=-HOUR), "fail"),  # it had ended before its last requests
    (lambda e: e.update(run_start_us=2 * 10**6), "pass"),
    (lambda e: e.update(run_start_us=None), "unknown"),  # nobody knows where the run lies on the clock of the calls
    (lambda e: (e.update(run_start_us=None), e["observation"].update(wall_us=2 * HOUR)), "fail"),  # too short in any place
    (lambda e: e["manifest"].update(wall_limit_us=2 * HOUR), "fail")])  # longer than its own limit
def test_the_observed_run_fits_its_process_and_its_requests(change, result):
    document = trial(1, change=lambda e, c, s: change(e[0]))
    assert {c["name"]: c["result"] for c in document["checks"]}["durations_agree"] == result


@pytest.mark.parametrize("rounds, result", [
    ([(0, 60), (60, 60), (120, 60)], "pass"), ([(0, 61), (60, 60), (120, 60)], "fail"),
    ([(0, 60), (60, 60), (121, 20)], "fail"),  # nothing begins and ends in the third
    ([(0, 60), (60, 60), (120, 29)], "unknown"),  # answers, and no tool result
    ([(0, 57 / 1e6), (60, 57 / 1e6), (120, 57 / 1e6)], "fail")])  # seconds written as microseconds
def test_rounds_follow_each_other_and_hold_finished_work(rounds, result):
    document = trial(1, change=lambda e, c, s: e[0].update(
        rounds=[{"round": n, "started_us": a * MIN, "wall_us": int(w * MIN)} for n, (a, w) in enumerate(rounds)]))
    assert {c["name"]: c["result"] for c in document["checks"]}["rounds_complete"] == result


def outcome(document, name):
    return {c["name"]: c["result"] for c in document["checks"]}[name]


def one_at_a_time(evidence, calls, samples):
    """After the first round each team makes one call at a time."""
    block = calls[4]["arrived_us"]
    part = (block - MIN) // 4
    for c in calls:
        if c["arrived_us"] >= 2 * block:
            at = c["arrived_us"] + int(c["actor"][1]) * part
            c.update(arrived_us=at, admitted_us=at, first_output_us=at, ended_us=at + part)


def no_history_in_round_2(evidence, calls, samples):
    block = calls[4]["arrived_us"]
    for c in calls:
        if 2 * block <= c["arrived_us"] < 4 * block:
            c["markers_visible"].remove(MARK.format(c["team"][1:]))


@pytest.mark.parametrize("change, part, value", [
    (lambda e, c, s: [t.update(handoffs=t["handoffs"][:1]) for t in e], "handoff", None),
    (one_at_a_time, "requested_overlap", False), (no_history_in_round_2, "long_history", False)])
def test_what_only_one_round_did_was_not_repeated(change, part, value):
    """Each round reads the history, calls at once, uses a tool and hands over. A short trial without that opens nothing."""
    assert outcome(trial(2, hours=1), "rounds_complete") == "pass"
    document = trial(2, hours=1, change=change)
    assert outcome(document, "rounds_complete") == ("unknown" if value is None else "fail")
    assert [r[part] for r in document["teams"][0]["round_parts"]][:2] == [True, value]
    done = judge([trial(1, hours=1), document, trial(3)], cycles(3))
    assert not done["tiers"][1]["trials"][0]["opens_next_tier"] and done["stable_teams"] is None


def test_a_short_screening_and_the_whole_limit_are_told_apart():
    done = judge([trial(1, hours=1), trial(2)], cycles(2))
    one, two = (t["trials"][0] for t in done["tiers"][:2])
    assert (one["evidence"], two["evidence"]) == ("short pressure screening", "whole run limit")
    assert (two["highest_card_memory_bytes"], two["highest_card_kv_bytes"]) == (60, 11)
    short = judge([trial(1, hours=1), trial(2, hours=1)], cycles(2))
    assert short["screened_teams"] == 2 and short["stable_teams"] is None and short["result"] == "not qualified"


def test_requested_effective_and_observed_concurrency_are_three_numbers():
    alone = altered(1, arm="B0")["overall"]["concurrency"]  # its manifest allows four, the arm one
    assert (alone["requested"], alone["effective"], alone["observed"]) == (4, 1, 1)
    def half(evidence, calls, samples):
        calls[:] = [c for c in calls if c["actor"] in ("a0", "a1")]
    seen = trial(2, change=half)["overall"]["concurrency"]
    assert (seen["requested"], seen["effective"], seen["observed"]) == (8, 8, 4)
    other = trial(1, change=lambda e, c, s: e[0]["observation"].update(host_calls=1))
    assert outcome(other, "call_limit") == "fail"  # the host itself lets fewer through than the arm


def test_attempts_and_calls_of_the_host_do_not_fill_the_overlap():
    def doubled(evidence, calls, samples):
        """Two calls at once, each with a second attempt that was sent before the first one had ended."""
        for c in calls:
            if c["actor"] in ("a2", "a3"):
                twin = c["call_id"].replace(c["call_id"].split("-")[1], str(int(c["call_id"].split("-")[1]) - 2))
                c.update(logical_id=twin, status="dropped", ended_us=c["ended_us"] - 1)
    document = trial(1, change=doubled)
    level = document["overall"]["concurrency"]
    assert (level["observed"], level["attempts"]) == (2, 4) and outcome(document, "overlap_reached") == "fail"
    assert outcome(document, "retries_within_policy") == "fail" and outcome(document, "call_limit") == "pass"
    def auxiliary(evidence, calls, samples):
        for c in calls:
            if c["actor"] == "a3":
                c["purpose"] = "auxiliary"
    assert outcome(trial(1, change=auxiliary), "overlap_reached") == "fail"


@pytest.mark.parametrize("change, result", [
    # the driver's own processes: one session for both, enough sessions, and one process that shows neither
    (lambda e: e["processes"].append({**e["processes"][0]}), "fail"),
    (lambda e: e["processes"].extend({**e["processes"][0], "session_id": f"n-{k}"} for k in range(3)), "pass"),
    (lambda e: None, "unknown"),
    (lambda e: [h.pop("by_hand") for h in e["handoffs"]], "pass")])  # the driver read it in the host's records
def test_a_claimed_session_is_compared_with_the_processes(change, result):
    def claimed(evidence, calls, samples):
        evidence[0]["observation"]["assignments"] = []
        for handoff in evidence[0]["handoffs"]:
            handoff.update(session_verified=True, by_hand=True)
        change(evidence[0])
    assert outcome(trial(1, change=claimed), "handoff_recovered") == result


@pytest.mark.parametrize("first, results, expected", [
    ([MARK.format(1), NOTE.format(1)], [], "fail"),  # its very first request held everything
    ([], [], "pass"),  # it got the material from a tool
    ([MARK.format(1), NOTE.format(1)], None, "unknown")])
def test_a_successor_with_only_the_files_starts_without_the_material(first, results, expected):
    def files(evidence, calls, samples):
        evidence[0]["handoffs"][0].update({"kind": "new session, files only", "to": "new"})
        evidence[0]["observation"]["assignments"].append({"previous": "s-1", "instance": "new", "at_us": BLOCK})
        at = BLOCK - MIN // 2
        rows = [{**calls[0], "call_id": f"x{n}", "logical_id": f"x{n}", "actor": "new", "arrived_us": at + n, "admitted_us": at + n,
                 "first_output_us": at + n, "ended_us": at + n + 1, "tool_calls": [f"x{n}"]} for n in range(2)]
        rows[0].update(markers_visible=first, tool_results=results)
        rows[1].update(markers_visible=[MARK.format(1), NOTE.format(1)], tool_results=["x0"])
        calls += rows
    assert outcome(trial(1, change=files), "handoff_recovered") == expected


@pytest.mark.parametrize("by_hand", [False, True])
def test_without_a_stream_only_the_drivers_own_times_count(by_hand):
    def change(evidence, calls, samples):
        as_full(evidence, calls)
        evidence[0]["observation"] = report.read_observation(None, evidence[0]["manifest"])
        evidence[0]["withheld"][0]["by_hand"] = by_hand
    assert outcome(trial(1, change=change), "reviewer_first_view") == ("unknown" if by_hand else "pass")


def test_a_control_that_somebody_only_claims_is_not_established():
    def without(state, claim):
        def change(evidence, calls, samples):
            evidence[0]["controls"]["arm_policy"] = state
            evidence[0]["claimed_controls"] = {"arm_policy": claim}
        return trial(1, change=change)
    assert outcome(without("enforced", "enforced"), "required_controls") == "pass"
    assert outcome(without("unknown", "enforced"), "required_controls") == "unknown"
    assert outcome(without("unsupported", "enforced"), "required_controls") == "fail"
    assert outcome(without("enforced", "violated"), "required_controls") == "fail"  # what somebody saw go wrong counts
    assert without("unknown", "enforced")["teams"][0]["claimed_controls"] == {"arm_policy": "enforced"}


def test_what_the_host_says_it_does_not_enforce_is_unsupported():
    start = {"run_id": "run-1", "at_us": 0, "actor": "host-1", "action": "run-start", "args": {
        "max_calls": {"requested": 4, "effective": 4}, "coverage": {
            "observer": "absent", "numerical": "unmetered", "physical_cores": "not-enforced-here"}}}
    def change(evidence, calls, samples):
        evidence[0]["observation"].update(not_enforced=report.timeline([start], "run-1")["not_enforced"])
        evidence[0]["controls"] = {}
        evidence[0]["claimed_controls"] = dict.fromkeys(report.required_controls("B1"), "enforced")
    document = trial(1, change=change)
    states = document["teams"][0]["controls"]
    assert {n for n, s in states.items() if s == "unsupported"} == {"run_observer", "optical_cpu_meter", "exclusive_cores"}
    assert outcome(document, "required_controls") == "fail"


@pytest.mark.parametrize("change, result", [
    (lambda e, c: None, "pass"),
    (lambda e, c: e.update(processes=[{**e["processes"][0], "session_id": "s-again"}]), "fail"),  # the second start
    (lambda e, c: c[0].update(run_id="run-9"), "fail"),
    (lambda e, c: e["observation"].update(assignments=[]), "unknown")])
def test_records_of_an_earlier_start_with_the_same_manifest_are_noticed(change, result):
    document = trial(1, change=lambda e, c, s: change(e[0], c))
    assert outcome(document, "records_of_this_launch") == result
    status = judge([document], cycles(1))["tiers"][0]["status"]
    assert status == {"pass": "passed", "fail": "failed", "unknown": "incomplete"}[result]


def test_teams_that_share_a_session_are_not_isolated():
    assert outcome(trial(2, change=lambda e, c, s: e[1]["processes"][0].update(session_id="s-1")), "teams_isolated") == "fail"


def human_too(evidence):
    evidence["observation"].update(human_replies=1)


def rejected(evidence):
    """The stream holds the reply of a person. Somebody writes down that the host replied."""
    evidence["observation"]["questions"][0]["reply_sender"] = "human"
    evidence["questions"] = [{"asked_us": 40 * MIN, "reply_sender": "host"}]


@pytest.mark.parametrize("change, result", [
    (human_too, "fail"), (rejected, "fail"),
    (lambda e: e.update(questions=[{"asked_us": 40 * MIN, "reply_sender": "host"}]), "pass"),  # the stream says the same
    (lambda e: e.update(questions=[{"asked_us": 90 * MIN, "reply_sender": "host"}]), "unknown")])  # it knows no such question
def test_the_hosts_stream_decides_who_replied(change, result):
    assert outcome(trial(1, change=lambda e, c, s: change(e[0])), "question_does_not_stop") == result


def test_what_the_driver_saw_at_a_question_stays_with_it():
    row = {"asked_us": 40 * MIN + 5, "reply_sender": "host", "pending_work": True}
    asked = trial(1, change=lambda e, c, s: e[0].update(questions=[row]))["teams"][0]["questions"]
    assert [(q["asked_us"], q["pending_work"], q["went_on"]) for q in asked] == [(40 * MIN, True, True)]


def test_a_recipient_that_knew_everything_before_shows_no_handoff():
    def unchanged(evidence, calls, samples):
        for c in calls:
            if c["actor"] == "a1":
                c["markers_visible"] = [MARK.format(1), NOTE.format(1)]
    document = trial(1, change=unchanged)
    assert document["teams"][0]["handoffs"][0]["new"] == []
    assert {c["name"]: c["result"] for c in document["checks"]}["handoff_recovered"] == "unknown"
    assert judge([document], cycles(1))["tiers"][0]["status"] == "incomplete"
    def cancelled(evidence, calls, samples):  # it had read the note, and got no answer
        calls.append({**calls[1], **between(), "call_id": "x", "logical_id": "x", "status": "cancelled",
                      "markers_visible": [MARK.format(1), NOTE.format(1)]})
    assert trial(1, change=cancelled)["teams"][0]["handoffs"][0]["recovered"] is None
    lost = trial(1, change=lambda e, c, s: [r["markers_visible"].remove(NOTE.format(1)) for r in c if r["call_id"] == "t1-9"])
    assert {c["name"]: c["result"] for c in lost["checks"]}["handoff_recovered"] == "fail"


def seal(at, recorded=None):
    def change(evidence, calls, samples):
        as_full(evidence, calls)
        evidence[0]["withheld"][0]["sealed_us"] = at
        evidence[0]["observation"]["judgments"] = [] if recorded is None else [{"actor": "a3", "at_us": recorded}]
    return change


@pytest.mark.parametrize("at, recorded, result", [
    (None, BLOCK, "pass"), (BLOCK, BLOCK, "pass"),
    (BLOCK, None, "unknown"),  # a time that somebody wrote down, and no judgement in the host's stream
    (None, None, "unknown"),  # nobody recorded a sealed judgement
    (BLOCK, 5 * BLOCK, "unknown"),  # not the time at which the host recorded it
    (None, MIN, "unknown"),  # sealed before the reader had answered anything
    (3 * BLOCK, 3 * BLOCK, "fail"), (None, 3 * BLOCK, "fail")])  # the ranking arrived before the seal
def test_the_first_view_ends_with_a_sealed_judgement(at, recorded, result):
    document = trial(1, change=seal(at, recorded))
    assert {c["name"]: c["result"] for c in document["checks"]}["reviewer_first_view"] == result


def test_another_name_for_the_reader_is_no_seal():
    def renamed(evidence, calls, samples):
        seal(None)(evidence, calls, samples)
        for c in calls:
            if RANKING in c["markers_visible"]:
                c["actor"] = "a3-disclosed"
    document = trial(1, change=renamed)
    assert {c["name"]: c["result"] for c in document["checks"]}["reviewer_first_view"] == "unknown"


def test_the_stream_is_placed_on_the_clock_of_the_calls_by_what_is_known():
    """The run started 3 s after the clock of the calls, and the ranking arrived 2 s before the seal."""
    def late(start):
        def change(evidence, calls, samples):
            seal(None, 2 * BLOCK + 10**6)(evidence, calls, samples)
            for c in calls:
                if RANKING in c["markers_visible"] and c["arrived_us"] == 2 * BLOCK:
                    c.update(dict.fromkeys(("arrived_us", "admitted_us", "first_output_us"), 2 * BLOCK + 2 * 10**6))
            evidence[0]["run_start_us"] = start
        return outcome(trial(1, change=change), "reviewer_first_view")
    assert late(3 * 10**6) == "fail" and late(None) == "unknown"


def test_every_reader_who_judged_needs_a_rule_and_a_name_in_the_calls():
    def second(rule):
        def change(evidence, calls, samples):
            as_full(evidence, calls)
            evidence[0]["observation"]["judgments"].append({"actor": "session-2", "at_us": BLOCK})
            evidence[0]["actors"]["session-2"] = "a2"
            if rule:
                evidence[0]["withheld"].append({"actor": "a2", "markers": [RANKING]})
        return trial(1, change=change)
    assert outcome(second(False), "reviewer_first_view") == "unknown"
    assert outcome(second(True), "reviewer_first_view") == "pass"


def test_a_short_screening_opens_the_tier_that_runs_for_the_whole_limit():
    done = judge([trial(1, hours=1), trial(2)], cycles(2))
    assert [t["status"] for t in done["tiers"]] == ["screened", "passed", "untested"]
    assert done["stable_teams"] == 2 and done["result"] == "qualified"
    # the screening itself is no capacity, a tier nobody screened opens nothing, and neither does one at less than full size
    assert judge([trial(1, hours=1)], cycles(1))["stable_teams"] is None
    assert judge([trial(2)], cycles(2))["stable_teams"] is None
    assert judge([altered(1, max_calls=1), trial(2)], cycles(2))["stable_teams"] is None
    assert judge([trial(1, hours=1), trial(2, hours=1), trial(3)], cycles(3))["stable_teams"] == 3


def test_a_cache_that_fills_once_does_not_fail_a_short_screening():
    def cold(evidence, calls, samples):
        samples[:] = [{**samples[0], "at_us": m * MIN, "device": d, "kv_used_bytes": m and 14 + m % 8}
                      for m in range(61) for d in ("gpu-0", "gpu-1")]
    done = judge([trial(1, hours=1, change=cold), trial(2)], cycles(2))
    assert done["tiers"][0]["status"] == "screened" and done["stable_teams"] == 2, done["tiers"][0]


@pytest.mark.parametrize("change, reason", [
    ({"environment": "small-server"}, "not measured with 1 teams"), ({"deployment": "other"}, "not measured with 1 teams"),
    ({"deployment": None}, "on which deployment")])
def test_cycles_of_another_place_or_deployment_do_not_vouch_for_a_tier(change, reason):
    tier = judge([trial(1)], [{**r, **change} for r in cycles(1)])["tiers"][0]
    assert tier["status"] == "screened" and any(reason in r for r in tier["trials"][0]["reasons"]), tier
    slow = [{**cycles(1, wall=2)[0], "cycle": 99, "environment": "small-server"}]
    assert judge([trial(1)], [*cycles(1), *slow])["tiers"][0]["status"] == "passed"
    nowhere = judge([trial(1)], cycles(1), environment=None)["tiers"][0]
    assert nowhere["status"] == "screened" and "in which environment" in nowhere["trials"][0]["reasons"][0]


def test_calls_of_the_fixture_make_a_trial_synthetic_whatever_it_says():
    for mark in ({"synthetic": True}, {"served_model": "local-fixture"}):
        document = trial(1, change=lambda e, c, s, mark=mark: c[3].update(mark))
        assert document["synthetic"] and document["overall"]["synthetic_calls"] == 1
        assert judge([document], cycles(1))["tiers"][0]["status"] == "untested"


def test_a_cycle_that_does_not_say_how_many_teams_ran_leaves_the_tier_open():
    tier = judge([trial(1)], [*cycles(1), {**cycles(1, wall=2)[0], "cycle": 99, "concurrent_teams": None}])["tiers"][0]
    assert tier["status"] == "screened" and any("how many teams" in r for r in tier["trials"][0]["reasons"])


def test_the_full_device_list_is_required():
    host = report.resources.summarize([{"at_us": 1, "device": "host", "memory_used_bytes": 1}], devices=["host"])
    assert "device list" in host["unknown"]
    telemetry = report.resources.summarize([{"at_us": 1, "device": "gpu-0", "memory_used_bytes": 1}])
    assert "device list" in telemetry["unknown"]


def test_a_failed_trial_is_not_replaced_by_a_better_one_and_a_gap_ends_the_count():
    bad = trial(2, trial_id="slow", change=spoil("no_truncation"))
    done = judge([trial(1), bad, trial(2), trial(3)], cycles(3))
    assert [t["status"] for t in done["tiers"]] == ["passed", "failed", "passed"]
    assert done["stable_teams"] == 1 and done["result"] == "limited" and done["net_days"] == 5.625


def test_trials_of_another_deployment_or_of_mixed_models_are_refused():
    with pytest.raises(TrialError, match="belongs to"):
        deployment.calibrate("other", [trial(1)])
    mixed = copy.deepcopy(trial(2))
    mixed["teams"][1]["manifest"]["model_ref"] = "n"
    with pytest.raises(TrialError, match="mixes models"):
        deployment.calibrate("cluster", [mixed])
    with pytest.raises(TrialError, match="twice"):
        deployment.calibrate("cluster", [trial(1), trial(1)])
    other = trial(2)
    for team in other["teams"]:
        team["manifest"]["model_ref"] = "n"
    with pytest.raises(TrialError, match="different models"):
        deployment.calibrate("cluster", [trial(1), other])
    for wrong in ({"teams": []}, [], {**trial(1), "schema": "os-optics.run.v1"}):
        with pytest.raises(TrialError, match="not a trial report"):
            deployment.calibrate("cluster", [wrong])
    rehearsal = {**trial(1, synthetic=True), "deployment": None}
    assert deployment.calibrate("cluster", [rehearsal])["tiers"][0]["status"] == "untested"


# ------------------------------------------------------------------------------------------------- budget

def test_the_reserve_is_exact():
    core, wall = 6 * HOUR * 8 // 30, 3 * HOUR * 8 // 30  # three such cycles take exactly 80% of 6 core-hours and 3 hours
    assert deployment.fits(core, wall, 6 * HOUR, 3 * HOUR)
    assert not deployment.fits(core + 1, wall, 6 * HOUR, 3 * HOUR)
    assert not deployment.fits(core, wall + 1, 6 * HOUR, 3 * HOUR)
    assert not deployment.fits(1, 1, 5, 1)  # more CPU than four cores can spend


def full_cycles(per_task=1, core=1.5, wall=0.7, **extra):
    return [{"environment": e, "task": t, "cycle": 3 * r + n, "core_us": int(core * HOUR), "wall_us": int(wall * HOUR),
             "synthetic": False, "concurrent_teams": 2, **extra} for e in ("a", "b") for r in range(per_task) for n, t in enumerate(("W", "C", "T"))]


def test_the_shortest_limit_then_the_smallest_budget():
    chosen = deployment.select_budget(full_cycles(), ["a", "b"])
    assert chosen["selected"] and chosen["candidate"] == {"run_limit_h": 3, "budget_core_h": 6}
    slow = full_cycles()
    slow[4]["wall_us"] = HOUR  # one slow cycle decides
    assert deployment.select_budget(slow, ["a", "b"])["candidate"] == {"run_limit_h": 4, "budget_core_h": 8}
    slow[4]["wall_us"] = 2 * HOUR
    assert deployment.select_budget(slow, ["a", "b"])["candidate"] is None


@pytest.mark.parametrize("rows, field", [
    ([r for r in full_cycles() if (r["environment"], r["task"]) != ("b", "T")], "missing"),
    ([r for r in full_cycles() if (r["environment"], r["task"]) not in {("a", "T"), ("b", "C")}], "missing"),  # four cycles
    (full_cycles(synthetic=True), "synthetic"),
    ([{**r, "core_us": None} if r["cycle"] == 2 else r for r in full_cycles()], "unmeasured"),
    (full_cycles(per_task=2)[:-1], "fewer_cycles_than_planned"),
])
def test_an_incomplete_set_of_cycles_selects_nothing(rows, field):
    planned = 6 if field == "fewer_cycles_than_planned" else 3
    chosen = deployment.select_budget(rows, ["a", "b"], per_environment=planned)
    assert chosen["selected"] is False and chosen[field]
    assert chosen["stage"] == ("preliminary screening" if field in ("missing", "fewer_cycles_than_planned") else "budget selection")


def test_six_cycles_select_a_budget_and_more_stay_possible():
    six = deployment.select_budget(full_cycles(), ["a", "b"])
    assert six["recorded_cycles"] == 6 and six["selected"] and six["stage"] == "budget selection"
    twelve = deployment.select_budget(full_cycles(per_task=2), ["a", "b"], per_environment=6)
    assert twelve["recorded_cycles"] == 12 and twelve["selected"] and twelve["candidate"] == six["candidate"]


def test_a_cycle_that_was_not_recorded_is_named():
    slow = {**full_cycles()[0], "cycle": 9, "wall_us": 2 * HOUR, "recorded": False}
    chosen = deployment.select_budget([*full_cycles(), slow], ["a", "b"])
    assert chosen["selected"] and chosen["not_recorded"] == ["a#9"]


def test_the_days_belong_to_the_limit_that_everybody_shares():
    tiers = judge([trial(1), trial(2)], cycles(2), budget_core_h=6)
    fast, slow = (deployment.select_budget(full_cycles(wall=w), ["a", "b"]) for w in (0.7, 1.0))
    same = deployment.reconcile(tiers, fast)
    assert same["agree"] and same["tiers"]["net_days"] == 2.875
    for budget in (slow, deployment.select_budget(full_cycles()[1:], ["a", "b"])):
        other = deployment.reconcile(tiers, budget)
        assert not other["agree"] and other["tiers"]["net_days"] is None and other["tiers"]["stable_teams"] == 2


def test_an_optional_third_team_does_not_lengthen_the_runs_of_two():
    third = {**full_cycles()[0], "cycle": 99, "wall_us": HOUR, "concurrent_teams": 3}
    chosen = deployment.select_budget([*full_cycles(), third], ["a", "b"])
    assert chosen["selected"] and chosen["candidate"] == {"run_limit_h": 3, "budget_core_h": 6}
    assert chosen["left_out"] == ["a#99"]
    # a study that adopts three teams there needs all its cycles with three
    three = deployment.select_budget([*full_cycles(), third], [deployment.configuration("a", 3), "b"])
    assert three["candidate"] == {"run_limit_h": 4, "budget_core_h": 8} and not three["selected"]
    assert three["missing"] == ["a/C", "a/T"] and three["fewer_cycles_than_planned"] == ["a"]


def test_a_budget_is_bound_to_the_adopted_configurations():
    rows = [{**r, "deployment": d} for r, d in zip(full_cycles(), ["m"] * 3 + ["n"] * 3)]
    planned = [deployment.configuration("a", deployment="m"), "b"]
    assert deployment.select_budget(rows, planned)["selected"]
    other = [*rows, {**rows[0], "cycle": 99, "wall_us": 2 * HOUR, "deployment": "n"}]
    assert deployment.select_budget(other, planned)["candidate"] == {"run_limit_h": 3, "budget_core_h": 6}
    for silent in ("deployment", "concurrent_teams"):
        open_ = deployment.select_budget([*rows, {**rows[0], "cycle": 99, silent: None}], planned)
        assert open_["selected"] is False and open_["configuration_unknown"] == ["a#99"]
    for wrong in ([], ["a", "a"], ["a", deployment.configuration("a", deployment="m")]):
        with pytest.raises(TrialError, match="once"):
            deployment.select_budget(rows, wrong)


def test_a_warm_up_must_be_marked_with_a_boolean():
    with pytest.raises(TrialError, match="recorded"):
        deployment.check_cycles([{**full_cycles()[0], "recorded": None}])


# ------------------------------------------------------------------------------------------------- schedule

def test_deployments_run_one_after_the_other_and_tiers_ask_for_4_8_and_12_calls():
    plan = schedule.schedule(max_teams=3)
    assert [d["deployment"] for d in plan["tiers"]] == ["deepseek-v4.1-flash", "qwen-4"]
    steps = plan["tiers"][0]["steps"]
    assert [s["overlap"] for s in steps if str(s["stage"]).endswith("-team")] == [4, 8, 12]
    # one screening opens the next. The two teams to adopt never wait for the optional third
    assert [(s["stage"], s["requires"]) for s in steps] == [
        ("identity", None), ("one-role", "identity"), ("1-team", "one-role"), ("2-team", "1-team"), ("3-team", "2-team"),
        ("2-team-duration", "2-team"), ("3-team-duration", "3-team")]
    assert [s["stage"] for s in steps if s.get("optional")] == ["3-team", "3-team-duration"]
    assert [s["stage"] for s in schedule.tiers(max_teams=2)[0]["steps"]][-2:] == ["2-team", "2-team-duration"]
    assert schedule.tiers(max_teams=1)[0]["steps"][-1]["requires"] == "1-team"


def test_the_neutral_workload_and_six_cycles_in_total():
    plan = schedule.schedule()
    assert plan["workload_totals"]["candidate_evaluation"] == 200
    assert plan["workload_totals"]["development_state_evaluation"] == 16
    assert plan["workload_totals"]["nominal_search_reading"] == 4
    recorded = [r for r in plan["cycles"]["rows"] if r["recorded"]]
    for environment in ("small-server", "cluster-node"):
        assert [r["task"] for r in recorded if r["environment"] == environment] == ["W", "C", "T"]
    assert plan["cycles"]["missing"] == [] and plan["cycles"]["recorded_total"] == 6
    more = schedule.schedule(per_environment=6)["cycles"]
    assert more["recorded_total"] == 12 and more["missing"] == []


def test_a_short_rehearsal_names_what_it_leaves_out():
    short = schedule.cycles(["a", "b"], per_environment=2, rehearsal=True)
    assert {r["task"] for r in short["rows"] if r["recorded"]} == {"W", "C", "T"}  # four cycles touch all three tasks
    assert short["missing"] == ["a/T", "b/C"] and "no budget" in short["stage"] and short["recorded_total"] == 4
    with pytest.raises(TrialError, match="rehearsal"):
        schedule.cycles(["a", "b"], per_environment=2)


# ------------------------------------------------------------------------------------------------- command line

def test_the_command_line_selects_from_six_cycles_and_gives_days_only_for_that_choice(tmp_path):
    rows = [{**r, "environment": {"a": "small-server", "b": "cluster-node"}[r["environment"]], "deployment": "cluster"}
            for r in full_cycles()]
    files = [write_json(tmp_path / f"{n}.json", d) for n, d in (("one", trial(1, hours=1)), ("two", trial(2)))]
    given = ["calibrate", "--deployment", "cluster", "--runs-in", "cluster-node", "--repeats", "5", "--run-limit-h", "3",
             *(a for f in files for a in ("--trial", str(f))), "--cycles", str(write_ndjson(tmp_path / "six.ndjson", rows))]
    for budget, days in ((6, 2.875), (8, None)):
        assert cli.main([*given, "--budget-core-h", str(budget), "--out", str(tmp_path / f"{budget}.json")]) == 0
        done = read_json(tmp_path / f"{budget}.json")
        assert done["budget"]["selected"] and done["tiers"]["net_days"] == days and done["agree"] == (budget == 6)
    # the final choice names every local model: one without its own cycles leaves the budget open
    assert cli.main([*given, "--budget-core-h", "6", "--environment", "small-server", "--environment", "cluster-node/cluster",
                     "--environment", "cluster-node/qwen-4", "--out", str(tmp_path / "both.json")]) == 0
    assert read_json(tmp_path / "both.json")["budget"]["selected"] is False


def test_an_imported_control_stays_a_claim(tmp_path):
    rehearsal.rehearse(tmp_path / "trial", rounds=1, history_bytes=2000)
    write_json(tmp_path / "claims.json", {"t1": {"controls": {"arm_policy": "enforced", "exclusive_cores": "enforced"}}})
    cli.main(["report", str(tmp_path / "trial"), "--out", str(tmp_path / "r.json"), "--extra-evidence", str(tmp_path / "claims.json")])
    team = read_json(tmp_path / "r.json")["teams"][0]
    assert team["controls"]["arm_policy"] == "unsupported" and set(team["claimed_controls"]) == {"arm_policy", "exclusive_cores"}
