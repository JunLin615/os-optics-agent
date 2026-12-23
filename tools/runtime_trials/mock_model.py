"""A neutral, scripted model on 127.0.0.1 that measures how a host calls it (OpenAI-compatible Chat Completions, SSE).

``tools/oso_mock_model.py`` answers one conversation for the packaged-GUI check. A trial needs something else: several
teams with several requests in flight, a rendezvous that proves the overlap instead of a sleep that hopes for it, a
bounded service capacity whose queue is visible, faults, and a record of every attempt. The message helpers are shared.

A request finds its script by the newest user message that starts with ``[trial-script:<team>.<actor>]``. The number of
assistant replies with tool calls after that marker is the number of steps made. A script step is one or more tool
calls in a single reply. After its last step the script's final text ends the turn.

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
    """One reply that calls tools: ``calls`` is ``((names, arguments), ...)``; the first offered name is called."""
    calls: tuple
    gate: str | None = None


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
    """Replies held until ``parties`` requests are in flight at this gate at once, or ``timeout_s`` has passed."""

    def __init__(self, parties: int, timeout_s: float) -> None:
        self.parties, self.timeout_s = parties, timeout_s
        self._barrier = threading.Barrier(parties)
        self.filled = 0

    def wait(self) -> bool:
        try:
            if self._barrier.wait(self.timeout_s) == 0:
                self.filled += 1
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
                 model_id: str = MODEL_ID, origin_ns: int | None = None) -> None:
        self.model_id, self.capacity = model_id, capacity
        self.first_output_s, self.finish_s = first_output_s, finish_s
        # not time.monotonic: on Windows it ticks every 16 ms, and a shorter call would have no length
        self.origin_ns = time.perf_counter_ns() if origin_ns is None else origin_ns
        self._slots = threading.Semaphore(capacity) if capacity else None
        self._lock = threading.Lock()
        self._scripts: dict[tuple[str, str], Script] = {}
        self._gates: dict[str, Rendezvous] = {}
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
                owner._answer(self, body)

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

    def gate(self, name: str, parties: int, timeout_s: float = 20.0) -> Rendezvous:
        gate = Rendezvous(parties, timeout_s)
        with self._lock:
            self._gates[name] = gate
        return gate

    # ------------------------------------------------------------------------------------------------- answers

    def now_us(self) -> int:
        return (time.perf_counter_ns() - self.origin_ns) // 1000

    def _begin(self, body: dict) -> tuple[dict, Script | None, Step | None, str | None]:
        messages = [m for m in body["messages"] if isinstance(m, dict)]
        key, at = None, -1
        for i, message in enumerate(messages):
            if message.get("role") == "user" and (found := BRIEF.match(content_text(message.get("content")))):
                key, at = found.groups(), i
        made = sum(1 for m in messages[at + 1:] if m.get("role") == "assistant" and m.get("tool_calls")) if key else 0
        texts = [content_text(m.get("content")) for m in messages]
        digest = hashlib.sha256(json.dumps([key, body["messages"]], sort_keys=True).encode()).hexdigest()
        offered = sorted(set(offered_tools(body)))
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
                "team": key[0] if key else None, "actor": key[1] if key else None,
                # a request without a script is the host's own: a title, a compaction, a check
                "purpose": "work" if script else "auxiliary",
                "requested_model": body.get("model") if isinstance(body.get("model"), str) else None,
                "served_model": None, "arrived_us": self.now_us(), "admitted_us": None, "first_output_us": None,
                "ended_us": None, "status": "open", "finish_reason": None,
                "input_bytes": sum(len(t.encode("utf-8", "replace")) for t in texts), "messages": len(messages),
                "tools_offered": offered, "tools_missing": [], "tool_calls": [], "tool_results": results,
                "markers_visible": sorted(set(MATERIAL_MARKER.findall("\n".join(texts)))),
                "input_cut": False, "step": made if script else None, "gate_filled": None, "_digest": digest}
        with self._lock:
            self._calls.append(call)
        return call, script, step, fault

    def _answer(self, handler, body: dict) -> None:
        call, script, step, fault = self._begin(body)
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
            for names, arguments in step.calls:
                name = next((n for n in names if n in call["tools_offered"]), None)
                (missing.append("/".join(names)) if name is None else calls.append((name, arguments)))
            text = f"TOOL-NOT-OFFERED: {', '.join(missing)}" if missing else ""
            if missing:
                calls = []
                call["tools_missing"] = missing
        served = (script.served_model if script else None) or self.model_id
        finish = "length" if fault == "length" else "tool_calls" if calls else "stop"
        call["served_model"], call["finish_reason"] = served, finish
        call["tool_calls"] = [f"{call['call_id']}-{i}" for i in range(len(calls))]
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
