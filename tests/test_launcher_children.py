"""The launcher's managed children: Viewer and workbench start, error, timeout and reuse paths, the Viewer instance
verification, and the installation check (os-optics-agent#1)."""
from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import os
import importlib.util
import json
import re
import signal
import socket
import subprocess
import sys
import threading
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
    """``hangs``: a process that never exits by itself, so ``wait`` times out as subprocess.Popen.wait does."""

    def __init__(self, returncode=None, hangs=False):
        self.returncode = returncode
        self.hangs = hangs
        self.pid = 4242
        self.waits: list = []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.hangs:
            raise subprocess.TimeoutExpired(["fake"], timeout)
        return self.returncode


class FakeChild:
    """Stands in for ``Child``: ``wait_for`` runs the predicate over scripted stdout lines (None when they run out,
    as when the process exits) or raises STARTUP_TIMEOUT when ``timeout`` is set."""

    instances: list["FakeChild"] = []
    script: dict = {}

    def __init__(self, name, argv, *, env, cwd, log, idle=False):
        self.name, self.argv, self.idle = name, argv, idle
        plan = FakeChild.script.get(name, {})
        self.lines = list(plan.get("lines", []))
        self.stderr = list(plan.get("stderr", []))
        self.timeout = plan.get("timeout", False)
        self.proc = FakeProc(plan.get("returncode"), plan.get("hangs", False))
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


def test_the_viewer_and_the_workbench_are_recorded_for_the_next_start(children, monkeypatch, tmp_path):
    """The record lets the next start stop them when this launcher ends without its cleanup (stop_left_children)."""
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"instance_id": "abc"})]},
                   "workbench": {"lines": ["dsh web: http://127.0.0.1:41000/?token=t"]}}
    monkeypatch.setattr(oso_launcher, "verify_viewer", lambda *a: INFO | {"endpoint_file": "viewer.json"})
    monkeypatch.setattr(oso_launcher, "process_marker", lambda pid: f"start of {pid}")
    oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    record = bundle.data / "oso" / "run" / "child-4242.json"
    doc = json.loads(record.read_text(encoding="utf-8"))
    assert doc == {"name": "viewer", "pid": 4242, "process": "start of 4242", "launcher": oso_launcher.own_record(),
                   "instance_id": "abc", "endpoint_file": "viewer.json"}
    oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert json.loads(record.read_text(encoding="utf-8"))["name"] == "workbench"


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


def test_a_viewer_error_record_from_a_process_that_does_not_exit(children, tmp_path):
    """proc.wait times out: the Viewer is stopped and the startup error is still the one it reported."""
    bundle, fake = children
    error = {"error": {"code": "VIEW_INPUT", "message": "no project"}}
    fake.script = {"viewer": {"lines": [json.dumps(error)], "hangs": True}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "VIEW_INPUT"
    assert fake.instances[0].stopped >= 1 and fake.instances[0].proc.waits == [10]


def test_a_reuse_helper_that_does_not_exit_is_stopped(children, monkeypatch, tmp_path):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"reused": True, "instance_id": "abc"})], "hangs": True}}
    monkeypatch.setattr(oso_launcher, "verify_viewer", lambda *a: pytest.fail("a hung helper is not verified"))
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == "VIEWER_FAILED" and "did not exit" in str(caught.value)
    assert fake.instances[0].stopped >= 1 and fake.instances[0].proc.waits == [30]


def test_child_stop_survives_a_process_that_outlives_sigkill(tmp_path, monkeypatch):
    """The last wait after the kill may time out too (an uninterruptible process): stop() still returns."""
    child = oso_launcher.Child.__new__(oso_launcher.Child)
    child.proc = FakeProc(None, hangs=True)
    child.log = open(tmp_path / "x.log", "w")  # noqa: SIM115
    monkeypatch.setattr(oso_launcher.os, "killpg", lambda *a: None, raising=False)
    monkeypatch.setattr(oso_launcher.os, "kill", lambda *a: None)
    child.proc.send_signal = child.proc.kill = lambda *a: None
    child.stop(grace=0.1)
    assert child.proc.waits == [0.1, 5] and child.log.closed


@pytest.mark.parametrize("failure", [
    LaunchError("VIEWER_IDENTITY", "failed the instance check"), ImportError("no module os_optics_kit"),
    OSError(5, "Input/output error"), SystemExit(143)], ids=["identity", "kit", "disk", "stop signal"])
def test_a_viewer_that_fails_verification_is_stopped(children, monkeypatch, tmp_path, failure):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"instance_id": "abc"})]}}

    def reject(*args):
        raise failure

    monkeypatch.setattr(oso_launcher, "verify_viewer", reject)
    with pytest.raises(type(failure)) as caught:
        oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert caught.value is failure
    assert fake.instances[0].stopped == 1


# ------------------------------------------------------------------------------------------------- the workbench

def test_the_workbench_url_is_read_and_checked(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": ["boot", "dsh web: http://127.0.0.1:41000/?token=t"]}}
    child = oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False)
    assert child.stop_again_s == oso_launcher.WORKBENCH_STOP_AGAIN_S
    url = oso_launcher.workbench_url(child, 41000)
    assert url == "http://127.0.0.1:41000/?token=t" and child.stopped == 0
    assert child.stop_again_s is None  # ready: asked to stop once
    argv = child.argv
    assert argv[argv.index("--host") + 1] == "127.0.0.1" and argv[argv.index("--port") + 1] == "41000"


def test_a_busy_workbench_port_is_reported(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": [], "returncode": 1, "stderr": ["Error: listen EADDRINUSE 127.0.0.1"]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.workbench_url(oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False), 41000)
    assert caught.value.code == "WORKBENCH_PORT_BUSY"
    assert fake.instances[0].stopped == 1


def test_a_workbench_on_another_origin_is_refused(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"lines": ["dsh web: http://localhost:41000/?token=t"]}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.workbench_url(oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False), 41000)
    assert caught.value.code == "WORKBENCH_ORIGIN"
    assert fake.instances[0].stopped == 1


def test_a_workbench_timeout_stops_the_workbench(children, tmp_path):
    bundle, fake = children
    fake.script = {"workbench": {"timeout": True}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.workbench_url(oso_launcher.start_workbench(bundle, tmp_path, 41000, {}, lan_only=False), 41000)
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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends the process at the first request")
@pytest.mark.parametrize("again, asked, ends", [(0.3, 2, "itself"), (None, 1, "killed")])
def test_a_workbench_that_is_still_loading_is_asked_to_stop_twice(tmp_path, again, asked, ends):
    """The runtime that is still loading its plugins does not finish at the first SIGTERM and exits at the second."""
    # os.write: a print in a signal handler fails when the signal arrives during another print
    script = ("import os, signal, time\nasked = 0\n"
              "def stop(*_):\n"
              "    global asked\n"
              "    asked += 1\n"
              "    os.write(1, b'asked\\n')\n"
              "    if asked == 2: raise SystemExit(7)\n"
              "signal.signal(signal.SIGTERM, stop)\nprint('up', flush=True)\n"
              "while True: time.sleep(0.05)\n")
    child = oso_launcher.Child("workbench", [sys.executable, "-c", script], env=None, cwd=tmp_path,
                               log=tmp_path / "logs" / "workbench.log")
    assert child.wait_for(lambda line: line == "up" or None, 30)
    child.stop_again_s = again
    child.stop(1.5)
    assert child.proc.returncode == (7 if ends == "itself" else -signal.SIGKILL)
    assert (tmp_path / "logs" / "workbench.log").read_text(encoding="utf-8").count("asked") == asked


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
    (lambda s: s["descriptor"].__setitem__("embed", {"parent_origins": [ORIGIN, "http://127.0.0.1:*"]}),
     "VIEWER_DESCRIPTOR", "not exactly the workbench origin"),
    (lambda s: s["descriptor"].__setitem__("instance_id", "other"), "VIEWER_DESCRIPTOR", "another instance"),
    (lambda s: s.__setitem__("probe", False), "VIEWER_IDENTITY", "instance check"),
])
def test_verify_viewer_rejections(endpoint, tmp_path, change, code, text):
    change(endpoint)
    with pytest.raises(LaunchError) as caught:
        verify(tmp_path)
    assert caught.value.code == code and text in str(caught.value)


def test_verify_viewer_checks_the_design_tree_it_serves(endpoint, tmp_path):
    """With --tree the descriptor must name the workspace as its tree_root (the Kit's design-tree source)."""
    bundle = oso_launcher.Bundle(tmp_path)
    endpoint["descriptor"]["tree_root"] = str(tmp_path)
    info = oso_launcher.verify_viewer(bundle, tmp_path, ORIGIN, {"instance_id": "abc"}, {}, tmp_path)
    assert info["tree_root"] == str(tmp_path)
    for served in (None, str(tmp_path / "elsewhere")):
        endpoint["descriptor"]["tree_root"] = served
        with pytest.raises(LaunchError) as caught:
            oso_launcher.verify_viewer(bundle, tmp_path, ORIGIN, {"instance_id": "abc"}, {}, tmp_path)
        assert caught.value.code == "VIEWER_DESCRIPTOR" and "design tree" in str(caught.value)
    # a Viewer started without --tree (an older Kit) is not asked for one
    endpoint["descriptor"].pop("tree_root")
    assert "tree_root" not in verify(tmp_path)


