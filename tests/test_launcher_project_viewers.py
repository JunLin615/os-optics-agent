"""The Viewers of the projects the workbench shows (ProjectViewers, os-optics-harness#r7 item 2).

The workbench plugin's Host lists the projects (workspaces other than the OS Optics workspace) that a workbench window
shows in a view with the Viewer (oso/run/viewer-requests.json); the desktop supervisor and the portable start start a
Viewer for each, with the bundled Kit and the same checks as the OS Optics workspace's Viewer, stop it when the
project is no longer listed and when they end, and say what they do in oso/run/viewer-status.json.

Most tests fake the Viewer process (start_viewer_or_off). With OSO_TEST_KIT_VENV naming a virtual environment that
holds the Kit and the engine (os-optics-kit view --live --embed --tree), the last test starts the real Kit Viewer for a
new project folder that has no endpoint, through the real start_viewer and verify_viewer, and checks that releasing
the project stops the process and retracts its descriptor."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_projects", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
LaunchError = oso_launcher.LaunchError
ORIGIN = "dsh-app://app"


class FakeProc:
    def __init__(self) -> None:
        self.code = None
        self.pid = 4242

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code


class FakeViewer:
    def __init__(self) -> None:
        self.proc = FakeProc()
        self.stopped = 0

    def stop(self, grace=8.0):
        self.stopped += 1
        self.proc.code = 0


class Starts:
    """start_viewer_or_off, faked: records each call and answers from ``plan`` (per project folder name)."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.viewers: list[FakeViewer] = []
        self.plan: dict[str, object] = {}
        self.gate: threading.Event | None = None

    def __call__(self, bundle, workspace, parent_origin, env, warned=None, target_of=None, on_spawn=None):
        self.calls.append({"workspace": Path(workspace), "origin": parent_origin, "target_of": target_of})
        spawned = None
        if self.gate is not None:
            if on_spawn is not None and self.plan.get(Path(workspace).name) == "spawn":
                spawned = FakeViewer()  # the Kit process exists; its readiness is what the gate holds
                self.viewers.append(spawned)
                on_spawn(spawned)
            self.gate.wait(10)
        if spawned is not None:
            if spawned.stopped:
                raise LaunchError("VIEWER_FAILED", "the OS Optics Viewer could not start: it exited")
            return spawned, {"url": "http://127.0.0.1:41001/", "instance_id": "spawned", "reused": False}
        answer = self.plan.get(Path(workspace).name)
        if isinstance(answer, Exception):
            raise answer
        if answer == "reused":
            return None, {"url": "http://127.0.0.1:41002/", "instance_id": "reused", "pid": os.getpid(),
                          "reused": True}
        if isinstance(answer, dict):
            return None, answer
        viewer = FakeViewer()
        self.viewers.append(viewer)
        return viewer, {"url": "http://127.0.0.1:41001/", "instance_id": f"i{len(self.viewers)}", "reused": False}


@pytest.fixture
def projects(tmp_path, monkeypatch):
    starts = Starts()
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", starts)
    retracted: list = []
    monkeypatch.setattr(oso_launcher, "retract_descriptor",
                        lambda bundle, info, wait_s=2.0: retracted.append(dict(info or {})) or True)
    root = tmp_path / "OS Optics 程序"
    root.mkdir()
    bundle = oso_launcher.Bundle(root, tmp_path / "数据")
    (bundle.data / "workspace").mkdir(parents=True)
    pv = oso_launcher.ProjectViewers(bundle, ORIGIN, {}, bundle.data / "workspace")
    yield types.SimpleNamespace(pv=pv, bundle=bundle, starts=starts, retracted=retracted, tmp=tmp_path)
    pv.close(wait_s=5)


def request(bundle, *folders: Path) -> None:
    oso_launcher.write_private(bundle.data / oso_launcher.VIEWER_REQUESTS, {
        "schema": oso_launcher.VIEWER_REQUESTS_SCHEMA, "v": 1,
        "workspaces": [{"path": str(folder), "workspace_id": f"w{i}"} for i, folder in enumerate(folders)]})


def status(bundle) -> dict:
    return json.loads((bundle.data / oso_launcher.VIEWER_STATUS).read_text(encoding="utf-8"))


def state_of(bundle, folder: Path) -> dict | None:
    return next((w for w in status(bundle)["workspaces"] if Path(w["path"]) == folder), None)


