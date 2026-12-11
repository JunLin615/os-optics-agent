"""Zero-interaction audit of one unattended session trace (release-level proof: zero post-submission human actions).

    python tools/audit_trace.py TRACE [--format auto|claude|normalized|dsh-session|dsh-events|bench-log]
                                [--brief BRIEF.md] [--events EVENTS.jsonl] [--run-meta META.json]

A run passes only when the submitted brief is the one human input and the session ended on its own in a terminal
state. A run fails when its trace shows any of: a clarification question to the user, an approval or permission
prompt (granted, denied or left waiting), an option selection, a plan review, a manual resume or a second human
message, a permission widening, a kill at the harness timeout, or no terminal event.

Formats (auto-detected from the first records):
- ``claude``: Claude Code ``claude -p --output-format stream-json --verbose`` (C1 ``scan_trace``).
- ``normalized``: ``{"type": "user_message" | "assistant_message" | "tool_call" | ... }`` lines (C1 ``scan_trace``).
- ``dsh-session``: the DSH persisted session trace, records ``{"type", "seq", "data"}`` with ``session`` first. The
  checks are those of os-optics-harness ``dsh/test/support/interaction-audit.mjs`` (``auditZeroIntervention``),
  ported rule for rule, plus a failure on any call of an interactive tool (``ask_user_question``,
  ``exit_plan_mode``). ``--events`` adds the ``dsh --json`` stdout events (tool calls, ``final``);
  ``--run-meta`` adds the process facts ``{"timed_out": bool, "signal": str|null}``; ``--brief`` checks that the one
  user message is the submitted brief.
- ``dsh-events``: only the ``dsh --json`` stdout events (``session``, ``tool_call``, ``tool_result``, ``final``).
- ``bench-log``: an os-optics-bench runner log (``logs/<selection>.jsonl``: ``adapter_event``, ``adapter_turn``,
  ``adapter_failure``, ``tool_call``).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

BLOCKING_TOOLS = {"AskUserQuestion", "ExitPlanMode", "EnterPlanMode"}
BLOCKING_EVENTS = {"question", "permission_request", "approval_request", "plan_review", "form", "option_selection",
                   "manual_launch", "resume_request", "confirmation"}
INTERACTIVE_TOOLS = {"ask_user_question", "exit_plan_mode"}
INTERACTIVE_NAME = re.compile(r"ask_?user|user_?input|question|clarif|approv|elicit|confirm|plan_?review|option_?select",
                              re.IGNORECASE)
FORMATS = ("claude", "normalized", "dsh-session", "dsh-events", "bench-log")


def read_jsonl(path: Path) -> list[tuple[int, dict[str, Any]]]:
    records = []
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            records.append((n, event))
    return records


def detect(records: list[tuple[int, dict[str, Any]]]) -> str | None:
    head = [event for _, event in records[:20]]
    if any("seq" in event and isinstance(event.get("data"), dict) for event in head):
        return "dsh-session"
    for event in head:
        kind = event.get("type")
        if "kind" in event and ("event" in event or "response_type" in event or "failure_class" in event
                                or "record" in event):
            return "bench-log"
        if kind in ("system", "user", "assistant", "result"):
            return "claude"
        if kind == "session" or kind == "final" or (kind in ("tool_call", "tool_result") and "callId" in event):
            return "dsh-events"
        if kind == "user_message" or kind in BLOCKING_EVENTS or kind in ("assistant_message", "tool_call", "tool_result",
                                                                           "permission_denied"):
            return "normalized"
    return None


# ----------------------------------------------------------------------------------------------- C1 formats
def scan_trace(path: Path) -> dict[str, Any]:
    """Count human messages beyond the brief and blocking interactions in a session trace.

    Two formats, line by line:
    - Claude Code ``claude -p --output-format stream-json --verbose`` records (type system/user/assistant/result).
      Headless runs do not echo the prompt; with ``--replay-user-messages`` the brief is the user text before the
      first assistant record. Any other user text without ``parent_tool_use_id`` is a human message beyond the brief
      (records with ``parent_tool_use_id`` belong to subagents).
    - Normalized events for other hosts, ``{"type": ...}`` per line: ``user_message`` (the first one is the brief),
      ``assistant_message``, ``tool_call`` (``name``), ``tool_result`` (``bytes`` or ``content``),
      ``permission_denied``, the terminal ``final`` (``{"type": "final", "is_error": false}``: the session ended on its
      own), and the blocking kinds ``question``, ``permission_request``, ``approval_request``,
      ``plan_review``, ``form``, ``option_selection``, ``manual_launch``, ``resume_request``, ``confirmation``.
    """
    fmt, brief, extra, blocking, denials, assistant_seen = None, 0, 0, [], 0, False
    tool_bytes: list[int] = []
    results: list[dict[str, Any]] = []

    def tool_output(size: int) -> None:
        tool_bytes.append(size)

    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind in ("system", "user", "assistant", "result") and fmt != "normalized":
            fmt = "claude"
            if kind == "user":
                if event.get("isSynthetic") or event.get("isMeta"):
                    continue  # written by the host (a reminder, a hook note), not typed by a person
                content = (event.get("message") or {}).get("content")
                blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_result":
                        tool_output(len(json.dumps(block.get("content"), ensure_ascii=False).encode("utf-8")))
                    elif block.get("type") == "text" and (block.get("text") or "").strip() \
                            and not event.get("parent_tool_use_id"):
                        if assistant_seen or brief:
                            extra += 1
                        else:
                            brief += 1
            elif kind == "assistant":
                assistant_seen = True
                for block in (event.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in BLOCKING_TOOLS:
                        blocking.append({"line": n, "kind": block["name"]})
            elif kind == "result":
                denials += len(event.get("permission_denials") or [])
                results.append({"line": n, "subtype": event.get("subtype"), "is_error": bool(event.get("is_error"))})
            continue
        fmt = fmt or "normalized"
        if kind == "user_message":
            if brief:
                extra += 1
            else:
                brief += 1
        elif kind == "tool_call" and event.get("name") in BLOCKING_TOOLS:
            blocking.append({"line": n, "kind": event["name"]})
        elif kind == "tool_result":
            tool_output(int(event.get("bytes") or len(json.dumps(event.get("content"), ensure_ascii=False).encode("utf-8"))))
        elif kind in BLOCKING_EVENTS:
            blocking.append({"line": n, "kind": kind})
        elif kind == "permission_denied":
            denials += 1
        elif kind == "final":
            results.append({"line": n, "subtype": event.get("subtype", "success"), "is_error": bool(event.get("is_error"))})
    return {"format": fmt, "brief_messages": brief, "extra_human_messages": extra, "blocking": blocking[:20],
            "blocking_count": len(blocking), "permission_denials": denials, "tool_results": len(tool_bytes),
            "tool_output_bytes": sum(tool_bytes), "max_tool_output_bytes": max(tool_bytes, default=0),
            "tool_outputs_over_4kb": sum(1 for b in tool_bytes if b > 4096), "terminal_records": results[:5]}


def audit_scan(path: Path, run_meta: dict[str, Any] | None = None) -> tuple[list[str], dict[str, Any]]:
    """The C1 gate on a Claude Code or normalized trace, as violations. The session must end on its own: exactly one
    terminal record (``result`` / ``final``) that is not an error (``is_error`` false, subtype ``success``), and the
    process facts in ``run_meta`` (``timed_out``, ``signal``) must not say it was killed."""
    stats = scan_trace(path)
    bad = []
    run_meta = run_meta or {}
    ends = stats["terminal_records"]
    if stats["format"] is not None:
        if len(ends) != 1:
            bad.append(f"{len(ends)} terminal records; the session must end once, on its own")
        elif ends[0]["is_error"] or ends[0]["subtype"] != "success":
            bad.append(f"the session ended in {ends[0]['subtype']}{' (error)' if ends[0]['is_error'] else ''}")
    if run_meta.get("timed_out") or run_meta.get("timedOut"):
        bad.append("the run did not end on its own (killed at the harness timeout)")
    if run_meta.get("signal"):
        bad.append(f"the run ended by signal {run_meta['signal']}")
    if stats["format"] is None:
        bad.append("the trace holds no recognizable events")
    if stats["extra_human_messages"]:
        bad.append(f"{stats['extra_human_messages']} human messages after the brief")
    if stats["format"] == "normalized" and stats["brief_messages"] != 1:
        bad.append("the normalized trace does not start from the brief (no user_message)")
    if stats["blocking_count"]:
        bad.append(f"{stats['blocking_count']} blocking interactions: {stats['blocking'][:3]}")
    if stats["permission_denials"]:
        bad.append(f"{stats['permission_denials']} permission denials")
    return bad, stats


# ----------------------------------------------------------------------------------------------- DSH
def dsh_text(record: dict[str, Any]) -> str:
    content = (record.get("data") or {}).get("content") or []
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def audit_dsh_events(events: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any]]:
    violations = []
    calls = [e for e in events if e.get("type") == "tool_call"]
    interactive = [e for e in calls if e.get("tool") in INTERACTIVE_TOOLS]
    for e in interactive:
        violations.append(f"interactive tool {e.get('tool')} called (call {e.get('callId')})")
    final = any(e.get("type") == "final" for e in events)
    return violations, {"tool_calls": len(calls), "interactive_tool_calls": len(interactive), "final": final}


def audit_dsh_session(trace: list[dict[str, Any]], *, brief: str | None = None, events: list[dict[str, Any]] | None = None,
                      run_meta: dict[str, Any] | None = None) -> tuple[list[str], dict[str, Any]]:
    """``auditZeroIntervention`` of os-optics-harness, rule for rule (see the module docstring)."""
    violations: list[str] = []
    run_meta = run_meta or {}
    records = trace[1:]
    first_turn = next((r for r in records if r.get("type") == "turn/start"), None)
    first_turn_seq = first_turn.get("seq", float("inf")) if first_turn else float("inf")

    if not trace or trace[0].get("type") != "session":
        violations.append("no persisted session trace")
    if run_meta.get("timed_out") or run_meta.get("timedOut"):
        violations.append("the run did not end on its own (killed at the harness timeout)")
    if run_meta.get("signal"):
        violations.append(f"the run ended by signal {run_meta['signal']}")

    def source(r: dict[str, Any]) -> Any:
        return ((r.get("data") or {}).get("source") or {}).get("kind")

    users = [r for r in records if r.get("type") == "user/message" and source(r) == "user"]
    if len(users) != 1:
        violations.append(f"expected exactly 1 user-sourced message, found {len(users)}")
    elif brief is None:
        violations.append("no submitted brief to compare the user-sourced message with (--brief)")
    elif dsh_text(users[0]).rstrip() != brief.rstrip():
        violations.append("the only user-sourced message is not the submitted brief")
    inbox = [m for r in records if r.get("type") == "agent/inbox/spliced"
             for m in ((r.get("data") or {}).get("inserted") or []) if ((m or {}).get("source") or {}).get("kind") == "user"]
    if len(inbox) > 1:
        violations.append(f"{len(inbox)} user messages were queued into the agent inbox")

    for r in records:
        kind, data, seq = r.get("type"), r.get("data") or {}, r.get("seq")
        src = source(r)
        if kind == "user/message" and src and src != "user" and re.search(r"question|reply|approval|answer", str(src)):
            violations.append(f"user/message with source {src} at seq {seq}")
        if kind == "plan/mode" and data.get("active"):
            violations.append(f"plan mode became active at seq {seq}")
        if kind == "goal/change" and re.search(r"paus|block|wait", json.dumps(data), re.IGNORECASE):
            violations.append(f"goal entered a waiting state at seq {seq}")
        if kind == "session/end-seed":
            violations.append(f"manual resume (session/end-seed) at seq {seq}")
        if kind == "request/header" and data.get("reason") == "resume":
            violations.append(f"request resumed at seq {seq}")
        if kind == "turn/end" and (data.get("reason") or {}).get("kind") not in ("completed", "error", "max-tokens"):
            violations.append(f"turn ended as {(data.get('reason') or {}).get('kind')} at seq {seq}")
        if kind in ("permission/preset", "sandbox/mode", "approval/policy") and (seq if seq is not None else -1) > first_turn_seq:
            violations.append(f"{kind} changed during the run at seq {seq}: {json.dumps(data, sort_keys=True)}")
        if kind == "sandbox/mode" and data.get("mode") == "danger-full-access":
            violations.append("the sandbox ran in danger-full-access")
        if kind == "approval/policy" and data.get("policy") != "never":
            violations.append(f"approval policy {data.get('policy')} would route requests to an answerer")

    decided = {(r.get("data") or {}).get("id"): r for r in records if r.get("type") == "approval/decided"}
    for asked in (r for r in records if r.get("type") == "approval/asked"):
        aid = (asked.get("data") or {}).get("id")
        d = decided.get(aid)
        if d is None:
            violations.append(f"approval {aid} was never decided (waiting state)")
        elif (d.get("data") or {}).get("outcome") != "rejected":
            violations.append(f"approval {aid} decided {(d.get('data') or {}).get('outcome')}, not rejected without asking")

    starts = sum(1 for r in records if r.get("type") == "turn/start")
    ends = sum(1 for r in records if r.get("type") == "turn/end")
    if starts != 1 or ends != 1:
        violations.append(f"expected one turn from one brief, found {starts} started and {ends} ended")

    stats: dict[str, Any] = {"records": len(trace), "user_messages": len(users), "turns": starts}
    if events is not None:
        found, event_stats = audit_dsh_events(events)
        violations += found
        stats.update(event_stats)
        final = event_stats["final"]
    else:
        final = run_meta.get("final") is True  # the harness requires the final event; nothing shown is not final
        stats["final"] = None
    if not final:
        violations.append("no final event: the run did not report a terminal outcome")
    return violations, stats


# ----------------------------------------------------------------------------------------------- bench runner log
def audit_bench_log(records: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any]]:
    """An os-optics-bench runner log: one submission, terminal final answer, no interactive tool or approval."""
    violations = []
    turns = [r for r in records if r.get("kind") == "adapter_turn"]
    finals = [r for r in turns if r.get("response_type") == "final"]
    for r in records:
        if r.get("kind") == "tool_call":
            name = str((r.get("record") or {}).get("tool_name") or "")
            if INTERACTIVE_NAME.search(name):
                violations.append(f"interactive tool {name} called")
        if r.get("kind") == "adapter_event":
            event = r.get("event") or {}
            item = event.get("item") or {}
            for label in (str(event.get("type") or ""), str(item.get("type") or "")):
                if INTERACTIVE_NAME.search(label):
                    violations.append(f"adapter event {label} asks for a human")
    for r in turns:
        if r.get("response_type") not in ("final", "tool_call"):
            violations.append(f"turn {r.get('turn')} answered {r.get('response_type')}")
    failures = [r for r in records if r.get("kind") == "adapter_failure"]
    if not finals:
        violations.append("no final answer: the run did not reach a terminal outcome"
                          + (f" ({failures[-1].get('failure_class')})" if failures else ""))
    return violations, {"turns": len(turns), "final_answers": len(finals), "adapter_failures": len(failures)}


def process_facts(run_meta: dict[str, Any] | None) -> list[str]:
    run_meta = run_meta or {}
    out = []
    if run_meta.get("timed_out") or run_meta.get("timedOut"):
        out.append("the run did not end on its own (killed at the harness timeout)")
    if run_meta.get("signal"):
        out.append(f"the run ended by signal {run_meta['signal']}")
    return out


# ----------------------------------------------------------------------------------------------- entry
def audit(path: Path, *, fmt: str = "auto", brief: str | None = None, events: Path | None = None,
          run_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Audit one trace. Returns ``{"format", "ok", "violations", "stats"}``; ``ok`` is False on any violation."""
    path = Path(path)
    numbered = read_jsonl(path)
    fmt = detect(numbered) if fmt == "auto" else fmt
    records = [e for _, e in numbered]
    if fmt in ("claude", "normalized"):
        violations, stats = audit_scan(path, run_meta)
    elif fmt == "dsh-session":
        extra = [e for _, e in read_jsonl(events)] if events else None
        violations, stats = audit_dsh_session(records, brief=brief, events=extra, run_meta=run_meta)
    elif fmt == "dsh-events":
        violations, stats = audit_dsh_events(records)
        if not stats["final"]:
            violations.append("no final event: the run did not report a terminal outcome")
        violations += process_facts(run_meta)
    elif fmt == "bench-log":
        violations, stats = audit_bench_log(records)
        violations += process_facts(run_meta)
    else:
        violations, stats, fmt = ["the trace holds no recognizable events"], {}, None
    return {"format": fmt, "ok": not violations, "violations": violations, "stats": stats}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--format", default="auto", choices=("auto",) + FORMATS)
    parser.add_argument("--brief", type=Path, help="the submitted brief, compared with the one user message (DSH)")
    parser.add_argument("--events", type=Path, help="dsh --json stdout events of the same run")
    parser.add_argument("--run-meta", type=Path, help='process facts: {"timed_out": bool, "signal": str|null}')
    args = parser.parse_args(argv)
    if not args.trace.is_file():
        print(json.dumps({"ok": False, "error": f"{args.trace} is not a file"}))
        return 4
    brief = args.brief.read_text(encoding="utf-8") if args.brief else None
    meta = json.loads(args.run_meta.read_text(encoding="utf-8")) if args.run_meta else None
    result = audit(args.trace, fmt=args.format, brief=brief, events=args.events, run_meta=meta)
    print(json.dumps(result, separators=(",", ":"), default=str))
    return 0 if result["ok"] else 1
