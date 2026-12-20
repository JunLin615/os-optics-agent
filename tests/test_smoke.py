"""tools/oso_smoke.py's judgement of a start without the Viewer (the launcher's EMBED_ENDPOINT_UNPROTECTED fallback):
a FAIL unless the smoke itself finds the parent folder the launcher names unsafe by the Kit's rule (always a FAIL with
--require-viewer), and its network namespace modes (the sudo namespace never falls back to a user namespace)."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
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
    smoke.netns_error, smoke.sudo_netns, smoke.require_viewer = None, False, False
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


@POSIX
@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() != 0, reason="chgrp to a shared group needs root")
def test_the_probe_agrees_with_the_kit_on_a_group_that_is_not_private(tmp_path):
    """A parent folder writable by its group, where that group is shared (not its owner's private group)."""
    import grp  # POSIX only

    endpoint = pytest.importorskip("os_optics_kit.viewer.endpoint")
    shared = next((g for g in grp.getgrall() if g.gr_gid != 0 and g.gr_name not in ("root",)), None)
    if shared is None:
        pytest.skip("no group other than root")
    parent = tmp_path / "parent"
    workspace = workspace_below(parent)
    os.chown(parent, 0, shared.gr_gid)
    parent.chmod(0o775)
    folder = oso_smoke.workspace_descriptor_dir(workspace)
    folder.mkdir(mode=0o700)
    with pytest.raises(Exception) as kit:  # noqa: PT011 - the Kit's SnapshotError
        endpoint._check_ancestors(folder)
    found = bare_smoke(tmp_path).unsafe_ancestor(folder, offline=False)
    assert found and found["folder"] == parent.as_posix() and found["why"] == "is writable by its group"
    assert f"its ancestor {found['folder']} {found['why']}" in str(kit.value)


def degraded(workspace: Path, folder: str | None, code="EMBED_ENDPOINT_UNPROTECTED") -> dict:
    return {"workspace": str(workspace), "viewer": {"disabled": code, "folder": folder,
                                                    "reason": f"the parent folder {folder} belongs to another user"},
            "workbench_workspace": {"registered": True, "created": False, "id": "ws-1", "path": str(workspace)}}


def opened(workspace: Path, **change) -> dict:
    return {"workspace": str(workspace),
            "workbench_workspace": {"registered": True, "created": True, "id": "ws-1", "path": str(workspace)} | change}


def test_a_start_passes_only_when_the_workbench_got_the_launchers_workspace(tmp_path):
    smoke = bare_smoke(tmp_path)
    assert smoke._workspace_opened(opened(tmp_path)) == []
    assert smoke._workspace_opened(opened(tmp_path, created=False)) == []  # a later start: the same Workspace
    missing = smoke._workspace_opened({"workspace": str(tmp_path)})
    assert missing and missing[0].startswith(f"the workbench did not get the workspace {tmp_path}")
    refused = smoke._workspace_opened({"workspace": str(tmp_path), "workbench_workspace": {
        "registered": False, "error": "the workbench refused the API sign-in (HTTP 401)"}})
    assert refused and "refused the API sign-in (HTTP 401)" in refused[0]
    other = bare_smoke(tmp_path)._workspace_opened(opened(tmp_path, path=str(tmp_path / "elsewhere")))
    assert other and "not the workspace" in other[0]


def test_a_later_start_must_not_register_the_workspace_again(tmp_path):
    smoke = bare_smoke(tmp_path)
    assert smoke._workspace_opened(opened(tmp_path)) == []
    again = smoke._workspace_opened(opened(tmp_path, id="ws-2"))
    assert any("registered again by a later start" in p for p in again)
    assert any("changed its workbench id: ws-1 -> ws-2" in p for p in again)


def test_the_launch_run_fails_a_start_that_left_the_workbench_without_its_workspace(tmp_path, monkeypatch):
    smoke = bare_smoke(tmp_path)
    ready = degraded(tmp_path, "/home") | {"origin": "http://127.0.0.1:41000",
                                           "workbench_http": {"status": 200, "title": "OS Optics"},
                                           "workbench_workspace": {"registered": False, "error": "no answer"}}
    monkeypatch.setattr(smoke, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, "OSO_READY " + json.dumps(ready) + "\n", WARNING + "\n"))
    monkeypatch.setattr(smoke, "unsafe_ancestor", lambda folder, offline: {"folder": "/home", "why": "belongs to "
                        "another user", "owner": 0, "euid": 1001})
    run = smoke._launch_once(smoke.env(), offline=False, proxy=None)
    assert run["problems"] == [f"proxied: the workbench did not get the workspace {tmp_path}: no answer"]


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