def settle(pv, predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pv.tick()
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("not settled")


def project(tmp: Path, name: str) -> Path:
    folder = tmp / "用户 项目" / name
    folder.mkdir(parents=True)
    return folder


def test_a_listed_project_gets_its_viewer_with_the_project_target_and_this_origin(projects):
    a = project(projects.tmp, "a")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")
    [call] = projects.starts.calls
    assert call["workspace"] == a and call["origin"] == ORIGIN
    assert call["target_of"] is oso_launcher.project_viewer_target
    shown = state_of(projects.bundle, a)
    assert shown["url"] == "http://127.0.0.1:41001/" and shown["instance_id"] == "i1"
    doc = status(projects.bundle)
    assert doc["schema"] == oso_launcher.VIEWER_STATUS_SCHEMA and doc["pid"] == os.getpid()
    for _ in range(3):  # still listed: nothing else is started
        projects.pv.tick()
    assert len(projects.starts.calls) == 1


def test_an_unlisted_project_is_stopped_and_its_descriptor_retracted(projects):
    a = project(projects.tmp, "a")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")
    request(projects.bundle)
    projects.pv.tick()
    assert projects.starts.viewers[0].stopped == 1
    assert projects.retracted[-1]["instance_id"] == "i1"
    assert status(projects.bundle)["workspaces"] == []


def test_the_os_optics_workspace_is_left_to_its_own_viewer(projects):
    request(projects.bundle, projects.bundle.data / "workspace")
    for _ in range(5):
        projects.pv.tick()
        time.sleep(0.02)
    assert projects.starts.calls == [] and status(projects.bundle)["workspaces"] == []


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_another_name_of_the_os_optics_workspace_gets_no_second_viewer(projects):
    alias = projects.tmp / "alias"
    alias.symlink_to(projects.bundle.data / "workspace", target_is_directory=True)
    request(projects.bundle, alias)
    settle(projects.pv, lambda: status(projects.bundle)["workspaces"] == [] and projects.pv.entries)
    assert projects.starts.calls == []


def test_folders_that_are_no_project_are_refused_in_plain_words(projects, monkeypatch):
    home = projects.tmp / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    gone = projects.tmp / "gone"
    private = projects.bundle.data / "dsh" / "sessions"
    private.mkdir(parents=True)
    request(projects.bundle, home, gone, private)
    settle(projects.pv, lambda: [w["state"] for w in status(projects.bundle)["workspaces"]] == ["refused"] * 3)
    codes = {Path(w["path"]).name: (w["state"], w["code"]) for w in status(projects.bundle)["workspaces"]}
    assert codes == {"home": ("refused", "PROJECT_TOO_WIDE"), "gone": ("refused", "PROJECT_MISSING"),
                     "sessions": ("refused", "PROJECT_PRIVATE")}
    assert all(w["reason"] for w in status(projects.bundle)["workspaces"])
    assert projects.starts.calls == []
    root = Path(os.path.abspath(os.sep))
    assert oso_launcher.project_refusal(projects.bundle, root)[0] == "PROJECT_TOO_WIDE"
    assert oso_launcher.project_refusal(projects.bundle, projects.bundle.root)[0] == "PROJECT_PRIVATE"
    assert oso_launcher.project_refusal(projects.bundle, projects.bundle.data)[0] == "PROJECT_PRIVATE"
    inner = projects.bundle.data / "workspace" / "子 项目"
    inner.mkdir()
    assert oso_launcher.project_refusal(projects.bundle, inner) is None  # a folder in the OS Optics workspace


def test_at_most_the_newest_requests_run(projects):
    folders = [project(projects.tmp, name) for name in "abcde"]
    request(projects.bundle, *folders)
    settle(projects.pv, lambda: len(projects.starts.viewers) == oso_launcher.PROJECT_VIEWERS_MAX)
    started = [c["workspace"] for c in projects.starts.calls]
    assert started == folders[:oso_launcher.PROJECT_VIEWERS_MAX]


def test_a_kit_refusal_is_reported_off_and_not_retried(projects):
    a = project(projects.tmp, "a")
    projects.starts.plan["a"] = {"disabled": "EMBED_ENDPOINT_UNPROTECTED", "reason": "the parent folder /x belongs "
                                 "to another user", "folder": "/x"}
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "off")
    for _ in range(3):
        projects.pv.tick()
    assert len(projects.starts.calls) == 1
    assert state_of(projects.bundle, a)["code"] == "EMBED_ENDPOINT_UNPROTECTED"


