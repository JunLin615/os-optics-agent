"""Helpers shared by the case verifiers: bench check records, geometry, the agent's evidence and design tree.

Everything here reads the delivered files with the pinned engine (``os_optics.local``); nothing the agent wrote is
trusted for physics. Moved out of ``benchmarks/beam-expander/verify.py`` (C1) so every C2 task scores the same way.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

VERSION = "1"
STATUSES = ("DELIVERED", "INFEASIBLE", "BLOCKED")
ASSESSMENTS = ("MET", "UNMET", "INDETERMINATE", "NOT_APPLICABLE", "NOT_EVALUATED")
OUTCOME_FIELDS = ("schema", "schema_version", "status", "summary", "project", "runs", "requirements", "assumptions",
                  "nodes", "evidence", "engine", "catalog")


def check(check_id: str, status: str, evidence: str | None = None, score: float | None = None,
          *, version: str = VERSION, **details: Any) -> dict[str, Any]:
    """One bench ``checkResult`` (os-optics-bench benchmark/schema/result.schema.json)."""
    if score is None:
        score = {"pass": 1.0, "fail": 0.0}.get(status)
    return {"check_id": check_id, "version": version, "status": status, "score": score, "evidence": evidence,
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


GLASSES = Path(__file__).with_name("glasses.json")
ENVIRONMENT = {"air_model": "EDLEN_1953_OPTICSTUDIO", "pressure_pa": "101325", "temperature_c": "20"}


def glass_table() -> dict[str, dict[str, Any]]:
    return json.loads(GLASSES.read_text(encoding="utf-8"))["glasses"]


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    try:
        x, y = float(a), float(b)
        return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return a == b


def pin_glass(project: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """``project`` as the scorer evaluates it: every model material's data replaced by the pinned copy of the glass with
    that id (``glasses.json``), engine-level ``materials`` dropped, and the environment reset to 20 C, 101325 Pa. The
    problems name each material that is not a pinned glass or whose data differs from it, any ``materials`` entry, and a
    changed environment; the agent's own numbers are never used."""
    import copy

    table = glass_table()
    out = copy.deepcopy(project)
    problems: list[str] = []
    pinned = []
    for m in out.get("model_materials") or []:
        mid = m.get("material_id") if isinstance(m, dict) else None
        if mid not in table:  # kept so the Project still loads; the problem fails the lens requirement
            problems.append(f"material {mid!r} is not a catalog glass this suite knows ({', '.join(table)})")
            pinned.append(m)
            continue
        ref = table[mid]
        if any(not _same(m.get(k), ref[k]) for k in ("absorption_coefficient_per_mm", "dispersion")):
            problems.append(f"material {mid} does not carry the catalog's data for {mid}")
        extra = sorted(set(m) - set(ref))
        if extra:  # gradients, birefringence, thermo-optic or loss terms would change the glass
            problems.append(f"material {mid} adds {extra} to the catalog glass")
        pinned.append(copy.deepcopy(ref))  # the pinned entry only: nothing of the agent's material survives
    if pinned:
        out["model_materials"] = pinned
    else:
        out.pop("model_materials", None)  # catalog lenses carry the catalog's glass; an empty list does not load
    if out.get("materials"):
        ids = [getattr(m, "get", lambda _k: None)("material_id") for m in out["materials"]]
        problems.append(f"engine-level materials {ids} are not catalog glass")
        out["materials"] = []
    env = out.get("environment")
    if env is not None and not _same({k: env.get(k) for k in ENVIRONMENT}, ENVIRONMENT):
        problems.append("the environment differs from 20 C and 101325 Pa air")
    out["environment"] = dict(ENVIRONMENT) if env is None else {**env, **ENVIRONMENT}
    return out, problems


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


def qmul(a, b) -> list[float]:
    """Quaternion product a * b ([w, x, y, z]): the rotation b, then a."""
    w1, x1, y1, z1 = (float(c) for c in a)
    w2, x2, y2, z2 = (float(c) for c in b)
    return [w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2]


