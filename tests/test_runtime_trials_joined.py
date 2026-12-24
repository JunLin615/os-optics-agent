"""tools/runtime_trials: which designs a cut holds, what an evaluator may receive and see, and how results join the cuts.

The last tests run the Kit's and the Engine's own commands: from the portable folder in OSO_TRIAL_BUNDLE, or as installed
for this Python. They are skipped where the installed Kit has no numerical jobs or no independent evaluation."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import blind, design_work, joined, launcher  # noqa: E402
from runtime_trials.records import TrialError, read_json, write_json  # noqa: E402

A, B, C = "a" * 64, "b" * 64, "c" * 64


# ------------------------------------------------------------------------------------------------- cuts

def event(action, args, accepted=True, stop=None):
    return {"action": action, "args": args, "accepted": accepted, "stop": stop}


def add(member, action="add", **args):
    return event(action, {"candidate": {"key": member}, **args})


def spend(execution, us, status="succeeded"):
    return event("receipt", {"execution": execution, "user_us": us - 1, "system_us": 1, "status": status})


def cuts(*events, budget=1000):
    return design_work.expected_snapshots({"events": [add(A, "init"), *events]}, budget)


def test_a_cut_takes_the_last_accepted_membership_not_after_it():
    closed = event("close", {}, stop="closed")
    seen = cuts(spend("x", 200, "running"), spend("x", 500), add(B), event("remove", {"key": A}),  # both exactly at half
                event("add", {"candidate": {"key": C}}, accepted=False),
                spend("y", 1, "cancelled"), add(C, "replace", key=B), event("restore", {"key": A}), closed)
    assert seen == {"0": [A], "50": [B], "100": [C, A]}


def test_an_early_stop_is_carried_forward_and_an_open_run_is_not():
    work = (spend("x", 300), add(B))
    assert cuts(*work, event("close", {}, stop="closed")) == {"0": [A], "50": [A, B], "100": [A, B]}
    assert cuts(*work) == {"0": [A], "50": None, "100": None}
    assert cuts(*work, spend("y", 300)) == {"0": [A], "50": [A, B], "100": None}
    assert cuts(*work, spend("y", 900)) == {"0": [A], "50": [A, B], "100": [A, B]}  # the hard limit ends it


def test_an_empty_portfolio_is_known_and_a_lost_ledger_is_not():
    empty = cuts(event("remove", {"key": A}), event("boundary", {}, stop="other_return"))
    assert empty == {"0": [A], "50": [], "100": []}
    assert design_work.expected_snapshots(None, 1000) == {"0": None, "50": None, "100": None}
    with pytest.raises(TrialError, match="after the run had ended"):
        cuts(event("close", {}, stop="closed"), add(B))


def test_a_ledger_that_disagrees_with_its_receipts_is_refused(tmp_path):
    ledger = {"events": [add(A, "init"), spend("x", 600), add(B), event("close", {}, stop="closed")]}
    write_json(tmp_path / "ledger.json", ledger)
    receipts = [{"args": spend("x", us)["args"]} for us in (200, 600)]
    reported = {"0": {"keys": [A]}, "50": {"keys": [A]}, "100": {"keys": [A, B]}}
    assert design_work.check_delivery(tmp_path, 1000, receipts, reported)["spend"]["meter_us"] == 600
    for wrong_receipts, wrong in ((receipts[:1], reported), (receipts, {**reported, "50": {"keys": [A, B]}}),
                                  (receipts, {**reported, "50": {"keys": None}})):
        with pytest.raises(TrialError, match="disagrees"):
            design_work.check_delivery(tmp_path, 1000, wrong_receipts, wrong)


class FakeMeter:
    def __init__(self, *rows):
        self.rows = [{"seq": i, "args": {"execution": x, "status": status, "verified": ok}} for i, (x, status, ok) in enumerate(rows, 1)]

    def receipts(self, after=0):
        return [row for row in self.rows if row["seq"] > after]


class FakeHost:
    def __init__(self):
        self.written = []

    def event(self, action, args):
        self.written.append((args["execution"], args["status"]))
        return f"event-{len(self.written)}"


def test_the_writer_takes_each_receipt_once_and_waits_for_a_settlement():
    meter, host = FakeMeter(("x", "running", True), ("x", "succeeded", True)), FakeHost()
    write = design_work.LedgerWriter(meter, host)
    assert write() == {"x": "event-2"} and write() == {}
    meter.rows += FakeMeter(*[("-", "running", True)] * 2, ("y", "running", True), ("y", "succeeded", False)).rows[2:]
    with pytest.raises(TrialError, match="settle"):
        write()
    assert len(host.written) == 2
    meter.rows.append({"seq": 5, "args": {"execution": "y", "status": "succeeded", "verified": True}})
    assert write() == {"y": "event-4"} and host.written[2:] == [("y", "running"), ("y", "succeeded")]


def test_the_edits_are_distinct_and_a_missing_direction_is_no_reading():
    lens = read_json(design_work.LENS)
    made = [design_work.edited(name) for name in ("refocused", "rebent")]
    assert len({json.dumps(p, sort_keys=True) for p in (lens, *made)}) == 3
    axis = {"numerical": {"values": [0.4]}}
    report = {"positions": [{"fields": [{"mtf": [{"meridional": axis, "sagittal": {"numerical": {"values": [0.3]}}}]}]}]}
    assert design_work.lowest_mtf(report) == 0.3
    report["positions"][0]["fields"][0]["mtf"][0]["sagittal"] = {"numerical": None}
    assert design_work.lowest_mtf(report) is None


def test_the_teams_measurement_and_the_evaluators_ask_for_the_same_directions():
    """So their nominal readings of one design can be compared. A team may measure differently."""
    ours, plan = read_json(design_work.MEASUREMENT), read_json(blind.PLAN)["profile"]
    edge = math.degrees(math.atan(plan["height_mm"] / plan["f0_mm"]))
    assert [f["angle_deg"] for f in ours["fields"]] == pytest.approx([0, edge, edge], abs=1e-12)
    assert [f["azimuth_deg"] for f in ours["fields"][1:]] == plan["azimuths_deg"]
    assert ours["pupil_samples"] == plan["pupil_samples"] and ours["frequencies_cyc_per_mm"] == [plan["frequency_cyc_per_mm"]]


# ------------------------------------------------------------------------------------------------- hand-over

def delivery(folder: Path, *keys, project=b'{"components": []}') -> Path:
    notice = b"licence"
    for key in keys:
        place = folder / "prescriptions" / key
        place.mkdir(parents=True)
        (place / "project.json").write_bytes(project)
        (place / f"notice-{hashlib.sha256(notice).hexdigest()}").write_bytes(notice)
    write_json(folder / "ledger.json", {"events": []})
    write_json(folder / "membership.json", {"snapshots": {}})
    return folder


def test_only_designs_and_notices_cross_and_nothing_tells_their_order(tmp_path):
    first, second = delivery(tmp_path / "one", B, A), delivery(tmp_path / "two", C, A)
    evaluator = tmp_path / "evaluator"
    evaluator.mkdir()
    handed = blind.hand_over([first, second], evaluator)
    files = [p for p in evaluator.rglob("*") if p.is_file()]
    assert len(handed) == len(files) == 6 and {p.parent.name for p in files} == {A, B, C}
    assert {p.name.split("-")[0] for p in files} == {"project.json", "notice"}
    assert {p.stat().st_mtime for p in evaluator.rglob("*")} == {blind.STAMP}


@pytest.mark.parametrize("name", ["score.json", "notice-" + "0" * 64])
def test_anything_else_beside_a_design_stops_the_hand_over(tmp_path, name):
    source = delivery(tmp_path / "one", A)
    (source / "prescriptions" / A / name).write_text("{}", encoding="utf-8")
    (tmp_path / "evaluator").mkdir()
    with pytest.raises(TrialError, match="only a design"):
        blind.hand_over(source, tmp_path / "evaluator")
    assert not (tmp_path / "evaluator" / "prescriptions").exists()


def test_two_writings_of_one_design_are_not_mixed(tmp_path):
    sources = [delivery(tmp_path / "one", A), delivery(tmp_path / "two", A, project=b"{}")]
    (tmp_path / "evaluator").mkdir()
    with pytest.raises(TrialError, match="separate folders"):
        blind.hand_over(sources, tmp_path / "evaluator")


LEDGER = {"events": [
    {"id": "1" * 64, "instance": "session-7", "action": "init", "spent_us": 0, "args": {
        "config": {"run_id": "run-9f", "budget_us": 15837763, "arm": "Full", "host": "host-1"},
        "candidate": {"key": A, "node_id": "2" * 64, "project_hash": "3" * 64, "branch": "start"}}},
    {"id": "4" * 64, "instance": "host-1", "action": "receipt", "spent_us": 6257218,
     "args": {"job": "job-3", "execution": "x-51", "user_us": 5432101, "wall_us": 6000000, "result_sha256": "5" * 64}}]}


def test_the_scan_finds_each_identity_wherever_it_is_put(tmp_path):
    team = tmp_path / "team-folder"
    values = blind.identities(LEDGER, paths=[team])
    folder = tmp_path / "evaluator"
    folder.mkdir()
    write_json(folder / "result.json", {"key": A, "cost": {"cpu_us": 6000000}, "batch": {"seed": 7}, "text": "Fullness, started"})
    assert blind.scan(folder, values, {"HOME": "/evaluator/home"})["found"] == []
    planted = ("run-9f", "session-7", "host-1", "15837763", "6257218", "5432101", "2" * 64, "3" * 64, "4" * 64, "5" * 64, "job-3",
               "x-51", "start", str(team))
    for value in planted:
        assert blind.scan(folder, values, {"X": f"before {value}/after"})["found"], value
        (folder / "note.txt").write_text(f"see {value}.", encoding="utf-8")
        assert blind.scan(folder, values)["found"], value
        (folder / "note.txt").unlink()
    for field in ("arm", "membership", "rank", "is_seed", "spent_us"):
        (folder / "extra.json").write_text(json.dumps({"rows": [{field: None}]}), encoding="utf-8")
        assert blind.scan(folder, values)["found"] == [f"extra.json: field {field}"]
    (folder / "extra.json").write_text('{"group": "Full"}', encoding="utf-8")
    assert blind.scan(folder, values)["found"]


@pytest.mark.parametrize("root", ["{run}/evaluator", "/home-of-another-file-system/{tail}/evaluator", "/data/Full/evaluator"])
def test_the_scan_finds_the_arm_and_the_run_in_the_source_of_a_mount(tmp_path, root):
    run, folder = tmp_path / "first-Full", tmp_path / "evaluator"
    folder.mkdir()
    write_json(folder / "result.json", {"text": "Full aperture"})  # an ordinary word in a file
    values, visible = blind.identities(LEDGER), blind.visible_identities(LEDGER, run)
    mount = root.format(run=run, tail=f"{tmp_path.name}/{run.name}")
    assert blind.scan(folder, values, {"mounts": [["/tmp/evaluation-x1", "/evaluator"]]}, visible)["found"] == []
    assert blind.scan(folder, values, {"mounts": [[mount, "/evaluator"]]}, visible)["found"]


def test_the_scan_knows_a_windows_path_in_each_of_its_spellings(tmp_path):
    path = "C:\\work\\first-Full"
    for spelling in (path, path.replace("\\", "\\\\"), path.replace("\\", "/")):
        (tmp_path / "note.txt").write_text(f"see {spelling}\\ledger", encoding="utf-8")
        assert blind.scan(tmp_path, [path])["found"] == ["note.txt: C:/work/first-Full"], spelling
    (tmp_path / "note.txt").unlink()
    assert blind.scan(tmp_path, [path], {"HOME": path + "\\home"})["found"]
    assert blind.scan(tmp_path, [path], {"HOME": path + "er\\home"})["found"] == []


def test_the_evaluator_works_in_a_place_without_a_name_of_the_search(tmp_path, monkeypatch):
    run, seen = tmp_path / "first-Full", []
    run.mkdir()
    write_json(tmp_path / "ledger.json", LEDGER)
    monkeypatch.setattr(blind, "hand_over", lambda _delivery, folder: {"files": len(list(folder.iterdir()))})
    monkeypatch.setattr(blind, "engine_producer", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(blind, "analyse", lambda *_args, **_kwargs: {})

    def evaluate(_tools, folder, _producer, *, isolate):
        seen.append(folder)
        (folder / "result.txt").write_text("measured", encoding="utf-8")
        return {"isolation": {"mounts": [[str(folder), "/evaluator"]]}}
    monkeypatch.setattr(blind, "evaluate", evaluate)
    after = blind.follow(None, run, tmp_path, env={}, engine={}, private=[run / "trial"])
    assert after["leaks"]["found"] == [] and "first-Full" not in str(seen[0])
    assert (run / "evaluator" / "result.txt").read_text(encoding="utf-8") == "measured" and not seen[0].exists()


def test_a_separation_is_only_what_the_probe_saw():
    outside = {"mnt": "mnt:[1]", "net": "net:[1]"}
    seen = {"found": ["/evaluator/isolation-control"], "software_writable": False, "namespaces": {"mnt": "mnt:[2]", "net": "net:[2]"}}
    assert blind.judge(seen, outside)["separated"] is True
    assert blind.judge({**seen, "found": []}, outside)["separated"] is None  # a probe that cannot see proves nothing
    for change in ({"found": [*seen["found"], "/work/team/.os-optics"]}, {"software_writable": True},
                   {"namespaces": {"mnt": "mnt:[2]", "net": "net:[1]"}}):
        assert blind.judge({**seen, **change}, outside)["separated"] is False


# ------------------------------------------------------------------------------------------------- analysis

def state(outcome, mtf, **extra):
    return {"outcome": outcome, "values": {"min_mtf": mtf}, "reasons": [] if outcome == "PASS" else ["MTF"], "worst": None, **extra}


def document(key, project_sha256):
    """What the Kit writes for one design, shortened to the fields that are read. One unit passes only after focusing, one is
    unknown."""
    moved = {"shift_mm": -0.15, "at_limit": True, "certainty": "KNOWN"}
    unit = {"sample": "s", "assembly": "a", "evidence_sha256": C}
    return {"key": key, "condition": "neutral-reduced", "state": "COMPLETE", "evaluation": C, "synthetic": False,
            "identity": {"project_sha256": project_sha256}, "batch": {"namespace": "development"},
            "nominal": {"status": "MEASURED", "reasons": [], "original": state("PASS", 0.42), "evidence_sha256": C},
            "robust": {"counts": {"planned": 2, "passed": 1, "failed": 0, "unknown": 1}, "min_passes": 1,
                       "original_counts": {"planned": 2, "passed": 0, "failed": 1, "unknown": 1}},
            "joint": {"nominal": "PASS", "nominal_target": "PASS", "robust": "PASS", "delivery": "PASS"},
            "units": [{**unit, "unit": 0, "status": "MEASURED", "outcome": "PASS", "reasons": [], "original": state("FAIL", 0.22),
                       "compensated": state("PASS", 0.41, **moved)},
                      {**unit, "unit": 1, "status": "UNKNOWN", "outcome": "UNKNOWN", "reasons": ["NOT_CONVERGED"],
                       "original": state("UNKNOWN", None), "compensated": state("UNKNOWN", None, shift_mm=None, at_limit=False,
                                                                                 certainty="UNKNOWN")}]}


class Replay:
    """Stands for the Kit's replay of the ledger."""

    def __init__(self, view=None):
        self.view = view

    def argv(self, *words):
        return list(words)

    def execute(self, label, argv, **_):
        if self.view is None:
            raise design_work.Refused(label, 4, {"error": {"code": "DELIVERY_CORRUPT"}})
        return 0, self.view