def test_a_failing_start_is_tried_a_few_times_then_reported_failed(projects, monkeypatch):
    monkeypatch.setattr(oso_launcher, "VIEWER_RETRY_S", 0.0)
    a = project(projects.tmp, "a")
    projects.starts.plan["a"] = LaunchError("VIEWER_FAILED", "the OS Optics Viewer could not start: boom")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "failed")
    assert len(projects.starts.calls) == oso_launcher.VIEWER_TRIES
    assert state_of(projects.bundle, a)["code"] == "VIEWER_FAILED"
    request(projects.bundle)  # taken off the list, then asked for afresh: tried again
    projects.pv.tick()
    projects.starts.plan.pop("a")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")


def test_a_viewer_that_stops_is_started_again(projects, monkeypatch):
    monkeypatch.setattr(oso_launcher, "VIEWER_RETRY_S", 0.0)
    a = project(projects.tmp, "a")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")
    projects.starts.viewers[0].proc.code = 1
    settle(projects.pv, lambda: len(projects.starts.viewers) == 2
           and (state_of(projects.bundle, a) or {}).get("state") == "running")
    assert projects.retracted[0]["instance_id"] == "i1"


def test_a_failed_project_viewer_is_tried_again_after_growing_pauses_and_stays_reported(projects, capsys):
    now = [1000.0]
    projects.pv.clock = lambda: now[0]
    a = project(projects.tmp, "a")
    projects.starts.plan["a"] = LaunchError("STARTUP_TIMEOUT", "viewer did not become ready within 120 s")
    request(projects.bundle, a)
    calls = projects.starts.calls

    def tried(count):
        settle(projects.pv, lambda: len(calls) == count and projects.pv.entries and
               all(entry["state"] == "exited" for entry in projects.pv.entries.values()))

    tried(2)  # at once, and again at once
    now[0] += oso_launcher.VIEWER_RETRY_S
    tried(3)
    for number, pause in enumerate((60, 120, 240), start=4):
        assert state_of(projects.bundle, a) == {"path": str(a), "state": "failed", "code": "STARTUP_TIMEOUT",
                                                "reason": "viewer did not become ready within 120 s"}
        now[0] += pause - 1
        for _ in range(3):
            projects.pv.tick()
        assert len(calls) == number - 1
        now[0] += 1
        tried(number)
    assert capsys.readouterr().err.count("[STARTUP_TIMEOUT]") == 3  # the later tries are silent
    projects.starts.plan.pop("a")
    now[0] += 480
    settle(projects.pv, lambda: state_of(projects.bundle, a)["state"] == "running")
    assert "code" not in state_of(projects.bundle, a)


def test_a_project_viewer_that_ran_well_for_a_while_starts_counting_again(projects):
    now = [1000.0]
    projects.pv.clock = lambda: now[0]
    a = project(projects.tmp, "a")
    request(projects.bundle, a)
    for number in range(1, 7):  # twice as often as a Viewer that keeps failing is started quickly
        settle(projects.pv, lambda: len(projects.starts.viewers) == number and
               state_of(projects.bundle, a)["state"] == "running")
        now[0] += oso_launcher.VIEWER_STEADY_S
        projects.starts.viewers[-1].proc.code = 1