def test_start_viewer_passes_the_tree_it_asked_for(children, monkeypatch, tmp_path):
    bundle, fake = children
    project = tmp_path / ".os-optics-viewer-start.json"
    monkeypatch.setattr(oso_launcher, "viewer_target",
                        lambda bundle, workspace, env: [str(project), "--tree", str(workspace)])
    fake.script = {"viewer": {"lines": [json.dumps({"instance_id": "abc", "url": INFO["url"]})]}}
    seen = []
    monkeypatch.setattr(oso_launcher, "verify_viewer", lambda *a: seen.append(a[5]) or dict(INFO))
    child, _info = oso_launcher.start_viewer(bundle, tmp_path, ORIGIN, {})
    assert seen == [tmp_path]
    argv = child.argv
    assert argv[argv.index("--tree") + 1] == str(tmp_path) and argv.index("--tree") > argv.index(str(project))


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
    oso_launcher.Bundle(root, elsewhere).prepare_data()
    assert run_check(root, capsys, elsewhere)[0] == 0
    (elsewhere / "dsh/profiles/web/node_modules/@os-optics/p/index.js").unlink()
    code, doc = run_check(root, capsys, elsewhere)
    assert code == 1 and doc["problems"] == ["missing: data/dsh/profiles/web/node_modules/@os-optics/p/index.js"]


def test_check_before_the_first_start_verifies_what_that_start_will_install(tmp_path, capsys):
    root = make_installed(tmp_path)
    fresh = tmp_path / "fresh"
    code, doc = run_check(root, capsys, fresh)
    assert code == 0 and doc["checked"] == {"files": 1, "data_files": 1} and not fresh.exists()
    plugin = root / "data/dsh/profiles/web/node_modules/@os-optics/p/index.js"
    oso_launcher.Bundle(root, fresh).prepare_data()
    plugin.write_bytes(b"plugin 2")  # an updated program folder, not started yet
    sums = root / "SHA256SUMS"
    sums.write_text(sums.read_text().replace(hashlib.sha256(b"plugin").hexdigest(),
                                             hashlib.sha256(b"plugin 2").hexdigest()))
    assert run_check(root, capsys, fresh)[0] == 0
    plugin.write_bytes(b"tampered")
    assert run_check(root, capsys, fresh)[0] == 1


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
    for name in ("TMPDIR", "DSH_HOME", "DSH_AGENTS_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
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


# ------------------------------------------------------------------------------------------------- the descriptor

def test_verify_viewer_refuses_a_descriptor_outside_the_workspace_root(endpoint, tmp_path):
    """The workbench plugin reads only <workspace>/.os-optics/run/viewer.json (a Project in deliverable/ without a
    store at the root would put it under deliverable/)."""
    elsewhere = tmp_path / "deliverable" / ".os-optics" / "run" / "viewer.json"
    with pytest.raises(LaunchError) as caught:
        verify(tmp_path, {"instance_id": "abc", "embed": {"endpoint_file": elsewhere.as_posix()}})
    assert caught.value.code == "VIEWER_DESCRIPTOR" and "where the OS Optics workbench reads it" in str(caught.value)
    info = verify(tmp_path, {"instance_id": "abc", "embed": {
        "endpoint_file": (tmp_path / ".os-optics" / "run" / "viewer.json").as_posix()}})
    assert Path(info["endpoint_file"]) == tmp_path / ".os-optics" / "run" / "viewer.json"


def fake_kit(tmp_path: Path, *, tree: bool = True, fail: bool = False) -> dict:
    """An os_optics_kit package on PYTHONPATH whose tree.store.open_store(create=True) writes .os-optics/VERSION."""
    pkg = tmp_path / "fakekit" / "os_optics_kit"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    if tree:
        (pkg / "tree").mkdir()
        (pkg / "tree" / "__init__.py").write_text("")
        body = "raise SystemExit('TREE_VERSION_UNSUPPORTED')" if fail else \
            ("    assert create\n    import pathlib\n    root = pathlib.Path(workspace) / '.os-optics'\n"
             "    root.mkdir(exist_ok=True)\n    (root / 'VERSION').write_text('{}')\n")
        (pkg / "tree" / "store.py").write_text("def open_store(workspace, *, create=False):\n" +
                                               (f"    {body}\n" if fail else body))
    return {"PYTHONPATH": str(pkg.parent), "PATH": os.environ.get("PATH", "")}


@pytest.fixture()
def kit_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(oso_launcher.Bundle, "python", property(lambda self: Path(sys.executable)))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return oso_launcher.Bundle(tmp_path / "OSO"), workspace


def test_a_missing_store_is_created_with_the_kit_api(kit_bundle, tmp_path):
    bundle, workspace = kit_bundle
    assert oso_launcher.ensure_tree_store(bundle, workspace, fake_kit(tmp_path)) is True
    assert (workspace / ".os-optics" / "VERSION").is_file()


def test_a_kit_without_design_trees_creates_no_store(kit_bundle, tmp_path):
    bundle, workspace = kit_bundle
    assert oso_launcher.ensure_tree_store(bundle, workspace, fake_kit(tmp_path, tree=False)) is False
    assert not (workspace / ".os-optics").exists()


def test_a_store_the_kit_refuses_is_a_startup_error(kit_bundle, tmp_path):
    bundle, workspace = kit_bundle
    with pytest.raises(LaunchError) as caught:
        oso_launcher.ensure_tree_store(bundle, workspace, fake_kit(tmp_path, fail=True))
    assert caught.value.code == "TREE_STORE" and "TREE_VERSION_UNSUPPORTED" in caught.value.details


def test_an_existing_store_is_left_alone(kit_bundle, monkeypatch):
    bundle, workspace = kit_bundle
    (workspace / ".os-optics").mkdir()
    (workspace / ".os-optics" / "VERSION").write_text("{}")
    monkeypatch.setattr(oso_launcher.subprocess, "run", lambda *a, **k: pytest.fail("no Kit call needed"))
    assert oso_launcher.ensure_tree_store(bundle, workspace, {}) is True


PROJECT = b'{"schema": "opensci.project"}'


@pytest.fixture()
def target(monkeypatch, tmp_path):
    """viewer_target with the Kit calls replaced: state['store'] (store support)."""
    state = {"store": True}
    workspace = (tmp_path / "ws").resolve()
    workspace.mkdir()

    def ensure(bundle, ws, env):
        if state["store"]:
            (ws / ".os-optics").mkdir(exist_ok=True)
            (ws / ".os-optics" / "VERSION").write_text("{}")
        return state["store"]

    monkeypatch.setattr(oso_launcher, "ensure_tree_store", ensure)
    monkeypatch.setattr(oso_launcher, "starter_project", lambda bundle, env: PROJECT)
    state["bundle"], state["workspace"] = oso_launcher.Bundle(tmp_path), workspace
    return state


def deliver(workspace: Path) -> Path:
    (workspace / "deliverable").mkdir()
    (workspace / "deliverable" / "project.json").write_bytes(PROJECT)
    return workspace / "deliverable" / "project.json"


def test_a_kit_with_tree_views_the_delivered_project_in_the_workspace_tree(target):
    ws = target["workspace"]
    delivered = deliver(ws)
    assert oso_launcher.viewer_target(target["bundle"], ws, {}) == [str(delivered), "--tree", str(ws)]
    assert (ws / ".os-optics" / "VERSION").is_file()


def test_a_kit_with_tree_and_no_delivery_views_the_starter_at_the_root(target):
    ws = target["workspace"]
    assert oso_launcher.viewer_target(target["bundle"], ws, {}) == [str(ws / ".os-optics-viewer-start.json"),
                                                                    "--tree", str(ws)]


def test_a_kit_without_stores_keeps_the_input_at_the_root(target):
    ws = target["workspace"]
    deliver(ws)
    target["store"] = False
    assert oso_launcher.viewer_target(target["bundle"], ws, {}) == [str(ws / ".os-optics-viewer-start.json")]


@pytest.mark.parametrize("damaged", [b"", bytes(40), PROJECT[:-8], b'{"schema": "other"}'],
                         ids=["empty", "nul", "cut", "other"])
def test_a_project_the_viewer_cannot_read_is_replaced_by_the_starter(target, capsys, damaged):
    """After a power loss: OS Optics' own starter file is written again, the user's delivery is named and kept."""
    ws, view = target["workspace"], lambda: oso_launcher.viewer_target(target["bundle"], target["workspace"], {})[0]
    starter = ws / ".os-optics-viewer-start.json"
    starter.write_bytes(damaged)
    assert view() == str(starter) and starter.read_bytes() == PROJECT and capsys.readouterr().err == ""
    delivered = deliver(ws)
    delivered.write_bytes(damaged)
    assert view() == str(starter) and delivered.read_bytes() == damaged
    assert str(delivered) in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------- already running

class _Answer(__import__("http.server").server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(401)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture()
def http_origin():
    import http.server
    import threading
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def write_lock(path: Path, **record) -> Path:
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_a_running_start_is_recognised(tmp_path, http_origin):
    lock = write_lock(tmp_path / "launcher.json", pid=os.getpid(), workbench_pid=os.getpid(),
                      url=f"{http_origin}/?token=t", origin=http_origin)
    assert oso_launcher.running_instance(lock)["url"] == f"{http_origin}/?token=t"


def test_a_stale_record_with_a_reused_pid_is_not_running(tmp_path, http_origin):
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    free = oso_launcher.os_assigned_port()
    cases = [
        {"pid": os.getpid(), "workbench_pid": dead.pid, "url": f"{http_origin}/?token=t", "origin": http_origin},
        {"pid": os.getpid(), "workbench_pid": os.getpid(), "url": f"http://127.0.0.1:{free}/?token=t"},
        {"pid": os.getpid(), "url": f"{http_origin}/?token=t", "origin": http_origin},
        {"pid": dead.pid, "workbench_pid": os.getpid(), "url": f"{http_origin}/?token=t", "origin": http_origin},
    ]
    for record in cases:
        assert oso_launcher.running_instance(write_lock(tmp_path / "launcher.json", **record)) is None, record
    (tmp_path / "launcher.json").write_text("not json")
    assert oso_launcher.running_instance(tmp_path / "launcher.json") is None


def test_launch_starts_anew_when_the_record_is_stale(children, monkeypatch, tmp_path):
    bundle, fake = children
    lock = bundle.data / "oso" / "run" / "launcher.json"
    lock.parent.mkdir(parents=True)
    write_lock(lock, pid=os.getpid(), url="http://127.0.0.1:9/?token=t")  # this test's own PID: alive
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "running_instance", lambda path: None)
    monkeypatch.setattr(oso_launcher, "start_viewer", lambda *a: (None, {"url": "http://127.0.0.1:2/"}))
    started = []
    monkeypatch.setattr(oso_launcher, "start_workbench",
                        lambda *a, **k: started.append(1) or FakeChild("workbench", [], env={}, cwd=tmp_path, log=None))
    monkeypatch.setattr(oso_launcher, "workbench_url", lambda child, port: "http://127.0.0.1:3/?token=t")
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: {"status": 200})
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=False)
    FakeChild.script = {"workbench": {"returncode": 0}}
    assert oso_launcher.launch(bundle, args) == 0 and started == [1]