def snapshot(keys, spent=0):
    return {"state": "active" if keys else "empty", "seq": 1, "spent": spent, "keys": keys}


VIEW = {"run_id": "r", "task": "neutral", "budget_us": 1000, "stop": "closed", "stop_spent": 600, "spent_us": 600, "meter": "host",
        "snapshots": {"0": snapshot([A]), "50": snapshot([A, B], 400), "100": snapshot([], 600)}}


@pytest.fixture
def finished(tmp_path):
    source, results = delivery(tmp_path / "delivery", A, B), tmp_path / "results"
    (results / "neutral-reduced").mkdir(parents=True)
    path = write_json(results / "neutral-reduced" / f"{A}.json",
                      document(A, design_work.sha256(source / "prescriptions" / A / "project.json")))
    write_json(results / "summary.json", {"manifest_sha256": C, "files": {f"neutral-reduced/{A}.json": design_work.sha256(path)}})
    return source, results, path


def analyse(finished, out, view=VIEW):
    return blind.analyse(Replay(view), finished[0], finished[1], out, env={})


def test_results_join_the_members_of_each_cut(finished, tmp_path):
    made = analyse(finished, tmp_path / "analysis.json")
    assert [(c["state"], c["members"], c["spent_us"]) for c in made["cuts"]] == [("active", 1, 0), ("active", 2, 500), ("empty", 0, 600)]
    issue, half, missing = made["rows"]
    assert (issue["cut_percent"], half["cut_percent"], missing["cut_percent"]) == (0, 50, 50)
    assert half["uncompensated"] == {"planned": 2, "passed": 0, "failed": 1, "unknown": 1}
    assert half["compensated"] == {"planned": 2, "passed": 1, "failed": 0, "unknown": 1} and half["delivery"] == "PASS"
    assert half["units"][0]["compensated"]["shift_mm"] == -0.15 and half["units"][0]["uncompensated"]["outcome"] == "FAIL"
    assert (half["units"][1]["outcome"], half["units"][1]["compensated"]["min_mtf"], half["units"][1]["reasons"]) == (
        "UNKNOWN", None, ["NOT_CONVERGED"])
    # A member without a reading is neither failed nor counted as zero passes
    assert (missing["key"], missing["state"], missing["reason"], missing["delivery"], missing["compensated"]) == (
        B, "UNKNOWN", "READING_MISSING", "UNKNOWN", None)
    assert read_json(tmp_path / "analysis.json") == made


