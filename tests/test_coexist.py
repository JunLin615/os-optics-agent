"""tools/oso_coexist.py, the coexistence check with a separate DSH of the user's own (#1 VM 6, #15 acceptance 1): its
file snapshots and their diff, the credential search, the recording stub model and its judgement, and where the
distribution workflow runs it (plan's coexist matrix, a dev run's targets, a rerun on an earlier run's bundles)."""
from __future__ import annotations

import copy
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_coexist  # noqa: E402

LOCK = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))
HOSTS = json.loads((REPO / ".github" / "distribution-hosts.json").read_text(encoding="utf-8"))
WORKFLOW = REPO / ".github" / "workflows" / "distribution.yml"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------------- snapshots

def test_an_unchanged_tree_has_no_differences(tmp_path):
    write(tmp_path / ".dsh" / "skills" / "mine" / "SKILL.md", "---\nname: mine\n---\n")
    write(tmp_path / ".dsh" / ".env", "KEY=value\n")
    before = oso_coexist.tree_snapshot(tmp_path)
    assert set(before) == {".dsh", ".dsh/.env", ".dsh/skills", ".dsh/skills/mine", ".dsh/skills/mine/SKILL.md"}
    assert oso_coexist.changed_paths(oso_coexist.diff_snapshots(before, oso_coexist.tree_snapshot(tmp_path))) == []


def test_added_removed_changed_and_touched_files_are_told_apart(tmp_path):
    env = write(tmp_path / ".dsh" / ".env", "KEY=value\n")
    config = write(tmp_path / ".dsh" / "profiles" / "web" / "cordis.patch.yml", "- id: a\n")
    gone = write(tmp_path / ".agents" / "skills" / "old.md", "old\n")
    before = oso_coexist.tree_snapshot(tmp_path)
    config.write_text("- id: b\n", encoding="utf-8")  # same size, other content
    os.utime(env, ns=(env.stat().st_atime_ns, env.stat().st_mtime_ns + 5_000_000_000))  # only its time
    gone.unlink()
    write(tmp_path / ".dsh" / "new.json", "{}")
    diff = oso_coexist.diff_snapshots(before, oso_coexist.tree_snapshot(tmp_path))
    assert diff == {"added": [".dsh/new.json"], "removed": [".agents/skills/old.md"],
                    "changed": [".dsh/profiles/web/cordis.patch.yml"], "touched": [".dsh/.env"]}
    ignored = oso_coexist.diff_snapshots(before, oso_coexist.tree_snapshot(tmp_path), ignore={".dsh/.env"})
    assert ignored["touched"] == []


def test_what_the_idle_standalone_changes_is_reported_not_dropped(tmp_path):
    """os-optics-agent#118: a path of the standalone's own churn that changes again while OS Optics runs is reported
    (``churn``), not failed and not left out; any other change in its trees fails, the rest of the home is listed."""
    log = write(tmp_path / "home" / ".dsh" / "logs" / "web.log", "a\n")
    env = write(tmp_path / "home" / ".dsh" / ".env", "KEY=value\n")
    other = write(tmp_path / "home" / ".cache" / "x", "1\n")
    baseline = oso_coexist.tree_snapshot(tmp_path)
    log.write_text("a\nb\n", encoding="utf-8")
    env.write_text("KEY=other\n", encoding="utf-8")
    other.write_text("22\n", encoding="utf-8")
    parts = oso_coexist.standalone_changes(baseline, oso_coexist.tree_snapshot(tmp_path),
                                           churn={"home/.dsh/logs/web.log"}, trees=("home/.dsh", "install"))
    assert oso_coexist.changed_paths(parts["strict"]) == ["home/.dsh/.env"]
    assert oso_coexist.changed_paths(parts["churn"]) == ["home/.dsh/logs/web.log"]
    assert oso_coexist.changed_paths(parts["others"]) == ["home/.cache/x"]


