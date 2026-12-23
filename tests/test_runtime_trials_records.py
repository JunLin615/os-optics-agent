"""tools/runtime_trials: the manifest a host accepts, and what model calls, receipts and resource samples show."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import launcher, measure, records, report, resources  # noqa: E402
from runtime_trials.records import TrialError  # noqa: E402

#: The neutral interchange example: one execution, two cumulative receipts, one question with a host reply.
MANIFEST = {"schema": "os-optics.run.v1", "run_id": "demo-01", "task": "neutral", "arm": "B1", "capacity": 10,
            "budget_us": 1000000, "wall_limit_us": 5000000, "physical_cores": 1, "max_calls": 4,
            "model_ref": "local-fixture", "meter": "synthetic"}


def receipt(status, user, system, **extra):
    return {"run_id": "demo-01", "source_id": f"r-{user}", "at_us": user, "actor": "host-1", "role": "host",
            "action": "receipt", "causes": [], "args": {
                "run_id": "demo-01", "job": "job-1", "attempt": 1, "execution": "exec-1", "input_sha256": "a" * 64,
                "verified": True, "started_us": 1000, "status": status, "user_us": user, "system_us": system,
                "wall_us": user, **extra}}


RECEIPTS = [receipt("running", 20000, 4000), receipt("cancelled", 30000, 5000, reconciled=True)]


def call(n, start, end, **extra):
    return {"call_id": f"a{n}", "logical_id": f"c{n}", "attempt": 1, "team": "t1", "actor": "lead", "purpose": "work",
            "requested_model": "m", "served_model": "m", "arrived_us": start, "admitted_us": start,
            "first_output_us": start, "ended_us": end, "status": "ok", "finish_reason": "stop", "input_cut": False,
            "tools_offered": [], "markers_visible": [], **extra}


def test_the_example_manifest_is_accepted_unchanged_and_b0_reasons_serially():
    assert records.check_manifest(MANIFEST) == MANIFEST
    assert records.effective_calls(MANIFEST) == 4
    assert records.effective_calls({**MANIFEST, "arm": "B0"}) == 1  # max_calls stays 4 in the manifest


@pytest.mark.parametrize("change", [
    {"schema": "os-optics.run.v2"}, {"arm": "B2"}, {"budget_us": 0}, {"budget_us": True}, {"budget_us": 1.0},
    {"max_calls": 5}, {"run_id": "../up"}, {"run_id": ""}, {"argv": ["x"]}, {"meter": "guess"},
])
def test_a_manifest_the_host_would_refuse_is_refused_here(change):
    with pytest.raises(TrialError):
        records.check_manifest({**MANIFEST, **change})
    with pytest.raises(TrialError, match="missing"):
        records.check_manifest({k: v for k, v in MANIFEST.items() if k != "wall_limit_us"})


@pytest.mark.parametrize("text", ['{"a": 1, "a": 2}', '{"a": NaN}', '{"a": Infinity}', "{"])
def test_ambiguous_json_is_refused(text):
    with pytest.raises(TrialError):
        records.parse(text)


def test_evidence_is_never_overwritten(tmp_path):
    folder = records.clean_folder(tmp_path / "run")
    records.write_json(folder / "report.json", {"a": 1})
    with pytest.raises(FileExistsError):
        records.write_json(folder / "report.json", {"a": 2})
    with pytest.raises(TrialError, match="new folder"):
        records.clean_folder(folder)
    assert json.loads((folder / "report.json").read_text(encoding="utf-8")) == {"a": 1}


# ------------------------------------------------------------------------------------------------- model calls

def test_a_line_separator_inside_a_string_does_not_split_a_row(tmp_path):
    path = tmp_path / "rows.ndjson"
    path.write_bytes('{"text": "a\u2028b\u0085c"}\r\n\r\n{"text": 2}\n'.encode())
    assert [r["text"] for r in records.read_ndjson(path)] == ["a\u2028b\u0085c", 2]
    assert launcher.read_events('{"text": "a\u2029b"}\n') == ([{"text": "a\u2029b"}], 0)


def test_overlap_counts_open_calls_and_touching_ends_do_not_overlap():
    assert measure.peak([(0, 10), (10, 20)]) == 1
    assert measure.peak([(0, 10), (9, 20), (5, 6)]) == 2
    assert measure.peak([(0, 10), (1, 10), (2, 10), (3, 4), (4, 5)]) == 4


def test_a_queue_is_open_but_not_in_service():
    calls = [call(n, 0, 10 * (n + 1), admitted_us=10 * n, first_output_us=10 * n + 1) for n in range(4)]
    seen = measure.summarize(records.check_calls(calls))
    assert seen["overlap"] == {"peak_open": 4, "peak_in_service": 1, "without_end": 0}
    assert seen["queue"]["max_us"] == 30 and seen["queue"]["values_us"] == [0, 10, 20, 30]
    assert seen["first_response"]["max_us"] == 31 and seen["completion"]["median_us"] == 20


def test_what_the_service_did_not_record_stays_unknown():
    bare = records.check_calls([{"call_id": "a", "status": "ok", "arrived_us": 5, "ended_us": 9},
                                {"call_id": "b", "status": "open", "arrived_us": 6}])
    seen = measure.summarize(bare)
    assert seen["overlap"] == {"peak_open": None, "peak_in_service": None, "without_end": 1}
    assert seen["queue"] == {"count": 0, "unknown": 2, "median_us": None, "p90_us": None, "max_us": None}
    assert seen["identity"]["unknown"] == 1 and seen["truncation"]["input_unknown"] == 2
    assert seen["retries"]["attempts_of_unknown_call"] == 2 and seen["tools"]["unknown"] == 2


@pytest.mark.parametrize("row", [
    {"status": "ok", "arrived_us": 1, "ended_us": 2}, {"call_id": "a", "status": "fine", "arrived_us": 1},
    {"call_id": "a", "status": "ok", "arrived_us": 1}, {"call_id": "a", "status": "ok", "arrived_us": 5, "ended_us": 4},
    {"call_id": "a", "status": "open"}, {"call_id": "a", "status": "open", "arrived_us": 1, "attempt": 0},
    {"call_id": "a", "status": "open", "arrived_us": 1, "markers_visible": ["head"]},
    *({"call_id": "a", "status": "open", "arrived_us": 1, key: value} for key in records.CALL_TEXT for value in ("", " ", "a ")),
])
def test_unusable_call_records_are_refused(row):
    with pytest.raises(TrialError):
        records.check_calls([row])


def test_retries_are_allowed_once_and_only_without_a_result():
    fine = [call(1, 0, 1, status="dropped"), call(2, 2, 3, logical_id="c1", attempt=2)]
    assert measure.retries(fine) == {"logical_calls": 1, "repeated_attempts": 1, "after_a_result": 0,
                                     "calls_with_more_than_one_retry": 0, "before_the_end_of_an_attempt": 0,
                                     "before_a_cancelled_attempt_ended": 0, "calls_without_a_result": 0,
                                     "attempts_of_unknown_call": 0, "failed_attempts_of_unknown_call": 0}
    twice = [call(1, 0, 1), call(2, 2, 3, logical_id="c1"), call(3, 4, 5, logical_id="c1", status="error")]
    seen = measure.retries(twice)
    assert (seen["after_a_result"], seen["calls_with_more_than_one_retry"], seen["calls_without_a_result"]) == (2, 1, 0)
    third = measure.retries([call(1, 0, 1, attempt=3)])  # the record starts at the last attempt
    assert (third["repeated_attempts"], third["calls_with_more_than_one_retry"]) == (2, 1)


@pytest.mark.parametrize("word, cut, unknown", [
    ("length", 1, 0), ("MAX_TOKENS", 1, 0), ("max_output_tokens", 1, 0), ("end_turn", 0, 0), ("STOP", 0, 0),
    ("something_new", 0, 1), (None, 0, 1)])
def test_an_answer_cut_at_its_limit_is_known_in_the_words_of_each_api(word, cut, unknown):
    seen = measure.truncation([call(1, 0, 1, finish_reason=word)])
    assert (seen["answers_at_limit"], seen["finish_unknown"]) == (cut, unknown)


def test_a_helper_or_auxiliary_call_on_another_model_is_named():
    calls = [call(1, 0, 1), call(2, 1, 2, purpose="auxiliary", served_model="small"),
             call(3, 2, 3, actor="helper", requested_model="other")]
    seen = measure.identity(calls, "m")
    assert seen["other_model"] == ["other", "small"] and seen["auxiliary_calls"] == 1


def test_the_slowest_team_is_unknown_while_one_team_is():
    assert measure.slowest_team({"t1": 10, "t2": 30}, 20) == {"team": "t2", "wall_us": 30, "ratio_to_one_team": 1.5}
    assert measure.slowest_team({"t1": 10, "t2": None})["team"] is None


# ------------------------------------------------------------------------------------------------- run observation

def test_two_receipts_of_one_execution_charge_35000_once():
    seen = report.receipts([*RECEIPTS, RECEIPTS[1]], "demo-01")
    assert seen["spent_us"] == 35000 and seen["executions"] == 1 and not seen["unreconciled"] and not seen["problems"]


def test_the_observer_report_is_read_and_its_total_cross_checked():
    document = {"run_id": "demo-01", "status": "stopped", "first_stop": "other_return", "stop_spent_us": 35000,
                "spent_us": 35000, "wall_us": 72000, "coverage": {}, "artifact_refs": []}
    seen = report.read_observation(document, MANIFEST, RECEIPTS)
    assert (seen["first_stop"], seen["spent_us"], seen["problems"]) == ("other_return", 35000, [])
    wrong = report.read_observation({**document, "spent_us": 59000}, MANIFEST, RECEIPTS)
    assert "59000" in wrong["problems"][0]
    with pytest.raises(TrialError):
        report.read_observation({**document, "run_id": "demo-02"}, MANIFEST)


def test_missing_stop_evidence_is_unknown_and_not_a_success():
    seen = report.read_observation({"run_id": "demo-01"}, MANIFEST)
    assert (seen["status"], seen["first_stop"], seen["spent_us"]) == ("unknown", "unknown", None)
    invalid = report.read_observation({"run_id": "demo-01", "status": "invalid"}, MANIFEST)
    assert invalid["problems"] == ["the observer calls the run invalid"]
    assert report.read_observation(None, MANIFEST)["present"] is False


@pytest.mark.parametrize("events, field", [
    ([receipt("running", 9, 1), receipt("running", 5, 1)], "problems"),
    ([receipt("running", 9, 1)], "unreconciled"),
    ([receipt("succeeded", 9, 1, reconciled=True, verified=False)], "unverified"),
])
def test_doubtful_receipts_are_named(events, field):
    seen = report.receipts(events, "demo-01")
    assert seen[field]
    assert (seen["spent_us"] is None) == (field != "unreconciled")


def signal(at, kind, **args):
    return {"run_id": "demo-01", "at_us": at, "actor": "host-1", "action": "signal", "args": {"kind": kind, **args}}


#: A question while a job runs. The job is cancelled 30 ms later, then the team returns. No model call is involved.
TRACE = [{**RECEIPTS[0], "at_us": 40000}, signal(41000, "request", recipient="user", logical_id="q1"),
         signal(42000, "reply", recipient="team", sender="host", request_id="q1"), {**RECEIPTS[1], "at_us": 71000}]


def question(events, calls=(), **stop):
    seen = report.read_observation({"run_id": "demo-01", "status": "settled", "first_stop": "other_return",
                                    "wall_us": 72000, **stop}, MANIFEST, events)
    return report.went_on(seen["questions"][0], list(calls), seen)


def test_pending_numerical_work_that_ends_before_the_stop_went_on_without_a_model_call():
    assert question(TRACE) is True
    assert question(TRACE, first_stop="terminal_request") is False  # the run ended waiting for the user
    assert question(TRACE, wall_us=60000) is False  # returned while the job was running
    assert question(TRACE, wall_us=60000, first_stop="hard_boundary") is None  # a limit cut it, and nothing else shows
    assert question(TRACE[:3]) is False and question(TRACE[:3], first_stop=None, wall_us=None) is None
    assert question([*TRACE[:2], TRACE[3]]) is None  # nobody recorded a reply
    human = [*TRACE[:2], signal(42000, "reply", recipient="team", sender="human", request_id="q1"), TRACE[3]]
    assert question(human) is False


def test_a_cancelled_job_counts_only_if_it_worked_on():
    def cancelled(user, at=41002):
        last = receipt("cancelled", user, 4000, reconciled=True)
        return question([*TRACE[:3], {**last, "at_us": at}])
    assert cancelled(20000) is False  # given up with the question: no CPU after it
    assert cancelled(20900, 71000) is None  # it may have spent that in the millisecond before the question
    assert cancelled(30000, 71000) is True
    assert question([TRACE[1], TRACE[2], TRACE[3]]) is None  # no reading before the question
    work = call(1, 43000, 44000, tool_calls=["x"])
    assert question([*TRACE[:3], {**receipt("cancelled", 20000, 4000, reconciled=True), "at_us": 41002}], [work]) is True


def test_one_human_reply_is_enough_and_without_a_first_stop_nothing_is_shown():
    human = signal(43000, "reply", recipient="team", sender="human", request_id="q1")
    assert question([*TRACE[:3], human, TRACE[3]]) is False  # after the host's own reply
    assert question(TRACE, interventions={"human_replies": 1}) is False
    assert question(TRACE, interventions={"human_replies": 0}) is True
    assert question(TRACE, first_stop=None) is None
    with pytest.raises(TrialError, match="human_replies"):
        question(TRACE, interventions={"human_replies": "one"})


def test_different_work_at_once_is_counted_without_attempts_and_auxiliary_calls():
    rows = [call(1, 0, 10, status="dropped"), call(2, 5, 20, logical_id="c1"), call(3, 0, 20), call(4, 0, 20, purpose="auxiliary")]
    assert measure.together(rows) == {"peak": 2, "unsure": 0} and measure.peak([(0, 10), (5, 20), (0, 20), (0, 20)]) == 4
    assert measure.retries(rows)["before_the_end_of_an_attempt"] == 1
    gone = [{**rows[0], "status": "cancelled"}, rows[1]]  # the client had left, and the service noticed it later
    assert (measure.retries(gone)["before_the_end_of_an_attempt"], measure.retries(gone)["before_a_cancelled_attempt_ended"]) == (0, 1)
    open_ = measure.together([*rows, call(5, 0, 20, logical_id=None)])
    assert open_["unsure"] == 1 and measure.reached(open_, 3) is None and measure.reached(open_, 2) is True
    assert measure.together(rows, 12, 20)["peak"] == 2 and measure.together(rows, 20, 30)["peak"] == 0


def test_an_answer_without_work_after_a_question_is_not_going_on():
    alone = TRACE[1:3]
    text, work = call(1, 43000, 44000, tool_calls=[]), call(1, 43000, 44000, tool_calls=["x"])
    assert question(alone, [text]) is False  # "tell me which one", and the team returned
    assert question(alone, [text], first_stop="authority_ended") is None
    assert question(alone, [work]) is True
    assert question(alone, [{**work, "arrived_us": 73000, "ended_us": 74000}]) is False  # after the stop
    assert question(alone, [{**work, "arrived_us": 100, "ended_us": 200}]) is False  # before the question
    assert question(alone, [call(1, 43000, 44000)]) is None  # the record does not say whether it used a tool


def test_a_tool_result_counts_only_in_a_later_request_of_the_same_actor():
    def returns(*rows):
        seen = measure.tool_returns([call(n, 10 * n, 10 * n + 5, **r) for n, r in enumerate(rows)])
        return seen["asked"], seen["returned"], seen["unknown"]
    asked, back = {"tool_calls": ["x"], "tool_results": []}, {"tool_calls": [], "tool_results": ["x"]}
    assert returns(asked, back) == (1, 1, 0)
    assert returns(back, asked) == returns(asked, {**back, "actor": "other"}) == (1, 0, 0)
    assert returns({}, back) == (0, 0, 1)


def test_requests_hours_apart_do_not_cover_the_time_between_them():
    pause = measure.PAUSE_US
    assert measure.window([call(1, 0, 10), call(2, 10 + pause, 20 + pause)], ["t1"]) == (0, 20 + pause)
    assert measure.window([call(1, 0, 10), call(2, 11 + pause, 31 + pause)], ["t1"]) == (11 + pause, 31 + pause)
    both = [call(1, 0, 100), call(2, 40, 200, team="t2")]
    assert measure.window(both, ["t1", "t2"]) == (40, 100) and measure.window(both, ["t1", "t3"]) is None
    assert measure.busy([call(1, 0, 10), call(2, 5, 20), call(3, 90, 200)], 8, 100) == 22


# ------------------------------------------------------------------------------------------------- resources

GB = 10**9


def sample(at, kv, device="gpu-0", **extra):
    return {"at_us": at, "device": device, "memory_used_bytes": 70 * GB, "memory_total_bytes": 80 * GB,
            "kv_used_bytes": kv * GB, "kv_total_bytes": 40 * GB, **extra}


def test_each_device_and_quantity_is_known_on_its_own():
    csv = ("timestamp, index, memory.used [MiB], memory.total [MiB]\n"
           "2026/12/23 10:00:00.000, 0, 100 MiB, 81920 MiB\n2026/12/23 10:00:01.500, 0, 300 MiB, 81920 MiB\n"
           "2026/12/23 10:00:01.500, 1, [N/A], 81920 MiB\n")
    rows = resources.read_nvidia_smi(csv, 500_000)
    assert rows[1]["at_us"] == 2_000_000
    assert [r["at_us"] for r in resources.read_nvidia_smi(csv, -1_000_000)] == [500_000, 500_000]  # before zero: left out
    seen = resources.summarize(rows, devices=["gpu-0", "gpu-1", "gpu-2"])
    assert seen["devices"]["gpu-0"]["memory_peak_bytes"] == 300 * 2**20
    assert seen["devices"]["gpu-0"]["kv_peak_bytes"] is None and seen["devices"]["gpu-2"]["samples"] == 0
    assert {"gpu-0.kv_peak_bytes", "gpu-1.memory_peak_bytes", "gpu-2.memory_peak_bytes",
            "events.out_of_memory"} <= set(seen["unknown"])


@pytest.mark.parametrize("levels, limit, reclaimed, exhausts", [
    ([5, 30, 5, 30, 5, 30], 60, True, False),
    ([5, 10, 15, 20, 25, 30], 60, False, True),   # +10 GB per third of the record: past 40 GB well before 60
    ([5, 10, 15, 20, 25, 30], 6, False, False),   # the same growth, still below the capacity at the limit
    ([5, 10], 60, None, None),
    ([4 * n for n in range(7)], 11, False, True),  # 44 of 40 GB at the limit, seen for little more than half of it
    ([4 * n for n in range(7)], 9, False, False),
    ([20, 25, 5, 10, 25, 30], 60, None, None),    # fell, then rose above its start: past the capacity if it goes on
    ([5, 12, 20, 27, 35, 35, 35], 6, False, False),  # seen until the limit, and it fitted
    ([5, 12, 20, 27, 35, 35, 35], 60, False, None),  # level at the end: a longer run needs more than this record
    ([0, 14, 22, 14, 22, 14, 22], 60, None, False),  # filled once, and level since
    ([0, 14, 22, 15, 22, 16, 22], 18, False, False),  # rises, and would still fit
    ([5, 10, 15, 20, 25, 30, 35], 12, False, True),
    ([0, 1, 2, 4, 8, 16, 30], 20, False, True),  # faster and faster
    ([5, 12, 20, 27, 35, 39, 35], 6, False, False),
    ([10, 30, 9, 30, 11, 30], 12, None, False),   # noise around a level that leaves room until the limit
])
def test_a_kv_cache_that_is_never_given_back_is_projected_to_the_limit(levels, limit, reclaimed, exhausts):
    rows = resources.check_samples([sample(at, kv) for at, kv in enumerate(levels)])
    seen = resources.kv_trend(rows, limit)
    assert (seen["reclaimed"], seen["exhausts_before_limit"]) == (reclaimed, exhausts)


def test_service_events_are_cumulative_and_unusable_samples_refused():
    rows = resources.check_samples([sample(0, 1, events={"out_of_memory": 0}), sample(1, 1, events={"out_of_memory": 2})])
    seen = resources.summarize(rows)
    assert seen["events"]["out_of_memory"] == 2 and seen["events"]["service_restarts"] is None
    for bad in ({"watts": 3}, {"memory_used_bytes": 90 * GB}, {"device": ""}, {"device": "gpu-0 "}, {"events": {"smoke": 1}}):
        with pytest.raises(TrialError):
            resources.check_samples([sample(0, 1) | bad])