def test_a_running_viewer_is_published_again_after_another_os_optics_replaced_it_and_quit(projects, monkeypatch):
    """Two OS Optics (two data folders) show one project: the later one's Viewer takes the project's one descriptor
    and removes it when it quits. The earlier one's page would say for ever that the Viewer is starting."""
    from os_optics_kit.viewer import endpoint  # noqa: PLC0415
    from os_optics_kit.viewer.embed import EmbedConfig  # noqa: PLC0415

    a = project(projects.tmp, "a")
    place = endpoint.default_endpoint_file(a)

    def descriptor(origin: str, port: int) -> dict:
        instance, secret = endpoint.new_identity()
        config = EmbedConfig(parent_origins=(origin,), instance_id=instance, secret=secret, workspace=str(a))
        return endpoint.build_descriptor(port=port, config=config, tree_root=str(a), channel=None,
                                         started_at=endpoint.utc_now())

    place.parent.mkdir(parents=True)
    endpoint.protect_dir(place.parent, managed=True)
    mine, others = descriptor(ORIGIN, 41001), descriptor("http://127.0.0.1:42222", 41002)
    viewer = FakeViewer()

    def start(*_args, **_kwargs):
        endpoint.publish(place, mine)
        return viewer, {"url": mine["url"], "instance_id": mine["instance_id"], "endpoint_file": str(place)}

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", start)
    monkeypatch.setattr(oso_launcher, "REUSED_CHECK_S", 0.05)
    alive = [others["instance_id"]]
    looked: list[str] = []
    monkeypatch.setattr(endpoint, "probe", lambda doc, **_: looked.append(doc["instance_id"]) or
                        doc["instance_id"] in alive)
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")

    endpoint.publish(place, others)
    settle(projects.pv, lambda: len(looked) >= 2)
    assert endpoint.read_descriptor(place) == others  # another Viewer at work is left alone
    endpoint.retract(place, others["instance_id"])  # the other OS Optics quits
    settle(projects.pv, lambda: endpoint.read_descriptor(place) == mine)
    endpoint.publish(place, others)  # it opens the project again, and is killed
    alive.clear()
    settle(projects.pv, lambda: endpoint.read_descriptor(place) == mine)
    assert not viewer.stopped  # the page that shows it goes on


def test_a_reused_viewer_is_used_but_never_stopped(projects):
    a = project(projects.tmp, "a")
    projects.starts.plan["a"] = "reused"
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "reused")
    request(projects.bundle)
    projects.pv.tick()
    assert projects.starts.viewers == [] and projects.retracted == []


def test_close_stops_every_viewer_and_a_start_still_running(projects):
    a, b = project(projects.tmp, "a"), project(projects.tmp, "b")
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")
    projects.starts.gate = threading.Event()
    request(projects.bundle, a, b)
    settle(projects.pv, lambda: len(projects.starts.calls) == 2)  # b's start is waiting inside the Kit
    closer = threading.Thread(target=projects.pv.close)
    closer.start()
    time.sleep(0.2)
    projects.starts.gate.set()
    closer.join(10)
    assert not closer.is_alive()
    assert [v.stopped for v in projects.starts.viewers] == [1, 1]
    assert not (projects.bundle.data / oso_launcher.VIEWER_STATUS).exists()
    assert not (projects.bundle.data / oso_launcher.VIEWER_REQUESTS).exists()


def test_a_project_listed_again_before_its_turn_gets_one_viewer(projects):
    """The worker is busy with another project (its folder may be unreachable) while the user leaves and returns: a
    second start would find the first one's Viewer, count it as another launcher's, and never stop it."""
    a, b = project(projects.tmp, "a"), project(projects.tmp, "b")
    projects.starts.gate = threading.Event()
    request(projects.bundle, a)
    settle(projects.pv, lambda: projects.starts.calls)
    for listed in ((a, b), (a,), (a, b)):
        request(projects.bundle, *listed)
        projects.pv.tick()
    projects.starts.gate.set()
    settle(projects.pv, lambda: (state_of(projects.bundle, b) or {}).get("state") == "running")
    settle(projects.pv, lambda: not projects.pv._jobs)
    time.sleep(0.2)
    assert [call["workspace"] for call in projects.starts.calls] == [a, b]


def test_an_unexpected_start_failure_is_this_projects_failure_and_its_kit_process_is_stopped(projects, monkeypatch):
    """Any error of a start (not only LaunchError/OSError) is reported for that project and retried a few times: the
    worker thread survives, the project never stays 'starting', and a Kit process the failed start spawned is stopped."""
    monkeypatch.setattr(oso_launcher, "VIEWER_RETRY_S", 0.0)
    a, b = project(projects.tmp, "a"), project(projects.tmp, "b")
    spawned: list[FakeViewer] = []
    plain = projects.starts

    def start(bundle, workspace, parent_origin, env, warned=None, target_of=None, on_spawn=None):
        if Path(workspace).name == "a":
            viewer = FakeViewer()
            spawned.append(viewer)
            if on_spawn is not None:
                on_spawn(viewer)
            raise KeyError("boom")
        return plain(bundle, workspace, parent_origin, env, warned, target_of, on_spawn)

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", start)
    request(projects.bundle, a)
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "failed")
    assert state_of(projects.bundle, a)["code"] == "VIEWER_FAILED"
    assert "KeyError" in state_of(projects.bundle, a)["reason"]
    assert len(spawned) == oso_launcher.VIEWER_TRIES and all(v.stopped == 1 for v in spawned)
    request(projects.bundle, b, a)  # the worker still serves the next project
    settle(projects.pv, lambda: (state_of(projects.bundle, b) or {}).get("state") == "running")


