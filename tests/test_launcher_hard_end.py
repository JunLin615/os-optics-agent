"""What a launcher leaves behind when it ends without its cleanup (killed, a crash), and a quit while its main thread is
held up (os-optics-agent#35, #37 items 2 to 4). The processes are real; only the Kit's Viewer is a stand-in that sleeps.

On Windows the children end with the launcher (a kill-on-close job object). Elsewhere the next start stops them, and
only a process that is exactly the recorded one."""
from __future__ import annotations

import contextlib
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

LAUNCHER = REPO / "packaging" / "launcher" / "oso_launcher.py"
spec = importlib.util.spec_from_file_location("oso_launcher_hard_end", LAUNCHER)
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
WINDOWS = sys.platform == "win32"
SLEEP = [sys.executable, "-c", "import time; time.sleep(120)"]

#: The launcher's own --desktop-supervisor. Each Viewer is a real Child that starts a process of its own; argv[4] is
#: run first and can hold the main thread up. The supervisor also starts a workbench Child and a "browser" of its own.
DRIVER = r"""
import importlib.util, json, os, subprocess, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
root, data = Path(sys.argv[2]), Path(sys.argv[3])
(root / "supervisor.pid").write_text(str(os.getpid()), encoding="ascii")
sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
tree = [sys.executable, "-c", "import subprocess, sys, time\n"
        "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']).pid, flush=True)\n"
        "time.sleep(120)"]
starts = 0


def child(bundle, name, folder, on_spawn=None):
    made = m.Child(name, tree, env=None, cwd=folder, log=bundle.data / "oso" / "logs" / (name + ".log"))
    m.record_child(bundle, made)
    if on_spawn is not None:
        on_spawn(made)
    return made, int(made.wait_for(lambda line: line, 60))


def viewer(bundle, workspace, origin, env, warned=None, target_of=None, on_spawn=None):
    global starts
    starts += 1
    made, inner = child(bundle, "viewer", workspace, on_spawn)
    pids = {"viewer": made.proc.pid, "viewer_child": inner}
    if starts == 1:
        workbench, inner = child(bundle, "workbench", workspace)
        browser = subprocess.Popen(sleep, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        pids |= {"workbench": workbench.proc.pid, "workbench_child": inner, "browser": browser.pid}
    (root / f"pids-{starts}.json").write_text(json.dumps(pids), encoding="utf-8")
    after(starts, made)
    return made, {"url": "http://127.0.0.1:1/", "reused": False}


def after(start, made):
    pass


m.check_ipv4_loopback = lambda: None
m.start_viewer_or_off = viewer
exec(sys.argv[4])
sys.exit(m.main(["--desktop-supervisor", "--data-dir", str(data)]))
"""


def running(pid: int) -> bool:
    return oso_launcher.process_marker(pid) is not None