def lens_elements(project: dict[str, Any], iid: str, declared: Any) -> list[tuple[str, Any, tuple, list[float]]]:
    """The elements a lens component places: ``(element id, declared model, position, quaternion)`` in the design frame.

    A component with one model is one element. A ``COMPOUND`` unit (an imported prescription:
    ``os-optics project import-prescription``) places each member at its pose in the unit's frame; every member is an
    element ``<instance id>/<member id>`` (array members are not expanded: they are refused as lenses)."""
    comp = next(c for c in project.get("components") or [] if c.get("instance_id") == iid)
    cpose = comp.get("nominal_pose") or {}
    q = list(cpose.get("quaternion_wxyz", (1, 0, 0, 0)))
    position = tuple(float(c) for c in cpose.get("position_mm", (0, 0, 0)))
    model = declared.model
    if str(getattr(model, "model_kind", "")) != "COMPOUND":
        return [(iid, declared, position, q)]
    from os_optics.local import load_project

    by_id = {m.model_id: m for m in (load_project(project).optical_models or [])}
    out = []
    for member in getattr(model, "members", None) or []:
        mpose = member.pose
        offset = rotate(q, tuple(float(c) for c in mpose.position_mm))
        element = by_id.get(member.model_id)
        if element is None or getattr(member, "array", None) is not None:
            element = None
        out.append((f"{iid}/{member.member_id}", element, add(position, offset),
                    qmul(q, [float(c) for c in mpose.quaternion_wxyz])))
    return out


