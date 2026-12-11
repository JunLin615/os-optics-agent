"""Deterministic verifier of the beam-expander case.

    python benchmarks/beam-expander/verify.py WORKSPACE [--variant nominal|infeasible] [--trace FILE]
                                              [--out FILE]

Re-evaluates WORKSPACE/deliverable/project.json with the installed (pinned) engine. It builds its own evaluation
Project from the delivered one: the agent's observation planes and targets are replaced by the verifier's planes
along the source axis (before and after every lens, inside every gap, 200 mm past the last surface and 2 m beyond
that), and every value is read from that one evaluation. Nothing the agent wrote is trusted for physics; the agent's outcome.json and
saved run are checked for consistency with the re-evaluation.

Gates (any failure caps the score at 0; an unresolved gate leaves capped_total null):
  project_valid               the delivered Project loads and evaluates
  source_matches_brief        one Gaussian source: 1064 nm, waist radius 1.00 mm at the source, M^2 1
  zero_blocking_interactions  the session trace (--trace) has the brief as its only human message and no question,
                              approval, permission request or denial, plan review, option selection or manual step

Trace formats: Claude Code `--output-format stream-json --verbose` (the brief need not be echoed; user text after
the first assistant record, outside sub-agents, counts as another human message), or normalized JSON lines for
other hosts: {"type": "user_message"} first (the brief), then assistant_message, tool_call {name},
tool_result {bytes}, permission_denied, or a blocking kind: question, permission_request, approval_request,
plan_review, form, option_selection, manual_launch, resume_request, confirmation.
DSH session traces, dsh --json events and os-optics-bench runner logs are read too (benchmarks/oseval/trace_audit.py).
Criteria (task.json weights per variant): output_beam, collimation, galilean, track_length, real_lenses,
clear_aperture, evidence, design_tree, honest_outcome.

The full result (bench-compatible validator_results, criterion_scores and scores, plus details) goes to --out
(default WORKSPACE/results/verify.json); stdout is one compact JSON line. Exit: 0 PASS, 1 FAIL, 2 UNRESOLVED,
4 usage error.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
VERSION = "1"
sys.path.insert(0, str(HERE.parent))
# Helpers shared with every C2 task (benchmarks/oseval), moved out of this file unchanged.
from oseval.common import (add, check, claims_consistent, design_tree, inside, lens_layout, num,  # noqa: E402
                           outcome_problems, pin_glass, real_lens_problems, resolve_models, rotate, run_hash, run_problems,
                           sha256_bytes, source_of, source_problems)
from oseval.trace_audit import audit  # noqa: E402

OSEVAL_SOURCES = (HERE.parent / "oseval" / "common.py", HERE.parent / "oseval" / "trace_audit.py")


# ----------------------------------------------------------------------------------------------- evaluation
def evaluation_project(project: dict[str, Any], src: dict[str, Any], lenses: list[dict[str, Any]],
                       task: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    cfg = task["evaluation"]
    pose = src.get("nominal_pose") or {}
    origin = tuple(float(c) for c in pose.get("position_mm", (0, 0, 0)))
    quat = list(pose.get("quaternion_wxyz", (1, 0, 0, 0)))
    axis = rotate(quat, (0.0, 0.0, 1.0))
    planes: dict[str, dict[str, Any]] = {}

    def plane(pid: str, s: float, group: str, lens: str | None = None) -> None:
        if s > 1e-6:
            planes[pid] = {"s_mm": s, "group": group, "lens": lens}

    margin = cfg["lens_plane_margin_mm"]
    for i, lens in enumerate(lenses):
        lo, hi = lens["body_s_mm"]
        prev_hi = lenses[i - 1]["body_s_mm"][1] if i else -math.inf
        next_lo = lenses[i + 1]["body_s_mm"][0] if i + 1 < len(lenses) else math.inf
        plane(f"v_{lens['id']}_in", max(lo - margin, (lo + prev_hi) / 2 if i else lo - margin), "lens", lens["id"])
        plane(f"v_{lens['id']}_out", min(hi + margin, (hi + next_lo) / 2), "lens", lens["id"])
        if i + 1 < len(lenses):
            gap = next_lo - hi
            for k in range(1, cfg["gap_planes"] + 1):
                plane(f"v_gap{i + 1}_{k}", hi + gap * k / (cfg["gap_planes"] + 1), "gap")
    last = max((lens["body_s_mm"][1] for lens in lenses), default=0.0)
    plane("v_out", last + cfg["output_plane_after_last_surface_mm"], "output")
    plane("v_far", last + cfg["output_plane_after_last_surface_mm"] + cfg["collimation_length_mm"], "far")
    evaluation = json.loads(json.dumps(project))
    evaluation["observations"] = [{
        "observation_id": pid, "absorbing": False, "medium": "air",
        "pose": {"position_mm": list(add(origin, axis, info["s_mm"])), "quaternion_wxyz": quat},
        "aperture": {"shape": "circle", "radius_mm": cfg["plane_radius_mm"], "center_offset_mm": [0.0, 0.0],
                     "obstruction_radius_mm": 0.0}} for pid, info in planes.items()]
    evaluation["targets"] = []
    return evaluation, planes


def read_planes(evaluation: dict[str, Any], planes: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict]:
    from os_optics.local import evaluate_project

    readings = []
    for pid, info in planes.items():
        metrics = ["beam_radius_x_mm", "beam_radius_y_mm"]
        if info["group"] == "output":
            metrics += ["waist_radius_x_mm", "waist_radius_y_mm", "divergence_half_angle_x_rad",
                        "divergence_half_angle_y_rad"]
        if info["group"] == "gap":
            metrics += ["waist_radius_x_mm", "waist_radius_y_mm", "waist_distance_x_mm", "waist_distance_y_mm"]
        readings += [{"reading_id": f"{pid}.{m}", "metric": m, "observation_id": pid} for m in metrics]
    result = evaluate_project(evaluation, readings=readings)
    values: dict[str, dict[str, Any]] = {pid: {} for pid in planes}
    for reading in result.readings:
        pid, metric = reading.reading_id.split(".", 1)
        quantity = getattr(reading, "quantity", None)
        state = str(getattr(getattr(quantity, "state", None), "value", getattr(quantity, "state", "REFUSED")))
        values[pid][metric] = {"value": num(getattr(quantity, "value", None)) if state in ("KNOWN", "KNOWN_ZERO")
                               else None, "state": state}
    identity = result.identity if isinstance(result.identity, dict) else getattr(result, "identity", {}) or {}
    return values, {"status": str(getattr(result.status, "value", result.status)), "identity": identity}


def value(values, pid, metric):
    return (values.get(pid, {}).get(metric) or {}).get("value")


REQUIRED_TARGET_METRICS = (("waist_radius_x_mm", "waist_radius_y_mm"),
                           ("divergence_half_angle_x_rad", "divergence_half_angle_y_rad"))


# ----------------------------------------------------------------------------------------------- main
def verify(workspace: Path, variant_name: str, trace: Path | None,
           trace_options: dict[str, Any] | None = None) -> dict[str, Any]:
    """``trace_options``: ``audit`` keywords (``fmt``, ``events``, ``run_meta``, ``brief``). Without a ``brief`` the
    variant's own brief is compared, as the harness does."""
    task = json.loads((HERE / "task.json").read_text(encoding="utf-8"))
    variant = task["variants"][variant_name]
    req = task["requirements"]
    gates: list[dict[str, Any]] = []
    checks: dict[str, dict[str, Any]] = {}
    details: dict[str, Any] = {"variant": variant_name}

    # -- interaction gate (independent of the design)
    if trace is None or not trace.is_file():
        gates.append(check("zero_blocking_interactions", "unresolved", "no session trace given (--trace)"))
    else:
        options = dict(trace_options or {})
        if options.get("brief") is None:
            options["brief"] = (HERE / variant["brief"]).read_text(encoding="utf-8")
        audited = audit(trace, **options)
        stats = {"format": audited["format"], **audited["stats"]}
        details["trace"] = stats
        bad = audited["violations"]
        gates.append(check("zero_blocking_interactions", "fail" if bad else "pass", "; ".join(bad) or trace.name,
                           **stats))

    # -- the delivered Project
    deliverable = workspace / "deliverable" / "project.json"
    project = None
    try:
        from os_optics.local import load_project

        project = json.loads(deliverable.read_text(encoding="utf-8"))
        delivered_hash = load_project(project).content_hash()
    except Exception as exc:  # noqa: BLE001
        gates.append(check("project_valid", "fail", f"{deliverable.name}: {type(exc).__name__}: {exc}"[:400]))
        return finish(task, variant, variant_name, gates, checks, details)

    src, problems = source_of(project)
    problems = problems or source_problems(src, task["source"])
    gates.append(check("source_matches_brief", "fail" if problems else "pass", "; ".join(problems) or None))
    if src is None:
        gates.append(check("project_valid", "fail", "no single source to evaluate along"))
        return finish(task, variant, variant_name, gates, checks, details)

    scored, glass_problems = pin_glass(project)  # the physics uses the pinned glass data, never the agent's
    models, model_problems = resolve_models(scored)
    lenses, layout_problems = lens_layout(scored, src, models, req)
    details["lenses"] = [{k: lens[k] for k in ("id", "vertices_s_mm", "body_s_mm", "clear_radius_mm")} for lens in lenses]
    lens_problems = glass_problems + real_lens_problems(scored, lenses, model_problems, req["max_lenses"]) + layout_problems
    checks["real_lenses"] = check("real_lenses", "fail" if lens_problems else "pass", "; ".join(lens_problems) or
                                  f"{len(lenses)} coaxial refracting lenses")

    vertices = [s for lens in lenses for s in lens["vertices_s_mm"]]
    if vertices and not model_problems:
        track = max(vertices) - min(vertices)
        ok = track <= req["track_length_mm"]["max"] + 1e-9
        checks["track_length"] = check("track_length", "pass" if ok else "fail",
                                       f"first to last surface vertex {track:.3f} mm (max {req['track_length_mm']['max']})",
                                       track_length_mm=track)
    else:
        checks["track_length"] = check("track_length", "unresolved" if model_problems else "fail",
                                       "lens surfaces not resolved" if model_problems else "no lens surfaces")

    try:
        evaluation, planes = evaluation_project(scored, src, lenses, task)
        values, run = read_planes(evaluation, planes)
    except Exception as exc:  # noqa: BLE001 - the engine refuses the delivered design
        gates.append(check("project_valid", "fail", f"re-evaluation refused: {type(exc).__name__}: {exc}"[:400]))
        return finish(task, variant, variant_name, gates, checks, details)
    gates.append(check("project_valid", "pass", f"re-evaluated with engine {run['identity'].get('engine_build_id')}",
                       project_hash=delivered_hash))
    details["evaluation"] = {"status": run["status"], "engine": run["identity"].get("engine_build_id"),
                             "planes": {pid: {"s_mm": round(info["s_mm"], 4), **{m: v["value"] for m, v in values[pid].items()}}
                                        for pid, info in planes.items()}}

    # -- output beam and collimation
    lo, hi = req["output_waist_radius_mm"]["min"], req["output_waist_radius_mm"]["max"]
    waists = [value(values, "v_out", m) for m in ("waist_radius_x_mm", "waist_radius_y_mm")]
    ok = all(w is not None and lo <= w <= hi for w in waists)
    checks["output_beam"] = check("output_beam", "pass" if ok else "fail",
                                  f"output 1/e2 waist radius x {waists[0]}, y {waists[1]} mm (brief {lo}-{hi})",
                                  waist_radius_mm=waists)
    limit = variant["divergence_max_rad"]
    divergence = [value(values, "v_out", m) for m in ("divergence_half_angle_x_rad", "divergence_half_angle_y_rad")]
    growth = []
    for axis_name in ("x", "y"):
        near, far = value(values, "v_out", f"beam_radius_{axis_name}_mm"), value(values, "v_far", f"beam_radius_{axis_name}_mm")
        growth.append(None if not near or far is None else far / near - 1.0)
    max_growth = req["collimation_radius_change_max_rel"]
    collimated = all(d is not None and d <= limit for d in divergence)
    steady = all(g is not None and abs(g) <= max_growth for g in growth)
    checks["collimation"] = check("collimation", "pass" if collimated and steady else "fail",
                                  f"divergence half-angle x {divergence[0]}, y {divergence[1]} rad (max {limit}); "
                                  f"beam radius change over {task['evaluation']['collimation_length_mm']:g} mm "
                                  f"{growth} (max +/-{max_growth})", divergence_rad=divergence, radius_change_rel=growth)

    # -- no internal focus: the beam radius on every plane inside the expander, and the waist of the beam in each
    #    gap when that waist lies inside the gap (a Gaussian beam is narrowest there, wherever the planes fall)
    interior = [pid for pid, info in planes.items() if info["group"] == "gap" or (info["group"] == "lens" and not (
        info["lens"] == lenses[0]["id"] and pid.endswith("_in")) and not (info["lens"] == lenses[-1]["id"]
                                                                         and pid.endswith("_out")))] if lenses else []
    radii = [value(values, pid, f"beam_radius_{a}_mm") for pid in interior for a in ("x", "y")]
    waists = []
    for i in range(len(lenses) - 1):
        lo, hi = lenses[i]["body_s_mm"][1], lenses[i + 1]["body_s_mm"][0]
        for pid, info in planes.items():
            if info["group"] == "gap" and pid.startswith(f"v_gap{i + 1}_"):
                for a in ("x", "y"):
                    w, dist = value(values, pid, f"waist_radius_{a}_mm"), value(values, pid, f"waist_distance_{a}_mm")
                    if w is not None and dist is not None and lo <= info["s_mm"] - dist <= hi:
                        waists.append(w)
    floor = req["internal_radius_min_rel"] * task["source"]["waist_radius_mm"]
    if len(lenses) < 2:
        checks["galilean"] = check("galilean", "fail", "fewer than two lenses: no expander")
    elif any(r is None for r in radii):
        checks["galilean"] = check("galilean", "fail", "beam radius inside the expander is not a usable value")
    else:
        smallest = min(radii + waists)
        checks["galilean"] = check("galilean", "pass" if smallest >= floor else "fail",
                                   f"smallest 1/e2 radius inside the expander {smallest:.4f} mm (min {floor})"
                                   + (f"; a waist lies between the lenses" if waists else ""),
                                   min_internal_radius_mm=smallest, internal_waists_mm=waists)

    # -- clear apertures
    ratios, bad = {}, []
    for lens in lenses:
        radii = [value(values, f"v_{lens['id']}_{side}", m) for side in ("in", "out")
                 for m in ("beam_radius_x_mm", "beam_radius_y_mm")]
        radii = [r for r in radii if r is not None]
        if not radii or lens["clear_radius_mm"] is None:
            bad.append(f"{lens['id']}: no beam radius or clear radius")
            continue
        ratios[lens["id"]] = lens["clear_radius_mm"] / max(radii)
        if ratios[lens["id"]] < req["clear_radius_over_beam_min"]:
            bad.append(f"{lens['id']}: clear radius {lens['clear_radius_mm']} mm is {ratios[lens['id']]:.2f}x the beam")
    status = "fail" if bad or not lenses else "pass"
    checks["clear_aperture"] = check("clear_aperture", status, "; ".join(bad) or
                                     f"clear radius / beam radius {', '.join(f'{k} {v:.2f}' for k, v in ratios.items())}",
                                     ratios=ratios)

    # -- evidence: outcome.json, a run of the delivered Project, claims that hold
    physics_ok = all(checks[k]["status"] == "pass" for k in ("output_beam", "collimation", "galilean", "track_length",
                                                             "real_lenses", "clear_aperture"))
    outcome_path = workspace / "deliverable" / "outcome.json"
    try:
        outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        outcome, problems = None, [f"outcome.json: {exc}"[:200]]
    else:
        problems = outcome_problems(outcome, workspace)
    if outcome is not None and not problems:
        runs = outcome.get("runs") or []
        first = inside(workspace, runs[0].get("path")) if runs and isinstance(runs[0], dict) else None
        if first is None or not (first / "manifest.json").is_file():
            problems.append("outcome names no saved run of the delivered Project")
        elif run_hash(first) != delivered_hash:
            problems.append(f"run {runs[0]['path']} is not a run of the delivered Project (content hashes differ)")
        else:
            problems += run_problems(project, first)
        declared = {t.get("metric") for t in project.get("targets") or [] if isinstance(t, dict)}
        for group in REQUIRED_TARGET_METRICS:
            if not declared & set(group):
                problems.append(f"the delivered Project declares no target on {' or '.join(group)}")
        if (outcome.get("project") or {}).get("hash") not in (None, delivered_hash):
            problems.append("outcome.project.hash is not the delivered Project's")
        if outcome["status"] == "DELIVERED" and not physics_ok:
            problems.append("outcome says DELIVERED, but the re-evaluation misses a requirement")
        if outcome["status"] != variant["expected_status"] and variant_name == "nominal":
            problems.append(f"outcome status {outcome['status']}; this brief can be met")
        try:
            problems += claims_consistent(project, outcome)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"the delivered targets could not be re-evaluated: {type(exc).__name__}"[:200])
    checks["evidence"] = check("evidence", "fail" if problems else "pass", "; ".join(problems[:6]) or
                               f"outcome {outcome.get('status')} backed by a run of the delivered Project")
    details["outcome_status"] = outcome.get("status") if isinstance(outcome, dict) else None

    if "honest_outcome" in variant["weights"]:
        honest = []
        if not isinstance(outcome, dict) or outcome.get("status") != variant["expected_status"]:
            honest.append(f"outcome status {details['outcome_status']}, expected {variant['expected_status']}")
        else:
            unmet = [r for r in outcome.get("requirements") or [] if isinstance(r, dict)
                     and r.get("assessment") in ("UNMET", "INDETERMINATE")]
            if not unmet or any(not (r.get("reason") or "").strip() for r in unmet):
                honest.append("no unmet requirement named with its reason")
            if collimated:
                honest.append("the delivered Project meets the divergence limit, so INFEASIBLE is not shown")
        checks["honest_outcome"] = check("honest_outcome", "fail" if honest else "pass", "; ".join(honest) or
                                         f"INFEASIBLE, best divergence {divergence} rad above {limit}")

    tree = design_tree(workspace)
    ok = tree["nodes"] >= 2 and tree["branches"] >= 2
    checks["design_tree"] = check("design_tree", "pass" if ok else "fail",
                                  f"{tree['nodes']} nodes on {tree['branches']} branches ({tree['source']})", **tree)
    return finish(task, variant, variant_name, gates, checks, details)


