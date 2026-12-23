"""tools/runtime_trials: the schedule, and when trials and cycles qualify a deployment."""
from __future__ import annotations

import copy
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import deployment, report, schedule  # noqa: E402
from runtime_trials.records import TrialError, make_manifest  # noqa: E402

HOUR = deployment.HOUR_US
MARK = "mk:t{}:head:0123abcd"


def trial(teams=2, *, hours=3, trial_id=None, synthetic=False, change=None):
    """A complete record of ``teams`` teams that covers ``hours``; ``change(evidence, calls)`` spoils it."""
    evidence, calls = [], []
    for t in range(1, teams + 1):
        manifest = make_manifest(f"run-{t}", model_ref="m", budget_us=8 * HOUR, wall_limit_us=3 * HOUR, meter="host",
                                 physical_cores=4)
        name = f"t{t}"
        for n in range(12):  # four at once at the start, in the middle and at the end
            start = (0, hours * HOUR // 2, hours * HOUR - 10)[n // 4]
            calls.append({"call_id": f"{name}-{n}", "logical_id": f"{name}-{n}", "team": name, "actor": f"a{n % 4}",
                          "purpose": "work", "requested_model": "m", "served_model": "m", "arrived_us": start,
                          "admitted_us": start, "first_output_us": start + 1, "ended_us": start + 10, "status": "ok",
                          "finish_reason": "stop", "input_cut": False, "tools_offered": [], "tools_missing": [],
                          "markers_visible": [MARK.format(t)]})
        seen = report.read_observation({"run_id": f"run-{t}", "status": "settled", "first_stop": "authority_ended",
                                        "stop_spent_us": 5, "spent_us": 5, "wall_us": 9,
                                        "coverage": {"complete": True}}, manifest, [
            {"run_id": f"run-{t}", "action": "receipt", "args": {
                "run_id": f"run-{t}", "execution": "e", "verified": True, "reconciled": True, "status": "succeeded",
                "user_us": 4, "system_us": 1}}])
        evidence.append({"team": name, "manifest": manifest, "workspace_id": name, "host_cpu_us": 7,
                         "rounds": [{"round": r, "started_us": r, "wall_us": 100 + t} for r in range(3)],
                         "expect": [{"actor": f"a{n}", "markers": [MARK.format(t)]} for n in range(4)],
                         "handoffs": [{"from": "a0", "to": "a1", "markers": [MARK.format(t)]}],
                         "questions": [{"request_id": "q1", "reply_sender": "host", "calls_after": 2}],
                         "processes": [{"ended": "exited", "exit_code": 0}], "observation": seen,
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
    return [{"environment": "node", "task": task, "cycle": n, "core_us": int(core * HOUR), "wall_us": int(wall * HOUR),
             "concurrent_teams": k, "synthetic": synthetic}
            for k in range(1, teams + 1) for n, task in enumerate(("W", "C", "T"), 10 * k)]


def judge(reports, rows, **options):
    return deployment.calibrate("cluster", reports, **{"run_limit_h": 3, "budget_core_h": 8, "cycles": rows, "repeats": 5}
                                | options)


def test_two_complete_tiers_with_reference_cycles_qualify():
    done = judge([trial(1), trial(2)], cycles(2))
    assert [t["status"] for t in done["tiers"]] == ["passed", "passed", "untested"], done
    assert done["result"] == "qualified" and done["stable_teams"] == 2
    assert done["net_days"] == 2.875  # 45 runs in 23 batches of 3 hours


@pytest.mark.parametrize("reports, rows, status, reason", [
    ([trial(1, hours=1)], cycles(1), "screened", "does not cover the run limit"),
    ([trial(1)], [], "screened", "no measured reference cycles"),
    ([trial(1)], cycles(1, synthetic=True), "screened", "no measured reference cycles"),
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
    """The same record in the Full arm: a3 judges first, and gets the ranking only later, under another name."""
    evidence[0]["manifest"].update(arm="Full")
    evidence[0]["controls"].update(reviewer_isolation="enforced")
    evidence[0]["withheld"] = [{"actor": "a3", "markers": [RANKING]}]
    calls.insert(0, {**calls[0], "call_id": "late", "logical_id": "late", "actor": "a3-disclosed", "arrived_us": 100,
                     "admitted_us": 100, "first_output_us": 101, "ended_us": 110, "markers_visible": [MARK.format(1), RANKING]})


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
    mine = [r for r in rows if r["team"] == f"t{team}"]
    return [{**r, "arrived_us": r["arrived_us"] + k, "admitted_us": r["arrived_us"] + k, "first_output_us": r["arrived_us"] + k,
             "ended_us": r["arrived_us"] + k + 10} for n, r in enumerate(mine) for k in [20 * (n % 4) - (60 if n > 7 else 0)]]


def early_end(evidence, calls, samples):
    for c in calls:
        if c["team"] == "t2" and c["arrived_us"]:
            at = 60 if c["arrived_us"] == 3 * HOUR // 2 else 80
            c.update(arrived_us=at, admitted_us=at, first_output_us=at + 1, ended_us=at + 10)


def idle_middle(evidence, calls, samples):
    calls[:] = [c for c in calls if c["arrived_us"] != 3 * HOUR // 2]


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
    (trial(2, change=idle_middle), "each third"),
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
    assert tier["status"] == "incomplete" and "gpu-0.kv growth" in tier["trials"][0]["reasons"][0]
    assert change is not early_end or document["covered_us"] < 100  # one team alone does not extend the trial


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
            evidence[0]["questions"][0]["calls_after"] = 0
        elif name == "rounds_complete":
            evidence[0]["rounds"].pop()
    return change


@pytest.mark.parametrize("name", ["overlap_reached", "call_limit", "teams_isolated", "long_history_visible", "one_model",
                                  "no_truncation", "required_controls", "deployment_resources", "host_processes_ended",
                                  "question_does_not_stop", "rounds_complete"])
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
    (lambda e, c, s: e[0].update(questions=None), "question_does_not_stop"),
    (lambda e, c, s: e[0]["observation"].update(spent_us=None), "audit_complete"),
    (lambda e, c, s: e[0].update(expect=[]), "long_history_visible"),
    (lambda e, c, s: e[0].update(handoffs=[]), "handoff_recovered"),
    (lambda e, c, s: e[0].update(questions=[]), "question_does_not_stop"),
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
    (lambda e, c, s: c.append({**c[0], "call_id": "x", "logical_id": None, "status": "dropped", "arrived_us": 20,
                               "admitted_us": 20, "first_output_us": None, "ended_us": 30}), "no_lost_call"),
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


#: Fields of a call that no check judges. A missing one is counted as unknown in the statistics.
STATISTICS = {"admitted_us", "first_output_us", "purpose", "requested_model"}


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
                      "arrived_us": 20, "admitted_us": 20, "first_output_us": 21, "ended_us": 30, "markers_visible": marks})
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
    ("questions", [{"reply_sender": "host"}]), ("questions", ["q1"]), ("controls", {"arm_polices": "enforced"}),
    ("controls", ["arm_policy"])])
def test_a_slip_in_hand_written_evidence_is_refused(field, value):
    with pytest.raises(TrialError, match="evidence of t1"):
        trial(1, change=lambda e, c, s: e[0].update({field: value}))


def test_a_fatal_fault_fails_the_tier():
    document = trial(1, change=lambda e, c, s: e[0]["observation"].update(first_stop="fatal_fault"))
    assert {c["name"]: c["result"] for c in document["checks"]}["no_fatal_fault"] == "fail"
    assert judge([document], cycles(1))["tiers"][0]["status"] == "failed"


def test_one_team_with_a_question_does_not_answer_for_the_other():
    document = trial(2, change=lambda e, c, s: e[1].update(questions=[]))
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


def full_cycles(per_task=2, core=1.5, wall=0.7, **extra):
    return [{"environment": e, "task": t, "cycle": 3 * r + n, "core_us": int(core * HOUR), "wall_us": int(wall * HOUR),
             "synthetic": False, **extra} for e in ("a", "b") for r in range(per_task) for n, t in enumerate(("W", "C", "T"))]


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
    (full_cycles(per_task=1), "fewer_cycles_than_planned"),
    (full_cycles(synthetic=True), "synthetic"),
    ([{**r, "core_us": None} if r["cycle"] == 2 else r for r in full_cycles()], "unmeasured"),
])
def test_an_incomplete_set_of_cycles_selects_nothing(rows, field):
    chosen = deployment.select_budget(rows, ["a", "b"])
    assert chosen["selected"] is False and chosen[field]