def test_the_workflow_says_the_coexistence_import_is_of_the_same_version():
    job = WORKFLOW.read_text(encoding="utf-8").split("\n  coexistence:\n", 1)[1].split("\n    name:", 1)[0]
    assert "upgraded into a second folder" not in job
    assert "same version" in job and "tools/oso_upgrade.py" in job


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and symbolic links")
def test_a_mode_change_is_a_change_and_links_are_never_followed(tmp_path):
    secret = write(tmp_path / "home" / ".dsh" / ".credentials.yaml", "version: 1\n")
    outside = write(tmp_path / "elsewhere" / "big.txt", "x")
    (tmp_path / "home" / "link").symlink_to(outside.parent, target_is_directory=True)
    before = oso_coexist.tree_snapshot(tmp_path / "home")
    assert before["link"] == ("link", str(outside.parent))
    assert not any(rel.startswith("link/") for rel in before)
    os.chmod(secret, 0o644 if (secret.stat().st_mode & 0o077) == 0 else 0o600)
    diff = oso_coexist.diff_snapshots(before, oso_coexist.tree_snapshot(tmp_path / "home"))
    assert diff["changed"] == [".dsh/.credentials.yaml"]


def test_split_by_prefix_keeps_whole_folders(tmp_path):
    snap = {"home/.dsh": ("dir", None), "home/.dsh/.env": ("file",), "home/.dshx": ("dir", None),
            "home/.cache/x": ("file",), "install/lib": ("dir", None)}
    inside, other = oso_coexist.split_by_prefix(snap, ("home/.dsh", "install"))
    assert set(inside) == {"home/.dsh", "home/.dsh/.env", "install/lib"}
    assert set(other) == {"home/.dshx", "home/.cache/x"}


# ------------------------------------------------------------------------------------------------- credentials