def test_require_viewer_fails_every_start_without_the_viewer(tmp_path, monkeypatch):
    smoke = bare_smoke(tmp_path)
    smoke.require_viewer = True
    ready = degraded(tmp_path, "/home") | {"origin": "http://127.0.0.1:41000",
                                           "workbench_http": {"status": 200, "title": "OS Optics"}}
    monkeypatch.setattr(smoke, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, "OSO_READY " + json.dumps(ready) + "\n", WARNING + "\n"))
    monkeypatch.setattr(smoke, "unsafe_ancestor", lambda folder, offline: {"folder": "/home", "why": "belongs to "
                        "another user", "owner": 0, "euid": 1001})
    run = smoke._launch_once(smoke.env(), offline=False, proxy=None)
    assert run["notes"] == [] and len(run["problems"]) == 1
    assert run["problems"][0].startswith("proxied: --require-viewer: the launcher started without the Viewer "
                                         "(EMBED_ENDPOINT_UNPROTECTED: the Viewer is off as intended: /home")


def sudo_smoke(tmp_path: Path) -> oso_smoke.Smoke:
    smoke = bare_smoke(tmp_path, mode="sudo")
    smoke.netns = ["sudo", "-n", "unshare", "-n", "--", sys.executable, "-I", "-c", oso_smoke.LOOPBACK_UP_AS,
                   "1001", "1001", "1001,4", "0022"]
    return smoke


@POSIX
def test_the_sudo_namespace_carries_the_environment_in_a_private_file(tmp_path):
    smoke = sudo_smoke(tmp_path)
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/光学 home"}
    with smoke.offline_command(["/opt/OSO (1)/launch.sh", "--check"], env) as argv:
        assert argv[:13] == smoke.netns and argv[14:] == ["/opt/OSO (1)/launch.sh", "--check"]
        env_file = Path(argv[13])
        assert env_file.parent == smoke.scratch and stat.S_IMODE(env_file.stat().st_mode) == 0o600
        assert json.loads(env_file.read_text(encoding="utf-8")) == env
        assert all(env["HOME"] not in a for a in argv)  # nothing of the environment on the command line
    assert not env_file.exists()
    # sys.argv of the helper: uid, gid, groups, umask, environment file, program...
    for line in ("os.setuid(uid)", "os.umask(int(sys.argv[4], 8))", "os.unlink(sys.argv[5])",
                 "os.execvpe(sys.argv[6], sys.argv[6:], env)"):
        assert line in oso_smoke.LOOPBACK_UP_AS
    smoke.netns_mode = "userns"
    with smoke.offline_command(["x"], env) as argv:
        assert argv == smoke.netns + ["x"]


class NotRoot:
    """The os module as a user who is not root sees it (only for oso_smoke's own name ``os``)."""

    def __getattr__(self, name):
        return getattr(os, name)

    @staticmethod
    def geteuid():
        return 1001


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux network namespaces")
@pytest.mark.parametrize("installed, stderr", [(("unshare", "sudo"), "sudo: a password is required"),
                                               (("unshare",), None)])
