"""The first start opens the launcher's workspace in the workbench.

The pinned runtime (@deepseek-ai/dsh 0.2.2-rc.5) opens no folder by itself: a browser with no saved selection opens
the most recently used registered Workspace (dsh-client-ui-workspace restoreSelection) and, with none registered,
creates <Documents>/deepseek-harness/default-workspace in the user's own home folder (the launcher leaves HOME and
USERPROFILE as they are since 2026-12-15; up to 1.0 it pointed them at data/home). The launcher registers its workspace
through the runtime's API before the browser opens, so that never happens on a start that works: these tests run it
against a stand-in for that API that keeps the runtime's rules (launch token only on GET /connect, an API cookie,
application/json client-request envelopes, workspace/create idempotent by path)."""
from __future__ import annotations

import http.server
import importlib.util
import json
import re
import sys
import threading
import time
import types
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import REPO

LAUNCHER_DIR = REPO / "packaging" / "launcher"
spec = importlib.util.spec_from_file_location("oso_launcher_workspace", LAUNCHER_DIR / "oso_launcher.py")
oso_launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oso_launcher)
WorkspaceNotOpened = oso_launcher.WorkspaceNotOpened

TOKEN = "launch-token-AAAA"
COOKIE = "dsh-auth-x=v2.api-peer.sig"