def test_an_altered_or_foreign_reading_is_unknown(finished, tmp_path):
    source, results, path = finished
    kept = path.read_bytes()
    path.write_bytes(kept.replace(b'"PASS"', b'"FAIL"', 1))
    row = analyse(finished, tmp_path / "1.json")["rows"][0]
    assert (row["delivery"], row["reason"]) == ("UNKNOWN", "RESULT_CHANGED")
    path.write_bytes(kept)
    (source / "prescriptions" / A / "project.json").write_bytes(b"{}")
    row = analyse(finished, tmp_path / "2.json")["rows"][0]
    assert (row["delivery"], row["reason"]) == ("UNKNOWN", "READING_OF_ANOTHER_PROJECT")


def test_without_a_sound_ledger_no_cut_is_known(finished, tmp_path):
    damaged = analyse(finished, tmp_path / "1.json", view=None)
    (finished[0] / "ledger.json").unlink()  # membership.json is still there, and nothing shows that it is right
    lost = analyse(finished, tmp_path / "2.json")
    for made, reason in ((damaged, "DELIVERY_CORRUPT"), (lost, "LEDGER_MISSING")):
        assert made["rows"] == [] and [(c["state"], c["members"], c["spent_us"], c["reason"]) for c in made["cuts"]] == [
            ("unknown", None, None, reason)] * 3
    still_open = copy.deepcopy(VIEW)
    still_open["snapshots"]["100"] = {"state": "unknown", "keys": None}
    assert blind.cut_records(still_open, None)[2]["reason"] == "CUT_NOT_PASSED"