def test_a_request_path_with_a_nul_character_is_ignored_and_the_loop_goes_on(projects):
    a = project(projects.tmp, "a")
    oso_launcher.write_private(projects.bundle.data / oso_launcher.VIEWER_REQUESTS, {
        "schema": oso_launcher.VIEWER_REQUESTS_SCHEMA, "v": 1,
        "workspaces": [{"path": str(a) + "\x00b", "workspace_id": "w0"}, {"path": str(a), "workspace_id": "w1"}]})
    assert oso_launcher.read_viewer_requests(projects.bundle.data) == [a]
    settle(projects.pv, lambda: (state_of(projects.bundle, a) or {}).get("state") == "running")
    assert [Path(w["path"]) for w in status(projects.bundle)["workspaces"]] == [a]


def test_quitting_while_a_start_is_under_way_stops_its_kit_process_without_waiting_for_it(projects):
    """The app quits (close with a short wait) while a project's Viewer is still getting ready: close stops the Kit
    process itself, so nothing survives when the process ends before the worker thread finishes."""
    a = project(projects.tmp, "a")
    projects.starts.plan["a"] = "spawn"
    projects.starts.gate = threading.Event()
    request(projects.bundle, a)
    settle(projects.pv, lambda: len(projects.starts.viewers) == 1)  # spawned, not ready
    started = time.monotonic()
    projects.pv.close(wait_s=0.1)
    assert time.monotonic() - started < 2.0
    assert projects.starts.viewers[0].stopped == 1  # stopped by close, the worker still waiting
    projects.starts.gate.set()
    worker = projects.pv._worker
    if worker is not None:
        worker.join(5)
    assert projects.starts.viewers[0].stopped >= 1 and len(projects.starts.viewers) == 1


def test_the_portable_start_clears_an_earlier_list_before_the_workbench_runtime_starts(tmp_path, monkeypatch):
    """A start after an unclean end: the earlier list goes before the runtime (and the plugin's Host, which would
    adopt it) starts; a request the Host writes once the runtime runs is kept."""
    bundle = oso_launcher.Bundle(tmp_path / "root", tmp_path / "data")
    bundle.prepare_data()
    stale = project(tmp_path, "stale")
    request(bundle, stale)  # left by a start that was killed
    fresh = project(tmp_path, "fresh")
    seen: dict = {}

    def workbench(*args, **kwargs):
        seen["stale_at_runtime_start"] = (bundle.data / oso_launcher.VIEWER_REQUESTS).exists()
        request(bundle, fresh)  # the Host lists the project a window shows
        proc = FakeProc()
        proc.code = 0
        return types.SimpleNamespace(proc=proc, stop=lambda grace=8.0: None)

    class Recording(oso_launcher.ProjectViewers):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            seen["listed_after_init"] = oso_launcher.read_viewer_requests(bundle.data)

    monkeypatch.setattr(oso_launcher, "start_viewer_or_off",
                        lambda *a, **k: (None, {"url": "http://127.0.0.1:41001/", "reused": True}))
    monkeypatch.setattr(oso_launcher, "start_workbench", workbench)
    monkeypatch.setattr(oso_launcher, "workbench_url", lambda child, port: "http://127.0.0.1:41000/?t")
    monkeypatch.setattr(oso_launcher, "ProjectViewers", Recording)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: 41000)
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: {"status": 200})
    args = types.SimpleNamespace(workspace=str(tmp_path / "ws"), no_browser=True, lan_only=False,
                                 exit_after_ready=True)
    assert oso_launcher.launch(bundle, args) == 0
    assert seen == {"stale_at_runtime_start": False, "listed_after_init": [fresh]}


def test_a_request_left_by_an_earlier_start_is_dropped_and_a_bad_one_ignored(tmp_path, monkeypatch):
    starts = Starts()
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", starts)
    bundle = oso_launcher.Bundle(tmp_path / "root", tmp_path / "data")
    a = project(tmp_path, "a")
    request(bundle, a)
    pv = oso_launcher.ProjectViewers(bundle, ORIGIN, {}, None)
    try:
        pv.tick()
        assert starts.calls == [] and status(bundle)["workspaces"] == []
        for doc in ({"schema": "other", "v": 1, "workspaces": [{"path": str(a)}]},
                    {"schema": oso_launcher.VIEWER_REQUESTS_SCHEMA, "v": 1, "workspaces": [{"path": "relative"}]}):
            oso_launcher.write_private(bundle.data / oso_launcher.VIEWER_REQUESTS, doc)
            pv.tick()
        (bundle.data / oso_launcher.VIEWER_REQUESTS).write_text("{not json", encoding="utf-8")
        pv.tick()
        assert starts.calls == []
    finally:
        pv.close()


