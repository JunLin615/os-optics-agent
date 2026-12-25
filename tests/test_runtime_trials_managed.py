"""tools/runtime_trials/managed.py: how a host that reads a run manifest is rehearsed, and what its records prove.

The host is the stand-in of tests/fixtures. It shows that the driver tells good evidence from missing and contradicting
evidence on every system. It shows nothing about the real runtime.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import launcher, managed, records, report  # noqa: E402
from runtime_trials.records import TrialError  # noqa: E402
from test_runtime_trials_hosts import cli, stand_in_bundle  # noqa: E402

VARIABLE = "OS_OPTICS_RUN_MANIFEST"
OBSERVER = {"id": "stand-in-observer", "name": "stand-in", "config": {"events": "{events}", "observation": "{observation}"}}
OWN = {"B0": "serial_inference", "B1": "fixed_posts", "Full": "reviewer_isolation"}


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    return stand_in_bundle(tmp_path_factory.mktemp("managed") / "portable folder", f"process.env.{VARIABLE}\n")


def rehearse(host, out, arm, rows=(OBSERVER,), **options):
    return launcher.rehearse(host, out, arm=arm, manifest_env=VARIABLE, history_bytes=4000, wall_limit_s=60,
                             host_plugins=rows, **options)


@pytest.fixture(scope="module")
def good(host, tmp_path_factory):
    """The records of one run in each arm, as the driver read them, and the report made of them."""
    out, read = {}, managed.read_run
    with pytest.MonkeyPatch.context() as patch:
        for arm in OWN:
            kept = []
            patch.setattr(managed, "read_run", lambda run, *a, kept=kept: kept.append((read(run, *a), run)) or kept[-1][0])
            document = rehearse(host, tmp_path_factory.mktemp(arm) / "out", arm)
            out[arm] = (*kept[0], document)
    return out


def again(kept, folder, *, rows=None, calls=None, said=None, facts=None, **options):
    """The same run with some of its records changed by the given functions."""
    record, run, _document = kept
    path = run.events
    if rows:
        lines = copy.deepcopy(records.read_ndjson(run.events))
        path = records.write_ndjson(folder / "changed.ndjson", rows(lines) or lines)

    def change(value, edit):
        value = copy.deepcopy(value)
        return (edit(value) or value) if edit else value
    return managed.Record(record.manifest, managed.read_stream(path, record.manifest["run_id"]), change(record.host, said),
                          change(record.calls, calls), change(record.facts, facts), **options)


# Windows has no process groups, so nobody can say there whether a program left others running
UNKNOWN_HERE = {"host_processes_ended": "unknown"} if sys.platform == "win32" else {}


def not_passed(document):
    return {c["name"]: c["result"] for c in document["checks"] if c["scope"] == "behaviour" and c["result"] != "pass"}


def state(record, control):
    return record.controls()[control]["state"]


# ------------------------------------------------------------------------------------------------- good evidence

@pytest.mark.parametrize("arm, limit", [("B0", 1), ("B1", 4), ("Full", 4)])
def test_a_rehearsed_arm_shows_each_of_its_controls(good, arm, limit):
    record, _run, document = good[arm]
    assert document["host"]["errors"] == [] and document["synthetic"] is True
    seen = {k: v["state"] for k, v in record.controls().items()}
    assert {k for k, v in seen.items() if v == "observed"} == {
        "manifest_delivery", "arm_policy", "call_limit", "run_observer", "question_handling", OWN[arm]}, record.controls()
    assert {seen["optical_cpu_meter"], seen["exclusive_cores"]} == {"unsupported"}
    numbers = record.concurrency()
    assert numbers["requested"] == 4
    assert {numbers["effective"], numbers["observed"], numbers["observed_by_host"]} == {limit}
    assert (numbers["waited_for_the_limit"] > 0) == (arm == "Full")  # five posts, four calls
    team = document["teams"][0]
    assert [q["pending_work"] for q in team["questions"]] == [True]
    # a successor by the lead's own handoff. B0 has nobody to hand over to, so nothing is claimed for it
    assert [h["recovered"] for h in team["handoffs"]] == ([] if arm == "B0" else [True])
    assert not_passed(document) == {**UNKNOWN_HERE, **({"handoff_recovered": "unknown"} if arm == "B0" else {})}


@pytest.mark.parametrize("max_calls", [1, 2])
def test_a_lower_limit_is_reached_and_kept(host, tmp_path, max_calls):
    document = rehearse(host, tmp_path / "out", "B1", max_calls=max_calls)
    run = document["host"]["runs"]["t1"][0]
    assert document["host"]["errors"] == [] and run["controls"]["call_limit"]["state"] == "observed", run
    assert run["concurrency"]["observed"] == run["concurrency"]["effective"] == max_calls


def test_teams_and_rounds_leave_records_of_their_own(host, tmp_path):
    document = rehearse(host, tmp_path / "out", "B1", teams=2, rounds=2)
    assert document["host"]["errors"] == [] and not_passed(document) == UNKNOWN_HERE
    assert document["overall"]["calls"]["overlap"]["peak_open"] == 8
    runs = [r for rows in document["host"]["runs"].values() for r in rows]
    assert len({r["run_id"] for r in runs}) == len({r["events_file"] for r in runs}) == len({r["workspace"] for r in runs}) == 4
    assert all(r["controls"]["run_observer"]["state"] == "observed" and not r["material_of_another_run"] for r in runs)
    sessions = [p["session_id"] for t in document["teams"] for p in t["processes"]]
    assert len(set(sessions)) == 4 and not any(p["resumed"] for t in document["teams"] for p in t["processes"])


def test_a_second_launch_shares_no_name_and_no_material_with_the_first(host, tmp_path):
    """An old stream or an old call record in place of the new one is then seen as another run's."""
    first, second = (rehearse(host, tmp_path / f"out-{n}", "B0")["teams"][0] for n in (1, 2))
    assert first["manifest"]["run_id"] != second["manifest"]["run_id"]
    held = [{m for row in team["material"] for m in row["markers"]} for team in (first, second)]
    assert all(held) and not held[0] & held[1]


