"""The launcher's managed children: Viewer and workbench start, error, timeout and reuse paths, the Viewer instance
verification, and the installation check (os-optics-agent#1)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_children", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
LaunchError = oso_launcher.LaunchError


class FakeProc:
    def __init__(self, returncode=None):
        self.returncode = returncode
        self.pid = 4242

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


class FakeChild:
    """Stands in for ``Child``: ``wait_for`` runs the predicate over scripted stdout lines (None when they run out,
    as when the process exits) or raises STARTUP_TIMEOUT when ``timeout`` is set."""

    instances: list["FakeChild"] = []
    script: dict = {}

    def __init__(self, name, argv, *, env, cwd, log):
        self.name, self.argv = name, argv
        plan = FakeChild.script.get(name, {})
        self.lines = list(plan.get("lines", []))
        self.stderr = list(plan.get("stderr", []))
        self.timeout = plan.get("timeout", False)
        self.proc = FakeProc(plan.get("returncode"))
        self.stopped = 0
        FakeChild.instances.append(self)

    def wait_for(self, predicate, timeout):
        if self.timeout:
            raise LaunchError("STARTUP_TIMEOUT", f"{self.name} did not become ready within {timeout:.0f} s")
        for line in self.lines:
            value = predicate(line)
            if value is not None:
                return value
        return None

    def stop(self, grace=8.0):
        self.stopped += 1


@pytest.fixture()
def children(monkeypatch, tmp_path):
    FakeChild.instances, FakeChild.script = [], {}
    monkeypatch.setattr(oso_launcher, "Child", FakeChild)
    monkeypatch.setattr(oso_launcher, "viewer_target", lambda bundle, workspace, env: [str(workspace)])
    bundle = oso_launcher.Bundle(tmp_path)
    return bundle, FakeChild


ORIGIN = "http://127.0.0.1:41000"
INFO = {"url": "http://127.0.0.1:41001/", "port": 41001, "instance_id": "abc"}


# ------------------------------------------------------------------------------------------------- the Viewer

def test_a_started_viewer_is_verified_and_kept(children, monkeypatch, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": ["starting", json.dumps({"instance_id": "abc", "url": INFO["url"]})]}}
    monkeypatch.setattr(oso_launcher, "verify_viewer", lambda *a: dict(INFO))
    child, info = oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert child is fake.instances[0] and child.stopped == 0
    assert info == INFO | {"reused": False}
    argv = child.argv
    assert argv[argv.index("--port") + 1] == "0" and argv[argv.index("--parent-origin") + 1] == ORIGIN
    assert {"--live", "--embed", "--ensure", "--no-open"} <= set(argv)


def test_a_reused_viewer_is_verified_and_its_helper_stopped(children, monkeypatch, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"reused": True, "instance_id": "abc"})], "returncode": 0}}
    monkeypatch.setattr(oso_launcher, "verify_viewer", lambda *a: dict(INFO))
    child, info = oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert child is None and info["reused"] is True
    assert fake.instances[0].stopped == 1


def test_a_viewer_error_record_is_a_startup_error(children, tmp_path):
    bundle, fake = children
    error = {"error": {"code": "EMBED_BIND", "message": "cannot bind 127.0.0.1"}}
    fake.script = {"viewer": {"lines": [json.dumps(error)], "returncode": 2, "stderr": ["trace"]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "EMBED_BIND" and "IPv4 loopback" in str(caught.value)
    assert fake.instances[0].stopped == 1


def test_a_viewer_that_exits_reports_the_error_from_stderr(children, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [], "returncode": 1,
                              "stderr": [json.dumps({"error": {"code": "VIEW_INPUT", "message": "no project"}})]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "VIEW_INPUT"
    assert fake.instances[0].stopped == 1


def test_a_viewer_that_exits_silently(children, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": ["not json"], "returncode": 1}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "VIEWER_FAILED"


def test_a_viewer_timeout_stops_the_viewer(children, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"timeout": True}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "STARTUP_TIMEOUT"
    assert fake.instances[0].stopped == 1


def test_a_viewer_that_fails_verification_is_stopped(children, monkeypatch, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"instance_id": "abc"})]}}

    def reject(*args):
        raise LaunchError("VIEWER_IDENTITY", "failed the instance check")

    monkeypatch.setattr(oso_launcher, "verify_viewer", reject)
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "VIEWER_IDENTITY"
    assert fake.instances[0].stopped == 1


# ------------------------------------------------------------------------------------------------- the workbench

def test_the_workbench_url_is_read_and_checked(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": ["boot", "dsh web: http://127.0.0.1:41000/?token=t"]}}
    child, url = oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert url == "http://127.0.0.1:41000/?token=t" and child.stopped == 0
    argv = child.argv
    assert argv[argv.index("--host") + 1] == "127.0.0.1" and argv[argv.index("--port") + 1] == "41000"


def test_a_busy_workbench_port_is_reported(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": [], "returncode": 1, "stderr": ["Error: listen EADDRINUSE 127.0.0.1"]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert caught.value.code == "WORKBENCH_PORT_BUSY"
    assert fake.instances[0].stopped == 1


def test_a_workbench_on_another_origin_is_refused(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": ["dsh web: http://localhost:41000/?token=t"]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert caught.value.code == "WORKBENCH_ORIGIN"
    assert fake.instances[0].stopped == 1


def test_a_workbench_timeout_stops_the_workbench(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"timeout": True}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert caught.value.code == "STARTUP_TIMEOUT"
    assert fake.instances[0].stopped == 1


def test_a_real_child_that_never_becomes_ready_is_stopped(tmp_path):
    """STARTUP_TIMEOUT with a real process in its own session: the process is gone afterwards."""
    child = oso_launcher.Child("sleeper", [sys.executable, "-c", "import time; print('up', flush=True); time.sleep(60)"],
                               env=None, cwd=tmp_path, log=tmp_path / "logs" / "sleeper.log")
    started = time.monotonic()
    with pytest.raises(LaunchError) as caught:
        oso_launcher._wait_or_stop(child, lambda line: None, 1.0)
    assert caught.value.code == "STARTUP_TIMEOUT"
    assert child.proc.poll() is not None
    assert time.monotonic() - started < 30
    assert "[sleeper] up" in (tmp_path / "logs" / "sleeper.log").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------- verify_viewer

@pytest.fixture()
def endpoint(monkeypatch, tmp_path):
    """A stand-in for os_optics_kit.viewer.endpoint (the Kit instance-verification contract)."""
    state = {"descriptor": {"url": "http://127.0.0.1:41001/", "port": 41001, "origin": "http://127.0.0.1:41001",
                            "pid": 7, "instance_id": "abc", "kit_version": "0.7.0", "secret": "s",
                            "embed": {"parent_origins": [ORIGIN]}},
             "probe": True}
    module = types.SimpleNamespace(
        default_endpoint_file=lambda workspace: Path(workspace) / ".os-optics" / "run" / "viewer.json",
        read_descriptor=lambda path: state["descriptor"],
        canonical_port=lambda doc: doc.get("port") if str(doc.get("url", "")).startswith("http://127.0.0.1:") else None,
        probe=lambda doc: state["probe"])
    kit = types.ModuleType("os_optics_kit")
    viewer = types.ModuleType("os_optics_kit.viewer")
    viewer.endpoint = module
    kit.viewer = viewer
    monkeypatch.setitem(sys.modules, "os_optics_kit", kit)
    monkeypatch.setitem(sys.modules, "os_optics_kit.viewer", viewer)
    return state


def verify(tmp_path, record=None):
    bundle = oso_launcher.Bundle(tmp_path)
    return oso_launcher.verify_viewer(bundle, tmp_path, ORIGIN, record or {"instance_id": "abc"}, {})


def test_verify_viewer_accepts_the_canonical_descriptor(endpoint, tmp_path):
    info = verify(tmp_path)
    assert info["url"] == "http://127.0.0.1:41001/" and info["instance_id"] == "abc"
    assert "secret" not in info


@pytest.mark.parametrize("change, code, text", [
    (lambda s: s.__setitem__("descriptor", None), "VIEWER_DESCRIPTOR", "no valid private descriptor"),
    (lambda s: s["descriptor"].__setitem__("url", "http://localhost:41001/"), "VIEWER_DESCRIPTOR", "canonical"),
    (lambda s: s["descriptor"].__setitem__("url", "http://127.0.0.1:41001/x"), "VIEWER_DESCRIPTOR", "canonical"),
    (lambda s: s["descriptor"].__setitem__("embed", {"parent_origins": ["http://127.0.0.1:1"]}), "VIEWER_DESCRIPTOR",
     "does not admit"),
    (lambda s: s["descriptor"].__setitem__("instance_id", "other"), "VIEWER_DESCRIPTOR", "another instance"),
    (lambda s: s.__setitem__("probe", False), "VIEWER_IDENTITY", "instance check"),
])
def test_verify_viewer_rejections(endpoint, tmp_path, change, code, text):
    change(endpoint)
    with pytest.raises(LaunchError) as caught:
        verify(tmp_path)
    assert caught.value.code == code and text in str(caught.value)


# ------------------------------------------------------------------------------------------------- --check, pids

def make_installed(tmp_path: Path) -> Path:
    root = tmp_path / "OSO"
    files = {"app/launcher/oso_launcher.py": b"code", "data/dsh/profiles/web/node_modules/@os-optics/p/index.js": b"plugin",
             "data/dsh/profiles/web/node_modules/.modules.yaml": b"pnpm", "data/dsh/.env": b"KEY=1"}
    lines = []
    for rel, body in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(body)
        lines.append(f"{hashlib.sha256(body).hexdigest()}  {rel}\n")
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    return root


def run_check(root: Path, capsys, data: Path | None = None):
    code = oso_launcher.check(oso_launcher.Bundle(root, data))
    return code, json.loads(capsys.readouterr().out)


def test_check_verifies_the_installed_plugin_code_but_not_user_state(tmp_path, capsys):
    root = make_installed(tmp_path)
    code, doc = run_check(root, capsys)
    assert code == 0 and doc["checked"] == {"files": 1, "data_files": 1}
    (root / "data/dsh/.env").write_text("KEY=2")  # user settings change
    (root / "data/dsh/profiles/web/node_modules/.modules.yaml").write_text("pnpm state")  # pnpm bookkeeping
    assert run_check(root, capsys)[0] == 0
    (root / "data/dsh/profiles/web/node_modules/@os-optics/p/index.js").write_text("tampered")
    code, doc = run_check(root, capsys)
    assert code == 1 and doc["problems"] == ["changed: data/dsh/profiles/web/node_modules/@os-optics/p/index.js"]


def test_check_uses_the_data_directory_in_use(tmp_path, capsys):
    root = make_installed(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    code, doc = run_check(root, capsys, elsewhere)
    assert code == 1 and doc["problems"] == ["missing: data/dsh/profiles/web/node_modules/@os-optics/p/index.js"]


@pytest.mark.parametrize("text, pid, alive", [
    ('"python.exe","1234","Console","1","10,000 K"\r\n', 1234, True),
    ('"python.exe","11234","Console","1","1,234 K"\r\n', 1234, False),
    ('"node.exe","4321","Console","1","1,234 K"\r\n', 1234, False),
    ("INFO: No tasks are running which match the specified criteria.\r\n", 1234, False),
    ("", 1234, False),
])
def test_tasklist_pid_is_compared_exactly(text, pid, alive):
    assert oso_launcher.tasklist_has_pid(text, pid) is alive


def test_children_keep_pnpm_and_xdg_state_in_data():
    data = Path("/opt/OSO/data")
    env = oso_launcher.child_environment({"XDG_DATA_HOME": "/home/u/.local/share", "XDG_CONFIG_HOME": "/home/u/.config",
                                          "PATH": "/usr/bin"}, root=Path("/opt/OSO"), data=data, os_name="linux")
    for name, sub in (("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_CONFIG_HOME", "config"),
                      ("XDG_STATE_HOME", "state")):
        assert env[name] == str(data / "xdg" / sub)
    assert "LOCALAPPDATA" not in env
    win = oso_launcher.child_environment({"LocalAppData": r"C:\Users\u\AppData\Local", "Path": r"C:\Windows"},
                                         root=Path("/opt/OSO"), data=data, os_name="win32")
    assert win["LocalAppData"] == str(data / "localappdata")
    assert [k for k in win if k.upper() == "LOCALAPPDATA"] == ["LocalAppData"]


def test_every_private_folder_is_created(tmp_path):
    bundle = oso_launcher.Bundle(tmp_path)
    bundle.prepare_data()
    env = bundle.environment({"PATH": "/usr/bin"})
    for name in ("HOME", "TMPDIR", "DSH_HOME", "DSH_AGENTS_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
                 "XDG_STATE_HOME", "MPLCONFIGDIR"):
        assert Path(env[name]).is_dir(), name


def test_the_contract_paths_block_is_documented_as_not_applied():
    text = (REPO / "docs" / "install.md").read_text(encoding="utf-8")
    assert "home/.os-optics/runtime" in text and "not its `paths`" in text
    assert "not its ``paths``" in (LAUNCHER_DIR / "oso_launcher.py").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sessions")
def test_child_stop_ends_the_whole_session(tmp_path):
    script = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); " \
             "print('ready', flush=True); time.sleep(60)"
    child = oso_launcher.Child("tree", [sys.executable, "-c", script], env=None, cwd=tmp_path, log=tmp_path / "t.log")
    assert child.wait_for(lambda line: line if line == "ready" else None, 30) == "ready"
    child.stop(grace=5)
    for _ in range(50):  # the killed grandchild may linger as a zombie until its new parent reaps it
        out = subprocess.run(["ps", "-o", "stat=", "-g", str(child.proc.pid)], capture_output=True, text=True)
        if all(state.startswith("Z") for state in out.stdout.split()):
            break
        time.sleep(0.1)
    assert all(state.startswith("Z") for state in out.stdout.split()), out.stdout
