"""tools/runtime_trials: the offline rehearsal and the launcher client, on Windows and Linux without a bundle."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import launcher, mock_model, records, rehearsal  # noqa: E402
from runtime_trials.records import TrialError  # noqa: E402

STAND_IN = Path(__file__).resolve().parent / "fixtures" / "stand_in_launcher.py"


def results(document):
    return {c["name"]: c["result"] for c in document["checks"]}


# ------------------------------------------------------------------------------------------------- synthetic host

@pytest.mark.parametrize("teams, arm, calls", [(1, "B0", 1), (1, "B1", 4), (2, "B1", 8), (3, "Full", 12)])
def test_the_rehearsal_reaches_the_requested_overlap_in_isolated_folders(tmp_path, teams, arm, calls):
    document = rehearsal.rehearse(tmp_path / "out", teams=teams, arm=arm, rounds=2, history_bytes=8000)
    assert document["behaviour"] == "passed", (document["checks"], document["host"])
    assert document["overall"]["calls"]["overlap"]["peak_open"] == document["overall"]["requested_overlap"] == calls
    assert document["synthetic"] and document["host"]["launcher_ran"] is False
    for team in document["teams"]:
        assert team["calls"]["overlap"]["peak_open"] <= team["effective_calls"]
        assert team["foreign_material"] == [] and len(team["handoffs"]) == 2
        # a question found the others at work, got the host's neutral reply, and the work went on
        assert [q["pending_work"] for q in team["questions"]] == [arm != "B0"] * 2
    folders = [tmp_path / "out" / t["team"] / "workspace" for t in document["teams"]]
    assert len({f.resolve() for f in folders}) == teams
    manifest = records.read_json(folders[0].parent / "manifest.json")
    assert records.check_manifest(manifest) == manifest


def test_the_events_carry_the_shared_envelope_and_a_host_reply(tmp_path):
    rehearsal.rehearse(tmp_path / "out", rounds=1, history_bytes=2000)
    rows = records.read_ndjson(tmp_path / "out/t1/events.ndjson")
    assert all(set(r) == {"run_id", "source_id", "at_us", "actor", "role", "action", "args", "causes"} for r in rows)
    known = set()
    for row in rows:
        assert set(row["causes"]) <= known and row["source_id"] not in known
        known.add(row["source_id"])
    reply = next(r for r in rows if r["action"] == "signal" and r["args"]["kind"] == "reply")
    assert reply["args"]["sender"] == "host" and reply["args"]["text"] == "User unavailable."
    assert not [r for r in rows if r["args"].get("sender") == "human"]


@pytest.mark.parametrize("defect, check", [
    ("lost-call", "no_lost_call"), ("answer-cut", "no_truncation"), ("input-cut", "long_history_visible"),
    ("other-model", "one_model"), ("foreign-material", "teams_isolated"), ("missing-tool", "tools_available"),
    ("too-many-calls", "call_limit"), ("early-disclosure", "reviewer_first_view"),
])
def test_a_planted_defect_is_reported(tmp_path, defect, check):
    document = rehearsal.rehearse(tmp_path / "out", arm="Full", rounds=1, history_bytes=4000, defect=defect,
                                  max_calls=2 if defect == "too-many-calls" else 4)
    assert results(document)[check] == "fail" and document["behaviour"] == "failed"


@pytest.mark.parametrize("arm, max_calls", [("Full", 4), ("B0", 1)])
def test_a_defect_that_could_not_show_is_refused_before_anything_is_written(tmp_path, arm, max_calls):
    with pytest.raises(TrialError, match="more posts than calls"):
        rehearsal.rehearse(tmp_path / "out", arm=arm, max_calls=max_calls, defect="too-many-calls")
    assert not (tmp_path / "out").exists()


def test_one_retry_without_a_result_is_allowed_and_counted(tmp_path):
    document = rehearsal.rehearse(tmp_path / "out", rounds=1, history_bytes=4000, defect="one-retry")
    assert document["behaviour"] == "passed"
    assert document["overall"]["calls"]["retries"]["repeated_attempts"] == 1
    assert document["overall"]["calls"]["status"]["error"] == 1


def test_a_service_with_one_slot_shows_a_queue():
    with mock_model.TrialModel(capacity=1, first_output_s=0.2) as model:
        jobs = [threading.Thread(target=rehearsal.request, args=(model.base_url, {"model": "m", "messages": [
            {"role": "user", "content": f"{n}"}]})) for n in range(3)]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        calls = records.check_calls(model.calls())
    from runtime_trials import measure
    seen = measure.summarize(calls)
    served = sorted(calls, key=lambda c: c["admitted_us"])
    assert all(a["ended_us"] <= b["admitted_us"] for a, b in zip(served, served[1:]))  # one after the other
    assert seen["overlap"]["peak_in_service"] == 1 and seen["queue"]["max_us"] > 0
    assert {c["purpose"] for c in calls} == {"auxiliary"}


def test_the_rehearsal_client_refuses_any_other_address():
    with pytest.raises(TrialError, match="127.0.0.1"):
        rehearsal.request("http://192.0.2.1:1/v1", {})


# ------------------------------------------------------------------------------------------------- launcher client

def stand_in_bundle(root, driver="// a driver that reads no manifest\n"):
    (root / "app/launcher").mkdir(parents=True)
    (root / "app/composition").mkdir()
    (root / "app/launcher/oso_launcher.py").write_text("# stand-in\n", encoding="utf-8")
    (root / launcher.DRIVER).write_text(driver, encoding="utf-8")
    (root / "build-info.json").write_text(json.dumps({"name": "stand-in", "version": "0", "agent_commit": None,
                                                      "computed": {"python_packages": {"os-optics": "0", "numpy": "1"}}}),
                                          encoding="utf-8")
    if sys.platform == "win32":
        (root / launcher.launcher_name()).write_text(f'@"{sys.executable}" "{STAND_IN}" %*\n@exit /b %ERRORLEVEL%\n', encoding="utf-8")
    else:
        script = root / launcher.launcher_name()
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STAND_IN}" "$@"\n', encoding="utf-8")
        script.chmod(0o755)
    return root


@pytest.fixture
def bundle(tmp_path):
    return stand_in_bundle(tmp_path / "portable folder")


def single(bundle, folder, *, wall_us=60_000_000, **options):
    return launcher.Run(bundle, records.clean_folder(folder), records.make_manifest("run-1", wall_limit_us=wall_us),
                        profile="# none\n", **options)


@pytest.mark.parametrize("teams, arm, calls", [(1, "B0", 1), (2, "Full", 8)])
def test_the_client_runs_history_helpers_and_both_handoffs(bundle, tmp_path, teams, arm, calls):
    document = launcher.rehearse(bundle, tmp_path / "out", teams=teams, arm=arm, history_bytes=6000)
    assert document["host"]["errors"] == [] and document["host"]["launcher_ran"]
    seen = results(document)
    # the current host offers no question tool, so the best behaviour is incomplete
    assert document["behaviour"] == "incomplete" and seen["question_does_not_stop"] == "unknown"
    assert {n for n, r in seen.items() if r == "fail"} == {"required_controls", "rounds_complete"}
    assert document["overall"]["calls"]["overlap"]["peak_open"] == calls
    assert all([h["recovered"] for h in t["handoffs"]] == [True, True] for t in document["teams"])
    assert document["host"]["bundle"]["packages"] == {"os-optics": "0"}
    for team in document["teams"]:
        assert [p["label"] for p in team["processes"]] == ["round-1-work", "round-1-resume", "round-1-successor"]
        assert (team["cpu"]["host_cpu_us"] is None) == (sys.platform == "win32")
        assert team["cpu"]["optical"]["spent_us"] is None  # host CPU is never counted as optical CPU


def test_each_platform_starts_the_launcher_that_it_ships(bundle, monkeypatch):
    lock = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))
    shipped = {t["os"]: t["launchers"] for t in lock["platforms"].values() if "launchers" in t}
    assert set(shipped) == {"win32", "linux", "darwin"}
    (bundle / launcher.launcher_name()).unlink()
    for platform, names in shipped.items():
        monkeypatch.setattr(sys, "platform", platform)
        (bundle / names[0]).write_text("", encoding="utf-8")
        assert [launcher.launcher_name()] == names and launcher.inspect_bundle(bundle)["launcher"] == names[0]
        (bundle / names[0]).unlink()


def test_windows_launcher_skips_startup_commands_before_reading_the_task(bundle, tmp_path, monkeypatch):
    run = single(bundle, tmp_path / "my run")
    task = "a task with % and &"

    class Started(Exception):
        pass

    def inspect(command, **kwargs):
        cmd = tmp_path / "System32" / "cmd.exe"
        assert command == (f'"{cmd}" /d /s /c ""{bundle / "launch.cmd"}" "--data-dir" "{run.data}" '
                           f'"--workspace" "{run.workspace}" "--lan-only" "--headless" "--json" "--session-id" "s1" "-""')
        assert kwargs["stdin"].read() == task.encode()
        raise Started

    monkeypatch.setenv("SYSTEMROOT", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "Popen", inspect)
    with pytest.raises(Started):
        run.start("first", task, resume="s1")


def seeded(bundle, **more):
    """data/ and SHA256SUMS as a build leaves them, plus files that appeared afterwards."""
    files = {"data/dsh/.env": "# no key\n", "data/oso/lan-model-hosts.txt": "# none\n",
             "data/dsh/profiles/web/package.json": "{}", "data/dsh/profiles/web/node_modules/p/index.js": "1"}
    for name, text in {**files, **more}.items():
        (bundle / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / name).write_bytes(text.encode())  # the same bytes on every system, as the digests below
    (bundle / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(t.encode()).hexdigest()}  {n}\n" for n, t in files.items()),
                                       encoding="utf-8")


def test_settings_left_in_a_used_portable_folder_reach_no_team(bundle, tmp_path):
    seeded(bundle, **{"data/dsh/sessions/old.jsonl": "a session of its user, which the launcher does not copy"})
    seed = launcher.inspect_bundle(bundle)["seed"]
    assert seed["files"] == 4 and len(seed["sha256"]) == 64
    (bundle / "data/dsh/.env").write_text("OSO_MARKER=left-by-its-user\n", encoding="utf-8")
    # what the real launcher does with it: every new data folder starts with the changed file
    spec = importlib.util.spec_from_file_location("oso_launcher_trials", REPO / "packaging/launcher/oso_launcher.py")
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    real.Bundle(bundle, tmp_path / "fresh")._copy_missing(bundle / "data")
    assert "left-by-its-user" in (tmp_path / "fresh/dsh/.env").read_text(encoding="utf-8")
    assert not (tmp_path / "fresh/dsh/sessions").exists()
    with pytest.raises(TrialError, match=r"data/dsh/\.env.*fresh copy"):
        launcher.rehearse(bundle, tmp_path / "out")
    (tmp_path / "provider.yml").write_text("# none\n", encoding="utf-8")
    with pytest.raises(TrialError, match="fresh copy"):
        launcher.launch(bundle, tmp_path / "out", [records.make_manifest("run-1")], deployment="local",
                        provider_patch=tmp_path / "provider.yml", task="stand-in: environment")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("change", [
    lambda b: (b / "data/oso/lan-model-hosts.txt").unlink(),
    lambda b: (b / "data/dsh/profiles/web/node_modules/p/extra.js").write_text("added", encoding="utf-8"),
    lambda b: (b / "SHA256SUMS").unlink()])
def test_a_seed_that_cannot_be_shown_to_be_neutral_is_refused(bundle, change):
    seeded(bundle)
    change(bundle)
    with pytest.raises(TrialError, match="fresh copy|no SHA256SUMS"):
        launcher.inspect_bundle(bundle)


@pytest.mark.parametrize("label, wanted, result", [
    ("round-1-successor", "not a new one", [True, False]), ("round-1-resume", "another one", [False, None])])
def test_a_handoff_in_the_wrong_session_is_not_recovered(bundle, tmp_path, monkeypatch, label, wanted, result):
    start = launcher.Run.start

    def confused(self, name, task, *, resume=None):
        if name == label:  # the successor goes on in the old session, the resumed team begins a new one
            resume = None if resume else self.processes[0]["session_id"]
        return start(self, name, task, resume=resume)
    monkeypatch.setattr(launcher.Run, "start", confused)
    document = launcher.rehearse(bundle, tmp_path / "out", arm="B0", history_bytes=2000)
    assert [h["recovered"] for h in document["teams"][0]["handoffs"]] == result
    assert results(document)["handoff_recovered"] == "fail" and wanted in document["host"]["errors"][0]


def test_a_run_inherits_no_credential_proxy_or_home(bundle, tmp_path, monkeypatch):
    for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "OS_OPTICS_FAREMA"):
        monkeypatch.setenv(name, "of the caller")
    run = single(bundle, tmp_path / "run", manifest_env="OS_OPTICS_RUN_MANIFEST", env={"GIVEN": "1"})
    row = run.start("probe", "stand-in: environment")
    assert row["exit_code"] == 0, (tmp_path / "run/probe.stderr.txt").read_text()
    seen = json.loads(records.read_ndjson(tmp_path / "run/probe.stdout.ndjson")[-1]["text"])
    assert "of the caller" not in seen["env"].values() and seen["env"]["GIVEN"] == "1"
    assert Path(seen["env"]["HOME"]) == tmp_path / "run/home"
    manifest = Path(seen["env"]["OS_OPTICS_RUN_MANIFEST"])
    assert manifest == tmp_path / "run/manifest.json" and not manifest.is_relative_to(run.workspace)
    assert "--lan-only" in seen["argv"] and seen["argv"][-1] == "-"


def test_a_manifest_the_driver_never_names_is_unsupported_and_naming_it_proves_nothing(bundle):
    assert launcher._controls(bundle, "OS_OPTICS_RUN_MANIFEST")["manifest_delivery"] == "unsupported"
    (bundle / launcher.DRIVER).write_text("process.env.OS_OPTICS_RUN_MANIFEST", encoding="utf-8")
    assert launcher._controls(bundle, "OS_OPTICS_RUN_MANIFEST")["manifest_delivery"] == "unknown"
    assert launcher._controls(bundle, None)["manifest_delivery"] == "unsupported"


def alive(pid):
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().rpartition(")")[2].split()[0] != "Z"


def test_the_wall_limit_ends_the_whole_process_tree(bundle, tmp_path):
    run = single(bundle, tmp_path / "run", wall_us=4_000_000)
    row = run.start("probe", "stand-in: hang")
    assert row["ended"] == "wall limit" and row["session_id"] == "s-1" and row["final_seen"] is False
    pid = int((run.data / "child.pid").read_text())
    end = time.monotonic() + 10
    while alive(pid) and time.monotonic() < end:
        time.sleep(0.05)
    assert not alive(pid)


@pytest.mark.skipif(sys.platform == "win32", reason="taskkill /T /F ends the tree at once on Windows")
def test_the_runtime_gets_the_time_to_stop_tools_in_their_own_sessions(bundle, tmp_path):
    run = single(bundle, tmp_path / "run", wall_us=2_500_000)
    row = run.start("probe", "stand-in: tidy")
    assert row["ended"] == "wall limit" and row["host_cpu_us"] is None  # nobody waited for the children of a killed tree
    assert not alive(int((run.data / "child.pid").read_text()))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no process groups to look into")
def test_a_process_left_behind_is_ended_and_reported(bundle, tmp_path):
    run = single(bundle, tmp_path / "run")
    row = run.start("probe", "stand-in: leave")
    assert row["ended"] == "exited" and row["exit_code"] == 0 and row["left_processes"] is True
    assert not alive(int((run.data / "child.pid").read_text()))


def test_a_long_unread_task_does_not_hold_up_the_wall_limit(bundle, tmp_path):
    begun = time.monotonic()
    row = single(bundle, tmp_path / "run", wall_us=1_500_000).start("probe", "stand-in: deaf\n" + "x" * 2_000_000)
    assert row["ended"] == "wall limit" and time.monotonic() - begun < 30


def test_a_stopped_driver_ends_its_launchers_and_says_so(bundle, tmp_path):
    run = single(bundle, tmp_path / "run")
    threading.Timer(1.0, run.stop.set).start()
    row = run.start("probe", "stand-in: hang")
    assert row["ended"] == "driver stopped"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_termination_still_writes_the_evidence(bundle, tmp_path):
    (tmp_path / "task.txt").write_text("stand-in: hang", encoding="utf-8")
    (tmp_path / "provider.yml").write_text("# none\n", encoding="utf-8")
    records.write_json(tmp_path / "m.json", records.make_manifest("run-1"))
    driver = subprocess.Popen([sys.executable, "-B", str(REPO / "tools/runtime_trials"), "launch", "--bundle", str(bundle),
                               "--out", str(tmp_path / "out"), "--deployment", "local", "--provider-patch",
                               str(tmp_path / "provider.yml"), "--task", str(tmp_path / "task.txt"), "--manifest",
                               str(tmp_path / "m.json")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    pid = tmp_path / "out/t1/data/child.pid"
    end = time.monotonic() + 30
    while not (pid.is_file() and pid.read_text()) and time.monotonic() < end:
        time.sleep(0.05)
    driver.terminate()
    _out, err = driver.communicate(timeout=60)
    assert driver.returncode == 1, err
    assert records.read_json(tmp_path / "out/evidence.json")[0]["processes"][0]["ended"] == "driver stopped"
    assert not alive(int(pid.read_text()))


@pytest.mark.parametrize("arms, given, expected", [
    (("B0", "B1", "Full"), None, [{"team_arch": "off"}, {"team_arch": "conventional_ma"}, {}]),
    (("B0", "Full"), {"team_arch": "off"}, [{"team_arch": "off"}] * 2)])
def test_a_launch_passes_the_assignment_nearest_to_each_arm(bundle, tmp_path, arms, given, expected):
    (tmp_path / "provider.yml").write_text("# none\n", encoding="utf-8")
    done = launcher.launch(bundle, tmp_path / "out", [records.make_manifest(f"run-{n}", arm=a) for n, a in enumerate(arms)],
                           deployment="local", provider_patch=tmp_path / "provider.yml", task="stand-in: environment",
                           assignment=given)
    seen = [json.loads(json.loads(records.read_ndjson(tmp_path / f"out/t{n}/run.stdout.ndjson")[-1]["text"])["env"]
                       ["OS_OPTICS_FAREMA"]) for n in range(1, len(arms) + 1)]
    assert seen == expected == list(done["host"]["assignment"].values()) and done["host"]["errors"] == []


def test_a_round_that_ends_early_leaves_its_handoffs_unproven(bundle, tmp_path, monkeypatch):
    start = launcher.Run.start

    def failing(self, label, task, **options):
        return start(self, label, "stand-in: failure" if label == "round-2-work" else task, **options)
    monkeypatch.setattr(launcher.Run, "start", failing)
    document = launcher.rehearse(bundle, tmp_path / "out", arm="B0", rounds=2, history_bytes=2000)
    assert results(document)["handoff_recovered"] == "unknown" and document["host"]["errors"]


def test_a_failed_launcher_is_reported_with_its_exit_code(bundle, tmp_path):
    row = single(bundle, tmp_path / "run").start("probe", "stand-in: failure")
    assert (row["ended"], row["exit_code"], row["unreadable_lines"], row["final_reason"]) == ("exited", 7, 1, None)


def test_a_folder_without_the_headless_driver_is_refused_before_anything_starts(bundle, tmp_path):
    (bundle / launcher.DRIVER).unlink()
    with pytest.raises(TrialError, match="os-optics-headless.mjs"):
        launcher.rehearse(bundle, tmp_path / "out")
    assert not (tmp_path / "out").exists()


# ------------------------------------------------------------------------------------------------- command line

def cli(*args, cwd=REPO):
    done = subprocess.run([sys.executable, "-B", str(REPO / "tools/runtime_trials"), *map(str, args)], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    return done.returncode, done.stdout, done.stderr


def test_an_operator_launch_becomes_a_report_once_its_records_are_imported(bundle, tmp_path):
    with mock_model.TrialModel() as model:
        marker = model.script("t1", "lead", mock_model.Script("done", (mock_model.Step(((("write",), {
            "file_path": "a.md", "content": "a"}),)),)))
        patch, task = tmp_path / "provider.yml", tmp_path / "task.txt"
        patch.write_text(launcher.FIXTURE_PROFILE.format(base_url=model.base_url, key="K", model="m", context=9000),
                         encoding="utf-8")
        task.write_text(f"{marker} neutral", encoding="utf-8")
        assert cli("manifest", "run-1", "--model-ref", "m", "--arm", "B0", "--out", tmp_path / "m.json")[0] == 0
        code, out, err = cli("launch", "--bundle", bundle, "--out", tmp_path / "trial", "--deployment", "local",
                             "--provider-patch", patch, "--task", task, "--manifest", tmp_path / "m.json")
        assert code == 0, err
        assert json.loads(out)["status"].startswith("unknown")
        records.write_ndjson(tmp_path / "calls.ndjson", model.calls())
    (tmp_path / "seen.json").write_text(json.dumps({"run_id": "run-1", "status": "stopped", "first_stop": "other_return",
                                                    "spent_us": 5}), encoding="utf-8")
    code, _out, err = cli("report", tmp_path / "trial", "--out", tmp_path / "report.json", "--calls",
                          tmp_path / "calls.ndjson", "--observation", tmp_path / "seen.json", "--trial-id", "one")
    assert code == 1, err  # one plain task shows neither a handoff nor a question
    document = records.read_json(tmp_path / "report.json")
    # the fixture answered: the import does not make a deployment of it, and its own name shows beside the one asked for
    assert document["synthetic"] is True and document["deployment"] == "local"
    assert {(r["requested"], r["served"]) for r in document["teams"][0]["calls"]["identity"]["seen"]} == {("m", "local-fixture")}
    assert document["teams"][0]["observation"]["first_stop"] == "other_return"
    assert document["teams"][0]["calls"]["attempts"] == 2
    code, out, _err = cli("calibrate", "--deployment", "local", "--trial", tmp_path / "report.json")
    assert code == 1 and json.loads(out)["tiers"]["tiers"][0]["status"] == "untested"


def test_the_observers_own_stream_is_accepted_with_its_last_line(tmp_path):
    from runtime_trials.cli import _observations
    rows = [{"type": "run", "run_id": "run-1"}, {"type": "event", "run_id": "run-1", "action": "boundary", "args": {}},
            {"type": "end", "events": 1}]
    evidence = [{"team": "t1", "manifest": records.make_manifest("run-1")}]
    _observations([], [records.write_ndjson(tmp_path / "stream.ndjson", rows)], evidence)
    assert evidence[0]["observation"]["receipts"]["executions"] == 0
    with pytest.raises(TrialError, match="not in this trial"):
        _observations([], [records.write_ndjson(tmp_path / "other.ndjson", [{"run_id": "run-2"}])], evidence)
    with pytest.raises(TrialError, match="not in this trial"):
        _observations([records.write_json(tmp_path / "odd.json", {"run_id": ["run-1"]})], [], evidence)


def test_an_environment_without_a_cycle_selects_no_budget(tmp_path):
    rows = [{"environment": "small-server", "task": t, "cycle": n, "core_us": 10**9, "wall_us": 10**9, "synthetic": False,
             "concurrent_teams": 2} for n, t in enumerate("WCTWCT")]
    path = records.write_ndjson(tmp_path / "c.ndjson", rows)
    code, out, _err = cli("calibrate", "--deployment", "d", "--cycles", path)
    budget = json.loads(out)["budget"]
    assert code == 1 and budget["selected"] is False and "cluster-node/W" in budget["missing"]
    code, out, _err = cli("calibrate", "--deployment", "d", "--cycles", path, "--environment", "small-server=2")
    assert json.loads(out)["budget"]["selected"] is True
    code, out, _err = cli("calibrate", "--deployment", "d", "--cycles", path, "--environment", "small-server/gpt=1")
    assert json.loads(out)["budget"]["left_out"] == [f"small-server#{n}" for n in range(6)]
    for wrong in ("small-server=", "small-server=4", "a/", "=2"):
        assert cli("calibrate", "--deployment", "d", "--cycles", path, "--environment", wrong)[0] == 2


def test_a_text_file_that_is_not_utf_8_is_refused(bundle, tmp_path):
    (tmp_path / "task.txt").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "provider.yml").write_text("# none\n", encoding="utf-8")
    records.write_json(tmp_path / "m.json", records.make_manifest("run-1"))
    code, _out, err = cli("launch", "--bundle", bundle, "--out", tmp_path / "out", "--deployment", "local",
                          "--provider-patch", tmp_path / "provider.yml", "--task", tmp_path / "task.txt", "--manifest",
                          tmp_path / "m.json")
    assert code == 2 and err.startswith("refused: ") and not (tmp_path / "out").exists()


def test_a_cut_report_and_a_csv_without_its_start_are_refused(bundle, tmp_path):
    records.write_json(tmp_path / "cut.json", {"schema": "os-optics.trial.v1", "trial_id": "x"})
    code, _out, err = cli("calibrate", "--deployment", "d", "--trial", tmp_path / "cut.json")
    assert code == 2 and err.startswith("refused: ") and "Traceback" not in err
    rehearsal.rehearse(tmp_path / "trial", rounds=1, history_bytes=2000)
    (tmp_path / "gpu.csv").write_text("timestamp, index, memory.used [MiB], memory.total [MiB]\n", encoding="utf-8")
    code, _out, err = cli("report", tmp_path / "trial", "--out", tmp_path / "r.json", "--resources", tmp_path / "gpu.csv")
    assert code == 2 and "--csv-start-us" in err
    records.write_json(tmp_path / "extra.json", [{"team": "t1"}])
    code, _out, err = cli("report", tmp_path / "trial", "--out", tmp_path / "r.json", "--extra-evidence",
                          tmp_path / "extra.json")
    assert code == 2 and "one entry per team" in err
    for n, controls in enumerate((["arm_policy"], "enforced", [], "", False, 0)):
        code, _out, err = cli("report", tmp_path / "trial", "--out", tmp_path / "r.json", "--extra-evidence",
                              records.write_json(tmp_path / f"extra-{n}.json", {"t1": {"controls": controls}}))
        assert code == 2 and "controls is an object" in err
    nulls = records.write_json(tmp_path / "nulls.json", {"t1": dict.fromkeys(("controls", "withheld", "expect", "rounds"))})
    code, _out, err = cli("report", tmp_path / "trial", "--out", tmp_path / "r.json", "--extra-evidence", nulls)
    assert code == 0, err  # null adds nothing to the rehearsal's own evidence


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_signal_that_the_caller_ignores_stays_ignored():
    import signal
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        stop = threading.Event()
        with launcher._stoppable(stop):
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.05)
            assert not stop.is_set()
            os.kill(os.getpid(), signal.SIGTERM)
            assert stop.wait(5)
    finally:
        signal.signal(signal.SIGHUP, before)


def test_refused_input_has_its_own_exit_code(tmp_path):
    code, out, err = cli("rehearse", "--out", tmp_path, "--teams", "1")
    assert code == 2 and out == "" and err.startswith("refused: ")
    assert cli("rehearse", "--out", tmp_path / "x", "--teams", "4")[0] == 2
    assert cli("schedule")[0] == 0


@pytest.mark.parametrize("text, key", [
    ("[trial-script:t1.lead-1] Read.", ("t1", "lead-1")),
    ("Agent lead sent a message: [trial-script:t1.helper-1-2] Read.", ("t1", "helper-1-2")),
    ('1. d-1 "[trial-script:t1.lead-1] Read."', None),
    ("Current requirement\n[trial-script:t1.lead-1] Read.", None)])
def test_a_quoted_brief_does_not_start_its_script_again(text, key):
    found = mock_model.BRIEF.match(text)
    assert (found and found.groups()) == key