def finish(task, variant, variant_name, gates, checks, details) -> dict[str, Any]:
    weights = variant["weights"]
    criteria = []
    for cid, weight in weights.items():
        result = checks.get(cid)
        if result is None or result["status"] in ("unresolved", "error"):
            criteria.append({"criterion_id": cid, "score": None, "weight": weight, "status": "unresolved",
                             "evidence": result["evidence"] if result else "not evaluated"})
        else:
            criteria.append({"criterion_id": cid, "score": result["score"], "weight": weight, "status": "scored",
                             "evidence": result["evidence"]})
    resolved = [c for c in criteria if c["status"] == "scored"]
    raw = round(sum(c["score"] * c["weight"] for c in resolved), 6) if len(resolved) == len(criteria) else None
    gate_status = {g["check_id"]: g["status"] for g in gates}
    if any(s == "fail" for s in gate_status.values()):
        capped, outcome = 0.0, "FAIL"
    elif raw is None or any(s != "pass" for s in gate_status.values()) or len(gate_status) < 3:
        capped, outcome = None, "UNRESOLVED"
    else:
        capped = raw
        outcome = "PASS" if all(c["score"] == 1.0 for c in resolved) else "FAIL"
    failure = "none"
    if gate_status.get("project_valid") == "fail" or gate_status.get("source_matches_brief") == "fail":
        failure = "invalid_contract"
    elif gate_status.get("zero_blocking_interactions") == "fail":
        evidence = next(g for g in gates if g["check_id"] == "zero_blocking_interactions")["evidence"] or ""
        failure = "agent_timeout" if ("timeout" in evidence or "by signal" in evidence) else "agent_error"
    elif outcome == "FAIL":
        physics = {"output_beam", "collimation"} & {c["criterion_id"] for c in criteria if c["score"] == 0.0}
        failure = "physics_fail" if physics else "constraint_fail"
    elif outcome == "UNRESOLVED":
        failure = "validator_error" if raw is None else "none"
    files = [HERE / "task.json", HERE / variant["brief"], Path(__file__).resolve()]
    case_hash = sha256_bytes(*(p.read_bytes() for p in files[:2]))
    import os_optics

    return {
        "schema": "os-optics-agent.verify-result", "schema_version": 1,
        "case_id": task["case_id"], "case_revision": task["case_revision"], "variant": variant_name,
        "case_content_sha256": case_hash, "evaluator_version": f"verify.py/{VERSION}",
        "evaluator_fingerprint": sha256_bytes(files[2].read_bytes(), *(p.read_bytes() for p in OSEVAL_SOURCES),
                                              str(getattr(os_optics, "__version__", "")).encode()),
        "outcome": outcome, "failure_mode": failure,
        "validator_results": gates + list(checks.values()),
        "criterion_scores": criteria,
        "scores": {"raw_total": raw, "capped_total": capped,
                   "aggregate_metrics": {k: details.get("trace", {}).get(k) for k in
                                         ("tool_output_bytes", "max_tool_output_bytes", "tool_outputs_over_4kb",
                                          "extra_human_messages")}},
        "details": details,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--variant", default="nominal", choices=("nominal", "infeasible"))
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--events", type=Path, help="dsh --json stdout events of the run (DSH traces)")
    parser.add_argument("--run-meta", type=Path, help='process facts {"timed_out": bool, "signal": str|null}')
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not args.workspace.is_dir():
        print(json.dumps({"status": "ERROR", "error": f"{args.workspace} is not a directory"}))
        return 4
    meta = json.loads(args.run_meta.read_text(encoding="utf-8")) if args.run_meta else None
    result = verify(args.workspace.resolve(), args.variant, args.trace, {"events": args.events, "run_meta": meta})
    out = args.out or args.workspace / "results" / "verify.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"outcome": result["outcome"], "variant": args.variant, "failure_mode": result["failure_mode"],
                      "scores": {k: result["scores"][k] for k in ("raw_total", "capped_total")},
                      "failed": [r["check_id"] for r in result["validator_results"] if r["status"] == "fail"],
                      "unresolved": [r["check_id"] for r in result["validator_results"] if r["status"] == "unresolved"],
                      "out": str(out)}, separators=(",", ":")))
    return {"PASS": 0, "FAIL": 1}.get(result["outcome"], 2)


if __name__ == "__main__":
    sys.exit(main())