def test_the_project_target_keeps_the_home_project_out_of_the_users_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(oso_launcher, "ensure_tree_store", lambda bundle, workspace, env: True)
    monkeypatch.setattr(oso_launcher, "starter_project", lambda bundle, env: b'{"schema": "opensci.project"}')
    bundle = oso_launcher.Bundle(tmp_path / "root", tmp_path / "data")
    a = project(tmp_path, "a")
    target = oso_launcher.project_viewer_target(bundle, a, {})
    home = a.resolve() / ".os-optics" / "run" / "viewer-home.json"
    assert target == [str(home), "--tree", str(a.resolve())] and home.read_bytes() == b'{"schema": "opensci.project"}'
    assert sorted(p.name for p in a.iterdir()) == [".os-optics"]  # nothing at the project's root
    (a / "deliverable").mkdir()
    (a / "deliverable" / "project.json").write_text('{"schema": "opensci.project"}', encoding="utf-16")  # as the Kit can
    assert oso_launcher.project_viewer_target(bundle, a, {})[0] == str(a.resolve() / "deliverable" / "project.json")


# ------------------------------------------------------------------------------------------------- the supervisor

def test_the_desktop_supervisor_serves_the_projects_the_host_lists_and_stops_them_when_the_app_quits(
        tmp_path, monkeypatch):
    starts = Starts()
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off", starts)
    monkeypatch.setattr(oso_launcher, "retract_descriptor", lambda bundle, info, wait_s=2.0: True)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    root = tmp_path / "Programs" / "OS Optics"
    (root / "app" / "launcher").mkdir(parents=True)
    (root / "versions.lock.json").write_text(json.dumps({"product": {"version": "1.0.0"}}), encoding="utf-8")
    bundle = oso_launcher.Bundle(root, tmp_path / "用户 数据" / "OS Optics", shell="desktop")
    a = project(tmp_path, "a")
    read_end, write_end = os.pipe()
    out = io.StringIO()
    args = types.SimpleNamespace(workspace=None, lan_only=False, parent_origin=None)
    result: list = []
    runner = threading.Thread(target=lambda: result.append(
        oso_launcher.desktop_supervisor(bundle, args, stdin=os.fdopen(read_end, "rb"), out=out)))
    runner.start()
    try:
        deadline = time.monotonic() + 30
        while "OSO_DESKTOP_READY" not in out.getvalue() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (bundle.data / oso_launcher.VIEWER_STATUS).is_file()  # before the Host can ask
        request(bundle, a)
        while time.monotonic() < deadline and not any(c["workspace"] == a for c in starts.calls):
            time.sleep(0.1)
        while time.monotonic() < deadline and (state_of(bundle, a) or {}).get("state") != "running":
            time.sleep(0.1)
        assert (state_of(bundle, a) or {}).get("state") == "running"
    finally:
        os.close(write_end)  # the app quits: stdin ends
        runner.join(30)
    assert result == [0]
    [startup, project_start] = starts.calls
    assert startup["workspace"] == bundle.data / "workspace" and project_start["origin"] == oso_launcher.\
        DESKTOP_PARENT_ORIGIN
    assert [v.stopped >= 1 for v in starts.viewers] == [True, True]
    assert not (bundle.data / oso_launcher.VIEWER_STATUS).exists()


# ------------------------------------------------------------------------------------------------- the real Kit

KIT_VENV = os.environ.get("OSO_TEST_KIT_VENV")