def gone(*pids: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while any(map(running, pids)) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not any(map(running, pids))


@pytest.fixture
def desktop(tmp_path):
    """Starts supervisors (``start(hold)``, ready when it returns) and ends whatever is left at the end."""
    data, driver = tmp_path / "用户 数据", tmp_path / "driver.py"
    driver.write_text(DRIVER, encoding="utf-8")
    started: list[tuple[subprocess.Popen, Path]] = []

    def start(hold: str = "") -> tuple[subprocess.Popen, dict]:
        root = tmp_path / f"start-{len(started)}"
        root.mkdir()
        with open(root / "stderr.txt", "wb") as err:
            proc = subprocess.Popen([sys.executable, "-B", str(driver), str(LAUNCHER), str(root), str(data), hold],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=tmp_path)
        started.append((proc, root))
        line = proc.stdout.readline()
        assert line.startswith(b"OSO_DESKTOP_READY "), (root / "stderr.txt").read_text(encoding="utf-8")
        assert proc.stdout.readline().startswith(b"OSO_DESKTOP_VIEWER ")
        return proc, json.loads((root / "pids-1.json").read_text(encoding="utf-8"))

    start.data, start.roots = data, started
    yield start
    killed = []
    for proc, root in started:
        proc.kill()
        proc.wait(10)
        proc.stdin.close()
        proc.stdout.close()
        for record in root.glob("pids-*.json"):
            for pid in json.loads(record.read_text(encoding="utf-8")).values():
                if running(pid):
                    killed.append(pid)
                    with contextlib.suppress(OSError):  # Windows refuses it for a process that is just ending
                        os.kill(pid, 9)
    # On Windows a kill only starts the end: until the process is gone its working folder (the workspace, or this
    # test's folder) stays open and the temporary folder cannot be removed.
    gone(*killed)


def test_a_killed_supervisor_leaves_no_viewer_for_the_next_start(desktop):
    first, pids = desktop()
    run = desktop.data / "oso" / "run"
    assert len(list(run.glob("child-*.json"))) == 2 and all(map(running, pids.values()))
    # A Windows venv may interpose a redirector. Kill the driver itself in either launch mode.
    supervisor = int((desktop.roots[0][1] / "supervisor.pid").read_text(encoding="ascii"))
    if WINDOWS:
        os.kill(supervisor, 9)
    else:
        assert first.pid == supervisor
        first.kill()
    first.wait(10)
    if WINDOWS:  # the job object ends them with it, before any other start
        assert gone(pids["viewer"], pids["viewer_child"], pids["workbench"])
    else:
        assert running(pids["viewer"])
    # what the workbench opened, and a browser the supervisor opened, are the user's
    assert running(pids["browser"])
    assert not WINDOWS or running(pids["workbench_child"])
    assert list(run.glob("headless-*.json"))
    second, others = desktop()
    assert gone(pids["viewer"], pids["viewer_child"], pids["workbench"]) and running(pids["browser"])
    actual = int((desktop.roots[1][1] / "supervisor.pid").read_text(encoding="ascii"))
    assert [json.loads(p.read_text(encoding="utf-8"))["pid"] for p in run.glob("headless-*.json")] == [actual]
    assert running(others["viewer"])
    second.stdin.close()
    assert second.wait(15) == 0
    assert gone(others["viewer"]) and not list(run.glob("headless-*.json"))
    assert not (run / f"child-{others['viewer']}.json").exists()


@pytest.mark.parametrize("hold, starts", [
    ("m.ProjectViewers.tick = lambda self: time.sleep(120)", 1),  # a call that does not return
    # the Viewer ends, and its restart takes its time
    ("after = lambda start, made: (made.proc.kill(), made.proc.wait()) if start == 1 else time.sleep(120)", 2),
], ids=["call", "restart"])
def test_the_app_quits_promptly_while_the_main_thread_is_held_up(desktop, hold, starts):
    proc, _pids = desktop(hold)
    root = desktop.roots[-1][1]
    deadline = time.monotonic() + 30
    while not (root / f"pids-{starts}.json").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(1.5)  # the main thread is in the held call by now
    pids = json.loads((root / f"pids-{starts}.json").read_text(encoding="utf-8"))
    assert proc.poll() is None and running(pids["viewer"])
    began = time.monotonic()
    proc.stdin.close()
    assert proc.wait(15) == 0
    assert time.monotonic() - began < 5.0  # the app kills it after 5 s
    assert gone(pids["viewer"])
    assert not list((desktop.data / "oso" / "run").glob("headless-*.json"))


# ------------------------------------------------------------------------------------------------- records

@pytest.fixture
def sleeper():
    proc = subprocess.Popen(SLEEP, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS)
    yield proc
    proc.kill()
    proc.wait(10)


def write(path: Path, **doc) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_a_process_is_named_by_its_id_and_its_start(sleeper):
    marker = oso_launcher.process_marker(sleeper.pid)
    assert marker and marker == oso_launcher.process_marker(sleeper.pid)
    assert oso_launcher.own_record() == {"pid": os.getpid(), "process": oso_launcher.process_marker(os.getpid())}
    assert oso_launcher._alive(sleeper.pid) and oso_launcher._record_alive({"pid": sleeper.pid, "process": marker})
    assert oso_launcher._record_alive({"pid": sleeper.pid})  # an earlier version's record: the ID alone
    assert not oso_launcher._record_alive({"pid": sleeper.pid, "process": "another start"})  # a reused ID
    sleeper.kill()
    sleeper.wait(10)  # on Windows its handle is still open here: an ended process that can still be opened
    assert oso_launcher.process_marker(sleeper.pid) is None and not oso_launcher._alive(sleeper.pid)
    assert not oso_launcher._record_alive({"pid": sleeper.pid, "process": marker})
    assert not oso_launcher._alive(0) and not oso_launcher._record_alive({"pid": "x"})


@pytest.mark.skipif(not WINDOWS, reason="Windows exit codes")
def test_an_exit_code_equal_to_still_active_is_not_a_running_process():
    proc = subprocess.Popen([sys.executable, "-c", "import os; os._exit(259)"], stdin=subprocess.DEVNULL)
    assert proc.wait(30) == 259
    assert not oso_launcher._alive(proc.pid)


def test_only_the_recorded_process_of_a_launcher_that_is_gone_is_stopped(tmp_path, sleeper, monkeypatch):
    bundle = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data")
    run = bundle.data / "oso" / "run"
    marker = oso_launcher.process_marker(sleeper.pid)
    retracted: list = []
    monkeypatch.setattr(oso_launcher, "retract_descriptor",
                        lambda bundle, info, wait_s=2.0: retracted.append(info.get("instance_id")))
    ended = {"pid": os.getpid(), "process": "an earlier process with this ID"}

    kept = write(run / "child-1.json", name="viewer", pid=sleeper.pid, process=marker,
                 launcher=oso_launcher.own_record())
    oso_launcher.stop_left_children(bundle)
    assert sleeper.poll() is None and kept.exists()  # its launcher runs
    kept.unlink()
    for process in ("another start", None):  # the ID now belongs to another program, or cannot be told
        other = write(run / "child-2.json", name="viewer", pid=sleeper.pid, process=process, launcher=ended)
        oso_launcher.stop_left_children(bundle)
        assert sleeper.poll() is None and not other.exists()
    retracted.clear()
    left = write(run / "child-3.json", name="viewer", pid=sleeper.pid, process=marker, launcher=ended,
                 instance_id="abc", endpoint_file="viewer.json")
    oso_launcher.stop_left_children(bundle)
    assert sleeper.wait(10) is not None and not left.exists() and retracted == ["abc"]


def test_the_project_viewers_of_a_killed_launcher_of_1_2_0_are_stopped(tmp_path, monkeypatch, sleeper):
    """viewer-status.json names the projects, and the descriptor in each project folder its Viewer's process."""
    bundle, project = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data"), tmp_path / "项目 two"
    monkeypatch.setattr(oso_launcher, "process_start", lambda pid, real=oso_launcher.process_start:
                        real(pid) and (real(pid)[0], "/x/OSO/runtime/python/bin/python3"))
    dead = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL)
    dead.wait(30)
    write(bundle.data / "oso" / "run" / "launcher.json", pid=dead.pid)
    descriptor = write(project.joinpath(*oso_launcher.DESCRIPTOR_REL), pid=sleeper.pid, instance_id="abc")
    began, _ = oso_launcher.process_start(sleeper.pid)

    def runs(pid=dead.pid, written=None, **entry) -> bool:
        write(bundle.data / oso_launcher.VIEWER_STATUS, pid=pid,
              workspaces=[{"path": str(project), "state": "running", "instance_id": "abc"} | entry])
        os.utime(descriptor, (written or time.time(),) * 2)
        oso_launcher.stop_left_children(bundle)
        return sleeper.poll() is None

    assert runs(instance_id="another")  # started by someone else since
    assert runs(state="reused")
    assert runs(pid=dead.pid + 1)  # another launcher's list
    assert runs(written=began - 60)  # a reused ID
    assert not runs()


