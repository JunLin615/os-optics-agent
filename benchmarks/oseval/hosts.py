"""One-shot optical benchmark hosts and their stdout projections.

The caller closes stdin, saves the raw streams and checks process exit and
deadline independently. None of these commands grants tools or permissions.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .trace_audit import BLOCKING_TOOLS, INTERACTIVE_NAME, INTERACTIVE_TOOLS

_COMMANDS = {
    "dsh": ("dsh", "--profile", "headless", "--json"),
    "claude": ("claude", "-p", "--output-format", "stream-json", "--verbose"),
    "opencode": ("opencode", "run", "--format", "json"),
}
_PERMISSION = re.compile(r"permission (?:requested|denied|required)|approval required|"
                         r"request for input|requires? (?:user )?approval|auto-rejecting", re.I)
Row = dict[str, Any]


def command(host: str, brief: str) -> list[str]:
    """Pass the suite brief as one literal positional argument without a shell."""
    if host not in _COMMANDS or not brief.strip() or brief.startswith("-") or "\0" in brief:
        raise ValueError("expected a supported host and a positional design brief")
    return [*_COMMANDS[host], brief]


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


class _Trace:
    def __init__(self, brief: str):
        # Headless hosts need not echo the command's one positional message.
        self.brief = brief
        self.events: list[Row] = [{"type": "user_message", "content": brief}]
        self.errors: list[str] = []
        self.tools: list[str] = []
        self.samples: list[Row] = []
        self.turns = 0
        self.done = False
        self.answer = None
        self.echo = False
        self.session = None
        self.pending: set[str] = set()
        self.in_step = False
        self.turn_started = False
        self.turn_ended = False

    def call(self, name: str, key: str) -> None:
        if not isinstance(name, str) or not name or not isinstance(key, str) or not key or key in self.pending:
            raise ValueError
        self.pending.add(key)
        self.tools.append(name)
        self.events.append({"type": "tool_call", "name": name})
        if name in BLOCKING_TOOLS or name in INTERACTIVE_TOOLS or INTERACTIVE_NAME.search(name):
            self.events.append({"type": "question"})

    def result(self, key: str, content: Any, failed: bool) -> None:
        self.pending.remove(key)
        size = len(json.dumps(content, ensure_ascii=False, allow_nan=False).encode())
        self.events.append({"type": "tool_result", "bytes": size})
        if failed and _PERMISSION.search(str(content)):
            self.events.append({"type": "permission_denied"})

    def start(self) -> None:
        if self.in_step:
            raise ValueError
        self.in_step = True
        self.turns += 1

    def end(self, **sample: Any) -> None:
        if not self.in_step:
            raise ValueError
        self.in_step = False
        self.samples.append(sample)

    def dsh(self, row: Row) -> None:
        # @deepseek-ai/dsh-headless 0.3.0-rc.2, src/json-stream.ts.
        kind = row["type"]
        if kind == "session" and not self.session and row["sessionId"]:
            self.session = row["sessionId"]
        elif not self.session or row.get("sessionId", self.session) != self.session:
            raise ValueError
        elif self.turn_ended and kind != "final":
            raise ValueError
        elif kind == "status":
            phase = row["phase"]
            if phase == "turn_start" and not self.turn_started:
                self.turn_started = True
            elif not self.turn_started or self.turn_ended:
                raise ValueError
            elif phase == "step_start":
                self.start()
            elif phase == "step_end":
                u = row.get("usage", {})
                self.end(input=u.get("inputTokens"), output=u.get("outputTokens"), total=u.get("totalTokens"),
                         cached_input=u.get("cacheReadTokens"), reasoning=u.get("reasoningTokens"))
            elif phase == "turn_end" and row["reason"]["kind"] == "completed":
                self.turn_ended = True
            else:
                raise ValueError
        elif kind in ("tool_call", "tool_result") and not self.turn_started:
            raise ValueError
        elif kind == "tool_call":
            self.call(row["tool"], row["callId"])
        elif kind == "tool_result":
            self.result(row["callId"], row["result"], row.get("status") == "error")
        elif kind == "final":
            self.done = self.turn_ended and row["sessionId"] == self.session and row["reason"]["kind"] == "completed"
            self.answer = row.get("text")
            if not self.done:
                self.errors.append("DSH did not complete the submitted session")
        elif kind not in ("thinking", "text"):
            raise ValueError

    def claude(self, row: Row) -> None:
        kind = row["type"]
        if row.get("session_id"):
            if self.session and row["session_id"] != self.session:
                raise ValueError
            self.session = row["session_id"]
        if kind == "result":
            if row.get("permission_denials"):
                self.events.append({"type": "permission_denied"})
            self.done = row["subtype"] == "success" and row["is_error"] is False
            if not self.done:
                self.errors.append("Claude Code reported a failed result")
            self.answer = row.get("result")
            if _count(row.get("num_turns")):
                self.turns = row["num_turns"]
            u = row.get("usage", {})
            self.samples.append(dict(input=u.get("input_tokens"), output=u.get("output_tokens"),
                                     cached_input=u.get("cache_read_input_tokens"), total=u.get("total_tokens")))
        elif kind == "assistant":
            self.turns += 1
            for block in row["message"]["content"]:
                if block["type"] == "tool_use":
                    self.call(block["name"], block["id"])
        elif kind == "user":
            content = row["message"]["content"]
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
            for block in blocks:
                if block["type"] == "tool_result":
                    self.result(block["tool_use_id"], block["content"], block.get("is_error", False))
                elif not (row.get("isSynthetic") or row.get("isMeta") or row.get("parent_tool_use_id")):
                    if self.turns or self.echo or block.get("text") != self.brief:
                        self.events.append({"type": "user_message"})
                    self.echo = True
        elif kind == "system":
            if "permissionMode" in row and row["subtype"] != "init":
                raise ValueError
            if row["subtype"] not in ("init", "status", "compact_boundary", "task_started", "task_progress",
                                     "task_notification", "hook_started", "hook_progress", "hook_response"):
                raise ValueError
        elif kind not in ("rate_limit_event", "tool_progress", "tool_use_summary"):
            raise ValueError

    def opencode(self, row: Row) -> None:
        kind, part = row["type"], row["part"]
        if row.get("sessionID"):
            if self.session and row["sessionID"] != self.session:
                raise ValueError
            self.session = row["sessionID"]
        if kind == "step_start":
            self.start()
        elif not self.in_step:
            raise ValueError
        elif kind == "step_finish":
            u = part.get("tokens", {})
            self.end(input=u.get("input"), output=u.get("output"), total=u.get("total"),
                     reasoning=u.get("reasoning"), cached_input=u.get("cache", {}).get("read"))
            if part["reason"] == "stop":
                self.done = True
            elif part["reason"] != "tool-calls":
                raise ValueError
        elif kind == "tool_use":
            state = part["state"]
            key = part.get("callID") or part["id"]
            self.call(part["tool"], key)
            if state["status"] == "completed":
                self.result(key, state["output"], False)
            elif state["status"] == "error":
                self.result(key, state["error"], True)
        elif kind == "text":
            self.answer = part["text"]
        elif kind != "reasoning":
            raise ValueError


def parse(host: str, stdout: str, stderr: str, brief: str) -> tuple[list[Row], Row]:
    """Normalize a captured process, keeping partial facts when the trace fails."""
    trace = _Trace(brief)
    if host not in _COMMANDS:
        raise ValueError("unsupported workflow host")
    consume = {"dsh": trace.dsh, "claude": trace.claude, "opencode": trace.opencode}[host]
    if _PERMISSION.search(stderr):
        trace.events.append({"type": "permission_request"})
    for n, line in enumerate(stdout.split("\n"), 1):
        if not line.strip():
            continue
        try:
            if trace.done:
                raise ValueError
            consume(json.loads(line))
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
            trace.errors.append(f"invalid or unexpected {host} event at line {n}")
    if trace.answer is not None and not isinstance(trace.answer, str):
        trace.errors.append("invalid host response")
        trace.answer = None
    if not trace.done or not trace.turns or trace.pending or trace.in_step:
        trace.errors.append("incomplete host trace")
    trace.events.append({"type": "final", "is_error": bool(trace.errors)})
    tokens = {}
    for key in ("input", "output", "total", "cached_input", "reasoning"):
        values = [s.get(key) for s in trace.samples]
        tokens[key] = sum(values) if values and not trace.in_step and all(map(_count, values)) else None
    return trace.events, {"tools_used": sorted(set(trace.tools)), "tool_call_count": len(trace.tools),
                          "tool_calls": [{"index": i, "tool_name": name} for i, name in enumerate(trace.tools, 1)],
                          "model_turn_count": trace.turns, "raw_answer": trace.answer,
                          "tokens": tokens, "trace_errors": trace.errors}