class Runtime:
    """What the runtime's Connection and Workspace Controller answer, and what they were asked."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.workspaces: dict[str, dict] = {}
        self.refuse_connect = False
        self.fail_create = False
        self.not_ready = 0          # answer 503 to this many sign-ins first
        self.garbage = False        # answer the create call with a broken status line
        self.reply = None           # answer the create call with this JSON instead
        self.create_status = []     # answer the create call with these statuses first (e.g. 503)
        self.hang_create = False    # never answer the create call


class _Handler(http.server.BaseHTTPRequestHandler):
    runtime: Runtime

    def log_message(self, *args) -> None:
        pass

    def _record(self, body: bytes = b"") -> dict:
        entry = {"method": self.command, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                 "body": body.decode("utf-8") if body else ""}
        self.runtime.requests.append(entry)
        return entry

    def do_GET(self) -> None:  # noqa: N802
        self._record()
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/connect" and self.runtime.not_ready > 0:
            self.runtime.not_ready -= 1
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if url.path == "/connect" and query.get("token") == [TOKEN] and not self.runtime.refuse_connect:
            if query.get("interactions", ["none"]) not in (["none"], ["answer"]):
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(302)
            self.send_header("Location", "./api/remote.mux")
            self.send_header("Set-Cookie", f"{COOKIE}; Max-Age=2592000; Path=/; HttpOnly; SameSite=Strict")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(401)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._record(body)
        if self.headers.get("Cookie") != COOKIE:
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            self.send_response(415)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.runtime.hang_create:
            time.sleep(10)
            return
        if self.runtime.create_status:
            self.send_response(self.runtime.create_status.pop(0))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.runtime.garbage:
            self.wfile.write(b"NOT-HTTP garbage\r\n\r\n")
            self.close_connection = True
            return
        if self.runtime.reply is not None:
            payload = json.dumps(self.runtime.reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        message = json.loads(body)
        assert self.path == f"/api/{message['method']}"
        path = message["payload"]["args"]["request"]["path"]
        if self.runtime.fail_create:
            result = {"ok": False, "error": {"code": "workspace/invalid-path", "message": "cannot create",
                                             "details": {"path": path}}}
        else:
            created = path not in self.runtime.workspaces
            workspace = self.runtime.workspaces.setdefault(path, {
                "workspaceId": f"ws-{len(self.runtime.workspaces) + 1}", "path": path, "title": Path(path).name,
                "sessionIds": [], "createdAt": "2026-12-12T00:00:00Z", "updatedAt": "2026-12-12T00:00:00Z"})
            result = {"ok": True, "value": {"workspace": workspace, "created": created}}
        payload = json.dumps({"type": "server-response", "rpcId": message["rpcId"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture()
def runtime():
    state = Runtime()
    handler = type("Handler", (_Handler,), {"runtime": state})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_address[1]}/?token={TOKEN}"
    state.origin = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


def test_the_workspace_is_registered_through_the_api_sign_in(runtime, tmp_path):
    workspace = tmp_path / "光学 workspace (1)"
    workspace.mkdir()
    registered = oso_launcher.register_workspace(runtime.url, workspace)
    assert registered == {"registered": True, "created": True, "id": "ws-1", "path": str(workspace),
                          "title": workspace.name}
    connect, create = runtime.requests
    # the launch token is exchanged once, on /connect, for a non-answering API Peer; the sign-in link is not used
    assert connect["method"] == "GET" and urlsplit(connect["path"]).path == "/connect"
    assert parse_qs(urlsplit(connect["path"]).query) == {"token": [TOKEN], "interactions": ["none"]}
    assert create["method"] == "POST" and create["path"] == "/api/workspace/create"
    assert create["headers"]["cookie"] == COOKIE and TOKEN not in json.dumps(create)
    assert create["headers"]["host"] == runtime.origin.split("//", 1)[1]  # loopback Host: the runtime's trust fence
    assert "origin" not in create["headers"]
    message = json.loads(create["body"])
    assert message["type"] == "client-request" and message["method"] == "workspace/create" and message["rpcId"]
    assert message["payload"] == {"args": {"request": {"path": str(workspace)}}}


def test_a_later_start_finds_the_workspace_already_registered(runtime, tmp_path):
    """workspace/create is idempotent: a later start changes nothing in the runtime's Workspaces (their order and
    the browser's saved selection, which reopens the user's last Session, stay as they are)."""
    first = oso_launcher.register_workspace(runtime.url, tmp_path)
    again = oso_launcher.register_workspace(runtime.url, tmp_path)
    assert first["created"] is True and again["created"] is False and again["id"] == first["id"]
    assert len(runtime.workspaces) == 1


@pytest.mark.parametrize("change, text", [
    ("refuse_connect", "refused the API sign-in (HTTP 401)"),
    ("fail_create", "workspace/invalid-path cannot create"),
])
def test_a_refusal_is_reported_as_workspace_not_opened(runtime, tmp_path, change, text):
    setattr(runtime, change, True)
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(runtime.url, tmp_path)
    assert text in str(caught.value)


@pytest.fixture()
def quick_retries(monkeypatch):
    monkeypatch.setattr(oso_launcher, "REGISTER_RETRY_DELAY_S", 0.05)


def test_an_api_that_is_not_ready_yet_is_tried_again(runtime, tmp_path, quick_retries):
    runtime.not_ready = 2
    registered = oso_launcher.register_workspace(runtime.url, tmp_path)
    assert registered["registered"] is True and registered["path"] == str(tmp_path)
    assert [r["path"].split("?")[0] for r in runtime.requests] == ["/connect"] * 3 + ["/api/workspace/create"]


def test_an_api_that_stays_not_ready_gives_up_after_the_last_try(runtime, tmp_path, quick_retries):
    runtime.not_ready = 99
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(runtime.url, tmp_path)
    assert "not ready (HTTP 503)" in str(caught.value)
    assert len(runtime.requests) == oso_launcher.REGISTER_ATTEMPTS


def test_a_create_call_that_is_not_ready_yet_is_tried_again(runtime, tmp_path, quick_retries):
    runtime.create_status = [503]
    assert oso_launcher.register_workspace(runtime.url, tmp_path)["registered"] is True
    assert [r["path"].split("?")[0] for r in runtime.requests] == ["/connect", "/api/workspace/create"] * 2


def test_a_runtime_that_never_answers_is_given_up_by_the_deadline(runtime, tmp_path, quick_retries, monkeypatch):
    monkeypatch.setattr(oso_launcher, "REGISTER_DEADLINE_S", 2.0)
    runtime.hang_create = True
    started = time.monotonic()
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(runtime.url, tmp_path)
    assert time.monotonic() - started < 2.0 + 1.5, "the deadline bounds every try and every operation"
    assert "did not answer" in str(caught.value) and TOKEN not in str(caught.value)


def test_a_refusal_is_not_tried_again(runtime, tmp_path, quick_retries):
    runtime.refuse_connect = True
    with pytest.raises(WorkspaceNotOpened):
        oso_launcher.register_workspace(runtime.url, tmp_path)
    assert len(runtime.requests) == 1


@pytest.mark.parametrize("reply", [[1, 2], {"result": [1]}, {"result": {"ok": True, "value": [1]}},
                                   {"result": {"ok": False, "error": "text"}}, "plain"])
def test_a_malformed_answer_is_a_warning_not_a_crash(runtime, tmp_path, quick_retries, reply):
    runtime.reply = reply
    with pytest.raises(WorkspaceNotOpened):
        oso_launcher.register_workspace(runtime.url, tmp_path)


def test_a_broken_reply_is_a_warning_not_a_crash(runtime, tmp_path, quick_retries):
    runtime.garbage = True
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(runtime.url, tmp_path)
    assert "did not answer" in str(caught.value) and TOKEN not in str(caught.value)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9/", "http://127.0.0.1:9/?token=a&token=b",
                                 "http://localhost:9/?token=t", "https://127.0.0.1:9/?token=t"])
def test_only_the_loopback_sign_in_link_is_used(url, tmp_path):
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(url, tmp_path)
    assert "token=t" not in str(caught.value)


def test_a_workbench_that_does_not_answer_is_reported_without_the_token(tmp_path, quick_retries):
    port = oso_launcher.os_assigned_port()  # nothing listens there
    with pytest.raises(WorkspaceNotOpened) as caught:
        oso_launcher.register_workspace(f"http://127.0.0.1:{port}/?token={TOKEN}", tmp_path, timeout=5)
    assert "did not answer" in str(caught.value) and TOKEN not in str(caught.value)


@pytest.mark.parametrize("language, words", [("en", "use Choose workspace"), ("zh-CN", "选择工作区")])
def test_a_failed_registration_warns_in_the_users_language_and_the_start_goes_on(tmp_path, capsys, monkeypatch,
                                                                                    language, words, quick_retries):
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", language)
    port = oso_launcher.os_assigned_port()
    record = oso_launcher.register_workspace_or_warn(f"http://127.0.0.1:{port}/?token={TOKEN}", tmp_path)
    assert record["registered"] is False and "did not answer" in record["error"]
    err = capsys.readouterr().err
    assert words in err and str(tmp_path) in err and TOKEN not in err


# ------------------------------------------------------------------------------------------------- launch()

class _Proc:
    pid = 4343

    def __init__(self, returncode=0):
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture()
def launch_with(runtime, monkeypatch, tmp_path):
    """launch() with fake Viewer and workbench children; the workbench's sign-in link points at ``runtime``."""
    bundle = oso_launcher.Bundle(tmp_path / "OSO")
    events: list = []
    workbench = types.SimpleNamespace(proc=_Proc(), stop=lambda grace=8.0: None)
    monkeypatch.setattr(oso_launcher, "check_ipv4_loopback", lambda: None)
    monkeypatch.setattr(oso_launcher, "start_viewer_or_off",
                        lambda *a, **k: (None, {"url": "http://127.0.0.1:2/", "reused": True}))
    monkeypatch.setattr(oso_launcher, "start_workbench", lambda *a, **k: workbench)
    monkeypatch.setattr(oso_launcher, "workbench_url", lambda child, port: runtime.url)
    monkeypatch.setattr(oso_launcher, "choose_port", lambda state: int(runtime.origin.rsplit(":", 1)[1]))
    monkeypatch.setattr(oso_launcher, "probe_workbench", lambda url: {"status": 200, "title": "OS Optics"})

    def browser(url, args):
        events.append(("browser", url, [r["path"] for r in runtime.requests]))

    monkeypatch.setattr(oso_launcher, "_open", browser)

    def run(*, exit_after_ready=False, workspace=None):
        args = types.SimpleNamespace(workspace=str(workspace) if workspace else None, no_browser=exit_after_ready,
                                     lan_only=False, exit_after_ready=exit_after_ready)
        return oso_launcher.launch(bundle, args)

    return bundle, run, events