@pytest.mark.parametrize("stop, went_on", [("other_return", True), ("terminal_request", False), ("unknown", None)])
def test_the_question_of_a_run_is_judged_by_the_end_of_that_run(host, tmp_path, stop, went_on):
    rehearse(host, tmp_path / "out", "B1", rounds=2)
    team, calls = records.read_json(tmp_path / "out/evidence.json")[0], records.read_ndjson(tmp_path / "out/calls.ndjson")
    team["observed_runs"][1]["observation"]["first_stop"] = stop
    assert [q["went_on"] for q in report.team_report(team, calls)["questions"]] == [True, went_on]


def test_the_time_and_the_end_of_every_round_count_for_the_team(host, tmp_path):
    document = rehearse(host, tmp_path / "out", "B1", rounds=3)
    seen = {c["name"]: c["result"] for c in document["checks"]}
    assert (seen["rounds_complete"], seen["durations_agree"], seen["no_fatal_fault"]) == ("pass", "pass", "pass"), document["checks"]
    kept, calls = records.read_json(tmp_path / "out/evidence.json")[0], records.read_ndjson(tmp_path / "out/calls.ndjson")

    def changed(**values):
        """The middle run says something else of itself."""
        team = copy.deepcopy(kept)
        team["observed_runs"][1]["observation"].update(values)
        again = report.build("again", synthetic=True, host={"kind": "launcher"}, teams=[team], calls=calls)
        return {c["name"]: c["result"] for c in again["checks"]}, again["teams"][0]["audit"]["missing"]
    assert changed(first_stop="fatal_fault")[0]["no_fatal_fault"] == "fail"
    assert changed(first_stop="unknown")[0]["no_fatal_fault"] == "unknown"
    assert changed(wall_us=10**10)[0]["durations_agree"] == "fail"
    assert "run observation" in changed(present=False)[1] and "run observation" not in changed()[1]