def test_a_browser_start_on_the_data_folder_of_the_open_desktop_app_is_refused(children, monkeypatch, tmp_path):
    """launch.sh --desktop beside the app: two runtimes on one set of session and workspace files, each of which writes
    them from its own memory (a project added in one is gone from the list at the other's next change)."""
    bundle, _fake = children
    run_dir = bundle.data / "oso" / "run"
    run_dir.mkdir(parents=True)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "DESKTOP_QUIT_WAIT_S", 0.3)
    started = []
    monkeypatch.setattr(oso_launcher, "start_workbench",
                        lambda *a, **k: started.append(1) or FakeChild("workbench", [], env={}, cwd=tmp_path, log=None))
    monkeypatch.setattr(oso_launcher, "start_viewer", lambda *a: (None, {"url": "http://127.0.0.1:2/"}))
    monkeypatch.setattr(oso_launcher, "workbench_url", lambda child, port: "http://127.0.0.1:3/?token=t")
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=False)
    FakeChild.script = {"workbench": {"returncode": 0}}
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (run_dir / f"headless-{app.pid}.json").write_text(json.dumps({"pid": app.pid, "kind": "desktop"}),
                                                          encoding="utf-8")
        with pytest.raises(oso_launcher.LaunchError) as caught:
            oso_launcher.launch(bundle, args)
        assert caught.value.code == "DESKTOP_RUNNING" and not started
        assert not (run_dir / oso_launcher.DATA_LOCK).exists()  # the refused start leaves nothing behind
    finally:
        app.kill()
        app.wait()
    assert oso_launcher.launch(bundle, args) == 0 and started == [1]  # the app has quit


def test_a_start_beside_one_that_is_still_starting_opens_that_one(children, monkeypatch, tmp_path, capsys, http_origin):
    """Two double-clicks in a row: one workbench, not two on the same data folder."""
    import threading
    bundle, _fake = children
    run_dir = bundle.data / "oso" / "run"
    run_dir.mkdir(parents=True)
    lock = write_lock(run_dir / oso_launcher.DATA_LOCK, pid=os.getppid(), kind="start")  # the other start
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "start_viewer", lambda *a: pytest.fail("a second Viewer was started"))
    opened = []
    monkeypatch.setattr(oso_launcher, "_open", lambda url, args: opened.append(url))

    def ready():
        write_lock(run_dir / "launcher.json", pid=os.getppid(), workbench_pid=os.getppid(), origin=http_origin,
                   url=f"{http_origin}/?token=t")
        lock.unlink()

    timer = threading.Timer(0.7, ready)
    timer.start()
    args = types.SimpleNamespace(workspace=None, no_browser=True, lan_only=False, exit_after_ready=False)
    assert oso_launcher.launch(bundle, args) == 0
    timer.join()
    assert opened == [f"{http_origin}/?token=t"] and not lock.exists()
    out = capsys.readouterr().out
    assert out.count("already starting from this folder") == 1 and "already running from this folder" in out


@pytest.mark.parametrize("lock", [{"pid": 0}, {"kind": "start"}])
def test_a_start_does_not_wait_for_ever(monkeypatch, tmp_path, lock):
    """A lock that names no process, or a start that never gets ready: this start goes on without the lock."""
    hold = oso_launcher.DataLock(tmp_path)
    hold.path.parent.mkdir(parents=True)
    write_lock(hold.path, **{"pid": os.getppid()} | lock)
    clock = [0.0]
    monkeypatch.setattr(oso_launcher.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(oso_launcher.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    oso_launcher.take_turn(hold)
    assert not hold.holding and hold.path.exists()
    assert clock[0] == (1.0 if lock.get("kind") is None else oso_launcher.OTHER_START_WAIT_S)


def test_a_restart_keeps_the_address_the_browser_knows(tmp_path):
    """The workbench stops while a browser tab is connected: its closed connection keeps the port for a minute."""
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"workbench_port": port}))
    tab = socket.create_connection(("127.0.0.1", port))
    connection, _ = server.accept()
    assert oso_launcher.choose_port(state) != port  # a running workbench has it
    connection.close()  # the server's side first, as when the workbench ends
    server.close()
    tab.close()
    assert oso_launcher.choose_port(state) == port


def test_a_childs_log_says_when_each_run_started(tmp_path):
    for _ in range(2):
        child = oso_launcher.Child("viewer", [sys.executable, "-c", "print('ready')"], env=None, cwd=tmp_path,
                                   log=tmp_path / "viewer.log")
        child.wait_for(lambda line: line or None, 30)
        child.stop()
    lines = [line for line in (tmp_path / "viewer.log").read_text(encoding="utf-8").splitlines() if "no job" not in line]
    assert [bool(re.fullmatch(r"--- \d{4}-\d\d-\d\d \d\d:\d\d:\d\d viewer starts", line)) for line in lines] == [
        True, False, True, False]
    assert lines[1] == lines[3] == "[viewer] ready"


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full")
def test_a_full_disk_does_not_block_a_child(tmp_path):
    """The child writes more than a pipe holds: its output must be read although no line of it can be logged."""
    script = "for _ in range(5000): print('x' * 99)\nprint('done', flush=True)"
    child = oso_launcher.Child("workbench", [sys.executable, "-c", script], env=None, cwd=tmp_path,
                               log=Path("/dev/full"))
    try:
        assert child.wait_for(lambda line: line if line == "done" else None, 30) == "done"
    finally:
        child.stop()


# ------------------------------------------------------------------------------------------------- stop signals

SIGNAL_SCRIPT = r"""
import importlib.util, json, signal, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
root = Path(sys.argv[2])
sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
pids = {}

def viewer(bundle, workspace, origin, env, target_of=None, on_spawn=None):
    child = m.Child("viewer", sleeper, env=None, cwd=workspace, log=root / "viewer.log")
    pids["viewer"] = child.proc.pid
    return child, {"url": "http://127.0.0.1:1/"}

def workbench(bundle, workspace, port, env, *, lan_only):
    child = m.Child("workbench", sleeper, env=None, cwd=workspace, log=root / "workbench.log")
    pids["workbench"] = child.proc.pid
    return child

m.workbench_url = lambda child, port: f"http://127.0.0.1:{port}/?token=t"
m.check_ipv4_loopback = lambda: None
m.start_viewer, m.start_workbench = viewer, workbench
m._open = lambda url, args: print("READY " + json.dumps(pids), flush=True)
if sys.argv[3:]:
    signal.signal(signal.SIGHUP, getattr(signal, sys.argv[3]))  # what the shell hands to a program it starts
sys.exit(m.main(["--no-browser", "--workspace", str(root / "ws")]))
"""