# ------------------------------------------------------------------------------------------------- a managed team's work

@pytest.mark.parametrize("change", [{}, {"stop": "other_return"}, {"0": None}, {"100": None}, {"100": [A, B]}, {"100": [B]}])
def test_only_the_scripted_delivery_passes(change):
    held = {"0": [A], "50": [A, B], "100": [B, C]} | change
    why = joined.unplanned(held.pop("stop", "closed"), held)
    assert (why is None) == (not change), why


def test_the_lead_alone_selects_and_every_measurement_is_a_metered_job():
    given = []

    def brief_of(actor, *steps, **kept):
        given.append((actor, steps))
        return actor

    def calls(steps):
        return [(names, arguments if isinstance(arguments, dict) else arguments([])) for step in steps for names, arguments, *_ in step.calls]

    work = joined.DesignWork()
    shared = calls(work.shared(1, lambda *a: (("team_delegate",), {"brief": a[-1]}), brief_of, lambda task: (("team_finish_task",), {})))
    for lead, others in ((calls(work.alone()), []), (shared, [c for _, steps in given for c in calls(steps)])):
        edits = [a["command"] for n, a in lead if "bash" in n]
        assert [c.split("--expect ")[1] for c in edits if "--expect" in c] == ["0", "1", "2", "3"]
        assert not [n for n, _ in others if "bash" in n]
        jobs = [a["command"] for n, a in lead + others if n == ("numerical_job",)]
        assert [c[2] for c in jobs] == ["refocused.json", "rebent.json"]
    assert len(given) == 2 and not [n for n, _ in shared if n == ("numerical_job",)]


