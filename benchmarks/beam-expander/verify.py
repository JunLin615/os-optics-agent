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
Criteria (task.json weights per variant): output_beam, collimation, galilean, track_length, real_lenses,
clear_aperture, evidence, design_tree, honest_outcome.

The full result (bench-compatible validator_results, criterion_scores and scores, plus details) goes to --out
(default WORKSPACE/results/verify.json); stdout is one compact JSON line. Exit: 0 PASS, 1 FAIL, 2 UNRESOLVED,
4 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
VERSION = "1"
BLOCKING_TOOLS = {"AskUserQuestion", "ExitPlanMode", "EnterPlanMode"}
BLOCKING_EVENTS = {"question", "permission_request", "approval_request", "plan_review", "form", "option_selection",
                   "manual_launch", "resume_request", "confirmation"}
STATUSES = ("DELIVERED", "INFEASIBLE", "BLOCKED")
ASSESSMENTS = ("MET", "UNMET", "INDETERMINATE", "NOT_APPLICABLE", "NOT_EVALUATED")
OUTCOME_FIELDS = ("schema", "schema_version", "status", "summary", "project", "runs", "requirements", "assumptions",
                  "nodes", "evidence", "engine", "catalog")


# ----------------------------------------------------------------------------------------------- small helpers
def check(check_id: str, status: str, evidence: str | None = None, score: float | None = None,
          **details: Any) -> dict[str, Any]:
    if score is None:
        score = {"pass": 1.0, "fail": 0.0}.get(status)
    return {"check_id": check_id, "version": VERSION, "status": status, "score": score, "evidence": evidence,
            "details": details or None}


def sha256_bytes(*chunks: bytes) -> str:
    digest = hashlib.sha256()
    for chunk in chunks:
        digest.update(hashlib.sha256(chunk).digest())
    return digest.hexdigest()