def start_signalled(tmp_path, *hangup):
    """SIGNAL_SCRIPT's launcher, ready: its process, its data folder and the IDs of its two children."""
    root = tmp_path / "OSO"
    (root / "data").mkdir(parents=True)
    script = tmp_path / "run_launcher.py"
    script.write_text(SIGNAL_SCRIPT)
    # PYTHONDONTWRITEBYTECODE: loading the launcher as a module must not leave a __pycache__ in the source tree
    env = {"PATH": os.environ.get("PATH", ""), "OSO_ROOT": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.Popen([sys.executable, str(script), str(LAUNCHER_DIR / "oso_launcher.py"), str(root), *hangup],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    line = ""
    while not line.startswith("READY "):
        line = proc.stdout.readline()
        assert line, proc.stderr.read()
    return proc, root / "data", json.loads(line[len("READY "):])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("signames", ["SIGTERM", "SIGHUP", "SIGINT", "SIGINT SIGTERM", "SIGHUP SIGTERM"])
def test_a_stop_signal_stops_the_viewer_and_the_workbench(tmp_path, signames):
    """Closing the Terminal behind launch.command sends SIGHUP; the children, in their own sessions, would not get
    it: the launcher's handler stops them and removes launcher.json. A second signal right after the first does not
    interrupt that; which of the two the launcher handles first, and exits with, is up to the system."""
    import signal
    exit_codes = {"SIGTERM": 128 + 15, "SIGHUP": 128 + 1, "SIGINT": 0}
    proc, data, pids = start_signalled(tmp_path, "SIG_DFL")
    try:
        assert (data / "oso" / "run" / "launcher.json").is_file()
        proc.send_signal(signal.SIGSTOP)  # so that two signals arrive together
        for signame in signames.split():
            proc.send_signal(getattr(signal, signame))
        proc.send_signal(signal.SIGCONT)
        assert proc.wait(30) in {exit_codes[signame] for signame in signames.split()}
    finally:
        if proc.poll() is None:
            proc.kill()
    for name, pid in pids.items():
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)  # stopped and reaped by the launcher
    assert not (data / "oso" / "run" / "launcher.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_start_with_nohup_outlives_its_terminal(tmp_path):
    import signal
    proc, data, pids = start_signalled(tmp_path, "SIG_IGN")
    try:
        proc.send_signal(signal.SIGHUP)
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(1.5)
        os.kill(pids["workbench"], 0)  # still running
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(30) == 128 + signal.SIGTERM
    finally:
        if proc.poll() is None:
            proc.kill()


TASK_SCRIPT = r"""
import importlib.util, signal, sys
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.TASK_STOP_S = 1.0
sys.exit(m.run_task([sys.executable, "-c", sys.argv[2]], stdin=None))
"""
#: A task that says it runs, then ends itself on SIGTERM ("tidy"), or takes no notice of anything ("deaf").
TASK = r"""
import os, signal, sys, time
def end(signum, frame):
    os.write(1, b"tidied up\n")  # print fails while the print below is still flushing
    sys.exit(0)
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGTERM, end if %r == "tidy" else signal.SIG_IGN)
print(os.getpid(), flush=True)
time.sleep(60)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("signame, kind", [("SIGTERM", "tidy"), ("SIGTERM", "deaf"), ("SIGINT", "tidy")])
def test_a_stopped_headless_launcher_ends_its_task(tmp_path, signame, kind):
    import signal
    script = tmp_path / "run_task.py"
    script.write_text(TASK_SCRIPT)
    proc = subprocess.Popen([sys.executable, "-B", str(script), str(LAUNCHER_DIR / "oso_launcher.py"), TASK % kind],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    task = int(proc.stdout.readline())
    try:
        proc.send_signal(getattr(signal, signame))
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 128 + getattr(signal, signame) and err == ""
        assert out == ("tidied up\n" if kind == "tidy" else "")
        with pytest.raises(ProcessLookupError):
            os.kill(task, 0)
    finally:
        if proc.poll() is None:
            proc.kill()
            with contextlib.suppress(ProcessLookupError):
                os.kill(task, 9)


def test_a_headless_task_keeps_its_exit_code():
    assert oso_launcher.run_task([sys.executable, "-c", "raise SystemExit(17)"], stdin=subprocess.DEVNULL) == 17


def test_stop_handlers_are_restored(monkeypatch):
    import signal
    before = signal.getsignal(signal.SIGINT)
    restore = oso_launcher.install_stop_handlers()
    assert signal.getsignal(signal.SIGINT) is oso_launcher._exit_on_signal
    restore()
    assert signal.getsignal(signal.SIGINT) is before


# ------------------------------------------------------------------------------------------------- start without the Viewer

def unprotected(folder: str) -> dict:
    """The Kit's refusal when a parent folder of the workspace is not private (os-optics-kit viewer/endpoint.py
    _check_ancestors; the linux-x64 and glibc 2.28 smokes of run 48900340487 saw it name /home)."""
    return {"error": {"code": "EMBED_ENDPOINT_UNPROTECTED",
                      "message": f"cannot keep the viewer endpoint private at {folder}/u/OSO (1)/data/workspace/"
                                 f".os-optics/run: its ancestor {folder} belongs to another user",
                      "path": f"{folder}/u/OSO (1)/data/workspace/.os-optics/run"}}


@pytest.fixture()
def foreign(tmp_path) -> str:
    """A shared parent folder that does not hold the test's bundle, wherever the temporary folder lives (a run with
    TMPDIR under /home must not make the Kit's usual /home a parent of the bundle)."""
    folder = Path(tmp_path.anchor, f"oso-shared-not-a-parent-{tmp_path.name}").as_posix()
    assert not tmp_path.as_posix().startswith(folder)
    return folder


def test_an_unprotected_endpoint_folder_starts_without_the_viewer(children, tmp_path, capsys, foreign):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [], "returncode": 2, "stderr": [json.dumps(unprotected(foreign))]}}
    child, info = oso_launcher.start_viewer_or_off(bundle, tmp_path, ORIGIN, {})
    assert child is None and fake.instances[0].stopped >= 1
    assert info["disabled"] == "EMBED_ENDPOINT_UNPROTECTED" and info["folder"] == foreign
    assert info["reason"] == f"the parent folder {foreign} belongs to another user"
    assert "IPv4 loopback" not in info["message"]
    warning = capsys.readouterr().err
    assert warning.count("\n") == 1 and "3D viewer is off" in warning and f"{foreign} belongs to another user" in warning
    assert "folder only you own, such as your home folder" in warning
    assert "Everything else works" in warning and "folder itself" not in warning


def test_the_warning_says_when_other_users_can_change_os_optics_itself(tmp_path):
    """A parent folder of the bundle (or of its data folder) that others may change is worse than a Viewer that is
    off: the warning must not say that everything else works."""
    root = tmp_path / "shared" / "OSO (1)"
    data = tmp_path / "elsewhere" / "data"
    bundle = oso_launcher.Bundle(root, data)

    def warning(folder):
        return oso_launcher.viewer_off_warning({"disabled": "EMBED_ENDPOINT_UNPROTECTED", "folder": folder,
                                                "reason": f"the parent folder {folder} can be changed by other users"},
                                               bundle)

    # the Kit names POSIX ancestors only (Windows uses ACLs), so "/" is a POSIX case
    for folder in (root, root.parent, tmp_path, *([] if sys.platform == "win32" else [Path("/")]), data, data.parent):
        text = warning(folder.as_posix())
        assert "Everything else works" not in text, folder
        assert f"Other users can also change the OS Optics folder itself ({root})" in text
        assert "matters more than the 3D viewer" in text and "folder only you own" in text
        assert text.startswith("OS Optics: the 3D viewer is off") and text.endswith("[EMBED_ENDPOINT_UNPROTECTED]")
    for folder in (tmp_path / "workspaces", root / "workspace", None):
        text = warning(folder.as_posix() if folder else None)
        assert "Everything else works. To turn the viewer on, move the OS Optics folder" in text, folder
        assert "folder itself" not in text
    assert "Everything else works" in oso_launcher.viewer_off_warning(
        {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "folder": "/", "reason": "r"})  # no bundle known


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_the_warning_compares_resolved_folders(tmp_path):
    real = tmp_path / "real"
    (real / "OSO").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    bundle = oso_launcher.Bundle(link / "OSO")
    assert oso_launcher.holds_bundle(real.as_posix(), bundle) and oso_launcher.holds_bundle(link.as_posix(), bundle)
    assert not oso_launcher.holds_bundle((tmp_path / "other").as_posix(), bundle)


@pytest.mark.parametrize("why, plain", [
    ("is writable by other users", "can be changed by other users"),
    ("is writable by its group, which is not its owner's private group", "can be changed by other users")])
def test_a_shared_parent_folder_is_named_in_plain_words(children, tmp_path, why, plain):
    bundle, fake = children
    error = {"error": {"code": "EMBED_ENDPOINT_UNPROTECTED",
                       "message": f"cannot keep the viewer endpoint private at /srv/x/.os-optics/run: its ancestor "
                                  f"/srv/shared dir {why}"}}
    fake.script = {"viewer": {"lines": [json.dumps(error)], "returncode": 2}}
    _child, info = oso_launcher.start_viewer_or_off(bundle, tmp_path, ORIGIN, {})
    assert info["folder"] == "/srv/shared dir" and info["reason"] == f"the parent folder /srv/shared dir {plain}"


def test_another_unprotected_cause_keeps_the_kit_reason(children, tmp_path):
    bundle, fake = children
    error = {"error": {"code": "EMBED_ENDPOINT_UNPROTECTED",
                       "message": "cannot keep the viewer endpoint private at C:/OSO/w/.os-optics/run: the ACL grants "
                                  "Everyone write access"}}
    fake.script = {"viewer": {"lines": [json.dumps(error)], "returncode": 2}}
    _child, info = oso_launcher.start_viewer_or_off(bundle, tmp_path, ORIGIN, {})
    assert info["folder"] is None
    assert info["reason"] == "the folder C:/OSO/w/.os-optics/run cannot be kept private (the ACL grants Everyone " \
                             "write access)"


@pytest.mark.parametrize("code", ["EMBED_BIND_FAILED", "EMBED_ENDPOINT_BUSY", "VIEW_INPUT"])
def test_every_other_viewer_error_still_stops_the_start(children, tmp_path, capsys, code):
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps({"error": {"code": code, "message": "no"}})], "returncode": 2}}
    with pytest.raises(LaunchError) as caught:
        oso_launcher.start_viewer_or_off(bundle, tmp_path, ORIGIN, {})
    assert caught.value.code == code and "3D viewer" not in capsys.readouterr().err


@pytest.fixture()
def degraded_launch(children, monkeypatch, tmp_path, foreign):
    """launch() with the Kit refusing the endpoint folder and a fake workbench that is up."""
    bundle, fake = children
    fake.script = {"viewer": {"lines": [json.dumps(unprotected(foreign))], "returncode": 2},
                   "workbench": {"lines": ["dsh web: http://127.0.0.1:41000/?token=t"], "returncode": 0}}
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: 41000)
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: {"status": 200, "title": "OS Optics"})
    return bundle, fake


def test_launch_runs_the_workbench_without_the_viewer(degraded_launch, tmp_path, capsys, foreign):
    bundle, fake = degraded_launch
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=True)
    assert oso_launcher.launch(bundle, args) == 0
    out = capsys.readouterr()
    ready = json.loads(next(line for line in out.out.splitlines() if line.startswith("OSO_READY "))[10:])
    assert ready["viewer"]["disabled"] == "EMBED_ENDPOINT_UNPROTECTED" and ready["viewer"]["folder"] == foreign
    assert ready["workbench_http"]["status"] == 200
    assert "(Viewer off)" in out.out and out.err.count("3D viewer is off") == 1
    assert [c.name for c in fake.instances] == ["workbench", "viewer"]
    assert not (tmp_path / "ws" / ".os-optics" / "run" / "viewer.json").exists()  # nothing for the plugin to frame