def test_what_a_killed_launcher_of_1_2_0_left_is_stopped(tmp_path, monkeypatch):
    """Its launcher.json is the only record. A process that started after it, or another program, is not its own."""
    bundle = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data")
    workbench, viewer = (subprocess.Popen(SLEEP, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS)
                         for _ in range(2))
    try:
        began, program = oso_launcher.process_start(workbench.pid)
        assert abs(began - time.time()) < 30 and "python" in os.path.basename(program).lower()
        programs = {workbench.pid: "/x/OSO/runtime/node/bin/node", viewer.pid: r"C:\OSO\runtime\python\python.exe"}
        monkeypatch.setattr(oso_launcher, "process_start", lambda pid, real=oso_launcher.process_start:
                            real(pid) and (real(pid)[0], programs.get(pid, "/usr/bin/other").replace("\\", "/")))
        record = write(bundle.data / "oso" / "run" / "launcher.json", pid=os.getpid(), workbench_pid=workbench.pid,
                       viewer={"pid": viewer.pid})

        def left(written: float, **changes) -> int:
            write(record, **json.loads(record.read_text(encoding="utf-8")) | changes)
            os.utime(record, (written, written))
            oso_launcher.stop_left_children(bundle)
            return sum(proc.poll() is None for proc in (workbench, viewer))

        dead = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL)
        dead.wait(30)
        assert left(time.time()) == 2  # its launcher (this process) runs
        assert left(began - 60, pid=dead.pid) == 2  # these processes got the IDs later
        assert left(time.time(), workbench_pid=viewer.pid, viewer={"pid": workbench.pid}) == 2  # another program
        assert left(time.time(), workbench_pid=workbench.pid, viewer={"pid": viewer.pid}) == 0
    finally:
        for proc in (workbench, viewer):
            proc.kill()
            proc.wait(10)


