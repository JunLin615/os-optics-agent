"""tools/oso_smoke.py's judgement of a start without the Viewer (the launcher's EMBED_ENDPOINT_UNPROTECTED fallback):
a FAIL unless the smoke itself finds the parent folder the launcher names unsafe by the Kit's rule, and its network
namespace modes."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_smoke  # noqa: E402

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder ownership")


def bare_smoke(tmp_path: Path, mode: str | None = None, owner_view: str | None = None) -> oso_smoke.Smoke:
    smoke = oso_smoke.Smoke.__new__(oso_smoke.Smoke)
    smoke.scratch = tmp_path / "scratch"
    smoke.scratch.mkdir(exist_ok=True)
    smoke.netns, smoke.netns_mode, smoke.netns_owner_view, smoke.offline = None, mode, owner_view, "auto"
    smoke.results = []
    smoke.launcher = tmp_path / "OSO (1)" / "launch.sh"
    return smoke


def workspace_below(parent: Path) -> Path:
    workspace = parent / "OS Optics 光学 smoke (1)" / "data" / "workspace"
    (workspace / ".os-optics").mkdir(parents=True)
    return workspace


@POSIX
def test_the_probe_finds_a_parent_folder_others_may_write_to(tmp_path):
    shared = tmp_path / "shared"
    workspace = workspace_below(shared)
    shared.chmod(0o777)
    found = bare_smoke(tmp_path).unsafe_ancestor(oso_smoke.workspace_descriptor_dir(workspace), offline=False)
    assert found["folder"] == shared.as_posix() and found["why"] == "is writable by other users"
    shared.chmod(0o1777)  # sticky, like /tmp
    assert bare_smoke(tmp_path).unsafe_ancestor(oso_smoke.workspace_descriptor_dir(workspace), offline=False) is None


@POSIX
@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() != 0, reason="chown to another user needs root")
def test_the_probe_finds_a_parent_folder_of_another_user(tmp_path):
    theirs = tmp_path / "theirs"
    workspace = workspace_below(theirs)
    os.chown(theirs, 54321, 54321)
    found = bare_smoke(tmp_path).unsafe_ancestor(oso_smoke.workspace_descriptor_dir(workspace), offline=False)
    assert found["folder"] == theirs.as_posix() and found["why"] == "belongs to another user"
    assert found["owner"] == 54321 and found["euid"] == 0


@POSIX
@pytest.mark.parametrize("mode", [0o777, 0o775, 0o1777, 0o755])
def test_the_probe_agrees_with_the_kit(tmp_path, mode):
    endpoint = pytest.importorskip("os_optics_kit.viewer.endpoint")
    parent = tmp_path / "parent"
    workspace = workspace_below(parent)
    parent.chmod(mode)
    folder = oso_smoke.workspace_descriptor_dir(workspace)
    folder.mkdir(mode=0o700)
    try:
        endpoint._check_ancestors(folder)
        kit = None
    except Exception as exc:  # noqa: BLE001 - the Kit's SnapshotError
        kit = str(exc)
    found = bare_smoke(tmp_path).unsafe_ancestor(folder, offline=False)
    if kit is None:
        assert found is None
    else:
        assert found and f"its ancestor {found['folder']} {found['why']}" in kit


def degraded(workspace: Path, folder: str | None, code="EMBED_ENDPOINT_UNPROTECTED") -> dict:
    return {"workspace": str(workspace), "viewer": {"disabled": code, "folder": folder,
                                                    "reason": f"the parent folder {folder} belongs to another user"}}


WARNING = "OS Optics: the 3D viewer is off for this session because ..."


@POSIX
def test_a_start_without_the_viewer_passes_only_when_the_smoke_finds_the_same_folder(tmp_path):
    shared = tmp_path / "shared"
    workspace = workspace_below(shared)
    shared.chmod(0o777)
    smoke = bare_smoke(tmp_path)
    problems, note = smoke._viewer_off(degraded(workspace, shared.as_posix()), WARNING, offline=False)
    assert problems == [] and note.startswith(f"the Viewer is off as intended: {shared.as_posix()} is writable")
    problems, note = smoke._viewer_off(degraded(workspace, "/somewhere/else"), WARNING, offline=False)
    assert note is None and "the first unsafe parent folder at " + shared.as_posix() in problems[0]
    problems, _ = smoke._viewer_off(degraded(workspace, shared.as_posix()), "", offline=False)
    assert problems == ["the launcher started without the Viewer but printed no warning"]
    problems, _ = smoke._viewer_off(degraded(workspace, shared.as_posix(), code="EMBED_BIND_FAILED"), WARNING,
                                    offline=False)
    assert "for 'EMBED_BIND_FAILED'" in problems[0]


@POSIX
def test_a_start_without_the_viewer_in_a_private_folder_is_a_failure(tmp_path):
    workspace = workspace_below(tmp_path / "private")
    problems, note = bare_smoke(tmp_path)._viewer_off(degraded(workspace, "/home"), WARNING, offline=False)
    assert note is None and "the smoke finds every parent folder private" in problems[0]


def test_on_windows_a_start_without_the_viewer_is_always_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(oso_smoke, "WINDOWS", True)
    problems, note = bare_smoke(tmp_path)._viewer_off(degraded(tmp_path, "C:/OSO"), WARNING, offline=False)
    assert note is None and problems


@POSIX
def test_the_note_explains_a_user_namespace(tmp_path, monkeypatch):
    smoke = bare_smoke(tmp_path, mode="userns", owner_view="remapped")
    monkeypatch.setattr(smoke, "unsafe_ancestor", lambda folder, offline: {"folder": "/", "why": "belongs to another "
                        "user", "owner": 65534, "euid": 0})
    problems, note = smoke._viewer_off(degraded(tmp_path, "/"), WARNING, offline=True)
    assert problems == [] and "--sudo-netns" in note


def test_the_launch_run_reports_a_degraded_start(tmp_path, monkeypatch):
    smoke = bare_smoke(tmp_path)
    ready = degraded(tmp_path, "/home") | {"origin": "http://127.0.0.1:41000",
                                           "workbench_http": {"status": 200, "title": "OS Optics"}}
    monkeypatch.setattr(smoke, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, "OSO_READY " + json.dumps(ready) + "\n", WARNING + "\n"))
    monkeypatch.setattr(smoke, "unsafe_ancestor", lambda folder, offline: None)
    run = smoke._launch_once(smoke.env(), offline=False, proxy=None)
    assert run["viewer_off"] and len(run["problems"]) == 1 and "every parent folder private" in run["problems"][0]
    monkeypatch.setattr(smoke, "unsafe_ancestor", lambda folder, offline: {"folder": "/home", "why": "belongs to "
                        "another user", "owner": 0, "euid": 1001})
    run = smoke._launch_once(smoke.env(), offline=False, proxy=None)
    assert run["problems"] == [] and run["notes"][0].startswith("proxied: the Viewer is off as intended: /home")


def test_the_sudo_namespace_carries_the_environment_as_an_argument(tmp_path):
    smoke = bare_smoke(tmp_path, mode="sudo")
    smoke.netns = ["sudo", "-n", "unshare", "-n", "--", sys.executable, "-I", "-c", oso_smoke.LOOPBACK_UP_AS,
                   "1001", "1001", "1001,4"]
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/光学 home"}
    argv = smoke.offline_argv(["/opt/OSO (1)/launch.sh", "--check"], env)
    assert argv[:12] == smoke.netns and argv[13:] == ["/opt/OSO (1)/launch.sh", "--check"]
    assert json.loads(base64.b64decode(argv[12])) == env
    # sys.argv of the helper: uid, gid, groups, environment, program...
    assert "os.setuid(uid)" in oso_smoke.LOOPBACK_UP_AS and "os.execvpe(sys.argv[5], sys.argv[5:], env)" in \
        oso_smoke.LOOPBACK_UP_AS
    smoke.netns_mode = "userns"
    assert smoke.offline_argv(["x"], env) == smoke.netns + ["x"]