def test_the_browser_opens_only_after_the_workspace_is_registered(launch_with, runtime):
    bundle, run, events = launch_with
    assert run() == 0
    (kind, url, asked), = events
    assert kind == "browser" and url == runtime.url
    assert "/api/workspace/create" in asked  # registered before the browser was opened
    workspace = (bundle.data / "workspace").resolve()  # the starter workspace in the data folder
    assert list(runtime.workspaces) == [str(workspace)]


def test_exit_after_ready_records_the_opened_workspace(launch_with, runtime, capsys, tmp_path):
    bundle, run, events = launch_with
    workspace = tmp_path / "designs" / "collimator"
    assert run(exit_after_ready=True, workspace=workspace) == 0
    out = capsys.readouterr().out
    ready = json.loads(next(line for line in out.splitlines() if line.startswith("OSO_READY "))[10:])
    assert ready["workbench_workspace"] == {"registered": True, "created": True, "id": "ws-1",
                                            "path": str(workspace.resolve()), "title": "collimator"}
    assert ready["workspace"] == str(workspace.resolve()) and not events  # --exit-after-ready opens no browser


def test_the_running_record_names_the_opened_workspace(launch_with, runtime, monkeypatch):
    bundle, run, events = launch_with
    lock = bundle.data / "oso" / "run" / "launcher.json"
    seen = {}
    monkeypatch.setattr(oso_launcher, "_open", lambda url, args: seen.update(json.loads(lock.read_text())))
    assert run() == 0
    assert seen["workbench_workspace"]["registered"] is True
    assert seen["workbench_workspace"]["path"] == seen["workspace"]


