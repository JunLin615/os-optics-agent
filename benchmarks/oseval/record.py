"""os-optics-bench records of one scored workflow run.

A verifier result (``os-optics-agent.verify-result``, from ``verify.py`` or ``oseval.scorer``) already uses the bench
shapes for ``validator_results``, ``criterion_scores``, ``scores`` and ``failure_mode``. This module wraps it with the
facts of the run (who ran it, tokens, time, tools) into

- a bench **result record** (``benchmark/schema/result.schema.json``, ``result_schema_version`` 0.1.0), and
- a bench **run record** (``benchmark/run_schema/run_record_v0.1.schema.json``),

both validated in CI against copies of the bench schemas pinned in ``benchmarks/schema/bench/`` (see its
``PROVENANCE.json``). Unknown counts, usage and cost stay ``null``; they are never inferred as zero.

Contract gaps, kept explicit here rather than papered over:
- the bench ``protocol`` enum has no unattended-workflow protocol, so the result record says ``tool_assisted`` (the
  closest: tools, no case library) and the run record names the real protocol,
  ``benchmarks/protocols/unattended_workflow.v1.json``, with the SHA-256 of the brief as its scientific payload;
- a workflow case is a ``task.json`` plus a brief, not a bench case YAML (whose scoring needs validators registered in
  the bench), so ``selection.track`` is ``development``.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "benchmarks" / "protocols" / "unattended_workflow.v1.json"
BENCHMARK_VERSION = "os-optics-agent-c2/1"
BENCH_PROTOCOL = "tool_assisted"


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def protocol_identity() -> dict[str, str]:
    doc = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    return {"id": doc["protocol_id"], "version": doc["version"]}


def result_record(verdict: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """Bench result record. ``run`` holds the run facts: run_id, system {name, provider, model_id, model_version,
    scaffold_id}, tools_available, tools_used, tool_call_count, tokens {input, output, total, cached_input},
    provider_usage, cost, wall_time_seconds, retry_count, raw_answer, structured_answer."""
    system = run.get("system") or {}
    tokens = run.get("tokens") or {}
    return {
        "result_schema_version": "0.1.0",
        "run_id": str(run.get("run_id") or "unnamed-run"),
        "case_id": verdict["case_id"],
        "case_revision": verdict.get("case_revision"),
        "case_content_sha256": verdict["case_content_sha256"],
        "evaluator_version": verdict["evaluator_version"],
        "evaluator_fingerprint": verdict["evaluator_fingerprint"],
        "benchmark_version": BENCHMARK_VERSION,
        "system": {"name": str(system.get("name") or "unknown"), "provider": system.get("provider"),
                   "model_id": str(system.get("model_id") or "unknown"), "model_version": system.get("model_version"),
                   "scaffold_id": system.get("scaffold_id")},
        "protocol": BENCH_PROTOCOL,
        "case_library_access": {"available": False, "snapshot_id": None, "retrieved_document_ids": []},
        "tools_available": sorted(set(run.get("tools_available") or [])),
        "tools_used": sorted(set(run.get("tools_used") or [])),
        "tool_call_count": _count(run.get("tool_call_count")),
        "tokens": {k: _count(tokens.get(k)) for k in ("input", "output", "total", "cached_input")},
        "provider_usage": run.get("provider_usage"),
        "cost": run.get("cost"),
        "wall_time_seconds": run.get("wall_time_seconds"),
        "retry_count": _count(run.get("retry_count")) or 0,
        "raw_answer": run.get("raw_answer"),
        "structured_answer": run.get("structured_answer"),
        "validator_results": verdict["validator_results"],
        "judge_results": [],
        "criterion_scores": verdict["criterion_scores"],
        "scores": verdict["scores"],
        "failure_mode": verdict["failure_mode"],
    }


def run_record(verdict: dict[str, Any], run: dict[str, Any], brief: Path) -> dict[str, Any]:
    """Bench run record of the same run. ``run`` adds to the result-record facts: execution_class, agent_identity
    {provider, model_id, model_version, framework, scaffold_id, system_prompt_version, adapter_type},
    model_turn_count, tool_calls, runner_source_revision."""
    agent = run.get("agent_identity") or {}
    system = run.get("system") or {}
    tokens = run.get("tokens") or {}
    wall = run.get("wall_time_seconds")
    missing = ([] if _count(run.get("model_turn_count")) is not None else ["model_turn_count"]) + \
        ([] if isinstance(wall, (int, float)) and not isinstance(wall, bool) and wall >= 0 else ["wall_time_seconds"])
    if missing:  # the record schema needs them, and a made-up 0 would read as a measured value
        raise ValueError(f"the run facts lack {missing}")
    failed = verdict["failure_mode"] in ("agent_timeout", "agent_error", "no_answer")
    payload = hashlib.sha256(Path(brief).read_bytes()).hexdigest()
    return {
        "run_record_version": "0.1.0",
        "run_id": str(run.get("run_id") or "unnamed-run"),
        "execution_class": run.get("execution_class", "real"),
        "selection": {"case_id": verdict["case_id"], "case_revision": verdict.get("case_revision") or "",
                      "variant_id": verdict.get("variant"), "track": "development",
                      "case_content_sha256": verdict["case_content_sha256"]},
        "protocol": {**protocol_identity(), "scientific_payload_sha256": payload},
        "agent_identity": {"provider": str(agent.get("provider") or system.get("provider") or "unknown"),
                           "model_id": str(agent.get("model_id") or system.get("model_id") or "unknown"),
                           "model_version": agent.get("model_version", system.get("model_version")),
                           "framework": str(agent.get("framework") or "unknown"),
                           "scaffold_id": agent.get("scaffold_id", system.get("scaffold_id")),
                           "system_prompt_version": agent.get("system_prompt_version"),
                           "adapter_type": str(agent.get("adapter_type") or "unattended_workspace")},
        "status": "failed" if failed else "completed",
        "failure_class": verdict["failure_mode"] if failed else None,
        "attempt_count": 1,
        "retry_count": _count(run.get("retry_count")) or 0,
        "model_turn_count": _count(run.get("model_turn_count")),
        "protocol_compliance_verified": next((g["status"] == "pass" for g in verdict["validator_results"]
                                              if g["check_id"] == "zero_blocking_interactions"), False),
        "tool_observation_scope": "runner_mediated_only",
        "first_attempt_success": verdict["outcome"] == "PASS",
        "retrieval": None,
        "tool_calls": [c for c in run.get("tool_calls") or [] if isinstance(c, dict)],
        "usage": {**{k: _count(tokens.get(k)) for k in ("input", "output", "total", "cached_input")},
                  "reasoning": _count(tokens.get("reasoning"))},
        "cost": run.get("cost"),
        "wall_time_seconds": float(run["wall_time_seconds"]),
        "raw_response": run.get("raw_answer"),
        "parsed_answer": run.get("structured_answer"),
        "score_result": {k: verdict[k] for k in ("outcome", "failure_mode", "scores", "criterion_scores")},
        "runner_source_revision": run.get("runner_source_revision"),
    }