def test_an_installation_check_fails_when_the_viewer_cannot_start(degraded_launch, tmp_path):
    bundle, fake = degraded_launch
    fake.script["viewer"] = {"lines": [json.dumps({"error": {"code": "VIEW_INPUT", "message": "no"}})], "returncode": 2}
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False, exit_after_ready=True)
    with pytest.raises(LaunchError, match="no"):
        oso_launcher.launch(bundle, args)
    assert {c.name: c.stopped > 0 for c in fake.instances} == {"workbench": True, "viewer": True}


@pytest.mark.parametrize("failure", [
    LaunchError("TREE_OBJECT_CORRUPT", "the OS Optics Viewer could not start: .os-optics/VERSION is corrupt"),
    LaunchError("STARTUP_TIMEOUT", "viewer did not become ready within 120 s"), ImportError("no module os_optics_kit")])
def test_a_viewer_that_cannot_start_does_not_keep_the_workbench_from_starting(running_launch, capsys, failure):
    """A damaged design tree or Project (a power loss) must not lock the user out of every conversation. The Viewer is
    tried again."""
    running_launch.viewers += [failure, viewer_at(2)]
    assert running_launch.run(until=lambda: running_launch.recorded and
                              running_launch.recorded[-1]["viewer"].get("url")) == 0
    first, last = running_launch.recorded[0]["viewer"], running_launch.recorded[-1]["viewer"]
    assert str(failure) in first["reason"] and "url" not in first and last["url"] == "http://127.0.0.1:41002/"
    told = capsys.readouterr()
    assert told.err.count("The 3D viewer could not start") == 1 and str(failure) in told.err
    assert "(Viewer off)" in told.out


def test_a_running_start_without_the_viewer_records_it_and_never_restarts_it(degraded_launch, monkeypatch, tmp_path,
                                                                            capsys):
    bundle, fake = degraded_launch
    lock = bundle.data / "oso" / "run" / "launcher.json"
    seen = {}
    real_open = oso_launcher._open
    monkeypatch.setattr(oso_launcher, "_open", lambda url, args: seen.update(json.loads(lock.read_text())) or
                        real_open(url, args))
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=False)
    assert oso_launcher.launch(bundle, args) == 0  # the fake workbench has exited: the loop ends
    assert seen["viewer"]["disabled"] == "EMBED_ENDPOINT_UNPROTECTED" and "url" not in seen["viewer"]
    assert [c.name for c in fake.instances] == ["workbench", "viewer"]  # no restart of a Viewer that is off
    assert not lock.exists()


def viewer_at(number, returncode=None):
    """A Viewer as start_viewer returns it: its process (ended already with ``returncode``) and its record."""
    child = types.SimpleNamespace(proc=FakeProc(returncode=returncode), stop=lambda grace=8.0: None)
    return child, {"url": f"http://127.0.0.1:4100{number}/", "instance_id": f"i{number}", "reused": False}


@pytest.fixture()
def running_launch(children, monkeypatch, tmp_path):
    """launch() up to its loop, which ends once ``until()`` holds (or after 10 s). ``viewers``: what each start of the
    Viewer gives (an exception is raised); ``recorded``: what launcher.json was given."""
    bundle, _fake = children
    state = types.SimpleNamespace(bundle=bundle, viewers=[], starts=0, recorded=[], write_error=None,
                                  write=oso_launcher.write_private)

    def viewer(*_args, **_kwargs):
        state.starts += 1
        given = state.viewers.pop(0)
        if isinstance(given, Exception):
            raise given
        return given

    def write(path, payload):
        if path.name == "launcher.json":
            state.recorded.append(payload)
            if state.write_error and len(state.recorded) > 1:
                raise state.write_error
        state.write(path, payload)

    def run(until):
        deadline = time.monotonic() + 10
        proc = FakeProc()
        proc.poll = lambda: 0 if until() or time.monotonic() > deadline else None
        workbench = types.SimpleNamespace(proc=proc, stop=lambda grace=8.0: None)
        monkeypatch.setattr(oso_launcher, "start_workbench", lambda *a, **k: workbench)
        args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                     exit_after_ready=False)
        return oso_launcher.launch(bundle, args)

    state.run = run
    monkeypatch.setattr(oso_launcher, "write_private", write)
    monkeypatch.setattr(oso_launcher, "start_viewer", viewer)
    monkeypatch.setattr(oso_launcher, "workbench_url", lambda child, port: "http://127.0.0.1:41000/?t")
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: 41000)
    monkeypatch.setattr(oso_launcher.time, "sleep", lambda s, sleep=time.sleep: sleep(0.002))
    return state


@pytest.mark.parametrize("failure, disabled, told", [
    (LaunchError("EMBED_ENDPOINT_UNPROTECTED", "the OS Optics Viewer could not start: cannot keep the viewer endpoint "
                 "private at /x/.os-optics/run: its ancestor /x belongs to another user"),
     "EMBED_ENDPOINT_UNPROTECTED", "3D viewer is off"),
    (LaunchError("STARTUP_TIMEOUT", "viewer did not become ready within 60 s"), "STARTUP_TIMEOUT",
     "could not be restarted (viewer did not become ready within 60 s)"),
    (OSError(28, "No space left on device"), "VIEWER_FAILED", "No space left on device"),
    (ImportError("no module os_optics_kit"), "VIEWER_FAILED", "no module os_optics_kit")])
def test_a_viewer_that_dies_and_cannot_start_again_leaves_the_workbench_running(running_launch, capsys, failure,
                                                                                disabled, told):
    """The restart loop: a Viewer that stopped is started again; a failure then turns it off (recorded in
    launcher.json, if the disk takes it) instead of ending OS Optics."""
    running_launch.viewers += [viewer_at(1, returncode=1), failure]
    running_launch.write_error = failure if isinstance(failure, OSError) else None
    assert running_launch.run(until=lambda: running_launch.recorded[-1]["viewer"].get("disabled")) == 0
    assert running_launch.starts == 2
    assert running_launch.recorded[-1]["viewer"]["disabled"] == disabled
    assert told in capsys.readouterr().err


def test_a_restarted_viewer_is_the_one_launcher_json_names(running_launch):
    """launcher.json said where the first Viewer was for as long as OS Optics ran."""
    running_launch.viewers += [viewer_at(1, returncode=1), viewer_at(2)]
    assert running_launch.run(until=lambda: len(running_launch.recorded) == 2) == 0
    assert [doc["viewer"]["instance_id"] for doc in running_launch.recorded] == ["i1", "i2"]
    assert running_launch.recorded[0]["url"] == running_launch.recorded[1]["url"]  # the rest of the record stays


def test_a_restarted_viewer_keeps_the_link_a_later_start_recorded(running_launch):
    """A start with --workspace while OS Optics runs puts its link into the running start's launcher.json."""
    lock = running_launch.bundle.data / "oso" / "run" / "launcher.json"
    running_launch.viewers += [viewer_at(1, returncode=1), viewer_at(2)]
    begin = running_launch.write

    def later_start(path, payload):
        begin(path, payload)
        if len(running_launch.recorded) == 1:
            begin(lock, payload | {"url": "http://127.0.0.1:41000/?t#os-optics-open=ws-2.0123456789abcdef"})

    running_launch.write = later_start
    assert running_launch.run(until=lambda: len(running_launch.recorded) == 2) == 0
    assert running_launch.recorded[1]["url"].endswith("#os-optics-open=ws-2.0123456789abcdef")


def test_the_pauses_between_the_tries_grow_and_a_viewer_that_ran_well_starts_counting_again():
    tries, now, pauses = oso_launcher.ViewerTries(0.0), 1000.0, []
    for _ in range(10):
        tries.ready(now)
        tries.failed(now + 1)
        pauses.append(tries.next - now - 1)
    assert pauses == [0, 5, 60, 120, 240, 480, 960, 1800, 1800, 1800]
    tries.ready(now)
    tries.failed(now + oso_launcher.VIEWER_STEADY_S)
    assert tries.failures == 1 and tries.next == now + oso_launcher.VIEWER_STEADY_S


@pytest.fixture()
def kept(monkeypatch, tmp_path):
    """A WorkspaceViewer on a clock of the test's own. ``plan``: what each start gives (viewer_at, an exception)."""
    state = types.SimpleNamespace(now=1000.0, plan=[], starts=0, published=[], retracted=[])

    def start(bundle, workspace, origin, env, warned=None, target_of=None, on_spawn=None):
        state.starts += 1
        given = state.plan.pop(0)
        if isinstance(given, Exception):
            raise given
        return given

    def passes(seconds=0.0):
        """``seconds`` later the loop ticks until it has nothing to do."""
        state.now += seconds
        for _ in range(4):
            state.viewer.tick()
            if state.viewer._worker is not None:
                state.viewer._worker.join(10)

    state.passes = passes
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", start)
    monkeypatch.setattr(oso_launcher, "retract_descriptor",
                        lambda bundle, info, wait_s=2.0: state.retracted.append(info.get("instance_id")) or True)
    state.viewer = oso_launcher.WorkspaceViewer(oso_launcher.Bundle(tmp_path), tmp_path, ORIGIN, {}, set(),
                                                publish=state.published.append, clock=lambda: state.now)
    yield state
    state.viewer.stop()