def test_a_warm_up_must_be_marked_with_a_boolean():
    with pytest.raises(TrialError, match="recorded"):
        deployment.check_cycles([{**full_cycles()[0], "recorded": None}])


# ------------------------------------------------------------------------------------------------- schedule

def test_deployments_run_one_after_the_other_and_tiers_ask_for_4_8_and_12_calls():
    plan = schedule.schedule(max_teams=3)
    assert [d["deployment"] for d in plan["tiers"]] == ["deepseek-v4.1-flash", "qwen-4"]
    steps = plan["tiers"][0]["steps"]
    assert [s["overlap"] for s in steps if str(s["stage"]).endswith("-team")] == [4, 8, 12]
    assert [s["requires"] for s in steps] == [None, "identity", "one-role", "1-team", "2-team", "3-team"]
    assert [s["stage"] for s in schedule.tiers(max_teams=2)[0]["steps"]][-2:] == ["2-team", "duration"]


def test_the_neutral_workload_and_six_cycles_per_environment():
    plan = schedule.schedule()
    assert plan["workload_totals"]["candidate_evaluation"] == 200
    assert plan["workload_totals"]["development_state_evaluation"] == 16
    assert plan["workload_totals"]["nominal_search_reading"] == 4
    recorded = [r for r in plan["cycles"]["rows"] if r["recorded"]]
    for environment in ("small-server", "cluster-node"):
        assert [r["task"] for r in recorded if r["environment"] == environment] == ["W", "C", "T"] * 2
    assert plan["cycles"]["missing"] == []


def test_a_short_rehearsal_names_what_it_leaves_out():
    short = schedule.cycles(["a", "b"], per_environment=2, rehearsal=True)
    assert {r["task"] for r in short["rows"] if r["recorded"]} == {"W", "C", "T"}  # four cycles touch all three tasks
    assert short["missing"] == ["a/T", "b/C"]
    with pytest.raises(TrialError, match="rehearsal"):
        schedule.cycles(["a", "b"], per_environment=2)
