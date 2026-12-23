"""A neutral, scripted model on 127.0.0.1 that measures how a host calls it (OpenAI-compatible Chat Completions, SSE).

``tools/oso_mock_model.py`` answers one conversation for the packaged-GUI check. A trial needs something else: several
teams with several requests in flight, a rendezvous that proves the overlap instead of a sleep that hopes for it, a
bounded service capacity whose queue is visible, faults, and a record of every attempt. The message helpers are shared.

A request finds its script by the newest user message that starts with ``[trial-script:<team>.<actor>]``. The number of
assistant replies with tool calls after that marker is the number of steps made. A script step is one or more tool
calls in a single reply. After its last step the script's final text ends the turn.

A managed host hands out work in messages of its own: the assignment, a task and a handoff can stand in one message. With
``dispatched`` a marker counts at the start of any line, once per conversation, and of several new ones in a message the
script that was registered last is meant. A reviewer gets the brief as data, so its script is found by its only tool.

The record of a call (``os-optics.model-calls.v1``, records.py) holds counts, names, times and the material markers found in the
request. It never holds message text, reasoning, headers or credentials. Every row says ``synthetic``, and the model that
answers gives its own name whatever name was asked for: the record still tells what it is after an import.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import re
import socket
import socketserver
import threading
import time
from dataclasses import dataclass, field

from oso_mock_model import content_text, offered_tools

from .records import CALLS_SCHEMA, FIXTURE_MODEL

MODEL_ID = FIXTURE_MODEL
SCRIPT_MARKER = re.compile(r"\[trial-script:([a-z0-9]+(?:-[a-z0-9]+)*)\.([a-z0-9]+(?:-[a-z0-9]+)*)\]")
# A brief carries its marker in the first line. A host may put a sender's name before it ("Agent lead sent a message: ").
# Where a host only quotes an earlier brief in its own context, the marker is in quotation marks or further down.
BRIEF = re.compile(r'\A\s*[^\n"\u201c]*?' + SCRIPT_MARKER.pattern)
DISPATCH = re.compile(r"(?m)^" + SCRIPT_MARKER.pattern)
RUN_PATH = re.compile(r"/run/([A-Za-z0-9][A-Za-z0-9._-]*)/")
#: What a scripted team waits with. A reply that only waits is no step of its script.
WAIT = "wait_agent"
#: A piece of rehearsal material that a request carries when the model can see it: mk:<owner>:<what>:<8 hex digits>.
MATERIAL_MARKER = re.compile(r"mk:[a-z0-9-]+:[a-z0-9-]+:[0-9a-f]{8}")
FAULTS = ("drop", "unavailable", "length", "cut-input")


def script_marker(team: str, actor: str) -> str:
    text = f"[trial-script:{team}.{actor}]"
    if not SCRIPT_MARKER.fullmatch(text):
        raise ValueError(f"team and actor are lower-case words joined by hyphens, not {team!r}, {actor!r}")
    return text


def material_marker(owner: str, what: str, seed: str) -> str:
    """A marker that is stable for a run and differs between owners (the digest also covers ``seed``)."""
    digest = hashlib.sha256(f"{seed}\0{owner}\0{what}".encode()).hexdigest()[:8]
    text = f"mk:{owner}:{what}:{digest}"
    if not MATERIAL_MARKER.fullmatch(text):
        raise ValueError(f"owner and what are lower-case words joined by hyphens, not {owner!r}, {what!r}")
    return text


@dataclass(frozen=True)
class Step:
    """One reply that calls tools: ``calls`` is ``((names, arguments), ...)``; the first offered name is called. With a third
    item, true, the first name is called although it is not offered: an attempt the host has to refuse. ``arguments`` may be
    a function of the texts of the request."""
    calls: tuple
    gate: str | None = None
    #: Actors of the same team whose scripts must have ended. Until then the reply is a call of the host's wait tool.
    until: tuple = ()


@dataclass(frozen=True)
class Script:
    final: str
    steps: tuple = ()
    final_gate: str | None = None
    #: {request number of this script (0-based): fault}; a faulted request is one attempt of the same logical call.
    faults: dict = field(default_factory=dict)
    #: The model name the replies carry instead of the fixture's own (it stands for an unannounced fallback).
    served_model: str | None = None


class Rendezvous:
    """Replies held until ``parties`` requests are in flight at this gate at once, or ``timeout_s`` has passed. With
    ``stays_open`` whoever comes after that passes: a host's own limit can hold back more callers than the gate needs.
    ``hold_s`` keeps the full gate shut a little longer, so that a caller beyond the limit has the time to show."""

    def __init__(self, parties: int, timeout_s: float, stays_open: bool = False, hold_s: float = 0.0) -> None:
        self.parties, self.timeout_s, self.stays_open, self.hold_s = parties, timeout_s, stays_open, hold_s
        self._barrier = threading.Barrier(parties)
        self.filled = 0

    def wait(self) -> bool:
        if self.stays_open and self.filled:
            return True
        try:
            if self._barrier.wait(self.timeout_s) == 0:
                self.filled += 1
            time.sleep(self.hold_s)
            return True
        except threading.BrokenBarrierError:
            return False


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


class TrialModel:
    """``capacity``: how many requests are served at once (None: no limit); the others wait, and the wait is
    recorded. ``first_output_s`` and ``finish_s`` shape a reply's time; both are zero unless a test needs them."""

    def __init__(self, *, capacity: int | None = None, first_output_s: float = 0.0, finish_s: float = 0.0,
                 model_id: str = MODEL_ID, origin_ns: int | None = None, dispatched: bool = False) -> None:
        self.model_id, self.capacity, self.dispatched = model_id, capacity, dispatched
        self.first_output_s, self.finish_s = first_output_s, finish_s
        # not time.monotonic: on Windows it ticks every 16 ms, and a shorter call would have no length
        self.origin_ns = time.perf_counter_ns() if origin_ns is None else origin_ns
        #: The wall clock at time 0 of the record, to place a host's own clock on it.
        self.origin_utc_us = time.time_ns() // 1000 - (time.perf_counter_ns() - self.origin_ns) // 1000
        self._slots = threading.Semaphore(capacity) if capacity else None
        self._lock = threading.Lock()
        self._scripts: dict[tuple[str, str], Script] = {}
        self._gates: dict[str, Rendezvous] = {}
        self._runs: dict[str, str] = {}  # run -> team, by the address that only this run was given
        self._readers: dict[tuple[str, str], tuple[str, tuple[str, str]]] = {}
        self._ended: set[tuple[str, str]] = set()
        self._served: dict[tuple[str, str], int] = {}
        self._open_logical: dict[str, tuple[str, int]] = {}  # content digest -> (logical id, attempts), failed so far
        self._calls: list[dict] = []
        self._seq = 0
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # silence the default stderr log
                pass

            def do_GET(self):  # noqa: N802
                if self.path.split("?", 1)[0].endswith("/models"):
                    return self._json(200, {"object": "list", "data": [{"id": owner.model_id, "object": "model"}]})
                return self._json(404, {"error": {"message": "not served", "type": "not_found"}})

            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                if not self.path.split("?", 1)[0].endswith("/chat/completions"):
                    return self._json(404, {"error": {"message": "not served", "type": "not_found"}})
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
                        raise ValueError("no messages")
                except ValueError:
                    return self._json(400, {"error": {"message": "not a chat request", "type": "invalid_request"}})
                owner._answer(self, body, (RUN_PATH.match(self.path) or [None, None])[1])

            def _json(self, status: int, payload: dict) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._httpd = _Server(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------------------------------------- scripts

    def script(self, team: str, actor: str, script: Script) -> str:
        """Register what ``actor`` of ``team`` does; returns the marker its brief carries."""
        if unknown := set(script.faults.values()) - set(FAULTS):
            raise ValueError(f"unknown faults {sorted(unknown)}")
        with self._lock:
            self._scripts[team, actor] = script
        return script_marker(team, actor)

    def reader(self, team: str, lead: str, actor: str, tool: str, script: Script) -> None:
        """The script of a reviewer: whoever is offered nothing but ``tool`` and holds the brief of ``lead`` as data."""
        self.script(team, actor, script)
        self._readers[team, lead] = (tool, (team, actor))

    def run_url(self, team: str, run_id: str) -> str:
        """An address of its own for one run. Each call that comes by it is this run's, also one without a script."""
        self._runs[run_id] = team
        return f"http://127.0.0.1:{self.port}/run/{run_id}/v1"

    def gate(self, name: str, parties: int, timeout_s: float = 20.0, stays_open: bool = False,
             hold_s: float = 0.0) -> Rendezvous:
        gate = Rendezvous(parties, timeout_s, stays_open, hold_s)
        with self._lock:
            self._gates[name] = gate
        return gate

    # ------------------------------------------------------------------------------------------------- answers

    def now_us(self) -> int:
        return (time.perf_counter_ns() - self.origin_ns) // 1000

    def _brief(self, messages, offered) -> tuple[tuple[str, str] | None, int]:
        """The script that this conversation is in, and the message that started it."""
        key, at, seen = None, -1, set()
        order = {k: n for n, k in enumerate(list(self._scripts))}
        users = [(i, content_text(m.get("content"))) for i, m in enumerate(messages) if m.get("role") == "user"]
        for i, text in users:
            if not self.dispatched:
                if found := BRIEF.match(text):
                    key, at = found.groups(), i
            elif new := [k for k in DISPATCH.findall(text) if k in order and k not in seen]:
                seen.update(new)
                key, at = max(new, key=order.get), i
        if key is None and self.dispatched:
            for i, text in users:
                for lead in SCRIPT_MARKER.findall(text):
                    tool, reader = self._readers.get(lead, (None, None))
                    if tool is not None and offered == [tool]:
                        return reader, i
        return key, at

    def _begin(self, body: dict, run: str | None = None) -> tuple[dict, Script | None, Step | None, str | None]:
        messages = [m for m in body["messages"] if isinstance(m, dict)]
        offered = sorted(set(offered_tools(body)))
        key, at = self._brief(messages, offered)
        replies = [{c["function"]["name"] for c in m["tool_calls"]} for m in messages[at + 1:]
                   if m.get("role") == "assistant" and m.get("tool_calls")] if key else []
        made = sum(not (self.dispatched and names == {WAIT}) for names in replies)
        texts = [content_text(m.get("content")) for m in messages]
        digest = hashlib.sha256(json.dumps([key, body["messages"]], sort_keys=True).encode()).hexdigest()
        results = [m["tool_call_id"] for m in messages if m.get("role") == "tool" and isinstance(m.get("tool_call_id"), str)]
        with self._lock:
            script = self._scripts.get(key) if key else None
            self._seq += 1
            seq = self._seq
            number = self._served.get(key, 0) if key else 0
            if key:
                self._served[key] = number + 1
            logical, attempts = self._open_logical.get(digest, (f"call-{seq}", 0))
            self._open_logical[digest] = (logical, attempts + 1)
        step = script.steps[made] if script and made < len(script.steps) else None
        fault = script.faults.get(number) if script else None
        call = {"schema": CALLS_SCHEMA, "synthetic": True, "call_id": f"attempt-{seq}", "logical_id": logical, "attempt": attempts + 1,
                # who sent it, by its address, and not whose script it carries: material can end up in the wrong team
                "team": self._runs.get(run) or (key[0] if key else None), "actor": key[1] if key else None, "run_id": run,
                # a request without a script is the host's own: a title, a compaction, a check
                "purpose": "work" if script else "auxiliary",
                "requested_model": body.get("model") if isinstance(body.get("model"), str) else None,
                "served_model": None, "arrived_us": self.now_us(), "admitted_us": None, "first_output_us": None,
                "ended_us": None, "status": "open", "finish_reason": None,
                "input_bytes": sum(len(t.encode("utf-8", "replace")) for t in texts), "messages": len(messages),
                # those that somebody sent, so that a prompt added by the host itself shows
                "user_messages": sum(m.get("role") in ("user", "system", "developer") for m in messages),
                "tools_offered": offered, "tools_missing": [], "tool_calls": [], "tools_called": [],
                "tool_results": results,
                # digests of what the tools answered, so that a host's fixed reply can be recognized without its text
                "tool_result_sha256": {m["tool_call_id"]: hashlib.sha256(t.encode("utf-8", "replace")).hexdigest()
                                       for m, t in zip(messages, texts) if m.get("tool_call_id") in results},
                "markers_visible": sorted(set(MATERIAL_MARKER.findall("\n".join(texts)))),
                "input_cut": False, "step": made if script else None, "gate_filled": None, "_digest": digest, "_key": key}
        with self._lock:
            self._calls.append(call)
        return call, script, step, fault

    def _answer(self, handler, body: dict, run: str | None = None) -> None:
        call, script, step, fault = self._begin(body, run)
        if step is not None and step.until:
            with self._lock:
                early = not {(call["_key"][0], actor) for actor in step.until} <= self._ended
            if early:
                step = Step((((WAIT,), {"timeout_ms": 10_000}),))
        gate_name = None if script is None else step.gate if step else script.final_gate
        slots = self._slots
        if slots is not None:
            slots.acquire()
        try:
            call["admitted_us"] = self.now_us()
            if gate_name is not None:
                with self._lock:
                    gate = self._gates[gate_name]
                call["gate_filled"] = gate.wait()
            if fault == "drop":  # the request was read and is answered by a closed connection
                self._end(call, "dropped")
                handler.close_connection = True
                try:
                    handler.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            if fault == "unavailable":
                self._end(call, "error")
                handler._json(503, {"error": {"message": "the fixture is busy", "type": "server_error"}})
                return
            if fault == "cut-input":  # a service that dropped the head of a long input without saying so
                call["input_cut"] = True
                text = "\n".join(content_text(m.get("content")) for m in body["messages"] if isinstance(m, dict))
                call["markers_visible"] = sorted(set(MATERIAL_MARKER.findall(text[len(text) // 2:])))
            self._stream(handler, body, call, script, step, fault)
        finally:
            if slots is not None:
                slots.release()

    def _stream(self, handler, body: dict, call: dict, script, step, fault) -> None:
        if script is None:
            text, calls = "Neutral fixture reply.", []
        elif step is None:
            text, calls = script.final, []
        else:
            calls, missing = [], []
            texts = [content_text(m.get("content")) for m in body["messages"] if isinstance(m, dict)]
            for names, arguments, *anyway in step.calls:
                name = names[0] if any(anyway) else next((n for n in names if n in call["tools_offered"]), None)
                (missing.append("/".join(names)) if name is None else
                 calls.append((name, arguments(texts) if callable(arguments) else arguments)))
            text = f"TOOL-NOT-OFFERED: {', '.join(missing)}" if missing else ""
            if missing:
                calls = []
                call["tools_missing"] = missing
        served = (script.served_model if script else None) or self.model_id
        finish = "length" if fault == "length" else "tool_calls" if calls else "stop"
        call["served_model"], call["finish_reason"] = served, finish
        call["tool_calls"] = [f"{call['call_id']}-{i}" for i in range(len(calls))]
        call["tools_called"] = [name for name, _arguments in calls]
        head = {"id": call["call_id"], "object": "chat.completion.chunk", "created": 1, "model": served}

        def chunk(delta: dict, reason=None) -> bytes:
            doc = {**head, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
            return f"data: {json.dumps(doc)}\n\n".encode()

        frames = [chunk({"role": "assistant", "content": text})]
        frames += [chunk({"tool_calls": [{"index": i, "id": call["tool_calls"][i], "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)}}]}) for i, (name, arguments) in enumerate(calls)]
        # a token here is four bytes of input: an estimate for the host's context accounting, not a measurement
        tokens = {"prompt_tokens": max(1, call["input_bytes"] // 4), "completion_tokens": max(1, len(text) // 4)}
        usage = {**head, "choices": [], "usage": {**tokens, "total_tokens": sum(tokens.values())}}
        try:
            handler.send_response(200)
            handler.send_header("content-type", "text/event-stream")
            handler.send_header("cache-control", "no-cache")
            handler.send_header("connection", "close")
            handler.end_headers()
            handler.close_connection = True
            if self.first_output_s:
                time.sleep(self.first_output_s)
            call["first_output_us"] = self.now_us()
            handler.wfile.write(frames[0])
            if self.finish_s:
                handler.wfile.flush()
                time.sleep(self.finish_s)
            # ended before the last byte leaves, so that a host's next request never seems to overlap this one
            self._end(call, "ok")
            handler.wfile.write(b"".join([*frames[1:], chunk({}, finish), f"data: {json.dumps(usage)}\n\n".encode(),
                                          b"data: [DONE]\n\n"]))
        except OSError:  # the host went away: a cancelled call, not a failed service
            self._end(call, "cancelled")

    def _end(self, call: dict, status: str) -> None:
        with self._lock:
            call["ended_us"], call["status"] = self.now_us(), status
            if status == "ok":  # an equal request after an answer is a new call, not another attempt
                self._open_logical.pop(call["_digest"], None)
                if call["_key"] and not call["tool_calls"]:
                    self._ended.add(call["_key"])

    # ------------------------------------------------------------------------------------------------- record

    def calls(self) -> list[dict]:
        with self._lock:
            return [{k: v for k, v in c.items() if not k.startswith("_")} for c in self._calls]

    def gates(self) -> dict[str, dict]:
        with self._lock:
            return {name: {"parties": g.parties, "filled": g.filled} for name, g in self._gates.items()}

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def __enter__(self) -> "TrialModel":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