def test_records_of_ended_runs_are_removed_at_the_next_start(tmp_path, sleeper):
    bundle = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data")
    run = bundle.data / "oso" / "run"
    dead = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL)
    dead.wait(30)
    marker = oso_launcher.process_marker(sleeper.pid)
    write(run / f"headless-{dead.pid}.json", pid=dead.pid)
    write(run / "headless-7.json", pid=sleeper.pid, process="another start", kind="desktop")
    live = write(run / f"headless-{sleeper.pid}.json", pid=sleeper.pid, process=marker, kind="desktop")
    os.utime(live, (time.time() - 86400,) * 2)  # the computer slept: no heartbeat, yet it is exactly this process
    assert oso_launcher.data_users(bundle.data) == ["desktop"]
    bundle.prepare_data()
    assert list(run.glob("headless-*.json")) == [live]


# ------------------------------------------------------------------------------------------------- project folders

def test_an_unreachable_project_folder_holds_up_neither_the_loop_nor_the_quit(tmp_path, monkeypatch):
    """File calls on a project of a dropped network drive may take a minute: they are made on the worker thread."""
    bundle = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data")
    away = tmp_path / "away"
    held, release = threading.Event(), threading.Event()

    def refusal(bundle, folder):
        held.set()
        release.wait(60)
        return "PROJECT_MISSING", "gone"

    monkeypatch.setattr(oso_launcher, "project_refusal", refusal)
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", lambda *a, **k: pytest.fail("not admitted"))
    pv = oso_launcher.ProjectViewers(bundle, "dsh-app://app", {}, None)
    try:
        oso_launcher.write_private(bundle.data / oso_launcher.VIEWER_REQUESTS, {
            "schema": oso_launcher.VIEWER_REQUESTS_SCHEMA, "v": 1, "workspaces": [{"path": str(away)}]})
        began = time.monotonic()
        pv.tick()
        assert held.wait(10)
        pv.tick()
        assert [w["state"] for w in pv.status()["workspaces"]] == ["starting"]
        pv.close(wait_s=0.2)
        assert time.monotonic() - began < 5.0
    finally:
        release.set()
        pv.close()


def test_a_descriptor_on_an_unreachable_drive_does_not_hold_up_a_stop(tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(oso_launcher, "RETRACT_LIMIT_S", 0.2)
    monkeypatch.setattr(oso_launcher, "retract_descriptor", lambda *a, **k: release.wait(60))
    bundle = oso_launcher.Bundle(tmp_path / "OSO", tmp_path / "data")
    pv = oso_launcher.ProjectViewers(bundle, "dsh-app://app", {}, None)
    children = [oso_launcher.Child("viewer", SLEEP, env=None, cwd=tmp_path, log=tmp_path / f"{i}.log")
                for i in range(3)]
    for i, child in enumerate(children):
        pv.entries[str(i)] = {"path": tmp_path / str(i), "state": "running", "child": child, "info": {}}
    try:
        began = time.monotonic()
        pv.close(wait_s=0.2)
        assert time.monotonic() - began < 5.0
        assert all(child.proc.poll() is not None for child in children)
    finally:
        release.set()


# ------------------------------------------------------------------------------------------------- supervisor.log

def test_the_supervisors_messages_are_utf8_whatever_the_code_page(tmp_path):
    """The app appends the supervisor's stderr to supervisor.log beside its own UTF-8 lines; ``-I`` ignores PYTHONUTF8,
    and a redirected stream has the ANSI code page on Windows."""
    installed = tmp_path / "程序"
    launcher = installed / "app" / "launcher" / "oso_launcher.py"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(LAUNCHER.read_bytes())
    done = subprocess.run([sys.executable, "-I", "-B", str(launcher), "--desktop-supervisor", "--data-dir",
                           str(installed / "data")], stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                          env=dict(os.environ, OSO_LANG="zh-CN"))
    text = done.stderr.decode("utf-8")
    assert done.returncode == 3 and oso_launcher.message("DESKTOP_DATA_IN_INSTALL.what", "zh-CN") in text
    assert str(installed) in text