def test_the_start_lens_is_dropped_whatever_was_named_before():
    member = {"branch": "refocused", "key": B}
    texts = [json.dumps({"action": "add", "args": {"candidate": member}}), json.dumps({"members": [{"branch": "s1", "key": A}, member]})]
    names, arguments = joined.DesignWork().alone()[-2].calls[0]
    assert f"portfolio remove {A} " in arguments(texts)["command"]


def test_the_run_host_keeps_its_records_out_of_the_teams_reach(tmp_path):
    places = {"bundle": str(tmp_path / "b"), "bundle_uri": (tmp_path / "b").as_uri(), "events": str(tmp_path / "h/events.ndjson"),
              "host": str(tmp_path / "h"), "observation": str(tmp_path / "h/observation.json")}
    assert '"os-optics-run-host"' in launcher.plugin_rows(joined.host_rows(design_work.LENS), places, tmp_path / "workspace")
    with pytest.raises(TrialError, match="the team's workspace"):
        launcher.plugin_rows(joined.host_rows(design_work.LENS), places | {"host": str(tmp_path / "workspace/h")}, tmp_path / "workspace")


def test_a_folder_without_the_run_host_is_refused(tmp_path):
    python = design_work.Tools.python(tmp_path / "b")
    python.parent.mkdir(parents=True)
    python.touch()
    with pytest.raises(TrialError, match="cannot meter a run"):
        joined.rehearse(tmp_path / "out", bundle=tmp_path / "b")