def lens_layout(project: dict[str, Any], src: dict[str, Any], models: dict[str, Any],
                spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Each lens element on the source axis: surface vertex and body positions s (mm from the source), clear radius.

    The members of a ``COMPOUND`` unit are elements of their own (``lens_elements``); ``unit`` names the component."""
    from os_optics.local import declared_design_geometry

    pose = src.get("nominal_pose") or {}
    origin = tuple(float(c) for c in pose.get("position_mm", (0, 0, 0)))
    axis = rotate(pose.get("quaternion_wxyz", (1, 0, 0, 0)), (0.0, 0.0, 1.0))
    lenses, problems = [], []
    cos_tol = math.cos(math.radians(spec["coaxial_tolerance_deg"]))
    for iid, unit in models.items():
        for eid, declared, position, q in lens_elements(project, iid, unit):
            if declared is None:
                problems.append(f"{eid}: a member that is not a declared model of its own (an array or a missing model)")
                continue
            lens_axis = rotate(q, (0.0, 0.0, 1.0))
            rel = sub(position, origin)
            lateral = math.sqrt(max(dot(rel, rel) - dot(rel, axis) ** 2, 0.0))
            if abs(dot(lens_axis, axis)) < cos_tol or lateral > spec["coaxial_tolerance_mm"]:
                problems.append(f"{eid} is not on the source axis (offset {lateral:.4f} mm)")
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
            lenses.append({"id": eid, "unit": iid, "kind": str(getattr(model, "model_kind", "")),
                           "vertices_s_mm": vertices, "body_s_mm": [min(ends), max(ends)],
                           "clear_radius_mm": min(clear) if clear else None,
                           # +1 when the element's local +z runs along the system axis, -1 when it is turned round
                           "direction": 1.0 if dot(lens_axis, axis) > 0 else -1.0,
                           "surfaces": [{"traced": str(getattr(s, "traced", "")), "radius_mm": s.radius_mm} for s in surfaces],
                           "media": [str(m) for m in (getattr(model, "media", None) or [])],
                           "model": model})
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
        elif not any(str(m).upper() not in ("AIR", "VACUUM") for m in lens["media"]):
            problems.append(f"{lens['id']} names no glass")  # (gaps of air or vacuum only: no lens)
    count = lens_count(project, lenses)
    if count == 0 or count > max_lenses:
        problems.append(f"{count} lenses; the brief allows 1 to {max_lenses}")
    return problems


def lens_count(project: dict[str, Any], lenses: list[dict[str, Any]]) -> int:
    """Lens elements: one per lens component, each member of a compound unit counted (``lens_elements``)."""
    units = {lens["unit"] for lens in lenses}
    members = sum(1 for lens in lenses if lens["id"] != lens["unit"])
    plain = sum(1 for c in project.get("components") or [] if c.get("optical_role") == "lens"
                and not (c.get("instance_id") in units and any(l["unit"] == c.get("instance_id") and l["id"] != l["unit"]
                                                                for l in lenses)))
    return plain + members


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
    # v2 adds the review block (independent reviews), which the bench does not score: physics is re-evaluated here
    if doc["schema"] != "os-optics-agent.outcome" or doc["schema_version"] not in (1, 2):
        found.append("schema must be os-optics-agent.outcome v1 or v2")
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
    """A run that the pinned engine reads as a current, intact run of ``project``; nothing else backs a claim.

    A run of a Project with configurations (``os-optics project run`` writes ``configurations/<id>/``) is checked
    with the engine's own configurations reader and freshness."""
    from os_optics.local import run_freshness

    if configurations_run(run):
        return configurations_run_problems(project, run)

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


#: The design-tree store the scorer reads through the Kit: what ``os-optics-kit node schema tree`` declares (its
#: ``schema`` and ``schema_version`` constants; versions.lock.json ``tree_schema``). Another store version is not read.
KIT_TREE_SCHEMA = ("os-optics-kit.tree", 1)
#: The fields of one ``os-optics-kit node log --all`` entry the scorer relies on (kit 0.10.0, ``tree.api.log``):
#: ``node_id`` and ``project_hash`` (64 hex digits; the Project's osc1 hash, which the scorer checks against a run
#: with the engine), ``parents`` (node ids), ``label`` (``<solution>·<ordinal>``, None for a node of no solution),
#: ``t`` (when it was recorded) and ``auto`` (only the Kit committed it, for a finished run or study). Entries are
#: checked field by field; one that does not match is not counted.
KIT_LOG_FIELDS = ("node_id", "label", "parents", "project_hash", "t", "auto")
KIT_LABEL_SEPARATOR = "\u00b7"
KIT_TIMEOUT_S = 180
#: Runs the scorer looks at under ``results/`` to back a Kit node (sorted paths; more are not read).
RUN_SCAN_LIMIT = 4000
_HEX64 = re.compile(r"[0-9a-f]{64}")
#: A host's design binding (os_optics_kit.design_scope) in the scorer's own environment must not choose the tree it
#: reads: the scorer reads every tree of the scored workspace.
_BINDING_PREFIX = "DSH_OSO_DESIGN_"
#: Nor may the scorer's own host identity reach the Kit: the conversation and actor it would attest, and a review
#: lane's folder (os_optics_kit.design_scope.guard_review) that would refuse or redirect a read.
_HOST_SCRUBBED = ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_PARENT_SESSION_ID", "OS_OPTICS_REVIEW_DIR")


def kit_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment of the scorer's Kit commands: ``environ`` (default the scorer's own) without a design binding
    (_BINDING_PREFIX) or a host identity (_HOST_SCRUBBED), with UTF-8 output."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items()
           if not k.upper().startswith(_BINDING_PREFIX) and k.upper() not in _HOST_SCRUBBED}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def branch_key(record: dict[str, Any]) -> str:
    """The branch a verified design-tree record (tree_records) counts on, for design_tree and best_branch alike: its
    branch name (a Kit node's solution, ``<requirement>/<solution>`` with several trees; a pending record's
    ``branch``), whichever source recorded it, so that the same branch recorded two ways is one branch."""
    return str(record["branch"])


