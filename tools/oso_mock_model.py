"""A scripted, OpenAI-compatible Chat Completions model (SSE) on 127.0.0.1, for the packaged-GUI check.

Adapted (same owner) from os-optics-harness packages/dsh-plugin-os-optics/test/fixtures/mock-model/server.mjs, the
mock the workbench's own browser tests use, rewritten with the Python standard library so that the GUI check
(tools/oso_gui_check.py) can drive it from the same process: hold a run open, fail one request, read its log.

Every request is classified from its own content, as in the harness mock:

  system prompt matches /concise title/i      a text-only title (TITLE_TEXT)
  last message role "tool", or a tool result  the final text, finish_reason "stop"
  already follows the turn's brief
  otherwise                                   one ``todo_write`` tool call, finish_reason "tool_calls"

A turn's tool call is made once. The runtime may add user-role context after a tool result and before the turn's next
model request (the OS Optics runtime does after a conversation's first design write: the call ran in the design's
working folder, so the workspace instructions come again for that folder). That request is still the turn's final one,
as in the harness mock, which counts a scripted turn's steps since its brief; its log entry records
``context_after_tool`` (how many messages follow the newest tool result).

Markers in the first user message that holds one (the brief):

  [os-optics-mock-tag:<word>]   appends `` [task <word>]`` to the final text, so runs can be told apart
  [oso-gui-hold]                the final answer waits until ``release(tag)`` (or HOLD_MAX_S): a run that stays
                                running for as long as the check needs, with no sleep standing in for it
  [oso-gui-fail-once]           the first chat request of that tag is answered by closing the connection without a
                                response (a recoverable connection error); every later request is answered normally
  [oso-gui-progress]            the tool-call reply carries a short progress update (``progress_text(tag)``) before
                                its tool call, in the same reply, as a model following the progress-updates section
                                writes it

``script_tool(tag, names, arguments)`` replaces the ``todo_write`` call of that tag's turn by a call of the first tool
in ``names`` that the request itself offers (its ``tools``; e.g. the runtime's shell tool, ``bash`` on POSIX and
``pwsh`` on Windows), with ``arguments``: the agent's own tool then runs it, once. The tool result that comes back with
the turn's final request is logged (``tool_result``, truncated) for that tag only; the call is never repeated, whatever
the result (the OS Optics runtime runs a call without a workdir in the conversation's design working folder, so a
first design write needs no second attempt).

Every chat request's log entry also records ``team_tools`` (the Agent Teams task tools the request offers: Team mode is
on for the calling agent's tree) and ``progress_section`` (whether its system prompt carries the progress-updates
section, recognised by the opening of upstream's sentence, PROGRESS_SECTION_START).

GET /v1/models answers a model list. No credential is ever needed or stored: the Authorization header is logged as
its length only.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import socket
import socketserver
import threading
import time

MODEL_ID = "os-optics-mock-model"
TITLE_TEXT = "OS Optics brief"
FINAL_TEXT = "MOCK-FINAL: OS Optics brief processed. The harmless tool ran and the run is complete."
TOOL = {"name": "todo_write", "args": {"todos": [{"content": "Record the OS Optics brief", "status": "completed"}]}}
#: How much of a scripted tool's result the log keeps (the result itself goes to the runtime, not to this log).
TOOL_RESULT_MAX = 6000
TAG_MARKER = re.compile(r"\[os-optics-mock-tag:([a-z0-9-]{1,32})\]", re.I)
HOLD_MARKER = "[oso-gui-hold]"
FAIL_ONCE_MARKER = "[oso-gui-fail-once]"
PROGRESS_MARKER = "[oso-gui-progress]"
#: The opening of upstream's progress-updates section (@deepseek-ai/dsh-progress-updates, backported by the OS Optics
#: workbench plugin as behavior:progress-updates); a request whose system prompt holds it was asked for updates.
PROGRESS_SECTION_START = "Send the user a 1\u20132 sentence update before starting"
#: The tools DSH Agent Teams offers every member of a tree whose root has Team mode on (dsh-tool-agent-team).
TEAM_TOOL_PREFIX = "team_task_"
# How long a held reply may wait for its release; scaled like the check's own waits (OSO_GUI_TIME_SCALE).
HOLD_MAX_S = 300.0 * max(1.0, float(os.environ.get("OSO_GUI_TIME_SCALE") or 1))
_CREATED = 1700000000


def content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p if isinstance(p, str) else str((p or {}).get("text") or "") for p in content)
    return ""


def offered_tools(body) -> list[str]:
    """The names of the tools a chat-completions request offers (``tools``: function entries or bare names)."""
    tools = body.get("tools") if isinstance(body, dict) else None
    names = []
    for entry in tools if isinstance(tools, list) else []:
        if isinstance(entry, dict):
            fn = entry.get("function") if isinstance(entry.get("function"), dict) else entry
            if isinstance(fn.get("name"), str):
                names.append(fn["name"])
    return names


def last_tool_result(messages) -> str:
    """The text of the newest ``tool`` message (the tool result the turn's final request carries)."""
    for m in reversed(messages if isinstance(messages, list) else []):
        if isinstance(m, dict) and m.get("role") == "tool":
            return content_text(m.get("content"))
    return ""


def team_tools(body) -> list[str]:
    """The Agent Teams task tools a request offers (sorted): present only while the tree's Team mode is on."""
    return sorted(n for n in offered_tools(body) if n.startswith(TEAM_TOOL_PREFIX))


def has_progress_section(body) -> bool:
    """Whether the request's system prompt carries the progress-updates section."""
    messages = body.get("messages") if isinstance(body, dict) else None
    return any(isinstance(m, dict) and m.get("role") in ("system", "developer")
               and PROGRESS_SECTION_START in content_text(m.get("content")) for m in messages or [])


def classify(body) -> dict:
    """The decision for one parsed chat-completions body (no side effects)."""
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or not messages:
        return {"classification": "unexpected", "tag": None, "hold": False, "fail_once": False, "progress": False,
                "last_role": None}
    last = messages[-1] if isinstance(messages[-1], dict) else {}
    last_role = last.get("role") if isinstance(last.get("role"), str) else None
    system = "\n".join(content_text(m.get("content")) for m in messages
                       if isinstance(m, dict) and m.get("role") in ("system", "developer"))
    if re.search(r"concise title", system, re.I):
        return {"classification": "title", "tag": None, "hold": False, "fail_once": False, "progress": False,
                "last_role": last_role}
    tag, hold, fail_once, progress = None, False, False, False
    brief = None  # the index of the turn's brief
    for i in range(len(messages) - 1, -1, -1):  # the newest user message that carries a marker: the turn answered
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        text = content_text(m.get("content"))
        found = TAG_MARKER.search(text)
        if found or HOLD_MARKER in text or FAIL_ONCE_MARKER in text or PROGRESS_MARKER in text:
            tag = found.group(1).lower() if found else None
            hold, fail_once, progress = HOLD_MARKER in text, FAIL_ONCE_MARKER in text, PROGRESS_MARKER in text
            brief = i
            break
    # The turn's one tool call is made once: when a tool result already follows the brief, the request is the turn's
    # final one even if user-role context the runtime adds mid-turn comes after that result (``context_after_tool``).
    answered = brief is not None and any(isinstance(m, dict) and m.get("role") == "tool"
                                         for m in messages[brief + 1:])
    kind = "final" if last_role == "tool" or answered else "tool-call"
    roles = [m.get("role") for m in messages if isinstance(m, dict)]
    tags = [f.group(1).lower() for m in messages if isinstance(m, dict) and m.get("role") == "user"
            for f in TAG_MARKER.finditer(content_text(m.get("content")))]
    trailing = len(roles) - 1 - max((i for i, r in enumerate(roles) if r == "tool"), default=len(roles) - 1)
    out = {"classification": kind, "tag": tag, "hold": hold, "fail_once": fail_once, "progress": progress,
           "last_role": last_role, "roles": "".join((r or "?")[0] for r in roles)[-40:], "user_tags": tags}
    if answered and last_role != "tool":
        out["context_after_tool"] = trailing
    return out


def final_text(tag: str | None) -> str:
    return FINAL_TEXT if tag is None else f"{FINAL_TEXT} [task {tag}]"


def progress_text(tag: str | None) -> str:
    """The progress update a [oso-gui-progress] turn writes in the same reply as its tool call."""
    return f"MOCK-PROGRESS [update {tag or 'none'}]: I read the brief; next I record it as a task."


def _chunk(cid: str, delta: dict, finish=None) -> dict:
    return {"id": cid, "object": "chat.completion.chunk", "created": _CREATED, "model": MODEL_ID,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _usage(cid: str) -> dict:
    return {"id": cid, "object": "chat.completion.chunk", "created": _CREATED, "model": MODEL_ID, "choices": [],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}


def text_frames(cid: str, text: str) -> list[dict]:
    return [_chunk(cid, {"role": "assistant", "content": ""}), _chunk(cid, {"content": text}),
            _chunk(cid, {}, "stop"), _usage(cid)]


def tool_frames(cid: str, call_id: str, name: str = TOOL["name"], args: dict | None = None,
                update: str | None = None) -> list[dict]:
    """A reply that calls one tool; with ``update``, that text comes first in the same reply (a progress update)."""
    lead = [] if update is None else [_chunk(cid, {"role": "assistant", "content": ""}),
                                      _chunk(cid, {"content": update})]
    opening = {} if update is not None else {"role": "assistant", "content": None}
    return [*lead, _chunk(cid, {**opening, "tool_calls": [
                {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": ""}}]}),
            _chunk(cid, {"tool_calls": [{"index": 0, "function": {
                "arguments": json.dumps(TOOL["args"] if args is None else args)}}]}),
            _chunk(cid, {}, "tool_calls"), _usage(cid)]


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MockModel:
    """The scripted model on an OS-assigned 127.0.0.1 port. ``base_url`` ends in /v1."""

    def __init__(self, log_file=None) -> None:
        self._lock = threading.Lock()
        self._entries: list[dict] = []
        self._seq = 0
        self._gates: dict[str | None, threading.Event] = {}
        self._failed: set[str | None] = set()
        self._scripted: dict[str, tuple[tuple[str, ...], dict]] = {}
        self._log_file = log_file
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # noqa: D401 - silence the default stderr log
                pass

            def do_GET(self):  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path.endswith("/models"):
                    owner._record({"method": "GET", "path": path, "classification": "models"}, self)
                    self._json(200, {"object": "list", "data": [{"id": MODEL_ID, "object": "model",
                                                                 "owned_by": "os-optics-mock"}]})
                    return
                owner._record({"method": "GET", "path": path, "classification": "unexpected"}, self)
                self._json(404, {"error": {"message": f"mock: no route GET {path}", "type": "not_found"}})

            def do_POST(self):  # noqa: N802
                path = self.path.split("?", 1)[0]
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                if not path.endswith("/chat/completions"):
                    owner._record({"method": "POST", "path": path, "classification": "unexpected"}, self)
                    self._json(404, {"error": {"message": f"mock: no route POST {path}", "type": "not_found"}})
                    return
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = None
                c = classify(body)
                entry = {"method": "POST", "path": path, **c,
                         "stream": body.get("stream") if isinstance(body, dict) else None}
                if c["classification"] in ("tool-call", "final"):
                    entry.update(team_tools=team_tools(body), progress_section=has_progress_section(body))
                scripted = owner._script_for(c["tag"]) if c["classification"] in ("tool-call", "final") else None
                call = None
                if scripted is not None and c["classification"] == "tool-call":
                    offered = offered_tools(body)
                    name = next((n for n in scripted[0] if n in offered), None)
                    entry["scripted_tool"] = name
                    if name is None:
                        entry["offered_tools"] = offered[:80]
                    else:
                        call = (name, scripted[1])
                elif scripted is not None:
                    # the scripted call ran once (the runtime runs a bound conversation's call in its working
                    # folder); whatever came back, a denial included, is the turn's result: no call is repeated
                    entry["tool_result"] = last_tool_result(body.get("messages"))[-TOOL_RESULT_MAX:]
                if c["classification"] in ("tool-call", "final") and c["fail_once"] and owner._fail_now(c["tag"]):
                    owner._record(entry | {"answer": "connection-dropped"}, self)
                    # a recoverable connection error: the request is read, then the socket closes with no response
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                seq = owner._record(entry, self)
                cid = f"chatcmpl-oso-gui-{seq}"
                if c["classification"] == "title":
                    frames = text_frames(cid, TITLE_TEXT)
                elif c["classification"] == "final":
                    if c["hold"]:
                        released = owner._gate(c["tag"]).wait(HOLD_MAX_S)
                        owner._record({"method": "POST", "path": path, "classification": "hold-ended",
                                       "tag": c["tag"], "released": released}, self)
                    frames = text_frames(cid, final_text(c["tag"]))
                elif c["classification"] == "tool-call" and call is not None:
                    frames = tool_frames(cid, f"call_oso_gui_{seq}", call[0], call[1],
                                         progress_text(c["tag"]) if c["progress"] else None)
                elif c["classification"] == "tool-call" and scripted is not None:  # the runtime offers none of them
                    frames = text_frames(cid, f"MOCK-NO-TOOL: none of {list(scripted[0])} is offered.")
                elif c["classification"] == "tool-call":
                    frames = tool_frames(cid, f"call_oso_gui_{seq}", update=progress_text(c["tag"]) if c["progress"]
                                         else None)
                else:
                    frames = text_frames(cid, "MOCK-UNEXPECTED: the request had no messages.")
                self._sse(frames)

            def _json(self, status: int, payload: dict) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _sse(self, frames: list[dict]) -> None:
                data = "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"
                encoded = data.encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                try:
                    self.wfile.write(encoded)
                except OSError:
                    pass  # the client went away (a stopped run)

        self._httpd = _Server(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------------------------------------- state

    def _record(self, entry: dict, handler) -> int:
        auth = handler.headers.get("authorization")
        with self._lock:
            self._seq += 1
            full = {"seq": self._seq, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry,
                    "authorization": f"<redacted len {len(auth)}>" if auth else None}
            self._entries.append(full)
            if self._log_file is not None:
                with open(self._log_file, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(full) + "\n")
            return self._seq

    def _gate(self, tag: str | None) -> threading.Event:
        with self._lock:
            return self._gates.setdefault(tag, threading.Event())

    def _fail_now(self, tag: str | None) -> bool:
        with self._lock:
            if tag in self._failed:
                return False
            self._failed.add(tag)
            return True

    def script_tool(self, tag: str, names, arguments: dict) -> None:
        """The turn of ``tag`` calls the first of ``names`` its request offers, with ``arguments`` (instead of
        ``todo_write``); its final request's tool result is logged as ``tool_result``."""
        with self._lock:
            self._scripted[tag.lower()] = (tuple(names), dict(arguments))

    def _script_for(self, tag: str | None):
        with self._lock:
            return self._scripted.get(tag) if tag else None

    def release(self, tag: str | None) -> None:
        """Let the held final answer of ``tag`` go (and every later one of that tag)."""
        self._gate(tag).set()

    def requests(self, **match) -> list[dict]:
        """The request log, optionally only the entries whose fields equal ``match``."""
        with self._lock:
            entries = list(self._entries)
        return [e for e in entries if all(e.get(k) == v for k, v in match.items())]

    def close(self) -> None:
        for gate in list(self._gates.values()):
            gate.set()
        self._httpd.shutdown()
        self._httpd.server_close()