def num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def rotate(q: list[float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Rotate v by the unit quaternion q = [w, x, y, z]."""
    w, x, y, z = (float(c) for c in q)
    norm = math.sqrt(w * w + x * x + y * y + z * z) or 1.0
    w, x, y, z = w / norm, x / norm, y / norm, z / norm
    vx, vy, vz = v
    # t = 2 q_vec x v ; v' = v + w t + q_vec x t
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx))


def dot(a, b) -> float:
    return sum(i * j for i, j in zip(a, b))


def sub(a, b):
    return tuple(i - j for i, j in zip(a, b))


def add(a, b, scale: float = 1.0):
    return tuple(i + scale * j for i, j in zip(a, b))


# ----------------------------------------------------------------------------------------------- geometry
def source_of(project: dict[str, Any]) -> tuple[dict | None, list[str]]:
    sources = [c for c in project.get("components") or [] if c.get("optical_role") == "source"
               or c.get("source_model") is not None]
    if len(sources) != 1:
        return None, [f"{len(sources)} sources; the brief asks for one laser"]
    return sources[0], []


def source_problems(source: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    model = source.get("source_model") or {}
    problems = []
    if model.get("model_kind") != "GAUSSIAN_BEAM":
        return [f"source model {model.get('model_kind')} is not GAUSSIAN_BEAM"]
    expect = [("wavelength_nm", spec["wavelength_nm"], spec["wavelength_tol_nm"]),
              ("waist_radius_mm", spec["waist_radius_mm"], spec["waist_radius_mm"] * spec["waist_radius_tol_rel"]),
              ("m2", spec["m2"], spec["m2_tol"]),
              ("waist_position_mm", spec["waist_position_mm"], spec["waist_position_tol_mm"])]
    for key, value, tol in expect:
        got = num(model.get(key, 0.0 if key == "waist_position_mm" else None))
        if got is None or abs(got - value) > tol + 1e-12:
            problems.append(f"source {key} = {model.get(key)}, brief: {value} +/- {tol}")
    return problems


def resolve_models(project: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Declared optical model (``ProjectOpticalModelV1``) of every lens component, by instance id."""
    from os_optics.local import declared_copy, load_project, load_public_catalog

    doc = load_project(project)
    declared = {m.model_id: m for m in (doc.optical_models or [])}
    models, problems = {}, {}
    catalogs: dict[str | None, Any] = {}
    for comp in doc.components:
        if getattr(comp, "source_model", None) is not None or str(getattr(comp, "optical_role", "")).endswith("source"):
            continue
        if comp.optical_model_id:
            if comp.optical_model_id in declared:
                models[comp.instance_id] = declared[comp.optical_model_id]
            else:
                problems[comp.instance_id] = f"optical model {comp.optical_model_id} is not declared"
        elif comp.product is not None:
            version = comp.product.catalog_version
            try:
                if version not in catalogs:
                    catalogs[version] = load_public_catalog(catalog_version=version)
                catalog = catalogs[version]
                product = next(p for p in catalog.products if p.optical_sku == comp.product.optical_sku)
                models[comp.instance_id] = declared_copy(product, catalog, model_kind="SURFACE_SEQUENCE")[0]
            except StopIteration:
                problems[comp.instance_id] = f"catalog has no product {comp.product.optical_sku}"
            except Exception as exc:  # noqa: BLE001 - catalog unavailable or product without a surface model
                problems[comp.instance_id] = f"catalog product not resolved: {type(exc).__name__}: {exc}"[:300]
        else:
            problems[comp.instance_id] = "no optical model or catalog product"
    return models, problems


def lens_layout(project: dict[str, Any], src: dict[str, Any], models: dict[str, Any],
                spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Each lens on the source axis: surface vertex and body positions s (mm from the source), clear radius."""
    from os_optics.local import declared_design_geometry

    pose = src.get("nominal_pose") or {}
    origin = tuple(float(c) for c in pose.get("position_mm", (0, 0, 0)))
    axis = rotate(pose.get("quaternion_wxyz", (1, 0, 0, 0)), (0.0, 0.0, 1.0))
    lenses, problems = [], []
    by_id = {c.get("instance_id"): c for c in project.get("components") or []}
    cos_tol = math.cos(math.radians(spec["coaxial_tolerance_deg"]))
    for iid, declared in models.items():
        comp = by_id[iid]
        cpose = comp.get("nominal_pose") or {}
        q = cpose.get("quaternion_wxyz", (1, 0, 0, 0))
        position = tuple(float(c) for c in cpose.get("position_mm", (0, 0, 0)))
        lens_axis = rotate(q, (0.0, 0.0, 1.0))
        rel = sub(position, origin)
        lateral = math.sqrt(max(dot(rel, rel) - dot(rel, axis) ** 2, 0.0))
        if abs(dot(lens_axis, axis)) < cos_tol or lateral > spec["coaxial_tolerance_mm"]:
            problems.append(f"{iid} is not on the source axis (offset {lateral:.4f} mm)")
            continue
        model = declared.model
        surfaces = list(getattr(model, "surfaces", None) or [])
        vertices = [dot(sub(add(position, lens_axis, float(s.vertex_z_mm)), origin), axis) for s in surfaces]
        geometry = declared_design_geometry(declared)
        if geometry is not None and getattr(geometry, "z_min_mm", None) is not None:
            ends = [dot(sub(add(position, lens_axis, float(z)), origin), axis)
                    for z in (geometry.z_min_mm, geometry.z_max_mm)]
        else:
            ends = [min(vertices) - spec.get("body_margin_mm", 1.0), max(vertices) + spec.get("body_margin_mm", 1.0)] \
                if vertices else [0.0, 0.0]
        clear = [num(s.clear_radius_mm) for s in surfaces if num(getattr(s, "clear_radius_mm", None)) is not None]
        lenses.append({"id": iid, "kind": str(getattr(model, "model_kind", "")),
                       "vertices_s_mm": vertices, "body_s_mm": [min(ends), max(ends)],
                       "clear_radius_mm": min(clear) if clear else None,
                       "surfaces": [{"traced": str(getattr(s, "traced", "")), "radius_mm": s.radius_mm} for s in surfaces],
                       "media": [str(m) for m in (getattr(model, "media", None) or [])]})
    lenses.sort(key=lambda lens: lens["body_s_mm"][0])
    return lenses, problems


def real_lens_problems(project: dict[str, Any], lenses: list[dict[str, Any]], model_problems: dict[str, str],
                       max_lenses: int) -> list[str]:
    problems = [f"{iid}: {text}" for iid, text in model_problems.items()]
    for comp in project.get("components") or []:
        role = comp.get("optical_role")
        if comp.get("source_model") is not None or role == "source":
            continue
        if role != "lens":
            problems.append(f"{comp.get('instance_id')} has role {role}; the brief allows lenses only")
    for lens in lenses:
        if "SURFACE_SEQUENCE" not in lens["kind"]:
            problems.append(f"{lens['id']} is a {lens['kind']} model, not a real refracting lens")
        elif len(lens["surfaces"]) < 2 or any("TRANSMITTED" not in s["traced"] for s in lens["surfaces"]):
            problems.append(f"{lens['id']} is not a refracting lens (needs two or more transmitted surfaces)")
        elif not lens["media"]:
            problems.append(f"{lens['id']} names no glass")
    count = sum(1 for c in project.get("components") or [] if c.get("optical_role") == "lens")
    if count == 0 or count > max_lenses:
        problems.append(f"{count} lenses; the brief allows 1 to {max_lenses}")
    return problems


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


# ----------------------------------------------------------------------------------------------- evidence
def inside(workspace: Path, path: Any) -> Path | None:
    """``path`` resolved inside the workspace, or None for an absolute path, a ``..`` step or a non-string."""
    if not isinstance(path, str) or not path or Path(path).is_absolute() or ".." in Path(path).parts or ":" in path:
        return None
    return workspace / path


def outcome_problems(doc: Any, workspace: Path) -> list[str]:
    if not isinstance(doc, dict):
        return ["outcome.json is not a JSON object"]
    missing = [f"missing field {name}" for name in OUTCOME_FIELDS if name not in doc]
    if missing:
        return missing
    found = []
    if doc["schema"] != "os-optics-agent.outcome" or doc["schema_version"] != 1:
        found.append("schema must be os-optics-agent.outcome v1")
    if doc["status"] not in STATUSES:
        found.append(f"status {doc['status']} is not one of {STATUSES}")
    for name in ("requirements", "evidence", "runs"):
        if not isinstance(doc[name], list):
            found.append(f"{name} must be a list")
    requirements = [r for r in doc["requirements"] if isinstance(r, dict)] if isinstance(doc["requirements"], list) else []
    for req in doc["requirements"] if isinstance(doc["requirements"], list) else []:
        if not isinstance(req, dict) or req.get("assessment") not in ASSESSMENTS:
            found.append(f"requirement {req.get('id') if isinstance(req, dict) else req}: bad assessment")
    open_ = [r for r in requirements if r.get("assessment") in ("UNMET", "INDETERMINATE")]
    if doc["status"] == "DELIVERED":
        if not requirements:
            found.append("DELIVERED names no requirement")
        not_met = [r for r in requirements if r.get("assessment") not in ("MET", "NOT_APPLICABLE")]
        if not_met:
            found.append("DELIVERED with requirements that are not met: " + ", ".join(str(r.get("id")) for r in not_met))
    if doc["status"] == "BLOCKED" and not str(doc.get("blocker") or "").strip():
        found.append("BLOCKED names no blocker")
    if doc["status"] == "INFEASIBLE":
        if not open_:
            found.append("INFEASIBLE names no unmet requirement")
        if any(not str(r.get("reason") or "").strip() for r in open_):
            found.append("INFEASIBLE with an unmet requirement that has no reason")
    for path in doc["evidence"] if isinstance(doc["evidence"], list) else []:
        where = inside(workspace, path)
        if where is None:
            found.append(f"evidence {path!r} is not a path inside the workspace")
        elif not where.exists():
            found.append(f"evidence {path} does not exist")
    return found


def run_problems(project: dict[str, Any], run: Path) -> list[str]:
    """A run that the pinned engine reads as a current, intact run of ``project``; nothing else backs a claim."""
    from os_optics.local import run_freshness

    try:
        state = run_freshness(project, str(run), verify=True)
    except Exception as exc:  # noqa: BLE001 - an unreadable or forged run backs nothing
        return [f"the engine cannot read the run: {type(exc).__name__}"]
    found = []
    if state.get("freshness") != "CURRENT":
        found.append(f"the run is {state.get('freshness')} for the delivered Project: "
                     + "; ".join(str(r) for r in (state.get("reasons") or [])[:2]))
    integrity = state.get("integrity") or {}
    if not integrity.get("consistent", False):
        found.append("the run's files do not match its own record: "
                     + "; ".join(str(p) for p in (integrity.get("problems") or [])[:2]))
    return found


REQUIRED_TARGET_METRICS = (("waist_radius_x_mm", "waist_radius_y_mm"),
                           ("divergence_half_angle_x_rad", "divergence_half_angle_y_rad"))


def run_hash(run: Path) -> str | None:
    from os_optics.local import load_project

    try:
        return load_project(run / "project.json").content_hash()
    except Exception:  # noqa: BLE001 - an unreadable run backs nothing
        return None


def claims_consistent(project: dict[str, Any], outcome: dict[str, Any]) -> list[str]:
    """Requirements the outcome calls MET that the engine, re-evaluating the delivered targets, does not."""
    from os_optics.local import evaluate_project

    claimed = {r.get("target") or r.get("id"): r for r in outcome.get("requirements") or []
               if isinstance(r, dict) and r.get("assessment") == "MET"}
    ids = {t.get("target_id") for t in project.get("targets") or []}
    checkable = [tid for tid in claimed if tid in ids]
    if not checkable:
        return []
    result = evaluate_project(project, outputs=("requirements",), targets=checkable)
    assessed = result.requirements() or {}
    met = set(assessed.get("met") or [])
    found = []
    for tid in checkable:
        if tid not in met:
            where = next((k for k in ("unmet", "indeterminate", "not_applicable") if tid in (assessed.get(k) or [])),
                         "not assessed")
            found.append(f"{tid} is claimed MET; the engine assesses it {where}")
    return found


def design_tree(workspace: Path) -> dict[str, Any]:
    """Nodes and branches in the kit store (kit#137) plus pending records backed by a real run.

    A pending record counts only when it names a run inside the workspace that the engine reads as intact and whose
    own Project hashes to the recorded hash (the Project file may have been edited since; the run keeps the copy
    that was committed). Records of the same design count once. Anything else is a line of text, not a milestone."""
    from os_optics.local import load_project, run_freshness

    store = workspace / ".os-optics"
    nodes, branches, sources, rejected, designs = 0, set(), [], 0, set()
    if (store / "nodes").is_dir():
        nodes += sum(1 for p in (store / "nodes").rglob("*") if p.is_file())
        heads = store / "refs" / "heads"
        branches |= {f"store:{p.relative_to(heads).as_posix()}" for p in heads.rglob("*") if p.is_file()} \
            if heads.is_dir() else set()
        sources.append(".os-optics")
    pending = workspace / "results" / "pending-nodes.jsonl"
    if pending.is_file():
        sources.append("results/pending-nodes.jsonl")
        for line in pending.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
                run = inside(workspace, record.get("run"))
                if run is None or not (run / "manifest.json").is_file():
                    raise ValueError("run")
                committed = load_project(run / "project.json")
                if committed.content_hash() != record.get("project_hash"):
                    raise ValueError("hash")
                state = run_freshness(committed, str(run), verify=True)
                if state.get("freshness") != "CURRENT" or not (state.get("integrity") or {}).get("consistent"):
                    raise ValueError("run")
            except Exception:  # noqa: BLE001 - a record that points at nothing real is not counted
                rejected += 1
                continue
            branches.add(f"store:{record.get('branch') or 'main'}")
            if record["project_hash"] in designs:
                continue
            designs.add(record["project_hash"])
            nodes += 1
    return {"source": " + ".join(sources) or "none", "nodes": nodes, "branches": len(branches),
            "rejected_records": rejected}


# ----------------------------------------------------------------------------------------------- trace
def scan_trace(path: Path) -> dict[str, Any]:
    """Count human messages beyond the brief and blocking interactions in a session trace.

    Two formats, line by line:
    - Claude Code ``claude -p --output-format stream-json --verbose`` records (type system/user/assistant/result).
      Headless runs do not echo the prompt; with ``--replay-user-messages`` the brief is the user text before the
      first assistant record. Any other user text without ``parent_tool_use_id`` is a human message beyond the brief
      (records with ``parent_tool_use_id`` belong to subagents).
    - Normalized events for other hosts, ``{"type": ...}`` per line: ``user_message`` (the first one is the brief),
      ``assistant_message``, ``tool_call`` (``name``), ``tool_result`` (``bytes`` or ``content``),
      ``permission_denied``, and the blocking kinds ``question``, ``permission_request``, ``approval_request``,
      ``plan_review``, ``form``, ``option_selection``, ``manual_launch``, ``resume_request``, ``confirmation``.
    """
    fmt, brief, extra, blocking, denials, assistant_seen = None, 0, 0, [], 0, False
    tool_bytes: list[int] = []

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
    return {"format": fmt, "brief_messages": brief, "extra_human_messages": extra, "blocking": blocking[:20],
            "blocking_count": len(blocking), "permission_denials": denials, "tool_results": len(tool_bytes),
            "tool_output_bytes": sum(tool_bytes), "max_tool_output_bytes": max(tool_bytes, default=0),
            "tool_outputs_over_4kb": sum(1 for b in tool_bytes if b > 4096)}


# ----------------------------------------------------------------------------------------------- main
def verify(workspace: Path, variant_name: str, trace: Path | None) -> dict[str, Any]:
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
        stats = scan_trace(trace)
        details["trace"] = stats
        bad = []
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

    models, model_problems = resolve_models(project)
    lenses, layout_problems = lens_layout(project, src, models, req)
    details["lenses"] = [{k: lens[k] for k in ("id", "vertices_s_mm", "body_s_mm", "clear_radius_mm")} for lens in lenses]
    lens_problems = real_lens_problems(project, lenses, model_problems, req["max_lenses"]) + layout_problems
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
        evaluation, planes = evaluation_project(project, src, lenses, task)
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
        "evaluator_fingerprint": sha256_bytes(files[2].read_bytes(), str(getattr(os_optics, "__version__", "")).encode()),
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
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not args.workspace.is_dir():
        print(json.dumps({"status": "ERROR", "error": f"{args.workspace} is not a directory"}))
        return 4
    result = verify(args.workspace.resolve(), args.variant, args.trace)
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