def test_a_runtime_that_refuses_still_starts_and_opens_the_browser(launch_with, runtime, capsys, monkeypatch):
    bundle, run, events = launch_with
    monkeypatch.setattr(oso_launcher, "_LANGUAGE", "en")
    runtime.fail_create = True
    assert run() == 0
    assert [e[0] for e in events] == ["browser"]
    assert "could not open the workspace" in capsys.readouterr().err


def mark_of(url: str) -> list[str]:
    """[workspace id, start] of a marked link."""
    return re.fullmatch(r"os-optics-open=([\w-]+)\.([0-9a-f]{16})", urlsplit(url).fragment).groups()


def test_a_start_that_names_a_folder_marks_the_link_it_opens(launch_with, runtime, tmp_path):
    bundle, run, events = launch_with
    assert run(workspace=tmp_path / "designs") == 0
    assert run(workspace=tmp_path / "designs") == 0
    links = [url for _kind, url, _asked in events]
    assert all(url.startswith(runtime.url + "#") and mark_of(url)[0] == "ws-1" for url in links)
    assert mark_of(links[0]) != mark_of(links[1])  # the page follows each start once


def test_no_mark_when_the_named_folder_was_not_registered(launch_with, runtime, tmp_path, capsys):
    bundle, run, events = launch_with
    runtime.fail_create = True
    assert run(workspace=tmp_path / "designs") == 0
    assert events[0][1] == runtime.url and "could not open the workspace" in capsys.readouterr().err


@pytest.fixture()
def running(launch_with, runtime, monkeypatch):
    """OS Optics already runs from the folder, started with another --workspace."""
    record = {"url": f"{runtime.url}#os-optics-open=ws-0.0123456789abcdef", "pid": 7}
    monkeypatch.setattr(oso_launcher, "running_instance", lambda lock: record)
    lock = launch_with[0].data / "oso" / "run" / "launcher.json"
    lock.parent.mkdir(parents=True)
    lock.write_text(json.dumps(record), encoding="utf-8")
    return launch_with


def test_a_start_that_names_a_folder_opens_it_in_the_running_workbench(running, runtime, tmp_path, capsys):
    bundle, run, events = running
    workspace = tmp_path / "designs" / "collimator"
    assert run(workspace=workspace) == 0
    assert list(runtime.workspaces) == [str(workspace.resolve())] and workspace.is_dir()
    (_kind, url, asked), = events
    assert url.startswith(runtime.url + "#") and mark_of(url)[0] == "ws-1" and "/api/workspace/create" in asked
    out = capsys.readouterr().out
    assert "already running" in out and f"opens the workspace {workspace.resolve()}" in out
    record = json.loads((bundle.data / "oso" / "run" / "launcher.json").read_text(encoding="utf-8"))
    assert record == {"url": url, "pid": 7}  # where --no-browser sends the user for the full link


def test_a_later_start_without_a_folder_opens_the_running_workbench_where_it_was(running, runtime):
    bundle, run, events = running
    assert run() == 0
    assert events == [("browser", runtime.url, [])]
    assert json.loads((bundle.data / "oso" / "run" / "launcher.json").read_text(encoding="utf-8"))["url"] == runtime.url