def test_a_folder_names_its_engine_and_a_published_one_needs_its_commit(tmp_path):
    root, built, stated = tmp_path / "b", "1" * 40, "2" * 40
    for path in (design_work.Tools.python(root), root / "wheels/os_optics-0.19.0-py3-none-any.whl",
                 root / "wheels/os_optics_kit-0.10.0-py3-none-any.whl"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    wheel = root.resolve() / "wheels/os_optics-0.19.0-py3-none-any.whl"
    write_json(root / "build-info.json", {"sources": {"builds": {}}})
    tools = design_work.Tools(root)
    with pytest.raises(TrialError, match="state the commit of that release"):
        tools.engine()
    assert tools.engine(stated) == {"revision": stated, "wheel": wheel}
    (root / "build-info.json").unlink()
    write_json(root / "build-info.json", {"sources": {"builds": {"os-optics": {"commit": built}}}})
    assert tools.engine() == tools.engine(built) == {"revision": built, "wheel": wheel}
    with pytest.raises(TrialError, match="was built from"):
        tools.engine(stated)
    wheel.unlink()
    with pytest.raises(TrialError, match="the one wheel"):
        tools.engine()


# ------------------------------------------------------------------------------------------------- the real commands

def real_tools():
    if os.environ.get("OSO_TRIAL_BUNDLE"):
        return design_work.Tools(os.environ["OSO_TRIAL_BUNDLE"])
    for module in ("os_optics", "os_optics_kit"):
        pytest.importorskip(module)
    for module in ("numerical_jobs", "independent_evaluation"):
        if find_spec(f"os_optics_kit.{module}") is None:
            pytest.skip(f"the installed Kit has no {module}")
    return design_work.Tools()


@pytest.mark.skipif(sys.platform == "win32", reason="the Kit runs numerical jobs on POSIX only")
def test_a_known_empty_portfolio_of_a_successor_session(tmp_path):
    """The real ledger with the ``host`` meter: a successor holds the post, and an emptied portfolio is empty, not unknown."""
    tools = real_tools()
    (tmp_path / "process").mkdir()
    env = design_work.team_environment(tools, tmp_path / "process", "B0")
    team = design_work.issue(tools, tmp_path / "team", env, budget_us=1_000_000, meter="host")
    design_work.succeed(team, "session-1")
    with pytest.raises(design_work.Refused, match="DELIVERY_DENIED"):
        team["owner"].portfolio("remove", team["seed_key"], "--expect", 0, "--spent-us", 0)
    owner = design_work.Session(tools, team["workspace"], env, "session-1", "host")
    owner.portfolio("remove", team["seed_key"], "--expect", 0, "--spent-us", 0)
    team["host"].event("boundary", design_work.IDLE)
    owner.portfolio("close", "--expect", 1, "--spent-us", 0)
    made = owner.portfolio("export", "--out", tmp_path / "delivery", "--projects")
    design_work.check_delivery(tmp_path / "delivery", 1_000_000, [], made["snapshots"])
    seen = blind.analyse(tools, tmp_path / "delivery", tmp_path / "none", tmp_path / "analysis.json", env=env, head=made["head"])
    assert [(c["state"], c["members"]) for c in seen["cuts"]] == [("active", 1), ("empty", 0), ("empty", 0)]
    (tmp_path / "delivery" / "ledger.json").write_text("{}", encoding="utf-8")
    seen = blind.analyse(tools, tmp_path / "delivery", tmp_path / "none", tmp_path / "again.json", env=env, head=made["head"])
    assert {(c["state"], c["members"], c["reason"]) for c in seen["cuts"]} == {("unknown", None, "DELIVERY_CORRUPT")}


@pytest.mark.skipif(sys.platform == "win32", reason="the Kit runs numerical jobs on POSIX only")
def test_the_joined_path_with_real_optics(tmp_path):
    """Real measurements under the Kit's meter, real cuts and a reduced independent evaluation. No model and no agent host."""
    tools = real_tools()
    engine = {}
    if tools.root is None:
        lock = read_json(REPO / "versions.lock.json")
        build = (lock.get("builds") or {}).get("os-optics") or {}
        # An Engine from the index names neither its commit nor its wheel: the variables give them.
        engine = {"revision": os.environ.get("OSO_TRIAL_ENGINE_REVISION") or build.get("commit"),
                  "wheel": os.environ.get("OSO_TRIAL_ENGINE_WHEEL")}
        if not engine["revision"]:
            pytest.skip("the installed Engine has no known commit: OSO_TRIAL_ENGINE_REVISION")
        # Exit 1 is a machine without a catalog.
        status = tools.execute("catalog", tools.argv("os_optics", "catalog", "status"), cwd=tmp_path,
                               env={**os.environ, **tools.variables()}, exits=(0, 1))[1]
        # The Kit refuses to mix the glass data in the lens with those of another release.
        if (status.get("active") or {}).get("catalog_version") != lock["catalog"]["release"]:
            pytest.skip("the installed Engine has another material release than the lens")
    else:
        engine = {"revision": os.environ.get("OSO_TRIAL_ENGINE_REVISION")}
    report = design_work.rehearse(tmp_path / "out", bundle=tools.root, **engine)
    work, analysis = report["work"], report["analysis"]
    assert [j["status"] for j in work["jobs"]] == ["succeeded", "cancelled", "succeeded", "succeeded"]
    assert work["check"]["agrees"] and work["spent_us"] == sum(j["cpu_us"] for j in work["jobs"]) < work["budget_us"]
    assert [c["members"] for c in analysis["cuts"]][::2] == [1, 2] and analysis["cuts"][0]["keys"] == [work["seed_key"]]
    assert report["leaks"]["found"] == [] and report["evaluation"]["synthetic"] is False
    measured = {row["key"]: row for row in analysis["rows"]}
    assert len(measured) == 3 and all(row["state"] == "COMPLETE" and row["synthetic"] is False for row in measured.values())
    # The team and the evaluator took different ways to the same Engine and must read the same nominal lens
    ours = sorted(j["min_mtf"] for j in work["jobs"] if j["min_mtf"] is not None)
    assert sorted(row["nominal"]["values"]["min_mtf"] for row in measured.values()) == pytest.approx(ours, abs=1e-9)


@pytest.mark.skipif(sys.platform == "win32", reason="the Kit runs numerical jobs on POSIX only")
@pytest.mark.parametrize("arm", list(launcher.MANAGED_ASSIGNMENT))
def test_a_managed_team_delivers_through_the_folders_own_runtime(tmp_path, arm):
    """The real agent host, meter, ledger, optics and evaluator. Only the model is a script."""
    root = os.environ.get("OSO_TRIAL_BUNDLE")
    if not root or not (Path(root) / joined.HOST_FILE).is_file():
        pytest.skip("needs a portable folder whose runtime has the run host: OSO_TRIAL_BUNDLE")
    report = joined.rehearse(tmp_path / "out", bundle=root, arm=arm, revision=os.environ.get("OSO_TRIAL_ENGINE_REVISION"))
    # A single designer of a managed run has no successor, so there is no handoff to see.
    unseen = [c["name"] for c in report["checks"] if c["scope"] == "behaviour" and c["result"] != "pass"]
    assert unseen == (["handoff_recovered"] if arm == "B0" else []) and report["observation"]["first_stop"] == "closed"
    assert {v["state"] for k, v in report["controls"].items() if k != "exclusive_cores"} == {"observed"}
    assert report["check"]["agrees"] and report["leaks"]["found"] == []
    assert set(report["evaluation"]["states"]) == {"COMPLETE"} and report["evaluation"]["synthetic"] is False
    assert len({row["key"] for row in report["analysis"]["rows"]}) == 3