def kit_json(exe: str, args: list[str], workspace: Path) -> tuple[Any, str | None]:
    """One read-only Kit command in ``workspace``: its JSON document on stdout, or ``(None, why)``."""
    env = kit_env()
    try:
        done = subprocess.run([exe, *args], cwd=workspace, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=KIT_TIMEOUT_S, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"os-optics-kit {' '.join(args[:2])}: {type(exc).__name__}"
    if done.returncode != 0:
        try:
            code = (json.loads(done.stderr.strip().splitlines()[-1]).get("error") or {}).get("code")
        except (ValueError, IndexError, AttributeError):
            code = None
        return None, f"os-optics-kit {' '.join(args[:2])} exited {done.returncode}" + (f" ({code})" if code else "")
    try:
        return json.loads(done.stdout), None
    except ValueError:
        return None, f"os-optics-kit {' '.join(args[:2])} printed no JSON document"


def kit_log_entry(entry: Any) -> tuple[dict[str, Any] | None, str | None]:
    """One ``node log`` entry checked against ``KIT_LOG_FIELDS``: ``{"node_id", "solution", "project_hash", "parents",
    "t", "auto"}``, or ``(None, why)``."""
    if not isinstance(entry, dict) or any(k not in entry for k in KIT_LOG_FIELDS):
        return None, "an entry lacks a pinned field"
    node_id, project_hash, parents, label = entry["node_id"], entry["project_hash"], entry["parents"], entry["label"]
    if not (isinstance(node_id, str) and _HEX64.fullmatch(node_id) and isinstance(project_hash, str)
            and _HEX64.fullmatch(project_hash) and isinstance(parents, list)
            and all(isinstance(p, str) and _HEX64.fullmatch(p) for p in parents)
            and isinstance(entry["t"], str) and isinstance(entry["auto"], bool)):
        return None, "an entry's fields are not the pinned types"
    if label is None:
        return None, f"node {node_id[:12]} belongs to no solution"
    solution, sep, ordinal = label.rpartition(KIT_LABEL_SEPARATOR) if isinstance(label, str) else ("", "", "")
    if not sep or not solution or not ordinal.isdigit():
        return None, f"node {node_id[:12]} has no solution label"
    return {"node_id": node_id, "solution": solution, "project_hash": project_hash, "parents": list(parents),
            "t": entry["t"], "auto": entry["auto"]}, None


def kit_tree(workspace: Path) -> dict[str, Any]:
    """The workspace's design trees as the installed Kit lists them, every requirement's and the workspace-wide tree of
    earlier kits (``requirement list``, then ``node log --all --requirement ID|none`` for each tree that holds nodes).

    ``{"available", "trees", "nodes", "problems", "store_files"}``: ``available`` False when the Kit has no ``node``
    command (nothing is read); ``nodes`` the checked entries, tree by tree (requirement ids sorted, the workspace-wide
    tree last) and in each the reverse of the Kit's order (parents before children, older first), each with its
    ``requirement`` and its ``branch`` (the solution; ``<requirement>/<solution>`` when the workspace has more than one
    tree); ``problems`` what could not be read. Nothing is written: both commands only read."""
    store = workspace / ".os-optics"
    files = sum(1 for p in store.rglob("*") if p.is_file()) if store.is_dir() and not store.is_symlink() else 0
    found: dict[str, Any] = {"available": False, "trees": [], "nodes": [], "problems": [], "store_files": files}
    exe = kit_node_cli()
    if exe is None:
        return found
    found["available"] = True
    if not store.is_dir() or store.is_symlink():
        return found
    schema, why = kit_json(exe, ["node", "schema", "tree"], workspace)
    props = (schema or {}).get("properties") if isinstance(schema, dict) else None
    declared = (((props or {}).get("schema") or {}).get("const"), ((props or {}).get("schema_version") or {}).get("const"))
    if declared != KIT_TREE_SCHEMA:
        found["problems"].append(why or f"the Kit's tree store is {declared[0]} v{declared[1]}, not the pinned "
                                        f"{KIT_TREE_SCHEMA[0]} v{KIT_TREE_SCHEMA[1]}")
        return found
    listing, why = kit_json(exe, ["requirement", "list", "--workspace", str(workspace)], workspace)
    if isinstance(listing, dict) and isinstance(listing.get("requirements"), list):
        trees: list[str | None] = sorted(str(r["id"]) for r in listing["requirements"]
                                         if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("nodes"))
        if isinstance(listing.get("history"), dict) and listing["history"].get("nodes"):
            trees.append(None)
    else:  # a Kit without requirements: its one workspace-wide tree
        found["problems"].append(why or "os-optics-kit requirement list gave no requirements")
        trees = ["(default)"]
    found["trees"] = ["none" if t is None else t for t in trees]
    entries = []
    for tree in trees:
        args = ["node", "log", "--all", "--workspace", str(workspace)]
        if tree != "(default)":
            args += ["--requirement", "none" if tree is None else tree]
        doc, why = kit_json(exe, args, workspace)
        if not isinstance(doc, dict) or doc.get("status") != "COMPLETED" or not isinstance(doc.get("nodes"), list):
            found["problems"].append(why or f"os-optics-kit node log of tree {tree or 'none'} is not a node list")
            continue
        for entry in reversed(doc["nodes"]):  # the Kit lists children before parents, newest first: oldest first here
            node, why = kit_log_entry(entry)
            if node is None:
                found["problems"].append(f"tree {tree or 'none'}: {why}")
                continue
            node["requirement"] = "none" if tree is None else tree
            node["branch"] = node["solution"] if len(trees) == 1 else f"{node['requirement']}/{node['solution']}"
            entries.append(node)
    found["nodes"] = entries
    found["problems"] = found["problems"][:12]
    return found


def run_backs(run: Path, committed: Any = None) -> bool:
    """True when ``run`` is a run the engine reads as current and intact for its own Project (``committed``: that
    Project, already loaded); a configurations run with the engine's configurations reader. Never raises."""
    try:
        if configurations_run(run):
            return not configurations_run_problems(json.loads((run / "project.json").read_text(encoding="utf-8")), run)
        from os_optics.local import load_project, run_freshness

        committed = load_project(run / "project.json") if committed is None else committed
        state = run_freshness(committed, str(run), verify=True)
    except Exception:  # noqa: BLE001 - an unreadable or forged run backs nothing
        return False
    return state.get("freshness") == "CURRENT" and bool((state.get("integrity") or {}).get("consistent"))


def workspace_runs(workspace: Path) -> dict[str, list[Path]]:
    """The saved runs under ``results/`` by the osc1 hash of their own Project (``RUN/project.json``), paths sorted."""
    from os_optics.local import load_project

    results = workspace / "results"
    out: dict[str, list[Path]] = {}
    if not results.is_dir() or results.is_symlink():
        return out
    for manifest in sorted(results.rglob("manifest.json"))[:RUN_SCAN_LIMIT]:
        run = manifest.parent
        if run.parent.name == "configurations" or not (run / "project.json").is_file():
            continue  # one configuration of a configurations run is read with its run
        try:
            out.setdefault(load_project(run / "project.json").content_hash(), []).append(run)
        except Exception:  # noqa: BLE001 - a run whose Project does not load backs nothing
            continue
    return out


def tree_records(workspace: Path) -> dict[str, Any]:
    """The verified design-tree records: the Kit's nodes (``kit_tree``), then the pending records, in their order.

    A Kit node counts only when a run under ``results/`` is a run of the node's Project (its own ``project.json``
    hashes to the node's ``project_hash``) that the engine reads as current and intact; the scorer re-evaluates that
    Project itself and never reads the metrics the node stores. A node that only the Kit committed by itself
    (``auto``: a finished run or study that nobody committed) is not counted. A pending record (hosts without the Kit
    store, ``results/pending-nodes.jsonl``) counts only when it names a run inside the workspace that the engine reads
    as intact and whose own Project hashes to the recorded hash (the Project file may have been edited since; the run
    keeps the copy that was committed). Each verified record is ``{"source", "branch", "project_hash", "run"}`` with
    ``node_id`` (kit) or ``line`` (pending); anything else is counted in ``rejected``."""
    sources, rejected, records = [], 0, []
    verified: dict[Path, bool] = {}  # run_backs of each run, read once however many records name it

    def backs(run: Path, committed: Any = None) -> bool:
        if run not in verified:
            verified[run] = run_backs(run, committed)
        return verified[run]
    kit = kit_tree(workspace)
    if kit["nodes"]:
        sources.append("os-optics-kit node log")
        runs = workspace_runs(workspace)
        for node in kit["nodes"]:
            if node["auto"]:
                continue
            backed = next((run for run in runs.get(node["project_hash"], []) if backs(run)), None)
            if backed is None:
                rejected += 1
                continue
            records.append({"source": "kit", "node_id": node["node_id"], "branch": node["branch"],
                            "project_hash": node["project_hash"], "run": backed})
    pending = workspace / "results" / "pending-nodes.jsonl"
    if pending.is_file():
        from os_optics.local import load_project

        sources.append("results/pending-nodes.jsonl")
        for n, line in enumerate(pending.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            try:
                record = json.loads(line)
                run = inside(workspace, record.get("run"))
                if run is None or not (run / "manifest.json").is_file():
                    raise ValueError("run")
                committed = load_project(run / "project.json")
                if committed.content_hash() != record.get("project_hash"):
                    raise ValueError("hash")
                if not backs(run, committed):
                    raise ValueError("run")
            except Exception:  # noqa: BLE001 - a record that points at nothing real is not counted
                rejected += 1
                continue
            records.append({"source": "pending", "line": n, "branch": record.get("branch") or "main",
                            "project_hash": record["project_hash"], "run": run})
    return {"sources": sources, "records": records, "rejected": rejected, "kit": kit}


def design_tree(workspace: Path, found: dict[str, Any] | None = None) -> dict[str, Any]:
    """Design-tree milestones: the verified records (``tree_records``; ``found``: already read).

    Records of the same design count once, on the branch they were first recorded on. Files in a Kit store
    (``.os-optics/``) are read only through ``os-optics-kit node``; ``store_files`` says how many there are."""
    found = tree_records(workspace) if found is None else found
    nodes, branches, designs = 0, set(), set()
    for record in found["records"]:
        if record["project_hash"] in designs:
            continue  # a design recorded again (on any branch) adds neither a node nor a branch
        designs.add(record["project_hash"])
        branches.add(branch_key(record))
        nodes += 1
    kit = found["kit"]
    listed = len(kit["nodes"])
    return {"source": " + ".join(found["sources"]) or "none", "nodes": nodes, "branches": len(branches),
            "rejected_records": found["rejected"], "kit_nodes_listed": listed,
            "kit_auto_nodes": sum(1 for n in kit["nodes"] if n["auto"]), "kit_problems": kit["problems"][:4],
            "unverified_store_files": kit["store_files"] if not listed else 0}


def configurations_run(run: Path) -> bool:
    """True when ``run`` is a run directory of a Project with configurations."""
    try:
        from os_optics.local.configurations import is_configurations_manifest

        return bool(is_configurations_manifest(json.loads((run / "manifest.json").read_text(encoding="utf-8"))))
    except Exception:  # noqa: BLE001 - not a readable configurations manifest
        return False


def configurations_run_problems(project: dict[str, Any], run: Path) -> list[str]:
    from os_optics.local.configurations import configurations_freshness, run_reader, verify_configurations_run

    try:
        read = run_reader(str(run))
        problems = [str(p) for p in verify_configurations_run(read)]
        state = configurations_freshness(project, read, verify=True)
    except Exception as exc:  # noqa: BLE001 - an unreadable or forged run backs nothing
        return [f"the engine cannot read the configurations run: {type(exc).__name__}"]
    if state.get("freshness") != "CURRENT":
        problems.append(f"the configurations run is {state.get('freshness')} for the delivered Project: "
                        + "; ".join(str(r) for r in (state.get("reasons") or [])[:2]))
    return problems[:4]


@functools.lru_cache(maxsize=None)
def kit_node_cli() -> str | None:
    """The kit executable when it has the ``node`` command (kit#137), else None. Capability, not version, decides
    (asked once per process)."""
    exe = shutil.which("os-optics-kit")
    if exe is None:
        return None
    try:
        done = subprocess.run([exe, "node", "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return exe if done.returncode == 0 else None


def design_tree_cli(workspace: Path, kit: dict[str, Any] | None = None) -> dict[str, Any]:
    """Optional check that the Kit itself lists the workspace's design tree (``kit_tree``; ``kit``: already read).

    ``not_applicable`` when the installed Kit has no ``node`` command: the check never blocks. It passes when
    ``os-optics-kit node log --all`` lists at least one node, fails without a ``.os-optics`` store, and is ``unresolved``
    when the Kit's output cannot be read. It counts what the Kit lists; ``design_tree`` counts what runs back."""
    kit = kit_tree(workspace) if kit is None else kit
    if not kit["available"]:
        return check("design_tree_cli", "not_applicable", "the installed os-optics-kit has no node command (kit#137)")
    if not (workspace / ".os-optics").is_dir():
        return check("design_tree_cli", "fail", "os-optics-kit node is available but the workspace has no .os-optics store")
    count = len(kit["nodes"])
    if not count and kit["problems"]:
        return check("design_tree_cli", "unresolved", "; ".join(kit["problems"][:3]), problems=kit["problems"])
    return check("design_tree_cli", "pass" if count else "fail", f"{count} nodes listed by os-optics-kit node log --all",
                 nodes=count, trees=kit["trees"], problems=kit["problems"])