def test_a_viewer_that_dies_after_each_start_is_not_restarted_without_limit(kept, capsys):
    kept.plan = [viewer_at(number, returncode=1) for number in range(1, 7)]
    kept.viewer.start()
    kept.passes()
    assert kept.starts == 2  # once at once
    kept.passes(oso_launcher.VIEWER_RETRY_S)
    assert kept.starts == 3
    assert kept.published[-1]["disabled"] == "VIEWER_FAILED"
    assert kept.published[-1]["reason"] == oso_launcher.VIEWER_ENDS_AGAIN
    told = capsys.readouterr().err
    assert told.count("restarting it") == 2 and told.count("could not be restarted") == 1
    for number, pause in enumerate((60, 120, 240), start=4):
        kept.passes(pause - 1)
        assert kept.starts == number - 1
        kept.passes(1)
        assert kept.starts == number
        assert [doc.get("instance_id") for doc in kept.published[-2:]] == [f"i{number}", None]
    assert capsys.readouterr().err == ""  # the later tries are silent
    assert kept.retracted == ["i1", "i2", "i3", "i4", "i5", "i6"]


def test_a_viewer_that_could_not_start_again_comes_back_later(kept, capsys):
    slow = LaunchError("STARTUP_TIMEOUT", "viewer did not become ready within 120 s")
    kept.plan = [viewer_at(1, returncode=1), slow, slow, slow, viewer_at(2)]
    kept.viewer.start()
    kept.passes()
    assert kept.published[-1]["disabled"] == "STARTUP_TIMEOUT"
    for pause in (5, 60, 120):
        kept.passes(pause)
    assert kept.starts == 5 and kept.published[-1]["instance_id"] == "i2"
    told = capsys.readouterr().err
    assert told.count("could not be restarted (viewer did not become ready within 120 s)") == 2
    kept.passes(oso_launcher.VIEWER_STEADY_S)
    kept.passes(oso_launcher.VIEWER_STEADY_S)
    assert capsys.readouterr().err.count("runs again") == 1 and kept.starts == 5


def test_a_viewer_the_kit_refuses_in_this_folder_stays_off(kept):
    kept.plan = [viewer_at(1, returncode=1), (None, {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "reason": "shared"})]
    kept.viewer.start()
    kept.passes()
    kept.passes(100000)
    assert kept.starts == 2 and kept.published == [{"disabled": "EMBED_ENDPOINT_UNPROTECTED", "reason": "shared"}]


def test_a_reused_viewer_that_ends_is_replaced_and_never_stopped(kept, monkeypatch, capsys):
    """It ran before OS Optics started (another OS Optics on the same workspace, a Viewer the user opened)."""
    running = {4242}
    monkeypatch.setattr(oso_launcher, "_alive", running.__contains__)
    monkeypatch.setattr(oso_launcher, "process_marker", lambda pid: f"start of {pid}")
    kept.plan = [(None, {"instance_id": "theirs", "pid": 4242, "reused": True}), viewer_at(2)]
    kept.viewer.start()
    for _ in range(3):
        kept.passes(oso_launcher.REUSED_CHECK_S)
    assert kept.starts == 1 and kept.published == []
    running.clear()
    kept.passes(oso_launcher.REUSED_CHECK_S)
    assert kept.starts == 2 and [info["instance_id"] for info in kept.published] == ["i2"]
    assert capsys.readouterr().err.count("restarting it") == 1
    # again one that is not ours, which is still there when OS Optics ends
    kept.viewer.child.proc.returncode = 1
    kept.plan = [(None, {"instance_id": "theirs", "pid": 4242, "reused": True})]
    running.add(4242)
    kept.passes(oso_launcher.VIEWER_STEADY_S)
    kept.viewer.stop()
    assert kept.starts == 3 and kept.retracted == ["i2"]


def test_a_slow_restart_holds_up_neither_the_loop_nor_the_end(kept, monkeypatch):
    spawned, release = FakeChild("viewer", [], env=None, cwd=None, log=None), threading.Event()

    def slow(bundle, workspace, origin, env, warned=None, target_of=None, on_spawn=None):
        on_spawn(spawned)
        release.wait(30)
        raise LaunchError("VIEWER_FAILED", "it was stopped")

    kept.plan = [viewer_at(1, returncode=1)]
    kept.viewer.start()
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", slow)
    monkeypatch.setattr(spawned, "stop", lambda grace=8.0: release.set() or FakeChild.stop(spawned, grace))
    began = time.monotonic()
    for _ in range(3):
        kept.viewer.tick()
    deadline = time.monotonic() + 10
    while kept.viewer._spawned is None and time.monotonic() < deadline:
        time.sleep(0.01)
    kept.viewer.stop()
    assert time.monotonic() - began < 10 and spawned.stopped == 1
    assert not kept.viewer._worker.is_alive()
    kept.passes(1000)
    assert kept.published == []  # nothing is started or reported after the end


def test_a_message_nobody_can_read_ends_nothing(monkeypatch):
    class Full(io.StringIO):
        def write(self, text):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(sys, "stderr", Full())
    oso_launcher.say("viewer_restart", file=sys.stderr)
    projects = oso_launcher.ProjectViewers.__new__(oso_launcher.ProjectViewers)
    tries = oso_launcher.ViewerTries(0.0)
    tries.failed(0.0)  # so that the next try is not at once
    entry = {"path": "/p", "state": "running", "tries": tries, "info": {},
             "child": types.SimpleNamespace(proc=FakeProc(returncode=1), stop=lambda grace=8.0: None)}
    monkeypatch.setattr(projects, "_retract", lambda entry: None, raising=False)
    projects._advance("p", entry, 1.0)
    assert entry["state"] == "exited" and tries.failures == 2


DEGRADED_SCRIPT = r"""
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
root = Path(sys.argv[2])
refusal = json.dumps({"error": {"code": "EMBED_ENDPOINT_UNPROTECTED", "message": sys.argv[3]}})
fake_viewer = "import sys; print(sys.argv[1], file=sys.stderr); sys.exit(2)"

def workbench(bundle, workspace, port, env, *, lan_only):
    child = m.Child("workbench", [sys.executable, "-c", "import time; print('up', flush=True); time.sleep(60)"],
                    env=None, cwd=workspace, log=root / "workbench.log")
    return child

m.workbench_url = lambda child, port: f"http://127.0.0.1:{port}/?token=t"
m.check_ipv4_loopback = lambda: None
m.viewer_target = lambda bundle, workspace, env: [str(workspace)]
m.Bundle.tool = lambda self, name: [sys.executable, "-c", fake_viewer, refusal]
m.start_workbench = workbench
m.probe_workbench = lambda url: {"status": 200, "title": "OS Optics"}
sys.exit(m.main(["--exit-after-ready", "--workspace", str(root / "ws")]))
"""


def test_the_launcher_process_starts_without_the_viewer_the_kit_refuses(tmp_path):
    """End to end through a real Viewer child that fails as the Kit does (the error on stderr, exit 2): exit 0, one
    warning, and the start recorded without the Viewer."""
    root = tmp_path / "OSO (1)"
    (root / "data").mkdir(parents=True)
    script = tmp_path / "run_launcher.py"
    script.write_text(DEGRADED_SCRIPT)
    message = (f"cannot keep the viewer endpoint private at {root.as_posix()}/ws/.os-optics/run: its ancestor "
               f"{tmp_path.as_posix()} is writable by other users")
    out = subprocess.run([sys.executable, str(script), str(LAUNCHER_DIR / "oso_launcher.py"), str(root), message],
                         env={"PATH": os.environ.get("PATH", ""), "OSO_ROOT": str(root), "OSO_LANG": "en",
                              "PYTHONDONTWRITEBYTECODE": "1",  # no __pycache__ beside the launcher's source
                              # Windows sockets need SystemRoot (WinError 10106 without it)
                              **{k: os.environ[k] for k in ("SystemRoot", "SYSTEMROOT", "WINDIR") if k in os.environ}},
                         capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    ready = json.loads(next(line for line in out.stdout.splitlines() if line.startswith("OSO_READY "))[10:])
    assert ready["viewer"] == {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "folder": tmp_path.as_posix(),
                               "reason": f"the parent folder {tmp_path.as_posix()} can be changed by other users",
                               "message": f"the OS Optics Viewer could not start: {message}"}
    assert out.stderr.count("3D viewer is off") == 1 and "could not start [" not in out.stderr
    # the folder at fault holds the OS Optics folder itself
    assert "Everything else works" not in out.stderr and "OS Optics folder itself" in out.stderr


def test_launcher_output_never_fails_on_unencodable_folder_names(monkeypatch):
    """A redirected stream in the ANSI code page must escape a CJK path instead of raising UnicodeEncodeError."""
    import io

    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(oso_launcher.sys, "stdout", out)
    monkeypatch.setattr(oso_launcher.sys, "stderr", out)
    oso_launcher._tolerant_output()
    print("workspace D:/OS Optics 光学 smoke (1)", file=oso_launcher.sys.stdout)
    out.flush()
    assert b"\\u5149\\u5b66" in out.buffer.getvalue()


def test_a_stopped_viewer_descriptor_is_retracted_by_instance(tmp_path, monkeypatch):
    calls = []

    class FakeEndpoint:
        @staticmethod
        def retract(path, instance_id, wait_s=0):
            calls.append((path, instance_id))
            return True

    import types
    kit = types.ModuleType("os_optics_kit")
    viewer = types.ModuleType("os_optics_kit.viewer")
    viewer.endpoint = FakeEndpoint
    kit.viewer = viewer
    monkeypatch.setitem(sys.modules, "os_optics_kit", kit)
    monkeypatch.setitem(sys.modules, "os_optics_kit.viewer", viewer)
    monkeypatch.setitem(sys.modules, "os_optics_kit.viewer.endpoint", FakeEndpoint)
    bundle = types.SimpleNamespace(windows=False, root=tmp_path)
    info = {"instance_id": "abc", "endpoint_file": str(tmp_path / "viewer.json")}
    assert oso_launcher.retract_descriptor(bundle, info) is True
    assert calls == [(tmp_path / "viewer.json", "abc")]
    assert oso_launcher.retract_descriptor(bundle, info | {"reused": True}) is False
    assert oso_launcher.retract_descriptor(bundle, {"disabled": "EMBED_ENDPOINT_UNPROTECTED"}) is False


@pytest.mark.parametrize("reused", [False, True])
def test_launch_retracts_only_the_viewers_it_started_after_they_exit(children, monkeypatch, tmp_path, reused):
    """launch(): a port retry retracts the first Viewer (instance a) and the final stop the second (b), each after
    its child stopped and exited; a reused Viewer (no child of ours) is never retracted."""
    bundle, fake = children
    events = []

    class Started:
        def __init__(self, name):
            self.name, self.proc = name, FakeProc()
            self.proc.poll = lambda: 0 if ("stop", self.name) in events else None
            self.proc.wait = lambda timeout=None: 0

        def stop(self, grace=8.0):
            events.append(("stop", self.name))

    names = iter("ab")

    def viewer(bundle_, workspace, origin, env, target_of=None, on_spawn=None):
        name = next(names)
        info = {"instance_id": name, "endpoint_file": str(tmp_path / "viewer.json"), "reused": reused}
        return (None, info) if reused else (Started(name), info)

    busy = iter([True, False])
    workbench = types.SimpleNamespace(proc=FakeProc(returncode=0), stop=lambda grace=8.0: None)
    workbench.proc.poll = lambda: 0

    def workbench_url(child, port):
        if next(busy):
            raise LaunchError("WORKBENCH_PORT_BUSY", "busy")
        return "http://127.0.0.1:41000/?t"

    monkeypatch.setattr(oso_launcher, "retract_descriptor",
                        lambda bundle_, info, wait_s=2.0: events.append(("retract", info["instance_id"])) or True)
    monkeypatch.setattr(oso_launcher, "start_viewer", viewer)
    monkeypatch.setattr(oso_launcher, "start_workbench", lambda *a, **k: workbench)
    monkeypatch.setattr(oso_launcher, "workbench_url", workbench_url)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: 41000)
    monkeypatch.setattr(oso_launcher.time, "sleep", lambda s: None)
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=False)
    assert oso_launcher.launch(bundle, args) == 0
    if reused:
        assert not [e for e in events if e[0] == "retract"]
    else:
        assert events == [("stop", "a"), ("retract", "a"), ("stop", "b"), ("retract", "b")]