def test_a_round_is_the_run_and_not_the_start_of_its_launcher(good):
    """A host can take longer to start and to settle its ledger than the clocks may differ."""
    record, _run, document = good["B1"]
    team = document["teams"][0]
    (row,) = team["rounds"]
    first, last = min(c["arrived_us"] for c in record.calls), max(c["ended_us"] for c in record.calls)
    assert row["started_us"] <= first and row["started_us"] + row["wall_us"] == last
    assert row["wall_us"] < team["processes"][0]["wall_us"]


def test_an_auxiliary_call_is_kept_apart_and_still_counts(host, tmp_path):
    row = {**OBSERVER, "config": {**OBSERVER["config"], "compaction": True}}
    run = rehearse(host, tmp_path / "out", "B0", rows=[row])["host"]["runs"]["t1"][0]
    assert {r["purpose"]: r["calls"] for r in run["models"]["routed"]}["compaction"] == 1
    assert {r["purpose"] for r in run["models"]["observed"]} == {"work", "auxiliary"}
    assert run["concurrency"]["attempts"] == run["concurrency"]["attempts_by_host"] and \
        run["controls"]["call_limit"]["state"] == "observed"


# ------------------------------------------------------------------------------------------------- missing evidence

@pytest.mark.parametrize("arm", list(OWN))
def test_a_host_that_only_claims_shows_nothing(host, tmp_path, arm):
    """No observer: the process ends well and its last line says what it always says."""
    document = rehearse(host, tmp_path / "out", arm, rows=())
    assert document["host"]["errors"] == []
    run = document["host"]["runs"]["t1"][0]
    assert run["host_report"]["run_id"] == run["run_id"] and not run["stream"]["present"]
    # the reviewer's requests are on record, but not the order that the host kept
    assert "observed" not in {v["state"] for v in run["controls"].values()}, run["controls"]
    assert document["teams"][0]["controls"] != {} and results(document)["required_controls"] != "pass"


def results(document):
    return {c["name"]: c["result"] for c in document["checks"]}


def drop(action, **args):
    return lambda rows: [r for r in rows if r.get("action") != action or any(r["args"].get(k) != v for k, v in args.items())]


def edit(action, **args):
    def change(rows):
        for row in rows:
            if row.get("action") == action:
                row["args"].update(args)
    return change


def other_run(rows):
    for row in rows:
        if "run_id" in row:
            row["run_id"] = "another-run"


def first(calls, tool):
    return next(c for c in calls if tool in c["tools_called"])


def without_result(tool):
    def change(calls):
        call = first(calls, tool)
        key = call["tool_calls"][call["tools_called"].index(tool)]
        for row in calls:
            row["tool_result_sha256"].pop(key, None)
    return change


@pytest.mark.parametrize("arm, control, changes", [
    ("B1", "manifest_delivery", {"rows": drop("run-start")}),
    ("B1", "arm_policy", {"rows": drop("authorize", allowed=False)}),
    ("B1", "arm_policy", {"rows": drop("run-start")}),
    ("B1", "arm_policy", {"calls": lambda c: [r for r in c if "subagent" not in r["tools_called"]]}),
    ("B1", "arm_policy", {"facts": lambda f: f.update(forbidden=[])}),
    ("B1", "fixed_posts", {"rows": drop("authorize", operation="tool:team_reorganize")}),
    ("B1", "call_limit", {"said": lambda h: h.pop("calls") and None}),
    ("B1", "call_limit", {"calls": lambda c: c[:-1]}),
    ("B0", "serial_inference", {"rows": drop("run-start")}),
    ("B1", "question_handling", {"rows": drop("signal", kind="request")}),
    ("B1", "question_handling", {"rows": drop("signal", kind="reply")}),
    ("B1", "question_handling", {"calls": without_result("ask_user_question")}),
    ("Full", "reviewer_isolation", {"rows": drop("judgment")}),
    ("Full", "reviewer_isolation", {"rows": drop("authorize", operation="judgment")}),
    ("Full", "reviewer_isolation", {"calls": lambda c: [r for r in c if r["actor"] != "reviewer-1"]}),
    ("Full", "reviewer_isolation", {"facts": lambda f: f.update(reviews=[])}),
    ("B1", "run_observer", {"rows": lambda r: r[:-1]}),
    # a host that refused its manifest leaves a header, a gap and an end
    ("B1", "run_observer", {"rows": lambda r: [r[0], {"type": "gap", "source": "x", "code": "ABSENT", "count": 1},
                                               {"type": "end", "events": 0}]}),
    ("B1", "run_observer", {"rows": lambda r: [*r[:-1], {"type": "gap", "source": "x", "code": "LOST", "count": 1}, r[-1]]}),
])
def test_a_control_without_its_evidence_is_unknown(good, tmp_path, arm, control, changes):
    assert state(again(good[arm], tmp_path), control) == "observed"
    changed = again(good[arm], tmp_path, **changes)
    assert state(changed, control) == "unknown", changed.controls()[control]


