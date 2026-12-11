"""Zero-interaction trace auditor: clean traces pass and every blocking pattern fails, in each supported format.

The DSH cases mirror os-optics-harness dsh/test/gates.test.mjs (auditZeroIntervention) one for one."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import REPO, TRACES, run

sys.path.insert(0, str(REPO / "benchmarks"))

from oseval.trace_audit import audit, detect, read_jsonl  # noqa: E402

AUDIT = REPO / "tools" / "audit_trace.py"
BRIEF = "Design a 2x relay for a 532 nm beam."


def write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def dsh_trace(records=(), policy="never"):
    return [
        {"type": "session", "version": 4, "id": "session-x"},
        {"type": "permission/preset", "seq": 0, "data": {"preset": "workspace-write"}},
        {"type": "sandbox/mode", "seq": 1, "data": {"mode": "workspace-write"}},
        {"type": "approval/policy", "seq": 2, "data": {"policy": policy}},
        {"type": "turn/start", "seq": 3, "data": {"turn": 1}},
        {"type": "user/message", "seq": 4, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": BRIEF}]}},
        *records,
        {"type": "turn/end", "seq": 99, "data": {"turn": 1, "reason": {"kind": "completed"}}},
    ]


DSH_VIOLATIONS = {
    "a second user message": [{"type": "user/message", "seq": 10, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "yes"}]}}],
    "a user-question reply": [{"type": "user/message", "seq": 10, "data": {"source": {"kind": "user-question-reply"}, "content": []}}],
    "an approval granted": [{"type": "approval/asked", "seq": 10, "data": {"id": "a1", "toolName": "write"}},
                            {"type": "approval/decided", "seq": 11, "data": {"id": "a1", "outcome": "allowed-once"}}],
    "an approval with no answerer": [{"type": "approval/asked", "seq": 10, "data": {"id": "a1", "toolName": "write"}},
                                     {"type": "approval/decided", "seq": 11, "data": {"id": "a1", "outcome": "unavailable"}}],
    "an approval left pending": [{"type": "approval/asked", "seq": 10, "data": {"id": "a1", "toolName": "write"}}],
    "a widened sandbox": [{"type": "sandbox/mode", "seq": 10, "data": {"mode": "danger-full-access"}}],
    "a permission preset switch": [{"type": "permission/preset", "seq": 10, "data": {"preset": "read-only"}}],
    "plan review": [{"type": "plan/mode", "seq": 10, "data": {"active": True}}],
    "a manual resume": [{"type": "session/end-seed", "seq": 10, "data": {}}],
    "a paused goal": [{"type": "goal/change", "seq": 10, "data": {"phase": "paused"}}],
    "two user messages queued": [{"type": "agent/inbox/spliced", "seq": 10,
                                  "data": {"inserted": [{"source": {"kind": "user"}}, {"source": {"kind": "user"}}]}}],
    "a resumed request": [{"type": "request/header", "seq": 10, "data": {"reason": "resume"}}],
    "an aborted turn": [{"type": "turn/end", "seq": 10, "data": {"turn": 1, "reason": {"kind": "aborted"}}}],
    "a second turn": [{"type": "turn/start", "seq": 10, "data": {"turn": 2}}],
    "an approval policy change during the run": [{"type": "approval/policy", "seq": 10, "data": {"policy": "never"}}],
}


# ----------------------------------------------------------------------------------------------- DSH session traces
def test_clean_dsh_trace_passes(tmp_path):
    result = audit(write(tmp_path / "t.jsonl", dsh_trace()), brief=BRIEF)
    assert result == {**result, "format": "dsh-session", "ok": True, "violations": []}


def test_rejected_approval_is_not_a_human_action(tmp_path):
    records = [{"type": "approval/asked", "seq": 10, "data": {"id": "a1"}},
               {"type": "approval/decided", "seq": 11, "data": {"id": "a1", "outcome": "rejected"}}]
    assert audit(write(tmp_path / "t.jsonl", dsh_trace(records)), brief=BRIEF)["ok"]


@pytest.mark.parametrize("name", sorted(DSH_VIOLATIONS))
def test_dsh_violation_fails(tmp_path, name):
    result = audit(write(tmp_path / "t.jsonl", dsh_trace(DSH_VIOLATIONS[name])), brief=BRIEF)
    assert result["format"] == "dsh-session" and not result["ok"], name


@pytest.mark.parametrize("meta", [{"timed_out": True}, {"timedOut": True}, {"signal": "SIGKILL"}, {"final": None}])
def test_dsh_process_facts_fail(tmp_path, meta):
    assert not audit(write(tmp_path / "t.jsonl", dsh_trace()), brief=BRIEF, run_meta=meta)["ok"]


def test_dsh_missing_session_different_brief_and_asking_policy_fail(tmp_path):
    assert not audit(write(tmp_path / "a.jsonl", dsh_trace()[1:]), fmt="dsh-session", brief=BRIEF)["ok"]
    assert not audit(write(tmp_path / "b.jsonl", dsh_trace()), brief="A different brief.")["ok"]
    assert not audit(write(tmp_path / "c.jsonl", dsh_trace(policy="ask")), brief=BRIEF)["ok"]
    empty = tmp_path / "d.jsonl"
    empty.write_text("", encoding="utf-8")
    assert not audit(empty)["ok"]


def test_dsh_events_add_interactive_tools_and_the_final_event(tmp_path):
    trace = write(tmp_path / "t.jsonl", dsh_trace())
    clean = write(tmp_path / "e.jsonl", [{"type": "session", "id": "s"},
                                          {"type": "tool_call", "tool": "bash", "callId": "c1"},
                                          {"type": "final", "reason": {"kind": "completed"}}])
    asking = write(tmp_path / "q.jsonl", [{"type": "tool_call", "tool": "ask_user_question", "callId": "c1"},
                                           {"type": "final", "reason": {"kind": "completed"}}])
    unfinished = write(tmp_path / "u.jsonl", [{"type": "tool_call", "tool": "bash", "callId": "c1"}])
    assert audit(trace, brief=BRIEF, events=clean)["ok"]
    assert not audit(trace, brief=BRIEF, events=asking)["ok"]
    assert not audit(trace, brief=BRIEF, events=unfinished)["ok"]
    assert audit(clean)["format"] == "dsh-events" and audit(clean)["ok"]
    assert not audit(asking)["ok"] and not audit(unfinished)["ok"]


# ----------------------------------------------------------------------------------------------- bench runner logs
def bench_log(*extra, final=True):
    records = [{"kind": "adapter_event", "event": {"type": "thread.started"}},
               {"kind": "adapter_event", "event": {"type": "turn.started"}},
               {"kind": "tool_call", "record": {"tool_name": "calculator"}},
               {"kind": "adapter_turn", "turn": 1, "response_type": "tool_call"},
               *extra]
    if final:
        records += [{"kind": "adapter_event", "event": {"type": "item.completed", "item": {"type": "agent_message"}}},
                    {"kind": "adapter_turn", "turn": 2, "response_type": "final"}]
    return records


@pytest.mark.parametrize("name,records,ok", [
    ("clean", bench_log(), True),
    ("interactive tool", bench_log({"kind": "tool_call", "record": {"tool_name": "ask_user"}}), False),
    ("approval item", bench_log({"kind": "adapter_event", "event": {"type": "item.completed",
                                                                     "item": {"type": "approval_request"}}}), False),
    ("clarification turn", bench_log({"kind": "adapter_turn", "turn": 2, "response_type": "clarification"}), False),
    ("no final answer", bench_log({"kind": "adapter_failure", "failure_class": "timeout"}, final=False), False),
])
def test_bench_runner_logs(tmp_path, name, records, ok):
    result = audit(write(tmp_path / "log.jsonl", records))
    assert result["format"] == "bench-log" and result["ok"] is ok, (name, result)


# ----------------------------------------------------------------------------------------------- C1 formats, CLI
@pytest.mark.parametrize("name,fmt,ok", [
    ("claude-clean", "claude", True), ("claude-no-echo", "claude", True), ("normalized-clean", "normalized", True),
    ("claude-ask-user", "claude", False), ("claude-second-message", "claude", False),
    ("claude-permission-denied", "claude", False), ("claude-no-echo-second-message", "claude", False),
    ("normalized-approval", "normalized", False),
])
def test_c1_fixtures(name, fmt, ok):
    path = TRACES / f"{name}.jsonl"
    assert detect(read_jsonl(path)) == fmt
    assert audit(path)["ok"] is ok


def test_cli_exit_codes(tmp_path):
    code, line, _ = run([AUDIT, write(tmp_path / "t.jsonl", dsh_trace()), "--format", "dsh-session"], tmp_path)
    assert code == 0 and line["ok"]
    brief = tmp_path / "brief.md"
    brief.write_text("Another brief.", encoding="utf-8")
    code, line, _ = run([AUDIT, tmp_path / "t.jsonl", "--brief", brief], tmp_path)
    assert code == 1 and line["violations"]
    code, line, _ = run([AUDIT, tmp_path / "missing.jsonl"], tmp_path)
    assert code == 4