def kit_bundle(tmp_path: Path) -> Path | None:
    """A bundle whose runtime/python is the Kit virtual environment's (its base interpreter, its pyvenv.cfg and its
    site-packages), so the launcher starts the real Kit exactly as a bundle's: ``python -s -P -m os_optics_kit``."""
    venv = Path(KIT_VENV)
    cfg = venv / "pyvenv.cfg"
    home = next((line.split("=", 1)[1].strip() for line in cfg.read_text().splitlines()
                 if line.split("=", 1)[0].strip() == "home"), None)
    site = sorted((venv / "lib").glob("python3*/site-packages"))
    if home is None or not site:
        return None
    base = sorted(Path(home).glob("python3.*[0-9]"))
    if not base:
        return None
    root = tmp_path / "OS Optics 光学"
    py = root / "runtime" / "python"
    (py / "bin").mkdir(parents=True)
    (py / "bin" / "python3").symlink_to(base[-1])
    shutil.copy2(cfg, py / "pyvenv.cfg")
    (py / "lib" / site[-1].parent.name).mkdir(parents=True)
    (py / "lib" / site[-1].parent.name / "site-packages").symlink_to(site[-1], target_is_directory=True)
    return root


@pytest.mark.skipif(not KIT_VENV or sys.platform == "win32",
                    reason="OSO_TEST_KIT_VENV names no Kit virtual environment (POSIX layout)")
def test_a_new_project_without_an_endpoint_gets_a_real_kit_viewer_and_loses_it_when_released(tmp_path):
    root = kit_bundle(tmp_path)
    if root is None:
        pytest.skip("OSO_TEST_KIT_VENV is not a usable virtual environment")
    bundle = oso_launcher.Bundle(root, tmp_path / "数据")
    env = dict(os.environ, TMPDIR=str(tmp_path / "tmp"), XDG_CACHE_HOME=str(tmp_path / "xdg"))
    env.pop("OS_OPTICS_KIT_LIVE_CHANNEL", None)
    (tmp_path / "tmp").mkdir()
    a = project(tmp_path, "新 项目 a")
    descriptor = a / ".os-optics" / "run" / "viewer.json"
    assert not descriptor.exists()
    pv = oso_launcher.ProjectViewers(bundle, ORIGIN, env, None)
    try:
        request(bundle, a)
        settle(pv, lambda: (state_of(bundle, a) or {}).get("state") in ("running", "failed", "off"), timeout=180)
        shown = state_of(bundle, a)
        assert shown["state"] == "running", shown
        doc = json.loads(descriptor.read_text(encoding="utf-8"))
        assert doc["url"] == shown["url"] and doc["instance_id"] == shown["instance_id"]
        assert doc["embed"]["parent_origins"] == [ORIGIN]
        assert Path(doc["tree_root"]).resolve() == a.resolve()
        assert (a / ".os-optics" / "VERSION").is_file()  # the project's design tree, created by the Kit's API
        assert sorted(p.name for p in a.iterdir()) == [".os-optics"]
        from os_optics_kit.viewer import endpoint  # noqa: PLC0415 - the same Kit's instance check
        assert endpoint.probe(endpoint.read_descriptor(descriptor))
        [entry] = pv.entries.values()
        proc = entry["child"].proc
        request(bundle)
        pv.tick()
        assert proc.poll() is not None  # stopped
        assert not descriptor.exists()  # and its descriptor retracted
    finally:
        pv.close()


@pytest.mark.skipif(not KIT_VENV or sys.platform == "win32",
                    reason="OSO_TEST_KIT_VENV names no Kit virtual environment (POSIX layout)")
def test_two_launchers_with_one_project_and_the_first_shows_it_again_when_the_second_quits(tmp_path, monkeypatch):
    root = kit_bundle(tmp_path)
    if root is None:
        pytest.skip("OSO_TEST_KIT_VENV is not a usable virtual environment")
    monkeypatch.setattr(oso_launcher, "REUSED_CHECK_S", 0.5)
    env = dict(os.environ, XDG_CACHE_HOME=str(tmp_path / "xdg"))
    env.pop("OS_OPTICS_KIT_LIVE_CHANNEL", None)
    a = project(tmp_path, "a")
    published = a / ".os-optics" / "run" / "viewer.json"

    def show(name: str, origin: str):
        bundle = oso_launcher.Bundle(root, tmp_path / name)
        pv = oso_launcher.ProjectViewers(bundle, origin, env, None)
        started.append(pv)
        request(bundle, a)
        settle(pv, lambda: (state_of(bundle, a) or {}).get("state") in ("running", "failed", "off"), timeout=180)
        return pv, state_of(bundle, a)["instance_id"]

    started: list = []
    try:
        first, instance = show("data 1", ORIGIN)
        second, other = show("data 2", "http://127.0.0.1:42222")
        assert json.loads(published.read_text(encoding="utf-8"))["instance_id"] == other != instance
        second.close()
        settle(first, lambda: published.exists(), timeout=60)
        assert json.loads(published.read_text(encoding="utf-8"))["instance_id"] == instance
        first.close()
        assert not published.exists()
    finally:
        for pv in started:
            pv.close()