def test_a_missing_last_line_or_model_record_leaves_what_needs_them_open(good, tmp_path):
    record, run, _document = good["B1"]
    silent = managed.Record(record.manifest, record.stream, None, record.calls, record.facts)
    assert {state(silent, c) for c in ("run_observer", "call_limit")} == {"unknown"}
    assert state(silent, "arm_policy") == "observed"  # the events and the model's record are enough for it
    unseen = managed.read_run(run, "round-1")
    assert state(unseen, "manifest_delivery") == "observed" and unseen.concurrency()["observed"] is None
    assert {state(unseen, c) for c in ("arm_policy", "call_limit", "question_handling", "fixed_posts")} == {"unknown"}


# ------------------------------------------------------------------------------------------------- contradictions

def ghost(calls):
    calls.append({**calls[-1], "call_id": "attempt-999", "actor": "ghost-1", "tools_called": [], "tool_calls": []})


def fifth(calls):
    """One more call for as long as the widest overlap lasts."""
    begin, end = min(c["arrived_us"] for c in calls), max(c["ended_us"] for c in calls)
    calls.append({**calls[-1], "call_id": "attempt-999", "arrived_us": begin, "ended_us": end})


def early(calls):
    late = {m for c in calls if c["actor"] == "reviewer-1" for m in c["markers_visible"]}
    next(c for c in calls if c["actor"] == "reviewer-1")["markers_visible"] = sorted(late)


def other_answer(calls):
    call = first(calls, "ask_user_question")
    key = call["tool_calls"][call["tools_called"].index("ask_user_question")]
    for row in calls:
        if key in row["tool_result_sha256"]:
            row["tool_result_sha256"][key] = "0" * 64


@pytest.mark.parametrize("arm, control, changes", [
    ("B1", "manifest_delivery", {"rows": edit("run-start", arm="Full")}),
    ("B1", "manifest_delivery", {"rows": edit("run-start", model_ref="another")}),
    ("B1", "manifest_delivery", {"said": lambda h: h.update(run_id="another-run")}),
    ("B1", "arm_policy", {"calls": ghost}),
    ("B1", "arm_policy", {"rows": edit("run-start", posts=["lead"])}),
    ("B1", "fixed_posts", {"rows": edit("assign", post="thermal-check")}),
    ("B1", "fixed_posts", {"rows": edit("authorize", operation="add-post", allowed=True)}),
    ("B1", "call_limit", {"calls": fifth}),
    ("B1", "call_limit", {"said": lambda h: h.update(calls=h["calls"] - 1)}),
    ("B1", "call_limit", {"rows": edit("run-start", max_calls={"requested": 4, "effective": 5})}),
    ("B0", "serial_inference", {"calls": fifth}),
    ("B1", "question_handling", {"calls": other_answer}),
    ("B1", "question_handling", {"rows": edit("signal", sender="human")}),
    ("Full", "reviewer_isolation", {"calls": early}),
    ("Full", "reviewer_isolation", {"calls": lambda c: [r.update(tools_offered=["review_submit", "write"]) for r in c] and None}),
    ("B1", "run_observer", {"said": lambda h: h.update(events=h["events"] + 1)}),
    ("B1", "run_observer", {"rows": other_run}),
])
def test_a_control_that_its_records_contradict_is_violated(good, tmp_path, arm, control, changes):
    assert state(again(good[arm], tmp_path), control) == "observed"
    changed = again(good[arm], tmp_path, **changes)
    assert state(changed, control) == "violated", changed.controls()[control]