# ------------------------------------------------------------------------------------------------- the launcher's stdin

SPAWNS = ("run", "Popen", "call", "check_call", "check_output")


def test_no_process_the_launcher_starts_is_given_the_launchers_stdin():
    """Every subprocess call of the launcher names the child's stdin (``stdin=`` or ``input=``). A call that names
    neither hands the child the launcher's own stdin; for the desktop supervisor that is the app's pipe, which a
    thread is blocked reading, and on Windows a child stops on it before it runs any code (the test below)."""
    tree = ast.parse((LAUNCHER_DIR / "oso_launcher.py").read_text(encoding="utf-8"))
    spawns = [node for node in ast.walk(tree)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SPAWNS
              and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"]
    assert len(spawns) >= 8  # the walk still finds the launcher's calls
    inheriting = [node.lineno for node in spawns if not {"stdin", "input"} & {kw.arg for kw in node.keywords}]
    assert inheriting == [], f"oso_launcher.py lines {inheriting}: pass stdin=subprocess.DEVNULL"


STDIN_DRIVER = r"""
import importlib.util, json, os, sys, threading, time
from pathlib import Path

spec = importlib.util.spec_from_file_location("oso_launcher_stdin", sys.argv[1])
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
workspace = Path(sys.argv[2])


def watch_stdin():  # as desktop_supervisor does once it has printed OSO_DESKTOP_READY
    read = sys.stdin.buffer.read1
    while read(1 << 16):
        pass


threading.Thread(target=watch_stdin, daemon=True).start()
time.sleep(0.5)  # the read is pending
launcher.Bundle.python = property(lambda self: Path(sys.executable))
bundle = launcher.Bundle(workspace.parent / "OSO")
env = dict(os.environ, PYTHONPATH=sys.argv[3])
print(json.dumps({"store": launcher.ensure_tree_store(bundle, workspace, env),
                  "alive": launcher._alive(os.getpid())}), flush=True)
os._exit(0)  # the thread still reads stdin
"""


def test_a_projects_viewer_helpers_run_while_the_supervisor_reads_its_stdin(tmp_path):
    """The desktop supervisor's helper processes (the one that makes the design-tree store) run to their end while
    another thread of the supervisor is blocked reading its stdin, an open pipe as the desktop app gives it. With the
    supervisor's stdin handed down, each of them hangs on Windows until its timeout (120 s), and the Viewer of every project but the OS Optics workspace's reports VIEWER_FAILED."""
    kit = fake_kit(tmp_path)
    workspace = tmp_path / "project"
    workspace.mkdir()
    driver = tmp_path / "supervisor_stdin.py"
    driver.write_text(STDIN_DRIVER, encoding="utf-8")
    with open(tmp_path / "out.txt", "w+b") as out, open(tmp_path / "err.txt", "w+b") as err:
        proc = subprocess.Popen([sys.executable, str(driver), str(LAUNCHER_DIR / "oso_launcher.py"), str(workspace),
                                 kit["PYTHONPATH"]], stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=tmp_path)
        try:
            code = proc.wait(60)  # the pipe stays open: the supervisor's read never ends
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(30)
            pytest.fail("a helper process of the launcher did not end while the launcher's stdin was being read")
        finally:
            proc.stdin.close()
        out.seek(0)
        err.seek(0)
        text, errors = out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")
    assert code == 0, errors[-2000:]
    assert json.loads(text.strip().splitlines()[-1]) == {"store": True, "alive": True}
    assert (workspace / ".os-optics" / "VERSION").is_file()


# ------------------------------------------------------------------------------------------------- Python's caches

FILL = """
import compileall, contextlib, importlib.util, json, sys, tempfile, warnings
try:
    import fcntl
except ImportError:
    import msvcrt
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
bundle = launcher.Bundle(launcher.Path(sys.argv[2]), launcher.Path(sys.argv[3]))
sys.path[:] = [str(bundle.root / "lib"), str(bundle.root / "lib" / "site-packages")]  # the "bundled Python"
launcher.own_bytecode(bundle)
if sys.argv[4] == "shipped":
    sys.dont_write_bytecode = True
sys.exit(launcher.fill_python_caches(bundle))
"""


@pytest.fixture()
def python_bundle(tmp_path):
    """A program folder with a small Python library (a Matplotlib that saves its font list when it is imported) and a
    separate data folder, and a function that fills the caches in a process of its own."""
    root, data = tmp_path / "程序 (1)", tmp_path / "data"
    files = {"lib/json_like.py": "A = 1\n", "lib/test/test_x.py": "A = 1\n",
             "lib/site-packages/os_optics/__init__.py": "", "lib/site-packages/os_optics/lazy/late.py": "B = 2\n",
             "lib/site-packages/numpy/tests/test_y.py": "A = 1\n", "lib/site-packages/numpy/broken.py": "def (\n",
             "lib/site-packages/matplotlib/__init__.py": "import os\n\ndef get_cachedir():\n    return "
                                                         "os.environ['MPLCONFIGDIR']\n",
             "lib/site-packages/matplotlib/font_manager.py":
                 "import os\n\nclass FontManager:\n    __version__ = '9'\n\n"
                 "with open(os.path.join(os.environ['MPLCONFIGDIR'], 'fontlist-v9.json'), 'a') as f:\n"
                 "    f.write('{}')\n",
             "SHA256SUMS": "0  x\n"}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")

    def fill(folder=data, bytecode="own", expect=0):
        (folder / "mpl").mkdir(parents=True, exist_ok=True)
        out = subprocess.run([sys.executable, "-I", "-B", "-c", FILL, str(LAUNCHER_DIR / "oso_launcher.py"), str(root),
                              str(folder), bytecode], env=os.environ | {"MPLCONFIGDIR": str(folder / "mpl")},
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert out.returncode == expect and not out.stderr, out.stderr
        return out.stdout
    return types.SimpleNamespace(root=root, data=data, fill=fill, bundle=oso_launcher.Bundle(root, data))


def compiled(folder: Path) -> set[str]:
    return {path.name.split(".")[0] for path in folder.rglob("*.pyc")}


MODULES = {"json_like", "__init__", "late", "font_manager"}


def test_the_caches_are_filled_in_a_separate_data_folder_once_for_each_build(python_bundle):
    """Lazily imported modules too, no test suites; a module that does not compile is left out. The program folder is
    not written. A second run does nothing until the build changes or a cache is deleted."""
    b = python_bundle
    assert not oso_launcher.python_caches_filled(b.bundle)
    assert b.fill().startswith("filled in ")
    assert compiled(b.data / oso_launcher.PYCACHE_DIR) == MODULES and not list(b.root.rglob("*.pyc"))
    fonts = b.data / "mpl" / "fontlist-v9.json"
    assert fonts.read_text() == "{}" and oso_launcher.python_caches_filled(b.bundle)
    assert b.fill() == "" and fonts.read_text() == "{}"
    fonts.unlink()
    assert not oso_launcher.python_caches_filled(b.bundle)
    assert b.fill().startswith("filled in ") and fonts.is_file()
    (b.root / "SHA256SUMS").write_text("1  another build\n", encoding="utf-8")
    assert not oso_launcher.python_caches_filled(b.bundle)
    (b.data / oso_launcher.PYTHON_CACHES_RECORD).write_text('{"files": 3, "bundle"', encoding="utf-8")  # damaged
    assert not oso_launcher.python_caches_filled(b.bundle)


def test_a_fill_that_outlives_its_launcher_is_no_error(python_bundle, tmp_path):
    """The launcher reads its output. When that is gone, the caches count as filled and no error is reported."""
    b = python_bundle
    (b.data / "mpl").mkdir(parents=True)
    read, write = os.pipe()
    os.close(read)
    try:
        out = subprocess.run([sys.executable, "-I", "-B", "-c", FILL, str(LAUNCHER_DIR / "oso_launcher.py"),
                              str(b.root), str(b.data), "own"], env=os.environ | {"MPLCONFIGDIR": str(b.data / "mpl")},
                             stdout=write, stderr=subprocess.PIPE, text=True, timeout=120)
    finally:
        os.close(write)
    assert "fill_python_caches" not in out.stderr, out.stderr  # Python itself may note the lost output
    assert oso_launcher.python_caches_filled(b.bundle)


def test_a_font_installed_later_is_listed_at_the_next_start(python_bundle, monkeypatch, tmp_path):
    """Matplotlib keeps a saved list for good, and FONT_MISSING tells the user to install a font."""
    b = python_bundle
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    b.fill()
    fonts = b.data / "mpl" / "fontlist-v9.json"
    fonts.write_text("without the new font", encoding="utf-8")
    assert oso_launcher.python_caches_filled(b.bundle)
    (oso_launcher.font_folders(b.data)[-1] / "noto").mkdir(parents=True)
    assert not oso_launcher.python_caches_filled(b.bundle)
    assert b.fill().startswith("filled in ") and fonts.read_text() == "{}"
    assert oso_launcher.python_caches_filled(b.bundle)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux finds the user's fonts in XDG_DATA_HOME")
def test_programs_in_os_optics_find_the_fonts_the_user_installed(python_bundle, monkeypatch, tmp_path):
    b, home = python_bundle, tmp_path / "home"
    installed, seen = home / ".local/share/fonts/hei.ttf", Path(b.data, "xdg/data/fonts/hei.ttf")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    b.bundle.prepare_data()
    assert not os.path.lexists(seen.parent)
    installed.parent.mkdir(parents=True)
    installed.write_text("font")
    b.bundle.prepare_data()
    env = b.bundle.environment()
    assert Path(env["XDG_DATA_HOME"], "fonts", "hei.ttf") == seen and seen.read_text() == "font"
    before = oso_launcher.fonts_changed_at(b.data)
    os.utime(installed.parent, ns=(before + 10**9,) * 2)
    assert oso_launcher.fonts_changed_at(b.data) == before + 10**9  # Matplotlib's list is renewed
    # a start by one of the children (its XDG_DATA_HOME is ours) keeps the link; another folder of the user's replaces it
    monkeypatch.setenv("XDG_DATA_HOME", env["XDG_DATA_HOME"])
    b.bundle.prepare_data()
    assert seen.read_text() == "font"
    (tmp_path / "share/fonts").mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    b.bundle.prepare_data()
    assert seen.parent.resolve() == tmp_path / "share/fonts" and installed.is_file()
    # fonts put into the data folder itself stay
    seen.parent.unlink()
    seen.parent.mkdir()
    seen.write_text("own")
    b.bundle.prepare_data()
    assert seen.read_text() == "own" and not seen.parent.is_symlink()


def test_the_portable_folder_and_shipped_bytecode_keep_their_rules(python_bundle):
    """Shipped unchecked-hash bytecode: only the font list is made, and an older version's cache goes. A data folder inside the program folder: the
    bytecode goes beside the modules, not under a mirrored path (Windows MAX_PATH)."""
    b = python_bundle
    b.fill()  # an older version, in the same data folder
    assert compiled(b.data)
    (b.root / "SHA256SUMS").write_text("1  a build with bytecode\n", encoding="utf-8")
    b.fill(bytecode="shipped")
    assert not compiled(b.root) and not (b.data / oso_launcher.PYCACHE_DIR).exists() and (b.data / "mpl" / "fontlist-v9.json").is_file()
    b.fill(folder=b.root / "data")
    assert compiled(b.root / "lib") == MODULES and not compiled(b.root / "data")


def test_a_fill_that_was_cut_short_goes_on_at_the_next_start(python_bundle):
    """What is there is kept; a lock left by a process killed while it saved the font list does not stay in the way."""
    b = python_bundle
    b.fill()
    (b.data / oso_launcher.PYTHON_CACHES_RECORD).unlink()  # as after a kill: written last
    [late] = b.data.rglob("late.*.pyc")
    [kept] = b.data.rglob("json_like.*.pyc")
    late.unlink()
    before = kept.stat().st_mtime_ns
    left = b.data / "mpl" / "fontlist-v9.json.matplotlib-lock"
    left.touch()
    os.utime(left, (1, 1))
    assert b.fill().startswith("filled in ")
    assert late.is_file() and kept.stat().st_mtime_ns == before and not left.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="holds the lock with flock")
def test_only_one_of_two_starts_fills_the_caches(python_bundle):
    import fcntl
    b = python_bundle
    (b.data / "oso" / "run").mkdir(parents=True)
    with open(b.data / "oso" / "run" / "python-caches.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert b.fill() == "" and not compiled(b.data)
    assert b.fill().startswith("filled in ")


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a folder this user cannot write")
def test_a_cache_that_cannot_be_written_is_no_error(python_bundle):
    b = python_bundle
    (b.data / oso_launcher.PYCACHE_DIR).mkdir(parents=True)
    (b.data / oso_launcher.PYCACHE_DIR).chmod(0o555)
    assert "cannot be written" in b.fill() and not oso_launcher.python_caches_filled(b.bundle)


def test_starting_the_fill_never_fails_a_start(children, monkeypatch, tmp_path):
    bundle, fake = children
    assert oso_launcher.start_python_caches(bundle, {}) is None and not fake.instances  # no bundled Python
    bundle.python.parent.mkdir(parents=True)
    bundle.python.write_text("")
    child = oso_launcher.start_python_caches(bundle, {"A": "1"})
    assert child.name == "python-caches" and child.idle and child.argv[1:3] == ["-I", "-B"]
    assert child.argv[-3:] == ["--fill-python-caches", "--data-dir", str(bundle.data)]

    def refuse(*args, **kwargs):
        raise PermissionError("no more processes")
    monkeypatch.setattr(oso_launcher, "Child", refuse)
    assert oso_launcher.start_python_caches(bundle, {}) is None


def test_a_portable_start_fills_the_caches_after_it_is_ready_and_stops_with_it(degraded_launch, monkeypatch, tmp_path,
                                                                               capsys):
    bundle, fake = degraded_launch
    bundle.python.parent.mkdir(parents=True)
    bundle.python.write_text("")
    order = []
    monkeypatch.setattr(oso_launcher, "_open", lambda url, args: order.append([c.name for c in fake.instances]))
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=False)
    assert oso_launcher.launch(bundle, args) == 0
    assert order == [["workbench", "viewer"]]
    assert fake.instances[-1].name == "python-caches" and fake.instances[-1].stopped == 1


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux portable launcher and SIGKILL")
@pytest.mark.parametrize("restart", ["headless", "workbench"])
def test_a_start_stops_only_an_orphaned_headless_task(tmp_path, restart):
    import shutil

    root = tmp_path / "OS Optics"
    bundle = oso_launcher.Bundle(root)
    bundle.data.mkdir(parents=True)
    app = root / "app"
    (app / "launcher").mkdir(parents=True)
    (app / "composition").mkdir()
    for name in ("os-optics.patch.yml", "os-optics-headless.patch.yml", "os-optics-headless.mjs"):
        (app / "composition" / name).write_text("fixture")
    launch = shutil.copy2(LAUNCHER_DIR / "launch.sh", root)
    shutil.copy2(LAUNCHER_DIR / "oso_launcher.py", app / "launcher")
    for path, script in (
        (bundle.python, f'#!/bin/sh\n[ "$4" = --fill-python-caches ] && exit 0\nexec "{sys.executable}" "$@"\n'),
        (bundle.node, '#!/bin/sh\nfor task do :; done\nif [ "$task" = sleep ]; then echo $$; exec sleep 60; fi\n'),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script)
        path.chmod(0o755)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    argv = [launch, "--workspace", str(tmp_path / "ws"), "--headless", "--json"]
    first = subprocess.Popen([*argv, "sleep"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    marker = None
    try:
        line = first.stdout.readline()
        assert line, first.stderr.read()
        pid = int(line)
        marker = oso_launcher.process_marker(pid)
        assert marker
        other = subprocess.run([*argv, "quick"], env=env, capture_output=True, text=True, timeout=20, check=True)
        assert not other.stdout and oso_launcher.process_marker(pid)
        first.kill()
        first.wait(10)
        assert oso_launcher.process_marker(pid)
        if restart == "headless":
            command = [*argv, "quick"]
        else:
            driver = tmp_path / "restart.py"
            driver.write_text(SIGNAL_SCRIPT.replace("--no-browser", "--exit-after-ready"))
            command = [sys.executable, "-B", driver, app / "launcher" / "oso_launcher.py", root]
            env["OSO_ROOT"] = str(root)
        again = subprocess.run(command, env=env, capture_output=True, text=True, timeout=20, check=True)
        assert restart != "headless" or not again.stdout
        assert f"Stopped the headless task (process {pid})" in again.stderr
        assert not oso_launcher.process_marker(pid)
        assert not list((bundle.data / "oso" / "run").glob("child-*.json"))
    finally:
        first.kill()
        first.wait(10)
        if marker and oso_launcher.process_marker(pid) == marker:
            os.kill(pid, signal.SIGKILL)