def test_sudo_netns_never_falls_back_to_a_user_namespace(tmp_path, monkeypatch, capsys, installed, stderr):
    smoke = bare_smoke(tmp_path)
    smoke.sudo_netns = True
    tried = []

    def fake_group_run(argv, **kwargs):
        tried.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", stderr)

    def fake_run(argv, **kwargs):
        tried.append(argv)
        return subprocess.CompletedProcess(argv, 0, '{"ok": true, "uid": 1001, "root_owner": 65534}\n', "")

    monkeypatch.setattr(oso_smoke, "os", NotRoot())
    monkeypatch.setattr(oso_smoke, "shutil", types.SimpleNamespace(
        which=lambda name: f"/usr/bin/{name}" if name in installed else None))
    monkeypatch.setattr(oso_smoke, "run_process_group", fake_group_run)
    monkeypatch.setattr(oso_smoke.subprocess, "run", fake_run)  # a user namespace probe would succeed
    assert smoke._netns_prefix() is None
    assert smoke.netns is None and smoke.netns_mode is None
    assert all(argv[0] == "sudo" for argv in tried) and len(tried) == (1 if stderr else 0)
    assert "no fallback to a user namespace" in smoke.netns_error
    assert (stderr or "sudo is not installed") in smoke.netns_error
    assert smoke.netns_error in capsys.readouterr().out
    smoke.check_launch()
    assert smoke.results[-1]["check"] == "launch" and smoke.results[-1]["status"] == "FAIL"
    assert smoke.results[-1]["detail"] == smoke.netns_error


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux network namespaces")
def test_without_sudo_netns_a_user_may_use_a_user_namespace(tmp_path, monkeypatch):
    smoke = bare_smoke(tmp_path)
    monkeypatch.setattr(oso_smoke, "os", NotRoot())
    monkeypatch.setattr(oso_smoke, "shutil", types.SimpleNamespace(which=lambda name: f"/usr/bin/{name}"))
    monkeypatch.setattr(oso_smoke.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(
        argv, 0, '{"ok": true, "uid": 0, "root_owner": 65534}\n', ""))
    assert smoke._netns_prefix()[:2] == ["unshare", "-rn"]
    assert smoke.netns_mode == "userns" and smoke.netns_owner_view == "remapped" and smoke.netns_error is None