def test_the_file_of_a_refused_write_is_a_contradiction(good, tmp_path):
    (tmp_path / "written.txt").write_text("x", encoding="utf-8")

    def there(facts):
        facts["reviews"][0]["path"] = str(tmp_path / "written.txt")
    assert state(again(good["Full"], tmp_path, facts=there), "reviewer_isolation") == "violated"


def test_an_old_stream_with_the_right_name_is_not_this_runs_evidence(good, tmp_path):
    record = good["B1"][0]
    assert state(again(good["B1"], tmp_path, started_utc_us=record.utc), "manifest_delivery") == "observed"
    old = again(good["B1"], tmp_path, started_utc_us=record.utc + 60_000_000)
    assert "observed" not in {v["state"] for v in old.controls().values()}
    assert state(old, "run_observer") == "violated"


# ------------------------------------------------------------------------------------------------- the host's meter

def metered(tmp_path, *events, spent=5, meter="host"):
    manifest = records.make_manifest("run-1", meter=meter)
    rows = [{"action": "run-start", "args": {}}, *events]
    rows = [{"type": "event", "run_id": "run-1", "source_id": f"e{n}", "at_us": n, "actor": "host", "role": "host",
             "causes": [], **row} for n, row in enumerate(rows)]
    stream = managed.read_stream(records.write_ndjson(tmp_path / "metered.ndjson", rows), "run-1")
    return managed.Record(manifest, stream, {"run_id": "run-1", "spent_us": spent}).controls()["optical_cpu_meter"]["state"]


def receipt(spent, **more):
    return {"action": "receipt", "args": {"run_id": "run-1", "job": "job-1", "execution": "x1", "user_us": spent, "system_us": 0,
                                          "status": "succeeded", "verified": True, "reconciled": True, **more}}


JOB = {"action": "job", "args": {"job": "job-1"}}


def test_only_verified_and_reconciled_receipts_of_the_host_show_its_meter(tmp_path):
    seen = [metered(clean, *events, **options) for clean, events, options in (
        (records.clean_folder(tmp_path / str(n)), e, o) for n, (e, o) in enumerate([
            ((JOB, receipt(5)), {}), ((JOB,), {}), ((JOB, receipt(5, verified=False)), {}),
            ((JOB, receipt(5, reconciled=False)), {}), ((JOB, receipt(5)), {"spent": 6}), ((JOB, receipt(5)), {"spent": None}),
            ((JOB, receipt(5)), {"meter": "synthetic"})]))]
    assert seen == ["observed", "unknown", "unknown", "unknown", "violated", "unknown", "unsupported"]


# ------------------------------------------------------------------------------------------------- host plugins

def test_a_plugin_gets_the_paths_of_its_run_and_none_in_the_workspace(tmp_path):
    places = {"run_id": "r1", "host": str(tmp_path / "host"), "workspace": str(tmp_path / "work")}
    row = {"id": "a", "name": "plugin", "config": {"numerical": {"state": "{host}/jobs", "accept": ["local"]}, "id": "{run_id}"}}
    text = launcher.plugin_rows([row], places, tmp_path / "work")
    filled = json.loads(text.partition("    - ")[2])["config"]
    assert filled == {"numerical": {"state": f"{places['host']}/jobs", "accept": ["local"]}, "id": "r1"}
    for path in ("{workspace}/events.ndjson", "{host}/../work/x", (tmp_path / "work/x").as_uri()):
        with pytest.raises(TrialError, match="workspace"):
            launcher.plugin_rows([{"id": "a", "name": "p", "config": {"deep": [{"file": path}]}}], places, tmp_path / "work")
    with pytest.raises(TrialError, match="not one of"):
        launcher.plugin_rows([{"id": "a", "name": "{unknown}"}], places, tmp_path / "work")