def test_the_secret_is_found_in_every_text_form_and_across_chunks(tmp_path):
    key = "sk-coexist-standalone-0123456789abcdef"
    write(tmp_path / "logs" / "plain.log", f"started\nAuthorization: Bearer {key}\n")
    (tmp_path / "logs" / "wide.log").write_bytes(f"x {key} y".encode("utf-16-le"))
    (tmp_path / "logs" / "boundary.bin").write_bytes(b"a" * 10 + key.encode() + b"b" * 10)
    write(tmp_path / "logs" / "clean.log", "nothing here sk-coexist-standalone-01234\n")
    hits = oso_coexist.find_secret([tmp_path / "logs"], key, chunk=16)
    assert sorted(Path(h).name for h in hits) == ["boundary.bin", "plain.log", "wide.log"]
    assert oso_coexist.find_secret([tmp_path / "logs" / "clean.log", tmp_path / "missing"], key) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_the_search_does_not_follow_links_out_of_the_folder(tmp_path):
    key = "sk-coexist-linked"
    write(tmp_path / "outside" / "file.txt", key)
    (tmp_path / "scope").mkdir()
    (tmp_path / "scope" / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
    assert oso_coexist.find_secret([tmp_path / "scope"], key) == []


# ------------------------------------------------------------------------------------------------- stub model

def post(model: oso_coexist.RecordingModel, body: dict, key: str) -> str:
    request = urllib.request.Request(model.base_url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=10) as response:
        return response.read().decode()


def test_the_recording_model_answers_and_records_each_request():
    model = oso_coexist.RecordingModel("test")
    try:
        mark = model.mark()
        title = post(model, {"messages": [{"role": "user", "content": "title"}]}, "k1")
        agent = post(model, {"tools": [{"type": "function", "function": {"name": "skill"}}],
                             "messages": [{"role": "user", "content": "catalog: my-skill marker-1"}]}, "k1")
        assert "data: [DONE]" in title and oso_coexist.FINAL_TEXT in agent
        requests = model.since(mark)
        assert [r["agent"] for r in requests] == [False, True] and {r["key"] for r in requests} == {"k1"}
        problems, evidence = oso_coexist.request_problems(
            requests, who="standalone", key="k1", present={"its skill": "marker-1"},
            absent={"the other skill": "marker-2"}, foreign_keys={"the other's": "k2"})
        assert problems == [] and evidence["own_key"] and evidence["present"] == {"its skill": True}
        assert "k1" not in json.dumps(evidence)  # evidence never holds a key
    finally:
        model.close()


def test_the_judgement_names_a_foreign_key_a_foreign_skill_and_a_missing_one():
    requests = [{"path": "/v1/chat/completions", "agent": True, "key": "k2", "text": "marker-2 and k2"}]
    problems, evidence = oso_coexist.request_problems(
        requests, who="OS Optics", key="k1", present={"its skill": "marker-1"},
        absent={"the standalone skill": "marker-2"}, foreign_keys={"the standalone's": "k2"})
    assert len(problems) == 4 and not evidence["own_key"]
    assert any("lacks its skill" in p for p in problems) and any("standalone skill" in p for p in problems)
    assert any("carries the standalone's key" in p for p in problems)
    assert oso_coexist.request_problems([], who="x", key="k", present={}, absent={}, foreign_keys={})[0] == [
        "x: no agent request reached its stub model (0 requests)"]


def test_the_report_never_holds_a_key_form():
    for key in ("sk-coexist-oso-abc", "sk-ü"):
        assert all(isinstance(f, bytes) and f for f in oso_coexist.secret_forms(key))
    assert oso_coexist.secret_forms("sk-ü")[3] == b"sk-\\u00fc"


def test_the_lock_is_read_from_either_archive_kind(tmp_path):
    doc = json.dumps({"dsh": {"npm": "@deepseek-ai/dsh", "version": "9.9.9"}}).encode()
    with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tf:
        info = tarfile.TarInfo("OSO-x/versions.lock.json")
        info.size = len(doc)
        tf.addfile(info, io.BytesIO(doc))
        info = tarfile.TarInfo("OSO-x/app/versions.lock.json")
        info.size = 2
        tf.addfile(info, io.BytesIO(b"{}"))
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as zf:
        zf.writestr("OSO-x/app/versions.lock.json", "{}")
        zf.writestr("OSO-x/versions.lock.json", doc)
    for name in ("a.tar.gz", "a.zip"):
        assert oso_coexist.archive_lock(tmp_path / name)["dsh"]["version"] == "9.9.9"


def test_a_command_line_names_a_folder(tmp_path):
    bundle = tmp_path / "OS Optics 光学 (1)" / "OSO-x"
    line = f"{bundle / 'runtime' / 'node' / 'bin' / 'node'} {bundle / 'app' / 'bin.js'} --profile web"
    assert oso_coexist.mentions_folder(line, bundle)
    assert not oso_coexist.mentions_folder(line, tmp_path / "sdsh")
    assert not oso_coexist.mentions_folder(None, bundle)


# ------------------------------------------------------------------------------------------------- the workflow

def test_the_plan_has_a_coexist_matrix_on_linux_windows_and_apple_silicon():
    planned = oso_bundle.plan(LOCK, HOSTS)
    assert {e["target"] for e in planned["coexist"]} == {"linux-x64", "win-x64", "darwin-arm64"}
    # macOS coexistence runs where the macOS smoke test runs
    assert HOSTS["platforms"]["darwin-arm64"]["coexist"]["runner"] in {
        h["runner"] for h in HOSTS["platforms"]["darwin-arm64"]["smoke"]}
    assert all(e["runner"] and "note" not in e for e in planned["coexist"])
    assert planned["node"] == LOCK["node"]["version"]


def test_the_standalone_workspaces_are_searched_and_its_model_is_watched_between_its_tasks(tmp_path):
    text = (REPO / "tools" / "oso_coexist.py").read_text(encoding="utf-8")
    assert "*self.oso_workspaces()" in text and "self.stub_standalone.since(between)" in text
    check = oso_coexist.Coexist.__new__(oso_coexist.Coexist)
    check.work = tmp_path
    for name in ("oso-start workspace", "oso task workspace", "home", "a"):
        (tmp_path / name).mkdir()
    assert [p.name for p in check.oso_workspaces()] == ["oso task workspace", "oso-start workspace"]


def test_targets_keep_only_those_platforms_in_a_dev_run():
    targets = oso_bundle.parse_targets("linux-x64, win-x64", LOCK, dev=True)
    planned = oso_bundle.plan(LOCK, HOSTS, dev=True, targets=targets)
    for key in ("build", "smoke", "gui", "coexist", "desktop"):
        assert {e["target"] for e in planned[key]} <= {"linux-x64", "win-x64"}, key
    assert {e["target"] for e in planned["build"]} == {"linux-x64", "win-x64"}
    assert len(planned["smoke"]) == 3  # both Linux smoke hosts stay
    only_linux = oso_bundle.plan(LOCK, HOSTS, dev=True, targets=["linux-x64"])
    assert only_linux["desktop"] == [] and [e["target"] for e in only_linux["build"]] == ["linux-x64"]
    assert oso_bundle.parse_targets("", LOCK, dev=False) is None
    assert oso_bundle.parse_targets("all", LOCK, dev=True) is None


@pytest.mark.parametrize("text, dev, message", [
    ("linux-x64", False, "only a dev run"),
    ("linux-arm64", True, "is not a platform of release.portable"),
    ("win-x64,win-x64", True, "named twice"),
])
def test_targets_are_refused_outside_a_dev_run_or_outside_the_selection(text, dev, message):
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.parse_targets(text, LOCK, dev=dev)


def test_a_release_plan_never_drops_a_platform():
    with pytest.raises(oso_bundle.BuildError, match="only a dev run"):
        oso_bundle.plan(LOCK, HOSTS, dev=False, targets=["linux-x64"])
    assert oso_bundle.main(["plan", "--targets", "linux-x64"]) != 0


def test_the_workflow_runs_the_check_and_can_rerun_only_it():
    from test_bundle_ci import workflow_jobs  # noqa: PLC0415 - the workflow tests' own reader
    text = WORKFLOW.read_text(encoding="utf-8")
    inputs = text.split("workflow_dispatch:", 1)[1].split("\npermissions:", 1)[0]
    for name in ("coexistence_bundles_from_run", "targets"):
        assert re.search(rf"(?m)^      {name}:$", inputs), name
    jobs = workflow_jobs(WORKFLOW)
    job = jobs["coexistence"]
    assert re.search(r"(?m)^    needs: \[plan, build\]$", job)
    assert re.search(r"(?m)^    if: .*inputs\.coexistence_bundles_from_run", job)
    permissions = job.split("    permissions:", 1)[1].split("    strategy:", 1)[0]
    assert "write" not in permissions  # it never writes to the repository
    assert "tools/oso_coexist.py" in job and "needs.plan.outputs.node" in job
    for uses in re.findall(r"uses: (\S+)", job):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", uses), uses
    # a rerun of only this check skips the lock check (and with it every build, smoke test, desktop app and draft)
    assert re.search(r"(?m)^    if: .*!inputs\.coexistence_bundles_from_run", jobs["lock"])
    assert "coexistence_bundles_from_run" not in jobs["draft-release"]
    planned = oso_bundle.plan(LOCK, HOSTS)
    for key in re.findall(r"steps\.plan\.outputs\.([a-z_]+)", jobs["plan"]):
        assert key in planned
    assert '--targets "$TARGETS"' in jobs["plan"]


def test_the_hosts_file_names_a_coexist_host_for_selected_platforms_only():
    hosts = copy.deepcopy(HOSTS)
    for target, host in hosts["platforms"].items():
        if host.get("coexist"):
            assert target in LOCK["release"]["portable"]
            assert host["coexist"]["runner"]