def _alive(pid: int) -> bool:
    """A running process (a zombie no reaper has collected counts as gone)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):  # gone between open and read: ProcessLookupError
        return False
    return state not in ("Z", "X")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_timeout_stops_the_whole_process_group(tmp_path):
    """sudo forks its program: the timeout must reach the program too, even one that ignores SIGTERM."""
    child = ("import signal, sys, subprocess, time\n"
             "g = subprocess.Popen([sys.executable, '-c', 'import signal, time; "
             "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)'])\n"
             "print(g.pid, flush=True)\n"
             "time.sleep(120)\n")
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        oso_smoke.run_process_group([sys.executable, "-c", child], env=None, cwd=str(tmp_path), timeout=2)
    grandchild = int(caught.value.output.split()[0])
    assert time.monotonic() - started < 30
    deadline = time.monotonic() + 5
    while _alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(grandchild)
    done = oso_smoke.run_process_group([sys.executable, "-c", "print('ok')"], env=None, cwd=str(tmp_path), timeout=30)
    assert done.returncode == 0 and done.stdout == "ok\n"


@pytest.mark.skipif(not sys.platform.startswith("linux") or os.geteuid() != 0 or not shutil.which("unshare"),
                    reason="a network namespace made as root (unshare -n)")
def test_loopback_up_as_runs_the_program_as_the_user_with_its_umask_and_environment(tmp_path):
    """LOOPBACK_UP_AS for real, under unshare -n as root: loopback up, no other network, then uid/gid/groups 65534,
    the umask passed, exactly the environment from the file, and the file deleted before the program starts."""
    probe = ("import json, os, socket, sys\n"
             "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
             "socket.create_connection(s.getsockname(), timeout=5).close()\n"
             "try:\n"
             "    socket.create_connection(('192.0.2.1', 9), timeout=3); outside = 'reached'\n"
             "except OSError as exc:\n"
             "    outside = type(exc).__name__\n"
             "m = os.umask(0); os.umask(m)\n"
             "print(json.dumps({'uid': os.getuid(), 'euid': os.geteuid(), 'gid': os.getgid(), "
             "'groups': os.getgroups(), 'umask': m, 'env': dict(os.environ), 'outside': outside, "
             "'env_file_left': os.path.exists(sys.argv[1])}))\n")
    env = {"PATH": "/usr/bin:/bin", "OSO_SMOKE_X": "光学 (1)"}
    with tempfile.TemporaryDirectory(prefix="oso-netns-test-", dir="/tmp") as private:
        os.chown(private, 65534, 65534)  # the user reads and deletes the environment file here
        os.chmod(private, 0o700)
        smoke = bare_smoke(tmp_path, mode="sudo")
        smoke.scratch = Path(private)
        smoke.netns = ["unshare", "-n", "--", sys.executable, "-I", "-c", oso_smoke.LOOPBACK_UP_AS,
                       "65534", "65534", "65534", "0027"]
        with smoke.offline_command(["/usr/bin/env", "python3", "-I", "-c", probe], env) as argv:
            env_file = argv[len(smoke.netns)]
            os.chown(env_file, 65534, 65534)  # made by root here; by the user itself in CI
            argv.append(env_file)
            out = subprocess.run(argv, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            assert out.returncode == 0, out.stderr
            doc = json.loads(out.stdout)
    assert (doc["uid"], doc["euid"], doc["gid"], doc["groups"]) == (65534, 65534, 65534, [65534])
    doc["env"].pop("LC_CTYPE", None)  # Python's own C locale coercion (PEP 538)
    assert doc["umask"] == 0o027 and doc["env"] == env and not doc["env_file_left"]
    assert doc["outside"] != "reached"


def test_the_environment_check_wants_the_official_skill_in_app_and_an_empty_user_skill_folder(tmp_path):
    """os-optics-agent#15: the launcher's child environment names app/skills as the bundled skill root, which holds
    the official skill, and data/agents/skills (the user's) ships empty."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("oso_launcher_smoke",
                                                  REPO / "packaging" / "launcher" / "oso_launcher.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    root = tmp_path / "OS Optics 光学 smoke (1)"
    (root / "app" / "skills" / "optical-design").mkdir(parents=True)
    (root / "app" / "skills" / "optical-design" / "SKILL.md").write_text("skill", encoding="utf-8")
    (root / "data" / "agents" / "skills").mkdir(parents=True)
    child = launcher.child_environment({"DSH_BUNDLED_SKILL_DIR": str(tmp_path / "other"), "PATH": "/usr/bin"},
                                       root=root, data=root / "data", os_name=sys.platform)
    assert oso_smoke.skill_layout_problems(root, child, "optical-design") == []
    (root / "data" / "agents" / "skills" / "optical-design").mkdir()
    problems = oso_smoke.skill_layout_problems(root, child | {"DSH_BUNDLED_SKILL_DIR": str(tmp_path / "other")},
                                               "optical-design")
    assert any("DSH_BUNDLED_SKILL_DIR" in p for p in problems)
    assert any("data/agents/skills is not empty" in p for p in problems)


def test_the_environment_check_follows_the_launchers_data_folder_contract(tmp_path):
    """The smoke test's environment check accepts exactly what the launcher's child_environment gives: OS Optics'
    own state in the data folder, HOME left to the user; and refuses a child that shares the runtime's homes."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("oso_launcher_env", REPO / "packaging" / "launcher" / "oso_launcher.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    root, home = tmp_path / "OSO", str(tmp_path / "user-home")
    data = root / "data"
    for windows in (False, True):
        inherited = {"PATH": "/usr/bin", "HOME": home, "USERPROFILE": home, "APPDATA": home, "LOCALAPPDATA": home}
        child = launcher.child_environment(inherited, root=root, data=data, os_name="win32" if windows else "linux")
        assert oso_smoke.data_folder_problems(child, data.resolve(), home, windows=windows) == [], windows
    shared = child | {"DSH_HOME": str(tmp_path / ".dsh")}
    assert any("DSH_HOME" in p for p in oso_smoke.data_folder_problems(shared, data.resolve(), home, windows=True))
    moved = launcher.child_environment({"HOME": home}, root=root, data=data, os_name="linux") | {"HOME": str(data)}
    assert any("HOME=" in p for p in oso_smoke.data_folder_problems(moved, data.resolve(), home, windows=False))