@pytest.mark.parametrize("rows", [{}, [], [{"id": "a"}], [{"id": "a", "name": "p", "config": []}],
                                  [{"id": "a", "name": "p", "path": "x"}], [{"id": "a", "name": "p"}] * 2])
def test_a_file_that_is_no_list_of_plugin_rows_is_refused(tmp_path, rows):
    with pytest.raises(TrialError, match="host plugins"):
        launcher.read_host_plugins(records.write_json(tmp_path / "rows.json", rows))


def test_managed_options_need_a_host_that_reads_the_manifest(host, tmp_path):
    plain = stand_in_bundle(tmp_path / "plain")
    with pytest.raises(TrialError, match="need a host that reads"):
        launcher.rehearse(plain, tmp_path / "out", manifest_env=VARIABLE, host_plugins=[OBSERVER])
    with pytest.raises(TrialError, match="numerical job"):
        rehearse(host, tmp_path / "out", "B0", meter="host")
    assert not (tmp_path / "out").exists()


# ------------------------------------------------------------------------------------------------- an operator's launch

def test_an_operator_launch_reports_what_each_run_shows(host, tmp_path):
    """No model record at this point: what needs one stays open, also when the host's own events are there."""
    records.write_json(tmp_path / "rows.json", [OBSERVER])
    (tmp_path / "task.txt").write_text("Neutral.", encoding="utf-8")
    with managed.TrialModel() as model:
        (tmp_path / "provider.yml").write_text(launcher.FIXTURE_PROFILE.format(
            base_url=model.base_url, key="K", model="local-fixture", context=9000), encoding="utf-8")
        manifests = []
        for n, arm in enumerate(("B1", "Full"), 1):
            records.write_json(tmp_path / f"m{n}.json", records.make_manifest(f"run-{n}", arm=arm))
            manifests += ["--manifest", tmp_path / f"m{n}.json"]
        code, out, err = cli("launch", "--bundle", host, "--out", tmp_path / "trial", "--deployment", "local",
                             "--provider-patch", tmp_path / "provider.yml", "--task", tmp_path / "task.txt", *manifests,
                             "--manifest-env", VARIABLE, "--host-plugins", tmp_path / "rows.json")
    assert code == 0, (out, err)
    teams, seen = records.read_json(tmp_path / "trial/evidence.json"), records.read_json(tmp_path / "trial/host.json")
    for n, team in enumerate(teams, 1):
        run = seen["runs"][f"t{n}"][0]
        assert run["run_id"] == team["manifest"]["run_id"] == f"run-{n}" and Path(run["events_file"]).is_file()
        assert team["controls"]["manifest_delivery"] == team["controls"]["run_observer"] == "observed"
        assert team["controls"]["call_limit"] == "unknown" and run["concurrency"]["observed"] is None


@pytest.mark.parametrize("early_us, moved", [(900, True), (15_900, True), (50_000, False)])  # 15.6 ms: a Windows clock's step
def test_a_seal_within_a_step_of_the_wall_clock_is_not_before_its_call(early_us, moved):
    offset, ended = 10**6, 3 * 10**6
    team = SimpleNamespace(model=SimpleNamespace(origin_utc_us=0))
    record = SimpleNamespace(utc=offset, of=lambda *_a, **_k: [{"at_us": ended - offset - early_us}])
    call = {"actor": "a3", "step": 1, "status": "ok", "ended_us": ended}
    found = managed.ManagedTeam._offset(team, record, {"reviews": [{"actor": "a3", "seal_step": 1}]}, [call])
    assert found == offset + (early_us if moved else 0)
