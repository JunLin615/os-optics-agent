"""Synthetic host transcripts exercise the same audit as score_run.py."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import REPO, TRACES

sys.path.insert(0, str(REPO / "benchmarks"))

from oseval.hosts import command, parse  # noqa: E402
from oseval.trace_audit import audit  # noqa: E402

BRIEF = "# Lens design\nDesign a 532 nm doublet."


@pytest.mark.parametrize("host,prefix", [
    ("dsh", ["dsh", "--profile", "headless", "--json"]),
    ("claude", ["claude", "-p", "--output-format", "stream-json", "--verbose"]),
    ("opencode", ["opencode", "run", "--format", "json"]),
])
def test_one_positional_brief(host, prefix):
    assert command(host, BRIEF) == [*prefix, BRIEF]
    with pytest.raises(ValueError):
        command(host, "--resume")


def check(tmp_path, host, rows, stderr="", expected=True):
    raw = rows if isinstance(rows, str) else "\n".join(map(json.dumps, rows))
    events, facts = parse(host, raw, stderr, BRIEF)
    path = tmp_path / "trace.jsonl"
    path.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
    report = audit(path)
    assert report["ok"] is expected, (report, facts)
    return report["stats"], facts


@pytest.mark.parametrize("fixture", ["no-echo", "ask-user", "second-message", "no-echo-second-message",
                                     "permission-denied"])
def test_claude(tmp_path, fixture):
    raw = (TRACES / f"claude-{fixture}.jsonl").read_text(encoding="utf-8")
    stats, facts = check(tmp_path, "claude", raw, expected=fixture == "no-echo")
    if fixture == "no-echo":
        assert stats["tool_results"] == facts["tool_call_count"] == 2
        assert facts["tools_used"] == ["Bash", "Task"]


def test_claude_echo_usage_and_terminal(tmp_path):
    rows = [{"type": "user", "message": {"content": BRIEF}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
             "usage": {"input_tokens": 5, "output_tokens": 2, "cache_read_input_tokens": 1}}]
    _, facts = check(tmp_path, "claude", rows)
    assert facts["tokens"] == dict(input=5, output=2, cached_input=1, total=None, reasoning=None)
    check(tmp_path, "claude", rows + rows[-1:], expected=False)
    rows[0]["message"]["content"] = "wrong brief"
    check(tmp_path, "claude", rows, expected=False)


def test_dsh(tmp_path):
    reason = {"kind": "completed"}
    rows = [{"type": "session", "sessionId": "s"},
            {"type": "status", "phase": "turn_start"},
            {"type": "status", "phase": "step_start"},
            {"type": "tool_call", "tool": "bash", "callId": "x"},
            {"type": "tool_result", "callId": "x", "result": "x" * 4500, "status": "completed"},
            {"type": "status", "phase": "step_end", "usage": {"inputTokens": 2, "outputTokens": 1}},
            {"type": "status", "phase": "step_start"},
            {"type": "status", "phase": "step_end", "usage": {"inputTokens": 5, "outputTokens": 4}},
            {"type": "status", "phase": "turn_end", "reason": reason},
            {"type": "final", "sessionId": "s", "reason": reason, "text": "done"}]
    stats, facts = check(tmp_path, "dsh", rows)
    assert facts["model_turn_count"] == 2
    assert facts["tokens"]["input"] == 7 and facts["tokens"]["output"] == 5
    assert stats["tool_outputs_over_4kb"] == 1
    assert facts["tool_calls"] == [{"index": 1, "tool_name": "bash"}]
    check(tmp_path, "dsh", rows[:3] + [dict(rows[3], sessionId="other")] + rows[4:], expected=False)
    check(tmp_path, "dsh", rows[:-1] + rows[3:5] + rows[-1:], expected=False)
    del rows[5]["usage"]
    assert check(tmp_path, "dsh", rows)[1]["tokens"]["input"] is None
    check(tmp_path, "dsh", rows[:-1], expected=False)
    check(tmp_path, "dsh", rows[:4] + rows[5:], expected=False)
    check(tmp_path, "dsh", rows[:-1] + [dict(rows[-1], sessionId="t")], expected=False)
    rows[3]["tool"] = "ask_user_question"
    check(tmp_path, "dsh", rows, expected=False)


def test_opencode(tmp_path):
    rows = [{"type": "step_start", "part": {}},
            {"type": "tool_use", "part": {"tool": "read", "id": "a",
                                          "state": {"status": "completed", "output": "lens"}}},
            {"type": "step_finish", "part": {"reason": "tool-calls", "tokens": {"output": 1}}},
            {"type": "step_start", "part": {}},
            {"type": "text", "part": {"text": "done"}},
            {"type": "step_finish", "part": {"reason": "stop", "tokens": {"output": 7}}}]
    _, facts = check(tmp_path, "opencode", rows)
    assert facts["tokens"]["output"] == 8
    assert facts["raw_answer"] == "done"
    check(tmp_path, "opencode", rows[:3], expected=False)
    check(tmp_path, "opencode", rows, "permission requested: bash", expected=False)
    rows[1]["part"]["tool"] = "question"
    check(tmp_path, "opencode", rows, expected=False)


@pytest.mark.parametrize("host", ["dsh", "claude", "opencode"])
def test_invalid_or_unexpected_output(tmp_path, host):
    _, facts = check(tmp_path, host, 'broken\n[]\n{"type":"approval_request"}', expected=False)
    assert facts["trace_errors"]
