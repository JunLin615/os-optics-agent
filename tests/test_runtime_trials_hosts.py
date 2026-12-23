"""tools/runtime_trials: the offline rehearsal and the launcher client, on Windows and Linux without a bundle."""
from __future__ import annotations

import json
import os
import subprocess
import sys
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
    with mock_model.TrialModel(capacity=1, first_output_s=0.05) as model:
        import threading
        jobs = [threading.Thread(target=rehearsal.request, args=(model.base_url, {"model": "m", "messages": [
            {"role": "user", "content": f"{n}"}]})) for n in range(3)]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        calls = records.check_calls(model.calls())
    from runtime_trials import measure
    seen = measure.summarize(calls)
    assert seen["overlap"]["peak_in_service"] == 1 and seen["queue"]["max_us"] >= 50_000
    assert {c["purpose"] for c in calls} == {"auxiliary"}


def test_the_rehearsal_client_refuses_any_other_address():
    with pytest.raises(TrialError, match="127.0.0.1"):
        rehearsal.request("http://192.0.2.1:1/v1", {})


# ------------------------------------------------------------------------------------------------- launcher client

@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "portable folder"
    (root / "app/launcher").mkdir(parents=True)
    (root / "app/composition").mkdir()
    (root / "app/launcher/oso_launcher.py").write_text("# stand-in\n", encoding="utf-8")
    (root / launcher.DRIVER).write_text("// a driver that reads no manifest\n", encoding="utf-8")
    (root / "build-info.json").write_text(json.dumps({"name": "stand-in", "version": "0", "agent_commit": None,
                                                      "computed": {"python_packages": {"os-optics": "0", "numpy": "1"}}}),
                                          encoding="utf-8")
    if sys.platform == "win32":
        (root / "launch.cmd").write_text(f'@"{sys.executable}" "{STAND_IN}" %*\n@exit /b %ERRORLEVEL%\n', encoding="utf-8")
    else:
        script = root / "launch.sh"
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STAND_IN}" "$@"\n', encoding="utf-8")
        script.chmod(0o755)
    return root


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
    assert document["synthetic"] is False and document["deployment"] == "local"
    assert document["teams"][0]["observation"]["first_stop"] == "other_return"
    assert document["teams"][0]["calls"]["attempts"] == 2
    code, out, _err = cli("calibrate", "--deployment", "local", "--trial", tmp_path / "report.json")
    assert code == 1 and json.loads(out)["tiers"]["tiers"][0]["status"] == "failed"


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