def test_a_running_workbench_that_refuses_the_folder_is_said_and_opened_unmarked(running, runtime, tmp_path, capsys):
    bundle, run, events = running
    runtime.fail_create = True
    assert run(workspace=tmp_path / "designs") == 0
    said = capsys.readouterr()
    assert events[0][1] == runtime.url
    assert "could not open the workspace" in said.err and str(tmp_path / "designs") in said.err
    assert "opens the workspace" not in said.out


def list_workspace(bundle, folder: Path) -> None:
    """The runtime's own list names ``folder``, as after an earlier start with it."""
    storage = bundle.data / oso_launcher.WORKSPACE_STORAGE
    storage.parent.mkdir(parents=True, exist_ok=True)
    storage.write_text(json.dumps({"unit": {"name": "workspace", "version": 2}, "global": {"workspaceIds": ["w-1"]},
                                   "tables": {"workspaces": {"w-1": {"path": str(folder), "sessionIds": []}}}}),
                       encoding="utf-8")


@pytest.mark.parametrize("already", [False, True], ids=["a new start", "already running"])
def test_a_used_folder_that_is_gone_is_said_and_not_made_again(request, already, tmp_path):
    bundle, run, events = request.getfixturevalue("running" if already else "launch_with")
    folder = (tmp_path / "designs" / "My 项目").resolve()
    list_workspace(bundle, folder)
    with pytest.raises(oso_launcher.LaunchError) as caught:
        run(workspace=folder)
    assert caught.value.code == "WORKSPACE_MISSING" and caught.value.values == {"folder": folder}
    assert not folder.parent.exists() and not events
    folder.mkdir(parents=True)  # put back
    assert run(workspace=folder) == 0


def test_a_folder_that_cannot_be_made_is_said_by_name(launch_with, tmp_path, monkeypatch):
    """--workspace on a drive that is not connected: FileNotFoundError on Windows, PermissionError elsewhere."""
    bundle, run, events = launch_with
    folder = tmp_path / "away" / "designs"
    mkdir = Path.mkdir

    def refuse(self, *args, **kwargs):
        if self == folder.resolve():
            raise FileNotFoundError(3, "The system cannot find the path specified", str(self))
        return mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refuse)
    with pytest.raises(oso_launcher.LaunchError) as caught:
        run(workspace=folder)
    assert caught.value.code == "WORKSPACE_MISSING" and caught.value.values == {"folder": folder.resolve()}


@pytest.mark.skipif(sys.platform == "win32", reason="creating a symlink needs a privilege on Windows")
def test_a_link_to_the_folder_is_the_same_workspace(running, runtime, tmp_path):
    bundle, run, events = running
    (tmp_path / "designs").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "designs")
    assert run(workspace=tmp_path / "designs") == 0 and run(workspace=tmp_path / "link") == 0
    assert [mark_of(url)[0] for _kind, url, _asked in events] == ["ws-1", "ws-1"]


def test_the_printed_address_keeps_the_mark_but_not_the_token(capsys):
    args = types.SimpleNamespace(no_browser=True)
    oso_launcher._open(f"http://127.0.0.1:9/?token={TOKEN}#os-optics-open=ws-1.0123456789abcdef", args)
    out = capsys.readouterr().out
    assert TOKEN not in out and "http://127.0.0.1:9/?token=<redacted>#os-optics-open=ws-1.0123456789abcdef" in out


def test_the_smoke_asks_the_running_workbench_for_the_workspace_the_same_way(runtime, tmp_path):
    sys.path.insert(0, str(REPO / "tools"))
    import oso_smoke  # noqa: PLC0415

    other = tmp_path / "never opened"
    assert oso_smoke.runtime_workspace(runtime.url, other)["created"] is True  # the smoke reports that as a problem
    first = oso_launcher.register_workspace(runtime.url, tmp_path)
    live = oso_smoke.runtime_workspace(runtime.url, tmp_path)
    assert live == {"created": False, "path": str(tmp_path), "id": first["id"]}
    runtime.refuse_connect = True
    assert "API sign-in: HTTP 401" in str(oso_smoke.runtime_workspace(runtime.url, tmp_path)["error"])