KILLED_LAUNCHER = """
import importlib.util, os, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("oso_launcher", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
bundle = m.Bundle(Path(sys.argv[2]), Path(sys.argv[3]))
child, info = m.start_viewer(bundle, Path(sys.argv[4]), "dsh-app://app", dict(os.environ), m.project_viewer_target)
print(child.proc.pid, flush=True)
os.kill(os.getpid(), 9)
"""


@pytest.mark.skipif(not KIT_VENV or sys.platform == "win32",
                    reason="OSO_TEST_KIT_VENV names no Kit virtual environment (POSIX layout)")
def test_a_real_kit_viewer_of_a_killed_launcher_is_stopped_by_the_next_start(tmp_path):
    root = kit_bundle(tmp_path)
    if root is None:
        pytest.skip("OSO_TEST_KIT_VENV is not a usable virtual environment")
    a = project(tmp_path, "新 项目 left")
    (tmp_path / "tmp").mkdir()
    env = dict(os.environ, TMPDIR=str(tmp_path / "tmp"), XDG_CACHE_HOME=str(tmp_path / "xdg"),
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("OS_OPTICS_KIT_LIVE_CHANNEL", None)
    done = subprocess.run([sys.executable, "-c", KILLED_LAUNCHER, str(LAUNCHER_DIR / "oso_launcher.py"), str(root),
                           str(tmp_path / "数据"), str(a)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          timeout=180)
    assert done.returncode == -9
    pid, descriptor = int(done.stdout), a / ".os-optics" / "run" / "viewer.json"
    assert oso_launcher.process_marker(pid) and json.loads(descriptor.read_text(encoding="utf-8"))["pid"] == pid
    oso_launcher.stop_left_children(oso_launcher.Bundle(root, tmp_path / "数据"))
    assert oso_launcher.process_marker(pid) is None and not descriptor.exists()


@pytest.mark.skipif(not KIT_VENV or sys.platform == "win32",
                    reason="OSO_TEST_KIT_VENV names no Kit virtual environment (POSIX layout)")
def test_quitting_during_a_slow_real_kit_start_leaves_no_viewer_and_no_descriptor(tmp_path, monkeypatch):
    """The real Kit, its readiness seen late (a slow cold start, as on Windows): the app quits with close's short wait
    after the Kit has published its descriptor but before the launcher read its ready line. Nothing survives."""
    root = kit_bundle(tmp_path)
    if root is None:
        pytest.skip("OSO_TEST_KIT_VENV is not a usable virtual environment")
    real_wait_for, quitting = oso_launcher.Child.wait_for, threading.Event()

    def late(self, predicate, timeout):
        quitting.wait(60)  # however long the Kit takes to publish on a busy machine
        time.sleep(3.0)  # longer than the quit's wait
        return real_wait_for(self, predicate, timeout)

    monkeypatch.setattr(oso_launcher.Child, "wait_for", late)
    bundle = oso_launcher.Bundle(root, tmp_path / "数据")
    env = dict(os.environ, TMPDIR=str(tmp_path / "tmp"), XDG_CACHE_HOME=str(tmp_path / "xdg"))
    env.pop("OS_OPTICS_KIT_LIVE_CHANNEL", None)
    (tmp_path / "tmp").mkdir()
    a = project(tmp_path, "新 项目 slow")
    descriptor = a / ".os-optics" / "run" / "viewer.json"
    pv = oso_launcher.ProjectViewers(bundle, ORIGIN, env, None)
    proc = None
    try:
        request(bundle, a)
        settle(pv, lambda: pv._spawned is not None and descriptor.exists(), timeout=60)
        proc = pv._spawned.proc
        assert proc.poll() is None  # the Kit runs and has published; the launcher has not seen it ready yet
        quitting.set()
        pv.close(wait_s=0.5)  # the quit's short wait
        assert proc.poll() is not None  # stopped by close itself
        assert not descriptor.exists()
    finally:
        quitting.set()
        pv.close(wait_s=0.5)
        if proc is not None and proc.poll() is None:
            proc.kill()
        worker = pv._worker
        if worker is not None:
            worker.join(30)
