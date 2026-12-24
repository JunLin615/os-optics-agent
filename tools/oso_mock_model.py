"""A scripted, OpenAI-compatible Chat Completions model (SSE) on 127.0.0.1, for the packaged-GUI check.

Adapted (same owner) from os-optics-harness packages/dsh-plugin-os-optics/test/fixtures/mock-model/server.mjs, the
mock the workbench's own browser tests use, rewritten with the Python standard library so that the GUI check
(tools/oso_gui_check.py) can drive it from the same process: hold a run open, fail one request, read its log.

Every request is classified from its own content, as in the harness mock:

  system prompt matches /concise title/i      a text-only title (TITLE_TEXT)
  as many tool results follow the turn's      the final text, finish_reason "stop"
  brief as the turn has steps (one, unless
  scripted otherwise); without a brief: the
  last message role "tool"
  otherwise                                   the turn's next tool call (one ``todo_write`` call unless scripted),
                                              finish_reason "tool_calls"

Each step of a turn is made once. The runtime may add user-role context after a tool result and before the turn's next
model request (the OS Optics runtime does after a conversation's binding to a requirement: its calls run in the
solution's working folder, so the workspace instructions come again for that folder; a switch of requirement comes as a
notice). Only tool results count, as in the harness mock, which counts a scripted turn's steps since its brief: the
request after the last step's result is the turn's final one, and its log entry records ``context_after_tool`` (how
many messages follow the newest tool result).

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
``pwsh`` on Windows), with ``arguments``: the agent's own tool then runs it, once. ``script_tools(tag, steps)`` scripts
a turn of several steps, ``[(names, arguments), ...]``, called in order, each once and each after the previous one's
result came back (e.g. the runtime's ``requirement`` tool choosing the requirement, then the shell call that writes in
it). A step's tool-call entry records ``step`` (its index) and ``scripted_tool``; the tool result that comes back with
the turn's final request is logged (``tool_result``, truncated) for that tag only, and with every step's result
(``step_results``, oldest first). No call is repeated, whatever the result (the OS Optics runtime runs a call without a
workdir in the conversation's working folder, so a bound conversation's write needs no second attempt).

Every chat request's log entry also records ``team_tools`` (the Agent Teams task tools the request offers: Team mode is
on for the calling agent's tree) and ``progress_section`` (whether its system prompt carries the progress-updates
section, recognised by the opening of upstream's sentence, PROGRESS_SECTION_START), and ``farema`` (the digest of the
FAREMA assignment its system prompt names, or None).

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
#: The assignment the workbench plugin states in the system prompt of every model call of an explicit FAREMA trial.
FAREMA_SECTION = re.compile(r"OS Optics FAREMA assignment ([0-9a-f]{64})")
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


#: Lines the workbench writes into a conversation as user-role text, which are no brief: a row of the requirement list,
#: the line naming the conversation's requirement and its switch marker (HOST_LINE of the harness mock). A requirement
#: named from the first message quotes that message, marker included.
HOST_LINE = re.compile(r'^(?:\d+\. d-[0-9a-f]{12} "|Requirement: d-[0-9a-f]{12} '
                       r'|OS Optics requirement(?: switch| choice)?: ).*$', re.MULTILINE)


def prompt_text(message) -> str:
    """The text of a message in which markers are looked for: its content without the workbench's own lines."""
    return HOST_LINE.sub("", content_text(message.get("content")))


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


def tool_results_after(messages, index: int) -> list[str]:
    """The texts of the ``tool`` messages after ``messages[index]`` (the step results of the turn of that brief)."""
    return [content_text(m.get("content")) for m in (messages if isinstance(messages, list) else [])[index + 1:]
            if isinstance(m, dict) and m.get("role") == "tool"]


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


def farema_assignment(body) -> str | None:
    """The digest of the FAREMA assignment a request's system prompt names, or None outside a trial."""
    messages = body.get("messages") if isinstance(body, dict) else None
    system = "\n".join(content_text(m.get("content")) for m in messages or []
                       if isinstance(m, dict) and m.get("role") in ("system", "developer"))
    found = FAREMA_SECTION.search(system)
    return found.group(1) if found else None


def classify(body, steps=None) -> dict:
    """The decision for one parsed chat-completions body (no side effects). ``steps``: the number of steps of the turn
    of a tag (a function of the tag; default one step each)."""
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
    brief = brief_index(messages)  # the newest user message that carries a marker: the turn answered
    if brief < 0:
        brief = None
    else:
        text = prompt_text(messages[brief])
        found = TAG_MARKER.search(text)
        tag = found.group(1).lower() if found else None
        hold, fail_once, progress = HOLD_MARKER in text, FAIL_ONCE_MARKER in text, PROGRESS_MARKER in text
    # Each step of the turn is made once: the tool results that follow the brief are the steps made so far. Once there
    # are as many as the turn has steps, the request is the turn's final one, even if user-role context the runtime
    # adds mid-turn comes after the last result (``context_after_tool``).
    made = 0 if brief is None else sum(1 for m in messages[brief + 1:] if isinstance(m, dict) and m.get("role") == "tool")
    count = max(1, int(steps(tag) if callable(steps) else 1))
    answered = brief is not None and made >= count
    kind = "final" if answered or (brief is None and last_role == "tool") else "tool-call"
    roles = [m.get("role") for m in messages if isinstance(m, dict)]
    tags = [f.group(1).lower() for m in messages if isinstance(m, dict) and m.get("role") == "user"
            for f in TAG_MARKER.finditer(prompt_text(m))]
    trailing = len(roles) - 1 - max((i for i, r in enumerate(roles) if r == "tool"), default=len(roles) - 1)
    out = {"classification": kind, "tag": tag, "hold": hold, "fail_once": fail_once, "progress": progress,
           "last_role": last_role, "roles": "".join((r or "?")[0] for r in roles)[-40:], "user_tags": tags}
    if answered and last_role != "tool":
        out["context_after_tool"] = trailing
    if kind == "tool-call" and brief is not None:
        out["step"] = made
    return out


def brief_index(messages) -> int:
    """The index of the turn's brief: the newest user message that carries a marker (-1 when there is none)."""
    for i in range(len(messages) - 1, -1, -1) if isinstance(messages, list) else ():
        m = messages[i]
        if isinstance(m, dict) and m.get("role") == "user":
            text = prompt_text(m)
            if TAG_MARKER.search(text) or any(k in text for k in (HOLD_MARKER, FAIL_ONCE_MARKER, PROGRESS_MARKER)):
                return i
    return -1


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
        self._scripted: dict[str, tuple[tuple[tuple[str, ...], dict], ...]] = {}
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
                c = classify(body, owner.steps_of)
                entry = {"method": "POST", "path": path, **c,
                         "stream": body.get("stream") if isinstance(body, dict) else None}
                if c["classification"] in ("tool-call", "final"):
                    entry.update(team_tools=team_tools(body), progress_section=has_progress_section(body),
                                 farema=farema_assignment(body))
                scripted = owner._script_for(c["tag"]) if c["classification"] in ("tool-call", "final") else None
                call = None
                if scripted is not None and c["classification"] == "tool-call":
                    names, arguments = scripted[min(c.get("step") or 0, len(scripted) - 1)]
                    offered = offered_tools(body)
                    name = next((n for n in names if n in offered), None)
                    entry["scripted_tool"] = name
                    if name is None:
                        entry["offered_tools"] = offered[:80]
                    else:
                        call = (name, arguments)
                elif scripted is not None:
                    # every scripted call ran once (the runtime runs a bound conversation's call in its working
                    # folder); whatever came back, a denial included, is the turn's result: no call is repeated
                    messages = body.get("messages")
                    entry["tool_result"] = last_tool_result(messages)[-TOOL_RESULT_MAX:]
                    entry["step_results"] = [r[-TOOL_RESULT_MAX:] for r in tool_results_after(
                        messages, brief_index(messages))]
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
        self.script_tools(tag, [(names, arguments)])

    def script_tools(self, tag: str, steps) -> None:
        """The turn of ``tag`` makes the calls ``steps`` (``[(names, arguments), ...]``) in order, one per request, each
        of the first of its ``names`` the request offers; then its final answer. Its final request logs the last
        result (``tool_result``) and every step's (``step_results``)."""
        script = tuple((tuple(names), dict(arguments)) for names, arguments in steps)
        if not script:
            raise ValueError("a scripted turn has at least one step")
        with self._lock:
            self._scripted[tag.lower()] = script

    def _script_for(self, tag: str | None):
        with self._lock:
            return self._scripted.get(tag) if tag else None

    def steps_of(self, tag: str | None) -> int:
        """How many steps the turn of ``tag`` has (one unless scripted otherwise)."""
        script = self._script_for(tag)
        return 1 if script is None else len(script)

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
