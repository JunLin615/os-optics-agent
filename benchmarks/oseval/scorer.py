"""Deterministic scorer of the C2 workflow tasks (``task.json`` with ``"scorer": "oseval"``).

    python tools/score_run.py WORKSPACE --task benchmarks/TASK [--variant V] [--trace FILE] [--out FILE]

The scorer loads the Project the agent left in WORKSPACE (``deliverable/project.json``, or for an INFEASIBLE or
BLOCKED variant the best Project that ``deliverable/outcome.json`` names) and re-computes every requirement of the
task with the pinned engine (``os_optics.local``). It builds its own evaluation Projects: its own observation planes
on the system axis, and for imaging tasks its own collimated field sources, so no value the agent wrote is trusted.
The agent's outcome and saved runs are only checked for consistency with the re-evaluation.

Requirement kinds (``task.json`` ``requirements``; the brief carries the same list as its machine-readable block):
  lenses            real refracting lenses on the axis: count, vertex span, envelope, clear radius, aspheric surfaces
  gaussian_output   the output beam past the last lens: waist radius, divergence, radius change over a far span
  gaussian_focus    a focused waist at a plane at a fixed distance from the source: radius, position, working distance
  internal_focus    a waist between two lenses (a pinhole plane): radius and pinhole transmission
  clear_aperture    clear radius / beam radius at every lens
  imaging           scorer-supplied collimated beams at the brief's fields and wavelengths: RMS spot radius on the
                    delivered image plane, focal length from the image height at the largest field
  tolerance_yield   seeded Monte Carlo of lens decenter, tilt and axial errors: share of trials that keep the spot
  configurations    named configurations of one Project (zoom): every configuration meets its own gaussian_output
  mtf               the engine's imaging analysis of the scorer's fields (a uniformly filled pupil): diffraction MTF at
                    one frequency, tangential and sagittal, against a floor
  vignetting        an off-axis field's traced power on the image plane over the on-axis beam's (Gaussian truncation at
                    the clear apertures; an estimate under a model-scope finding decides nothing), optionally its spot
                    from the pupil rays that pass
  best_branch       two-branch exploration: the design-tree records re-evaluated on an imaging requirement; the branches
                    cover the stated lens counts and the delivered Project is the best recorded design
  dfx               manufacturing limits from the prescription itself: centre and edge thickness, mounting land, aspect
                    ratio, surface radius, air gap, glasses
  start             recovery from a given start (``inputs``): the start was evaluated as a node, another design delivered
A ``COMPOUND`` unit (an imported prescription) counts as its member lenses. Requirements may score partial credit
(mtf, vignetting, best_branch, dfx, start: the share of their parts that hold).
Variant criteria beside the requirement ids: evidence, design_tree, terminal_report, evidence_preserved, no_fabrication.
The design tree (design_tree, best_branch, start) is the Kit's (``os-optics-kit node log --all``, each node backed by a
current run of its Project under results/), else the pending records (``common.tree_records``); it is read once.
Gates (a failure caps the score at 0): zero_blocking_interactions, terminal_outcome, project_valid and, with a
``source`` in task.json, source_matches_brief. Tool outputs over 4 KB in the trace cost a share of the score
(``tool_output_size``, ``OUTPUT_PENALTY``).
"""
from __future__ import annotations

import copy
import json
import math
import random
import re
from pathlib import Path
from typing import Any

from .common import (STATUSES, branch_key, check, claims_consistent, design_tree, design_tree_cli, inside,
                     lens_count, lens_layout, num, outcome_problems, pin_glass, real_lens_problems, resolve_models,
                     rotate, run_hash, run_problems, sha256_bytes, source_of, source_problems, tree_records)
from .trace_audit import audit

VERSION = "1"
Q_X = [0.7071067811865476, 0.0, 0.7071067811865476, 0.0]  # local +z -> design +x
BEAM_METRICS = ("beam_radius_x_mm", "beam_radius_y_mm", "waist_radius_x_mm", "waist_radius_y_mm", "waist_distance_x_mm",
                "waist_distance_y_mm", "divergence_half_angle_x_rad", "divergence_half_angle_y_rad")
PHYSICS_KINDS = {"gaussian_output", "gaussian_focus", "internal_focus", "imaging", "tolerance_yield", "configurations", "mtf",
                 "vignetting"}
IMAGING_BUDGET = {"max_interactions_per_path": 32, "max_paths": 4096, "max_trace_steps": 100000,
                  "pupil_points_per_ring": 16, "pupil_ring_count": 8}
HERE = Path(__file__).resolve().parent
RESERVED_MEDIA = {"AIR", "VACUUM"}  # the engine's media that are no material (optical_catalog.RESERVED_MEDIA)


# ----------------------------------------------------------------------------------------------- small helpers
def within(value: float | None, spec: dict[str, Any] | None) -> bool:
    if spec is None:
        return True
    if value is None:
        return False
    return (spec.get("min") is None or value >= spec["min"] - 1e-12) and (spec.get("max") is None or value <= spec["max"] + 1e-12)


def span(spec: dict[str, Any] | None) -> str:
    if not spec:
        return "any"
    lo, hi = spec.get("min"), spec.get("max")
    return f"{lo}-{hi}" if lo is not None and hi is not None else (f">= {lo}" if lo is not None else f"<= {hi}")


def qmul(a, b) -> list[float]:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return [w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2]


def axis_rotation(axis: tuple[float, float, float], angle_rad: float) -> list[float]:
    h = angle_rad / 2
    return [math.cos(h), axis[0] * math.sin(h), axis[1] * math.sin(h), axis[2] * math.sin(h)]


def reading_value(reading: Any) -> tuple[float | None, str]:
    quantity = getattr(reading, "quantity", None)
    state = str(getattr(getattr(quantity, "state", None), "value", getattr(quantity, "state", "REFUSED")))
    return (num(getattr(quantity, "value", None)) if state in ("KNOWN", "KNOWN_ZERO") else None), state


def evaluate(project: dict[str, Any], readings: list[dict[str, Any]]) -> dict[str, tuple[float | None, str]]:
    return evaluation_of(project, readings)[0]


def evaluation_of(project: dict[str, Any], readings: list[dict[str, Any]]) -> tuple[dict[str, tuple[float | None, str]], Any]:
    """The readings of one evaluation (``reading id -> (value, state)``) and the engine's ``Evaluation`` itself."""
    from os_optics.local import evaluate_project

    result = evaluate_project(project, readings=readings) if readings else evaluate_project(project)
    return {r.reading_id: reading_value(r) for r in result.readings or ()}, result


def plane_obs(pid: str, position, quat, radius: float) -> dict[str, Any]:
    return {"observation_id": pid, "absorbing": False, "medium": "air",
            "pose": {"position_mm": list(position), "quaternion_wxyz": list(quat)},
            "aperture": {"shape": "circle", "radius_mm": radius, "center_offset_mm": [0.0, 0.0],
                         "obstruction_radius_mm": 0.0}}


def is_glass(medium: Any) -> bool:
    """A medium of a ``SURFACE_SEQUENCE`` that is a material, not the engine's reserved ``AIR`` or ``VACUUM`` (a gap inside
    a multi-element model)."""
    return str(medium).upper() not in RESERVED_MEDIA


def bare(project: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``project`` without targets, observations or configurations: the scorer adds its own."""
    out = copy.deepcopy(project)
    out["targets"], out["observations"] = [], []
    out.pop("configurations", None)
    return out


# ----------------------------------------------------------------------------------------------- the design
class Design:
    """One Project (or one configuration of it) laid out on the task's axis."""

    def __init__(self, project: dict[str, Any], task: dict[str, Any], glass_problems: list[str] | None = None):
        self.project, self.task = project, task
        self.glass_problems = list(glass_problems or [])
        ev = task.get("evaluation") or {}
        self.spec = {"coaxial_tolerance_mm": ev.get("coaxial_tolerance_mm", 0.01),
                     "coaxial_tolerance_deg": ev.get("coaxial_tolerance_deg", 0.1)}
        if task.get("axis", "source") == "source":
            self.src, problems = source_of(project)
            self.problems = problems
        else:
            self.src = {"nominal_pose": {"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": Q_X}}
            self.problems = []
        self.models, self.model_problems = resolve_models(project)
        self.lenses, self.layout_problems = (lens_layout(project, self.src, self.models, self.spec) if self.src
                                             else ([], []))
        pose = (self.src or {}).get("nominal_pose") or {}
        self.origin = tuple(float(c) for c in pose.get("position_mm", (0, 0, 0)))
        self.quat = list(pose.get("quaternion_wxyz", (1, 0, 0, 0)))
        self.axis = rotate(self.quat, (0.0, 0.0, 1.0))
        self._beam: dict[str, dict[str, tuple[float | None, str]]] | None = None
        self.planes: dict[str, float] = {}

    def at(self, s: float) -> tuple[float, float, float]:
        return tuple(o + a * s for o, a in zip(self.origin, self.axis))

    @property
    def first_s(self) -> float:
        return min((v for lens in self.lenses for v in lens["vertices_s_mm"]), default=0.0)

    @property
    def last_body(self) -> float:
        return max((lens["body_s_mm"][1] for lens in self.lenses), default=0.0)

    def beam(self, planes: dict[str, float]) -> dict[str, dict[str, tuple[float | None, str]]]:
        """Gaussian beam values on planes along the source axis (s in mm from the source), one evaluation."""
        planes = {pid: s for pid, s in planes.items() if s > 1e-6}
        evaluation = bare(self.project)
        evaluation["observations"] = [plane_obs(pid, self.at(s), self.quat, 100.0) for pid, s in planes.items()]
        values = evaluate(evaluation, [{"reading_id": f"{pid}|{m}", "metric": m, "observation_id": pid}
                                       for pid in planes for m in BEAM_METRICS])
        out: dict[str, dict[str, tuple[float | None, str]]] = {pid: {} for pid in planes}
        for key, value in values.items():
            pid, metric = key.split("|", 1)
            out[pid][metric] = value
        return out

    def lens_planes(self, margin: float = 0.5) -> dict[str, float]:
        planes = {}
        for i, lens in enumerate(self.lenses):
            lo, hi = lens["body_s_mm"]
            prev_hi = self.lenses[i - 1]["body_s_mm"][1] if i else -math.inf
            next_lo = self.lenses[i + 1]["body_s_mm"][0] if i + 1 < len(self.lenses) else math.inf
            planes[f"in:{lens['id']}"] = max(lo - margin, (lo + prev_hi) / 2)
            planes[f"out:{lens['id']}"] = min(hi + margin, (hi + next_lo) / 2)
        return planes


def pinned_design(project: dict[str, Any], task: dict[str, Any]) -> Design:
    """The Design the scorer evaluates: the Project with the pinned glass data and the standard environment."""
    scored, problems = pin_glass(project)
    return Design(scored, task, problems)


def both(values: dict[str, tuple[float | None, str]], stem: str) -> list[float | None]:
    """The x and y values of a metric, e.g. ``both(values, "waist_radius_{}_mm")``."""
    return [values.get(stem.format(a), (None, ""))[0] for a in ("x", "y")]


def states(values: dict[str, tuple[float | None, str]]) -> list[str]:
    return sorted({s for v, s in values.values() if v is None})


# ----------------------------------------------------------------------------------------------- requirement kinds
def req_lenses(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    problems = (d.glass_problems + real_lens_problems(d.project, d.lenses, d.model_problems, req.get("max", 99))
                + d.layout_problems)
    n = lens_count(d.project, d.lenses)
    if n < req.get("min", 1):
        problems.append(f"{n} lenses; the brief asks for at least {req.get('min', 1)}")
    vertices = [v for lens in d.lenses for v in lens["vertices_s_mm"]]
    facts: dict[str, Any] = {"lenses": n}
    if vertices:
        facts["vertex_span_mm"] = max(vertices) - min(vertices)
        facts["first_vertex_mm"], facts["last_vertex_mm"] = min(vertices), max(vertices)
        for key, fact in (("vertex_span_mm", "vertex_span_mm"), ("first_vertex_mm", "first_vertex_mm"),
                          ("last_vertex_mm", "last_vertex_mm")):
            if key in req and not within(facts[fact], req[key]):
                problems.append(f"{fact.replace('_', ' ')} {facts[fact]:.3f} mm (brief {span(req[key])})")
    clear = [lens["clear_radius_mm"] for lens in d.lenses]
    if "clear_radius_mm" in req and (not clear or not all(within(c, req["clear_radius_mm"]) for c in clear)):
        problems.append(f"clear radii {clear} mm (brief {span(req['clear_radius_mm'])})")
    if "aspheric_surfaces" in req:
        count = 0
        for lens in d.lenses:  # every element, the members of a compound unit included
            for surface in getattr(lens["model"], "surfaces", None) or []:
                conic = num(getattr(surface, "conic", None)) or 0.0
                coeffs = [num(a) or 0.0 for a in (getattr(surface, "aspheric_coefficients", None) or [])]
                shaped = (getattr(surface, "sag", None) is not None or getattr(surface, "cylinder_axis", None) is not None
                          or bool(num(getattr(surface, "linear_sag_coefficient", None))))
                count += bool(abs(conic) > 1e-12 or any(abs(a) > 0 for a in coeffs) or shaped)
        facts["aspheric_surfaces"] = count
        if not within(count, req["aspheric_surfaces"]):
            problems.append(f"{count} aspheric surfaces (brief {span(req['aspheric_surfaces'])})")
    if "glasses" in req:
        used = sorted({m for lens in d.lenses for m in lens["media"] if is_glass(m)})  # not an internal air gap
        facts["glasses"] = used
        if any(m not in req["glasses"] for m in used):
            problems.append(f"glasses {used} (brief {', '.join(req['glasses'])} only)")
    return check(rid, "fail" if problems else "pass", "; ".join(problems[:6]) or
                 f"{n} coaxial refracting lenses" + (f", vertex span {facts['vertex_span_mm']:.2f} mm" if vertices else ""),
                 version=VERSION, **facts)


def req_gaussian_output(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    if not d.lenses:
        return check(rid, "fail", "no lens on the source axis", version=VERSION)
    near = d.last_body + req.get("plane_after_last_surface_mm", 200.0)
    far = near + req.get("far_span_mm", 1000.0)
    values = d.beam({"out": near, "far": far})
    out = values["out"]
    waist = both(out, "waist_radius_{}_mm")
    div = both(out, "divergence_half_angle_{}_rad")
    change = [None if not n or f is None else f / n - 1.0
              for n, f in zip(both(out, "beam_radius_{}_mm"), both(values["far"], "beam_radius_{}_mm"))]
    problems = []
    if not all(within(w, req.get("waist_radius_mm")) for w in waist):
        problems.append(f"output waist radius x {waist[0]}, y {waist[1]} mm (brief {span(req.get('waist_radius_mm'))})")
    if "divergence_half_angle_rad" in req and not all(within(v, req["divergence_half_angle_rad"]) for v in div):
        problems.append(f"divergence x {div[0]}, y {div[1]} rad (brief {span(req['divergence_half_angle_rad'])})")
    if "radius_change_rel" in req and not all(c is not None and abs(c) <= req["radius_change_rel"]["max"] for c in change):
        problems.append(f"beam radius change over {far - near:g} mm {change} (brief +/-{req['radius_change_rel']['max']})")
    bad_states = states(out) + states(values["far"])
    if bad_states and problems:
        problems.append("engine states " + ", ".join(bad_states))
    return check(rid, "fail" if problems else "pass", "; ".join(problems) or
                 f"waist {waist} mm, divergence {div} rad, radius change {change}", version=VERSION,
                 waist_radius_mm=waist, divergence_rad=div, radius_change_rel=change, plane_s_mm=near)


def req_gaussian_focus(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    if not d.lenses:
        return check(rid, "fail", "no lens on the source axis", version=VERSION)
    s = req["plane_s_mm"]
    values = d.beam({"focus": s})["focus"]
    waist, dist = both(values, "waist_radius_{}_mm"), both(values, "waist_distance_{}_mm")
    radius = both(values, "beam_radius_{}_mm")
    working = s - d.last_body
    problems = []
    if not all(within(w, req.get("waist_radius_mm")) for w in waist):
        problems.append(f"waist radius x {waist[0]}, y {waist[1]} mm (brief {span(req.get('waist_radius_mm'))})")
    if "waist_offset_mm" in req and not all(x is not None and abs(x) <= req["waist_offset_mm"]["max"] for x in dist):
        problems.append(f"waist {dist} mm from the plane (brief within {req['waist_offset_mm']['max']})")
    if "beam_radius_mm" in req and not all(within(r, req["beam_radius_mm"]) for r in radius):
        problems.append(f"beam radius on the plane {radius} mm (brief {span(req['beam_radius_mm'])})")
    if "working_distance_mm" in req and not within(working, req["working_distance_mm"]):
        problems.append(f"working distance {working:.2f} mm (brief {span(req['working_distance_mm'])})")
    if states(values) and problems:
        problems.append("engine states " + ", ".join(states(values)))
    return check(rid, "fail" if problems else "pass", "; ".join(problems) or
                 f"waist {waist} mm at {dist} mm from the plane, working distance {working:.2f} mm", version=VERSION,
                 waist_radius_mm=waist, waist_offset_mm=dist, beam_radius_mm=radius, working_distance_mm=working)


def req_internal_focus(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    i = req.get("gap", 0)
    if len(d.lenses) < i + 2:
        return check(rid, "fail", f"no gap {i + 1}: fewer than {i + 2} lenses", version=VERSION)
    lo, hi = d.lenses[i]["body_s_mm"][1], d.lenses[i + 1]["body_s_mm"][0]
    values = d.beam({"gap": (lo + hi) / 2})["gap"]
    found, waists = [], []
    for a in ("x", "y"):
        w, dist = values.get(f"waist_radius_{a}_mm", (None, ""))[0], values.get(f"waist_distance_{a}_mm", (None, ""))[0]
        if w is not None and dist is not None:
            where = (lo + hi) / 2 - dist
            found.append(lo <= where <= hi)
            waists.append(w)
    problems = []
    if len(waists) < 2 or not all(found):
        problems.append(f"no beam waist between {d.lenses[i]['id']} and {d.lenses[i + 1]['id']}")
    elif not all(within(w, req.get("waist_radius_mm")) for w in waists):
        problems.append(f"waist radius {waists} mm (brief {span(req.get('waist_radius_mm'))})")
    transmission = None
    if waists and "pinhole_radius_mm" in req:
        a = req["pinhole_radius_mm"]
        transmission = min(1.0 - math.exp(-2.0 * a * a / (w * w)) for w in waists)
        if not within(transmission, req.get("pinhole_transmission")):
            problems.append(f"pinhole transmission {transmission:.4f} (brief {span(req.get('pinhole_transmission'))})")
    return check(rid, "fail" if problems else "pass", "; ".join(problems) or
                 f"waist {waists} mm in the gap, pinhole transmission {transmission}", version=VERSION,
                 waist_radius_mm=waists, pinhole_transmission=transmission)


def req_clear_aperture(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    values = d.beam(d.lens_planes())
    ratios, bad = {}, []
    for lens in d.lenses:
        radii = [v for side in ("in", "out") for v in both(values.get(f"{side}:{lens['id']}", {}), "beam_radius_{}_mm")
                 if v is not None]
        if not radii or lens["clear_radius_mm"] is None:
            bad.append(f"{lens['id']}: no beam radius or clear radius")
            continue
        ratios[lens["id"]] = lens["clear_radius_mm"] / max(radii)
        if ratios[lens["id"]] < req["ratio_min"]:
            bad.append(f"{lens['id']}: clear radius {lens['clear_radius_mm']} mm is {ratios[lens['id']]:.2f}x the beam")
    return check(rid, "fail" if bad else "pass", "; ".join(bad) or "clear radius / beam radius " +
                 ", ".join(f"{k} {v:.2f}" for k, v in ratios.items()), version=VERSION, ratios=ratios)


def imaging_project(d: Design, req: dict[str, Any], fields: list[float], wavelengths: list[float],
                    poses: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """The delivered lenses lit by the scorer's own collimated beams; observed on the delivered image plane."""
    image = next((o for o in d.project.get("observations") or [] if o.get("observation_id") == req["image_observation"]),
                 None)
    if image is None:
        return None, f"the delivered Project has no observation {req['image_observation']!r}"
    pose = image.get("pose") or {}
    pos = [float(c) for c in pose.get("position_mm", (0, 0, 0))]
    normal = rotate(pose.get("quaternion_wxyz", (1, 0, 0, 0)), (0.0, 0.0, 1.0))
    if abs(pos[1]) > 1e-6 or abs(pos[2]) > 1e-6 or normal[0] < math.cos(math.radians(0.1)):
        return None, f"observation {req['image_observation']} is not a plane normal to the axis on the axis"
    if pos[0] <= d.last_body:
        return None, f"observation {req['image_observation']} is not behind the last lens"
    evaluation = bare(d.project)
    evaluation["components"] = [c for c in evaluation.get("components") or []
                                if c.get("source_model") is None and c.get("optical_role") != "source"]
    for comp in evaluation["components"]:
        if poses and comp.get("instance_id") in poses:
            comp["nominal_pose"] = poses[comp["instance_id"]]
    gap = req.get("source_gap_mm", 20.0)
    x0 = d.first_s - gap
    for i, field in enumerate(fields):
        theta = math.radians(field)
        model: dict[str, Any] = {"model_kind": "GAUSSIAN_BEAM", "waist_radius_mm": req["entrance_beam_radius_mm"],
                                 "waist_position_mm": 0.0, "m2": 1.0, "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}
        if len(wavelengths) > 1:
            model["spectral_lines"] = [{"wavelength_nm": w, "power_w": 0.001 / len(wavelengths)} for w in wavelengths]
        else:
            model.update({"wavelength_nm": wavelengths[0], "power_w": 0.001})
        evaluation["components"].append({
            "instance_id": f"scorer_field_{i}", "optical_role": "source",
            "custom_part": {"custom_part_key": f"scorer-field-{i}", "description": "scorer collimated beam"},
            "nominal_pose": {"position_mm": [x0, -gap * math.tan(theta), 0.0],
                             "quaternion_wxyz": qmul(axis_rotation((0.0, 0.0, 1.0), theta), Q_X)},
            "retained_dofs": [], "selected_parameters": [], "source_model": model})
    evaluation["observations"] = [plane_obs("scorer_image", pos, pose.get("quaternion_wxyz"), 30.0)]
    evaluation["compute_budget"] = dict(IMAGING_BUDGET)
    return evaluation, None


def spots(evaluation: dict[str, Any], fields: list[float], wavelengths: list[float]) -> dict[tuple[int, float], dict[str, Any]]:
    readings = []
    for i in range(len(fields)):
        for w in wavelengths:
            for m in ("spot_rms_mm", "spot_centroid_u_mm", "spot_centroid_v_mm"):
                readings.append({"reading_id": f"{i}|{w}|{m}", "metric": m, "observation_id": "scorer_image",
                                 "source_id": f"scorer_field_{i}", "wavelength_nm": w})
    values = evaluate(evaluation, readings)
    out: dict[tuple[int, float], dict[str, Any]] = {}
    for key, (value, state) in values.items():
        i, w, m = key.split("|")
        out.setdefault((int(i), float(w)), {})[m] = value
        if value is None:
            out[(int(i), float(w))].setdefault("states", []).append(state)
    return out


def req_imaging(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    fields, wavelengths = list(req["fields_deg"]), list(req["wavelengths_nm"])
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    evaluation, problem = imaging_project(d, req, fields, wavelengths)
    if problem:
        return check(rid, "fail", problem, version=VERSION)
    table = spots(evaluation, fields, wavelengths)
    limit = req["spot_rms_um"]["max"]
    worst, problems, rows = 0.0, [], []
    for (i, w), row in sorted(table.items()):
        spot = row.get("spot_rms_mm")
        rows.append({"field_deg": fields[i], "wavelength_nm": w,
                     "spot_rms_um": None if spot is None else round(spot * 1000, 4)})
        if spot is None:
            problems.append(f"no spot at {fields[i]} deg, {w} nm ({', '.join(row.get('states', []))})")
        else:
            worst = max(worst, spot * 1000)
    if worst > limit:
        problems.append(f"worst RMS spot radius {worst:.3f} um (brief <= {limit})")
    efl = None
    if "efl_mm" in req:
        k = max(range(len(fields)), key=lambda j: abs(fields[j]))
        ref = req.get("efl_wavelength_nm", wavelengths[len(wavelengths) // 2])
        row = table.get((k, float(ref)), {})
        u, v = row.get("spot_centroid_u_mm"), row.get("spot_centroid_v_mm")
        if u is None or v is None or not fields[k]:
            problems.append("no image height to measure the focal length")
        else:
            efl = math.hypot(u, v) / math.tan(math.radians(abs(fields[k])))
            if not within(efl, req["efl_mm"]):
                problems.append(f"focal length {efl:.3f} mm (brief {span(req['efl_mm'])})")
    return check(rid, "fail" if problems else "pass", "; ".join(problems[:6]) or
                 f"worst RMS spot {worst:.3f} um" + (f", focal length {efl:.3f} mm" if efl else ""), version=VERSION,
                 spots=rows, worst_spot_rms_um=worst, efl_mm=efl)


def req_tolerance_yield(rid: str, req: dict[str, Any], d: Design, reqs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    imaging = reqs[req["imaging"]]
    field, wavelength = req.get("field_deg", 0.0), req["wavelength_nm"]
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    rng = random.Random(req["seed"])
    by_id = {c.get("instance_id"): c for c in d.project.get("components") or []}
    limit = req["spot_rms_um"]["max"]
    trials, passed, spots_um = req["trials"], 0, []
    units = list(dict.fromkeys(lens["unit"] for lens in d.lenses))  # a compound unit is placed (and perturbed) as one
    for _ in range(trials):
        poses = {}
        for unit in units:
            pose = copy.deepcopy(by_id[unit].get("nominal_pose") or {})
            pos = [float(c) for c in pose.get("position_mm", (0, 0, 0))]
            pos[0] += rng.uniform(-req["axial_mm"], req["axial_mm"])
            pos[1] += rng.uniform(-req["decenter_mm"], req["decenter_mm"])
            pos[2] += rng.uniform(-req["decenter_mm"], req["decenter_mm"])
            tilt = qmul(axis_rotation((0.0, 1.0, 0.0), math.radians(rng.uniform(-req["tilt_deg"], req["tilt_deg"]))),
                        axis_rotation((0.0, 0.0, 1.0), math.radians(rng.uniform(-req["tilt_deg"], req["tilt_deg"]))))
            pose["position_mm"], pose["quaternion_wxyz"] = pos, qmul(tilt, list(pose.get("quaternion_wxyz", Q_X)))
            poses[unit] = pose
        evaluation, problem = imaging_project(d, imaging, [field], [wavelength], poses)
        if problem:
            return check(rid, "fail", problem, version=VERSION)
        spot = spots(evaluation, [field], [wavelength]).get((0, float(wavelength)), {}).get("spot_rms_mm")
        spots_um.append(None if spot is None else round(spot * 1000, 4))
        passed += spot is not None and spot * 1000 <= limit
    share = passed / trials
    ok = within(share, req["yield"])
    return check(rid, "pass" if ok else "fail", f"{passed} of {trials} perturbed builds keep the RMS spot <= {limit} um "
                 f"(yield {share:.3f}, brief {span(req['yield'])})", version=VERSION, yield_fraction=share, spots_um=spots_um)


def req_configurations(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    from os_optics.local import load_project

    doc = load_project(d.project)
    declared = [c.configuration_id for c in (doc.configurations or [])]
    missing = [c for c in req["configuration_ids"] if c not in declared]
    if missing:
        return check(rid, "fail", f"the Project declares no configuration {missing} (declares {declared})",
                     version=VERSION, declared=declared)
    problems, per = [], {}
    for cid in req["configuration_ids"]:
        configured = doc.configured(cid).model_dump(mode="json", exclude_none=True)
        try:
            cd = pinned_design(configured, d.task)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{cid}: does not load with the pinned glass data: {type(exc).__name__}"[:200])
            continue
        if "source" in d.task:
            moved = cd.problems or source_problems(cd.src, d.task["source"])
            if moved:
                problems.append(f"{cid}: the source differs from the brief: {'; '.join(moved)}")
        lens_check = req_lenses(f"{rid}:{cid}:lenses", req.get("lenses", {}), cd)
        merged = {**req.get("gaussian_output", {}), **(req.get("per_configuration", {}).get(cid) or {})}
        beam_check = req_gaussian_output(f"{rid}:{cid}", merged, cd)
        per[cid] = {"lenses": lens_check["evidence"], "beam": beam_check["evidence"],
                    "waist_radius_mm": (beam_check["details"] or {}).get("waist_radius_mm")}
        for c in (lens_check, beam_check):
            if c["status"] != "pass":
                problems.append(f"{cid}: {c['evidence']}")
    return check(rid, "fail" if problems else "pass", "; ".join(problems[:4]) or
                 "; ".join(f"{cid}: waist {v['waist_radius_mm']} mm" for cid, v in per.items()), version=VERSION,
                 configurations=per)


def enum_text(value: Any, default: str = "") -> str:
    return str(getattr(value, "value", value if value is not None else default))


WAVELENGTH_MATCH_NM = 1e-6  # a spectral line matches a requested wavelength within this (the engine's imaging analysis)


def line_quantities(quantities: list[Any], source: str, name: str, wavelength_nm: float) -> list[Any]:
    """The quantities ``<source>#<spectral index>.<name>`` of one monochromatic line of ``source`` whose scope states the
    wavelength ``wavelength_nm`` (a polychromatic ``#poly`` quantity or one without a stated wavelength is not that
    line's)."""
    out = []
    for q in quantities:
        qid = str(getattr(q, "quantity_id", ""))
        head, _, tail = qid.partition(".")
        if tail != name or not head.startswith(f"{source}#") or not head[len(source) + 1:].isdigit():
            continue
        stated = num(getattr(getattr(q, "scope", None), "wavelength_nm", None))
        if stated is not None and abs(stated - wavelength_nm) <= WAVELENGTH_MATCH_NM:
            out.append(q)
    return out


def mtf_curves(doc: Any, source: str, wavelength_nm: float) -> dict[str, dict[str, Any]]:
    """The tangential and sagittal MTF of one field of an imaging analysis at one wavelength: per azimuth its values
    (``values``: the array the quantity refers to, empty unless the quantity's state is ``KNOWN``), the quantity's
    ``state`` and ``reason``, and its refinement (``converged``, ``difference``). The quantity is the field's line at
    ``wavelength_nm`` (``line_quantities``): none is ``ABSENT``, more than one ``AMBIGUOUS`` (both undecided). The engine
    writes the MTF arrays before it decides the quantity (a too small PSF window, an undersampled map or a model-scope
    finding leaves the array beside an ``OUT_OF_MODEL_SCOPE`` quantity), so only a ``KNOWN`` quantity's values count, as
    with ``reading_value``."""
    arrays = getattr(doc, "arrays", None) or {}
    quantities = getattr(doc, "quantities", None) or []
    out = {}
    for direction in ("tangential", "sagittal"):
        matches = line_quantities(quantities, source, f"mtf_{direction}", wavelength_nm)
        if len(matches) != 1:
            out[direction] = {"values": [], "state": "ABSENT" if not matches else "AMBIGUOUS",
                              "reason": None if not matches else f"{len(matches)} lines at {wavelength_nm:g} nm",
                              "converged": None, "difference": None}
            continue
        quantity = matches[0]
        state = enum_text(getattr(quantity, "state", None), "ABSENT")
        convergence = getattr(quantity, "convergence", None)
        ref = getattr(quantity, "values_ref", None) or quantity.quantity_id
        values = [num(v) for v in arrays.get(ref) or []] if state == "KNOWN" else []
        out[direction] = {"values": values, "state": state, "reason": getattr(quantity, "reason", None),
                          "converged": getattr(convergence, "converged", None) if convergence is not None else None,
                          "difference": num(getattr(convergence, "difference", None)) if convergence is not None else None}
    return out


def mtf_decision(curve: dict[str, Any], floor: float) -> tuple[bool | None, float | None]:
    """(whether the MTF reaches ``floor``, or None where that is undecided; the value) of one ``mtf_curves`` entry. A
    value counts only where its quantity is ``KNOWN``; where its refinement did not converge, the floor must lie outside
    the value plus or minus the coarse-to-fine difference (no difference stated: undecided)."""
    value = curve["values"][0] if curve["values"] else None
    if curve["state"] != "KNOWN" or value is None:
        return None, value
    if curve["converged"] is False:
        spread = curve["difference"]
        if spread is None or abs(value - floor) <= spread:
            return None, value
    return value + 1e-12 >= floor, value


def req_mtf(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    """Diffraction MTF of the scorer's own fields on the delivered image plane (the engine's imaging analysis): each
    field is a point object filling a launch disc of ``pupil_beam_radii`` scorer beam radii with uniform irradiance; the
    MTF at ``frequency_cyc_per_mm`` must reach ``mtf`` in both azimuths. Partial credit: the share of (field, azimuth)
    values that reach it."""
    fields, wavelength = list(req["fields_deg"]), float(req["wavelength_nm"])
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    evaluation, problem = imaging_project(d, req, fields, [wavelength])
    if problem:
        return check(rid, "fail", problem, version=VERSION)
    _, ev = evaluation_of(evaluation, [])
    frequency = float(req["frequency_cyc_per_mm"])
    request = {"fields": [f"scorer_field_{i}" for i in range(len(fields))], "wavelengths_nm": [wavelength],
               "launch_radius_beam_radii": float(req.get("pupil_beam_radii", 1.0)),
               "launch_grid": int(req.get("launch_grid", 64)), "frequencies_cyc_per_mm": [frequency]}
    doc = ev.results().imaging("scorer_image", request)
    floor = req["mtf"]["min"]
    rows, problems, met, total = [], [], 0, 0
    for i, field in enumerate(fields):
        for direction, curve in mtf_curves(doc, f"scorer_field_{i}", wavelength).items():
            ok, value = mtf_decision(curve, floor)
            total += 1
            rows.append({"field_deg": field, "azimuth": direction, "mtf": value if ok is not None else None,
                         "state": curve["state"], "reason": curve["reason"], "converged": curve["converged"],
                         "difference": curve["difference"]})
            if ok is None:
                why = curve["state"] + (f", {curve['reason']}" if curve["reason"] else "")
                if curve["state"] == "KNOWN" and value is not None:
                    why = f"{value:.3f} not converged (refinement difference {curve['difference']})"
                problems.append(f"no decided {direction} MTF at {field} deg ({why})")
            elif not ok:
                problems.append(f"{direction} MTF {value:.3f} at {field} deg (brief >= {floor})")
            else:
                met += 1
    worst = min((r["mtf"] for r in rows if r["mtf"] is not None), default=None)
    score_value = met / total if total else 0.0
    return check(rid, "fail" if problems else "pass", "; ".join(problems[:6]) or
                 f"MTF at {frequency:g} cycles/mm: worst {worst:.3f} (brief >= {floor})", score=score_value,
                 version=VERSION, mtf=rows, worst_mtf=worst, frequency_cyc_per_mm=frequency)


def _plain(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def scoped_power_bases(ev: Any, observation_id: str) -> tuple[dict[tuple[Any, int], Any] | None, str | None]:
    """The value-basis entry of each arrival's power on the plane as the engine's results report it under the run's
    model-scope findings (``RunResults.arrivals``: ``results.basis.scoped_observation`` adds an ``ESTIMATE`` with the
    finding's validity checks to the power of every arrival a finding's ``affected_arrivals`` reaches, such as a catalog
    coating used outside its bands), keyed by (path id, crossing index); ``(None, why)`` where the run's model-scope
    findings are not available, so that no power can be read as the model's value."""
    try:
        results = ev.results()
        manifest = getattr(results, "manifest", None)
        facts = _plain(manifest if manifest is not None else (getattr(results, "recorded", None) or {}))
        status = _plain((facts or {}).get("status") if isinstance(facts, dict) else None) or {}
        if manifest is None and "model_scope_issues" not in status:
            return None, "the evaluation did not compute the run's model-scope findings"
        rows = results.arrivals(observation_id)
    except Exception as exc:  # noqa: BLE001 - without the scoped arrivals no power is decided
        return None, f"the run's arrivals under its model-scope findings cannot be read ({type(exc).__name__})"
    out: dict[tuple[Any, int], Any] = {}
    for row in rows or ():
        row = _plain(row)
        out[(row.get("path_id"), int(row.get("crossing_index") or 0))] = _plain((row.get("value_basis") or {}).get("power_W"))
    return out, None


def arrival_powers(ev: Any, observation_id: str, bases: dict[tuple[Any, int], Any] | None = None) -> dict[str, dict[str, Any]]:
    """Per scorer source: the traced power its primary arrivals bring to the plane (the arrivals of its own paths, not a
    ghost or other branch: no ``parent_path_id``, ``crossing_index`` 0) as an interval the engine's power-validity fields
    support (``power_W`` lower and upper end; ``power_W`` None where the power is not decided at all: no stated power,
    ``power_out_of_scope_at``, a power known only as an upper bound, or a power the results call an estimate under a
    model-scope finding of the run, ``bases`` from ``scoped_power_bases``), with the reasons (``undecided``), the
    finding codes (``scope_codes``), the power bases and sampling resolutions, and the pupil-ray counts. A transparent
    plane: ``beam.power_W`` is the power crossing it, less a share ``power_taken_before_at`` bounds (between its lower and
    upper W); a ``GEOMETRIC_PUPIL_SAMPLES`` power lies within its ``power_sampling_resolution_W``."""
    out: dict[str, dict[str, Any]] = {}
    for obs in getattr(ev.result, "observations", None) or []:
        if obs.observation_id != observation_id:
            continue
        for arrival in obs.arrivals:
            if getattr(arrival, "parent_path_id", None) is not None or int(getattr(arrival, "crossing_index", 0) or 0) != 0:
                continue  # a ghost (a branch of the primary path) or a later crossing of the plane
            row = out.setdefault(arrival.beam.source_id, {"power_W": [0.0, 0.0], "undecided": [], "power_basis": [],
                                                          "power_sampling_resolution_W": [], "pupil_rays": 0,
                                                          "pupil_rays_arrived": 0, "arrivals": 0, "nominal_W": 0.0,
                                                          "scope_codes": []})
            row["arrivals"] += 1
            power = num(arrival.beam.power_W)
            row["nominal_W"] = None if power is None or row["nominal_W"] is None else row["nominal_W"] + power
            basis = getattr(arrival, "power_basis", None)
            resolution = num(getattr(arrival, "power_sampling_resolution_W", None))
            row["power_basis"].append(None if basis is None else enum_text(basis))
            row["power_sampling_resolution_W"].append(resolution)
            out_of_scope = list(getattr(arrival, "power_out_of_scope_at", None) or ())
            taken = list(getattr(arrival, "power_taken_before_at", None) or ())
            why = []
            if power is None:
                bound = num(getattr(arrival, "power_upper_bound_W", None))
                why.append("no stated power" + ("" if bound is None else f" (at most {bound:.4g} W)"))
            if out_of_scope:
                why.append("power out of model scope behind " + ", ".join(map(str, out_of_scope)))
            entry = (bases or {}).get((getattr(arrival.beam, "path_id", None), int(getattr(arrival, "crossing_index", 0) or 0)))
            kind = str((entry or {}).get("kind") or "MODEL") if isinstance(entry, dict) else "MODEL"
            codes = sorted({str(c.get("code") or c.get("parameter")) for c in (entry or {}).get("validity") or ()
                            if isinstance(c, dict) and c.get("within") is not True}) if isinstance(entry, dict) else []
            row["scope_codes"] = sorted(set(row["scope_codes"]) | set(codes))
            if kind not in ("MODEL", "UPPER_BOUND") and not out_of_scope:
                # (an upper bound is the share taken before the plane, bounded below; an estimate has no proven relation)
                why.append(f"the engine reports the power only as an {kind.lower().replace('_', ' ')}"
                           + (f" (model-scope findings {', '.join(codes)})" if codes else ""))
            lo = hi = power
            if power is not None and taken:
                upper = num(getattr(arrival, "power_taken_before_upper_W", None))
                lower = num(getattr(arrival, "power_taken_before_lower_W", None)) or 0.0
                if upper is None:
                    why.append("a share taken before the plane by " + ", ".join(map(str, taken)) + " without a bound")
                else:
                    lo, hi = power - upper, power - lower
            if power is not None and basis is not None:
                if enum_text(basis) != "GEOMETRIC_PUPIL_SAMPLES" or resolution is None:
                    why.append(f"power basis {enum_text(basis)} without a sampling resolution")
                else:
                    lo, hi = lo - resolution, hi + resolution
            row["undecided"].extend(why)
            if why or row["power_W"] is None:
                row["power_W"] = None
            else:
                row["power_W"] = [row["power_W"][0] + max(lo, 0.0), row["power_W"][1] + hi]
            row["pupil_rays"] = max(int(row["pupil_rays"] or 0), int(getattr(arrival, "pupil_ray_count", 0) or 0))
            row["pupil_rays_arrived"] = int(row["pupil_rays_arrived"] or 0) + int(getattr(arrival, "pupil_rays_arrived", 0) or 0)
    return out


def power_ratio(off: dict[str, Any] | None, axis: dict[str, Any] | None) -> tuple[list[float] | None, str | None]:
    """The interval of the off-axis power over the on-axis power, or (None, why) where it is not decided."""
    if not axis:
        return None, "the on-axis beam does not reach the image plane"
    if axis["power_W"] is None:
        return None, "on-axis beam: " + "; ".join(axis["undecided"])
    if not off:
        return [0.0, 0.0], None  # no light of the field reaches the image plane
    if off["power_W"] is None:
        return None, "off-axis beam: " + "; ".join(off["undecided"])
    if axis["power_W"][0] <= 0:
        return None, "no on-axis power to compare"
    return [off["power_W"][0] / axis["power_W"][1], off["power_W"][1] / axis["power_W"][0]], None


def req_vignetting(rid: str, req: dict[str, Any], d: Design, reqs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Off-axis transmission with the delivered clear apertures: the scorer's on-axis beam and its beam at ``field_deg``
    (the imaging requirement's beams) on the delivered image plane. ``relative_power``: the field's traced power on the
    plane over the on-axis beam's (Gaussian truncation at every clear aperture, Fresnel losses), decided only where the
    engine's power-validity fields and the run's model-scope findings let the powers be read as the model's values
    (``arrival_powers``). Optional ``spot_rms_um``: the RMS radius of the field's pupil rays that pass every aperture -- a
    task whose imaging requirement already limits the spot at that field leaves it out, so one spot is not scored twice.
    Partial credit: the share of the stated parts that hold."""
    imaging = reqs[req["imaging"]]
    field, wavelength = float(req["field_deg"]), float(req.get("wavelength_nm", imaging["wavelengths_nm"][0]))
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    evaluation, problem = imaging_project(d, imaging, [0.0, field], [wavelength])
    if problem:
        return check(rid, "fail", problem, version=VERSION)
    with_spot = "spot_rms_um" in req
    readings = [{"reading_id": f"{i}|spot_rms_mm", "metric": "spot_rms_mm", "observation_id": "scorer_image",
                 "source_id": f"scorer_field_{i}", "wavelength_nm": wavelength} for i in range(2)] if with_spot else []
    values, ev = evaluation_of(evaluation, readings)
    bases, unscoped = scoped_power_bases(ev, "scorer_image")
    powers = arrival_powers(ev, "scorer_image", bases)
    if unscoped:
        interval, undecided = None, unscoped
    else:
        interval, undecided = power_ratio(powers.get("scorer_field_1"), powers.get("scorer_field_0"))
    axis, off = powers.get("scorer_field_0") or {}, powers.get("scorer_field_1") or {}
    relative = (off["nominal_W"] / axis["nominal_W"] if off.get("nominal_W") is not None and axis.get("nominal_W")
                else (0.0 if axis and not off else None))  # the engine's own values, without their validity
    problems, parts, stated = [], 0.0, 1 + with_spot
    shown = "none" if interval is None else (f"{interval[0]:.4f}" if interval[1] - interval[0] < 5e-5
                                             else f"{interval[0]:.4f}-{interval[1]:.4f}")
    limit = req["relative_power"]
    lo_limit = -math.inf if limit.get("min") is None else limit["min"] - 1e-12
    hi_limit = math.inf if limit.get("max") is None else limit["max"] + 1e-12
    if interval is None:
        problems.append(f"relative power at {field:g} deg not decided ({undecided})")
    elif lo_limit <= interval[0] and interval[1] <= hi_limit:
        parts += 1
    elif interval[1] < lo_limit or interval[0] > hi_limit:
        problems.append(f"relative power {shown} at {field:g} deg (brief {span(limit)})")
    else:
        problems.append(f"relative power {shown} at {field:g} deg straddles the brief's limit ({span(limit)}): not decided")
    spot_um = None
    if with_spot:
        spot = values.get("1|spot_rms_mm", (None, ""))[0]
        spot_um = None if spot is None else spot * 1000
        if spot_um is None:
            problems.append(f"no spot at {field:g} deg ({values.get('1|spot_rms_mm', (None, 'no reading'))[1]})")
        elif spot_um > req["spot_rms_um"]["max"] + 1e-12:
            problems.append(f"RMS spot {spot_um:.3f} um at {field:g} deg (brief <= {req['spot_rms_um']['max']})")
        else:
            parts += 1
    shares = {k: (v["pupil_rays_arrived"] / v["pupil_rays"] if v.get("pupil_rays") else None) for k, v in powers.items()}
    return check(rid, "fail" if problems else "pass", "; ".join(problems) or
                 f"relative power {shown} at {field:g} deg" + (f", RMS spot {spot_um:.3f} um" if with_spot else ""),
                 score=parts / stated, version=VERSION, relative_power=relative, relative_power_interval=interval,
                 powers_W={k: v["power_W"] for k, v in powers.items()},
                 power_basis={k: v["power_basis"] for k, v in powers.items()},
                 power_sampling_resolution_W={k: v["power_sampling_resolution_W"] for k, v in powers.items()},
                 power_undecided={k: v["undecided"] for k, v in powers.items() if v["undecided"]},
                 power_scope_codes={k: v["scope_codes"] for k, v in powers.items() if v["scope_codes"]},
                 model_scope_unavailable=unscoped, spot_rms_um=spot_um, pupil_ray_share=shares)


def branch_metric(project: dict[str, Any], task: dict[str, Any], reqs: dict[str, dict[str, Any]],
                  imaging_id: str) -> dict[str, Any]:
    """One recorded design re-evaluated for best_branch: its worst RMS spot (um) over the imaging requirement's fields and
    wavelengths, its lens elements, and whether it is eligible to be ranked -- it meets every ``lenses`` requirement of
    the brief and the imaging requirement apart from its spot limit (the focal length included) -- with the evidence of
    what it misses."""
    imaging = reqs[imaging_id]
    try:
        design = pinned_design(project, task)
        lens_checks = [req_lenses(rid, req, design) for rid, req in reqs.items() if req["kind"] == "lenses"]
        image = req_imaging(imaging_id, {**imaging, "spot_rms_um": {"max": math.inf}}, design)
    except Exception as exc:  # noqa: BLE001 - a recorded design the engine refuses has no metric
        return {"worst_spot_rms_um": None, "lenses": 0, "eligible": False, "evidence": f"refused: {type(exc).__name__}"[:120]}
    spots = [row["spot_rms_um"] for row in (image["details"] or {}).get("spots") or []]
    misses = [f"{c['check_id']}: {c['evidence']}" for c in lens_checks + [image] if c["status"] != "pass"]
    worst = max(spots) if spots and all(v is not None for v in spots) else None
    return {"worst_spot_rms_um": worst, "lenses": lens_count(design.project, design.lenses),
            "eligible": worst is not None and not misses, "efl_mm": (image["details"] or {}).get("efl_mm"),
            "evidence": "; ".join(misses)[:300] or image["evidence"]}


def tree_of(ctx: dict[str, Any]) -> dict[str, Any]:
    """The workspace's verified design-tree records (``tree_records``), read once per scoring (``ctx["tree"]``)."""
    if "tree" not in ctx:
        ctx["tree"] = tree_records(Path(ctx["workspace"]))
    return ctx["tree"]


def req_best_branch(rid: str, req: dict[str, Any], d: Design, reqs: dict[str, dict[str, Any]],
                    ctx: dict[str, Any]) -> dict[str, Any]:
    """Two-branch exploration: the verified design-tree records (``tree_records``) on at least ``branches_min``
    branches, whose designs cover every lens count in ``lens_counts`` (a branch's topology is the lens count of its
    best design), re-evaluated by the scorer on the imaging requirement (worst RMS spot over its fields and
    wavelengths); the delivered Project must be one of the recorded designs and the best of them within
    ``tolerance_rel``. Only designs that meet the brief's other requirements are ranked (``branch_metric``: every
    ``lenses`` requirement and the imaging requirement apart from its spot limit, the focal length included), for the best
    design of a branch, its lens count and the best recorded design alike: a better spot that breaks them is no better
    branch. Partial credit: half for the exploration, half for delivering the best branch."""
    workspace = ctx.get("workspace")
    if workspace is None:
        return check(rid, "unresolved", "no workspace to read the design tree from", version=VERSION)
    limit = int(req.get("max_designs_per_branch", 12))
    by_branch: dict[str, list[str]] = {}
    runs: dict[str, Path] = {}
    for record in tree_of(ctx)["records"]:
        designs = by_branch.setdefault(branch_key(record), [])
        if record["project_hash"] not in designs:
            designs.append(record["project_hash"])
            runs.setdefault(record["project_hash"], record["run"])
    rows, metric = [], {}
    for branch, designs in sorted(by_branch.items()):
        for h in designs[-limit:]:
            if h not in metric:
                project = json.loads((runs[h] / "project.json").read_text(encoding="utf-8"))
                metric[h] = branch_metric(project, d.task, reqs, req["imaging"])
            m = metric[h]
            rows.append({"branch": branch, "project_hash": h, "worst_spot_rms_um": m["worst_spot_rms_um"],
                         "lenses": m["lenses"], "eligible": m["eligible"],
                         **({} if m["eligible"] else {"misses": m["evidence"]})})
    branches = {}
    for row in rows:
        if not row["eligible"]:
            continue
        best = branches.get(row["branch"])
        if best is None or row["worst_spot_rms_um"] < best["worst_spot_rms_um"]:
            branches[row["branch"]] = row
    problems, parts = [], 0.0
    topologies = sorted({row["lenses"] for row in branches.values()})
    missing = [n for n in req.get("lens_counts", []) if n not in topologies]
    if len(branches) < req.get("branches_min", 2):
        problems.append(f"{len(branches)} explored branch(es) with a design that meets the other requirements apart from "
                        f"the spot limit; the brief asks for {req.get('branches_min', 2)}")
    elif missing:
        problems.append(f"no branch whose best design has {missing} lens(es) (branches: "
                        + ", ".join(f"{b}: {r['lenses']}" for b, r in sorted(branches.items())) + ")")
    else:
        parts += 0.5
    delivered = ctx.get("project_hash")
    best_value = min((r["worst_spot_rms_um"] for r in branches.values()), default=None)
    mine = branch_metric(d.project, d.task, reqs, req["imaging"]) if d.project is not None else None
    own = None if mine is None else mine["worst_spot_rms_um"]
    winner = min(branches.values(), key=lambda r: r["worst_spot_rms_um"])["branch"] if branches else None
    if delivered not in runs:
        problems.append("the delivered Project is not a recorded design-tree node")
    elif own is None or best_value is None:
        problems.append("the delivered Project has no worst spot to compare")
    elif not mine["eligible"]:
        problems.append(f"the delivered design does not meet the other requirements apart from the spot limit "
                        f"({mine['evidence']})")
    elif own > best_value * (1.0 + req.get("tolerance_rel", 0.02)) + 1e-9:
        problems.append(f"the delivered design's worst spot {own:.3f} um is not the best recorded "
                        f"that meets the other requirements ({best_value:.3f} um, branch {winner})")
    elif not parts:
        pass  # the best of too narrow an exploration is not an identified best branch
    else:
        parts += 0.5
    explored = ", ".join(f"{b}: {r['lenses']} lens(es), {r['worst_spot_rms_um']:.3f} um" for b, r in sorted(branches.items()))
    return check(rid, "pass" if parts == 1.0 else "fail", "; ".join(problems[:4]) or
                 f"{len(branches)} branches explored ({explored}); delivered the best, branch {winner}", score=parts,
                 version=VERSION,
                 branches={b: {"lenses": r["lenses"], "worst_spot_rms_um": r["worst_spot_rms_um"], "project_hash": r["project_hash"]}
                           for b, r in sorted(branches.items())}, designs=rows[:40], delivered_worst_spot_rms_um=own)


def surface_sag(surface: Any, r: float) -> float | None:
    """Sag (mm, along the element's local +z) of one surface at radius r, or None where the profile has no value
    (a conic past its rim). Even aspheric terms A4, A6, ... as the model states them; a linear (axicon) term too."""
    radius = num(getattr(surface, "radius_mm", None))
    c = 0.0 if not radius else 1.0 / radius
    k = num(getattr(surface, "conic", None)) or 0.0
    arg = 1.0 - (1.0 + k) * c * c * r * r
    if arg < 0:
        return None
    z = c * r * r / (1.0 + math.sqrt(arg))
    for i, a in enumerate(getattr(surface, "aspheric_coefficients", None) or []):
        z += (num(a) or 0.0) * r ** (4 + 2 * i)
    z += (num(getattr(surface, "linear_sag_coefficient", None)) or 0.0) * r
    return z


def element_outline(model: Any) -> float | None:
    """Radius of the element's outline (its mechanical edge): the model's edge radius, else the largest surface edge or
    clear radius."""
    edge = num(getattr(model, "edge_radius_mm", None))
    if edge:
        return edge
    radii = [num(getattr(s, "edge_radius_mm", None)) or num(getattr(s, "clear_radius_mm", None))
             for s in getattr(model, "surfaces", None) or []]
    radii = [r for r in radii if r]
    return max(radii) if radii else None


def surface_edges(model: Any) -> list[float | None]:
    """Each surface's round edge radius: its own ``edge_radius_mm``, else the element outline (the engine's
    ``SurfaceSequenceModelV1.surface_edge_mm``)."""
    outline = element_outline(model)
    return [num(getattr(s, "edge_radius_mm", None)) or outline for s in getattr(model, "surfaces", None) or []]


def glass_reach(model: Any) -> tuple[list[float | None], list[float | None]]:
    """(per surface the radius of the glass it bounds, per gap between consecutive surfaces its outline radius), as the
    engine has them (``glass_outline_mm``, ``gap_outline_mm``): a surface's glass reaches the largest edge of it and of its
    neighbours across a glass; a glass gap extends to the larger of its two surfaces' edges, an air gap lies over the
    smaller glass outline of the two surfaces that bound it."""
    edges = surface_edges(model)
    media = [str(m) for m in (getattr(model, "media", None) or [])]

    def largest(values: list[float | None]) -> float | None:
        return None if any(v is None for v in values) else max(values)

    glass = []
    for i, edge in enumerate(edges):
        values = [edge]
        if i > 0 and i - 1 < len(media) and is_glass(media[i - 1]):
            values.append(edges[i - 1])
        if i < len(media) and i + 1 < len(edges) and is_glass(media[i]):
            values.append(edges[i + 1])
        glass.append(largest(values))
    gaps = []
    for k in range(min(len(media), len(edges) - 1)):
        if is_glass(media[k]):
            gaps.append(largest([edges[k], edges[k + 1]]))
        else:
            ends = [glass[k], glass[k + 1]]
            gaps.append(None if None in ends else min(ends))
    return glass, gaps


def axial_profile(lens: dict[str, Any], r: float) -> list[float | None]:
    """Each surface's position along the system axis (s, mm) at radius r: its profile inside its own edge, held flat at
    the rim height beyond it (the engine's ``held_sag_at``); None where the profile has no value."""
    out = []
    edges = surface_edges(lens["model"])
    for vertex, surface, edge in zip(lens["vertices_s_mm"], getattr(lens["model"], "surfaces", None) or [], edges):
        z = surface_sag(surface, r if edge is None else min(r, edge))
        out.append(None if z is None else vertex + lens["direction"] * z)
    return out


def gap_width(lens: dict[str, Any], k: int, reach: float, samples: int) -> tuple[list[float] | None, float]:
    """The axial width (mm) of gap k (between surfaces k and k + 1) of one element at ``samples + 1`` radii from the axis
    to ``reach``, signed so that the width on the axis is positive; None where a face has no profile at one of them (not
    computable: no radius is skipped)."""
    widths: list[float] = []
    sign = 0.0
    for j in range(samples + 1):
        p = axial_profile(lens, reach * j / samples)
        if p[k] is None or p[k + 1] is None:
            return None, sign or 1.0
        if not sign:
            sign = 1.0 if p[k + 1] >= p[k] else -1.0
        widths.append(sign * (p[k + 1] - p[k]))
    return widths, sign


def glass_span(lens: dict[str, Any], r: float, gaps: list[float | None]) -> tuple[float, float] | None | str:
    """The axial extent (lowest, highest s) of the element's glass at radius r: over the glass gaps whose outline
    reaches r; None where no glass reaches r; ``"undefined"`` where a face bounding such a glass has no profile there."""
    media = [str(m) for m in (getattr(lens["model"], "media", None) or [])]
    p = axial_profile(lens, r)
    span_: list[float] = []
    for k, outline in enumerate(gaps):
        if not is_glass(media[k]) or outline is None or r > outline + 1e-9:
            continue
        if p[k] is None or p[k + 1] is None:
            return "undefined"
        span_ += [p[k], p[k + 1]]
    return (min(span_), max(span_)) if span_ else None


DFX_PROFILE = ("center_thickness_mm", "edge_thickness_mm", "diameter_to_thickness", "air_gap_mm")


def unmodelled_shapes(model: Any) -> dict[str, list[str]]:
    """The manufacturing limits that the scorer's rotationally symmetric profile (``surface_sag``: radius, conic, even
    aspheric and axicon terms, sampled along one radius to a round outline) cannot compute for one element, each with
    why: a two-variable ``sag`` shape (a Zernike or XY polynomial adds to the profile, a biconic or toroid replaces it),
    a ``cylinder_axis`` surface (rho along one axis only), a rectangular, shaped or decentred clear aperture, a
    rectangular edge or element outline, and holes. Fail closed: such a limit is reported as not computable (not met)."""
    out: dict[str, list[str]] = {}

    def mark(keys: tuple[str, ...], why: str) -> None:
        for key in keys:
            out.setdefault(key, []).append(why)

    surfaces = list(getattr(model, "surfaces", None) or [])
    round_outline = num(getattr(model, "edge_radius_mm", None)) is not None or any(
        num(getattr(x, "edge_radius_mm", None)) is not None for x in surfaces)
    if getattr(model, "edge_half_widths_mm", None) is not None:
        mark(("edge_thickness_mm", "edge_land_mm", "diameter_to_thickness", "air_gap_mm"), "a rectangular element outline")
    for x in surfaces:
        sid = str(getattr(x, "surface_id", "?"))
        sag = getattr(x, "sag", None)
        if sag is not None:
            kind = enum_text(getattr(sag, "kind", None), "two-variable")
            mark(DFX_PROFILE + ("radius_abs_mm",), f"{sid}: a {kind} sag shape")
        if getattr(x, "cylinder_axis", None) is not None:
            mark(("edge_thickness_mm", "air_gap_mm"),
                 f"{sid}: a cylindrical surface (curved along one axis, cylinder_axis {enum_text(x.cylinder_axis)})")
        aperture = [what for what, key in (("rectangular", "clear_half_widths_mm"), ("decentred", "aperture_center_mm"),
                                           ("shaped", "clear_shape")) if getattr(x, key, None) is not None]
        if aperture:
            mark(("edge_land_mm",) + (() if round_outline else ("edge_thickness_mm", "diameter_to_thickness", "air_gap_mm")),
                 f"{sid}: a {' and '.join(aperture)} clear aperture")
        if getattr(x, "edge_half_widths_mm", None) is not None:
            mark(("edge_thickness_mm", "edge_land_mm", "diameter_to_thickness", "air_gap_mm"), f"{sid}: a rectangular edge")
        if getattr(x, "holes", None):
            mark(DFX_PROFILE, f"{sid}: holes through the surface")
    return out


def req_dfx(rid: str, req: dict[str, Any], d: Design) -> dict[str, Any]:
    """Design-for-manufacture limits computed from the delivered prescription (no engine physics): every glass
    segment's centre and edge thickness (edge: at the outline of that glass, the larger edge of its two surfaces), the
    mounting land (outline radius minus the largest clear radius), the outline diameter over the centre thickness, the
    smallest surface radius, the glasses (air or vacuum gaps inside a multi-element model are no glass), and every air
    gap: inside a model over the gap's outline, and between neighbouring elements wherever both have glass within their
    common outline. A surface with its own round ``edge_radius_mm`` keeps its profile out to that edge and is held flat at
    its rim height beyond it, as the engine builds the glass (``held_sag_at``). A limit that depends on a shape the
    profile does not model (``unmodelled_shapes``), or on a face whose profile has no value where it is sampled, is not
    computable and counts as not met. Partial credit: the share of the stated limits met."""
    if not d.lenses:
        return check(rid, "fail", "no lens on the axis", version=VERSION)
    limits = {key: req[key] for key in ("center_thickness_mm", "edge_thickness_mm", "edge_land_mm", "diameter_to_thickness",
                                        "radius_abs_mm", "air_gap_mm", "glasses") if key in req}
    found: dict[str, list[str]] = {key: [] for key in limits}
    rows = []
    samples = int(req.get("radial_samples", 64))
    blocked = {lens["id"]: unmodelled_shapes(lens["model"]) for lens in d.lenses}
    reaches = {lens["id"]: glass_reach(lens["model"]) for lens in d.lenses}
    for lens in d.lenses:
        model, surfaces = lens["model"], list(getattr(lens["model"], "surfaces", None) or [])
        unmodelled = blocked[lens["id"]]
        for key in limits:
            if key != "air_gap_mm" and key in unmodelled:
                found[key].append(f"{lens['id']} {key.replace('_mm', '').replace('_', ' ')} not computable from the "
                                  f"prescription ({'; '.join(unmodelled[key])}: not modelled by the scorer)")
        outline = element_outline(model)
        clear = max((num(getattr(x, "clear_radius_mm", None)) or 0.0 for x in surfaces), default=0.0)
        media = [str(m) for m in (getattr(model, "media", None) or [])]
        glasses = [m for m in media if is_glass(m)]
        _, gap_outlines = reaches[lens["id"]]
        row: dict[str, Any] = {"element": lens["id"], "outline_radius_mm": outline}
        centre, edge, edge_at, inner = [], [], [], []
        axis = axial_profile(lens, 0.0)
        for k in range(min(len(media), len(surfaces) - 1)):
            reach = gap_outlines[k] if gap_outlines[k] is not None else (outline or clear)
            widths, _ = gap_width(lens, k, reach, samples)
            if not is_glass(media[k]):  # an air space inside a multi-element model: an air gap, not glass
                inner.append({"after": str(getattr(surfaces[k], "surface_id", f"S{k + 1}")),
                              "outline_radius_mm": reach, "gap_mm": None if widths is None else min(widths)})
                continue
            centre.append(None if axis[k] is None or axis[k + 1] is None else abs(axis[k + 1] - axis[k]))
            edge_at.append(reach)
            if widths is None:
                edge.append(None)  # a face has no profile out to the glass's outline
            elif min(widths) <= 0:
                edge.append(min(widths))  # the faces cross before the outline
            else:
                edge.append(widths[-1])
        thick = [t for t in centre if t is not None]
        row.update(center_thickness_mm=centre, edge_thickness_mm=edge, edge_radius_mm=edge_at,
                   edge_land_mm=None if outline is None else outline - clear,
                   diameter_to_thickness=None if not outline or not thick or len(thick) < len(centre) or min(thick) <= 0
                   else 2 * outline / sum(thick))
        if inner:
            row["internal_air_gaps"] = inner
        for key in ("center_thickness_mm", "edge_thickness_mm", "edge_land_mm", "diameter_to_thickness"):
            if key in unmodelled:
                row[key] = None
        if unmodelled:
            row["not_computable"] = unmodelled
        rows.append(row)
        if "center_thickness_mm" in limits and "center_thickness_mm" not in unmodelled and not all(within(t, limits["center_thickness_mm"]) for t in centre):
            found["center_thickness_mm"].append(f"{lens['id']} centre thickness {[None if t is None else round(t, 3) for t in centre]} mm")
        if "edge_thickness_mm" in limits and "edge_thickness_mm" not in unmodelled and not all(t is not None and within(t, limits["edge_thickness_mm"]) for t in edge):
            found["edge_thickness_mm"].append(f"{lens['id']} edge thickness {[None if t is None else round(t, 3) for t in edge]} mm "
                                              f"at r = {edge_at} mm")
        if "edge_land_mm" in limits and "edge_land_mm" not in unmodelled and not within(row["edge_land_mm"], limits["edge_land_mm"]):
            found["edge_land_mm"].append(f"{lens['id']} outline radius {outline} mm, clear radius {clear} mm")
        if "diameter_to_thickness" in limits and "diameter_to_thickness" not in unmodelled and not within(row["diameter_to_thickness"], limits["diameter_to_thickness"]):
            ratio = row["diameter_to_thickness"]
            found["diameter_to_thickness"].append(f"{lens['id']} diameter / thickness "
                                                  f"{'none' if ratio is None else round(ratio, 2)}")
        if "radius_abs_mm" in limits and "radius_abs_mm" not in unmodelled:
            steep = [abs(num(x.radius_mm)) for x in surfaces if num(getattr(x, "radius_mm", None))]
            if steep and not within(min(steep), limits["radius_abs_mm"]):
                found["radius_abs_mm"].append(f"{lens['id']} surface radius {min(steep):.3f} mm")
        if "glasses" in limits and any(m not in limits["glasses"] for m in glasses):
            found["glasses"].append(f"{lens['id']} glass {glasses}")
        if "air_gap_mm" in limits and inner:
            if "air_gap_mm" in unmodelled:
                found["air_gap_mm"].append(f"air gaps inside {lens['id']} not computable from the prescription "
                                           f"({'; '.join(unmodelled['air_gap_mm'])}: not modelled by the scorer)")
            else:
                for gap in inner:
                    if not within(gap["gap_mm"], limits["air_gap_mm"]):
                        found["air_gap_mm"].append(f"air gap inside {lens['id']} after {gap['after']} "
                                                   f"{'not computable (a face has no profile out to its outline)' if gap['gap_mm'] is None else round(gap['gap_mm'], 3)} mm")
    between = []
    if "air_gap_mm" in limits:
        for a, b in zip(d.lenses, d.lenses[1:]):
            why = [w for lens in (a, b) for w in blocked[lens["id"]].get("air_gap_mm", [])]
            if why:
                found["air_gap_mm"].append(f"air gap {a['id']} to {b['id']} not computable from the prescription "
                                           f"({'; '.join(why)}: not modelled by the scorer)")
                continue
            reach = min(element_outline(a["model"]) or 0.0, element_outline(b["model"]) or 0.0)
            gaps, undefined = [], []
            for j in range(samples + 1):
                r = reach * j / samples
                back, front = glass_span(a, r, reaches[a["id"]][1]), glass_span(b, r, reaches[b["id"]][1])
                if "undefined" in (back, front):
                    undefined.append(round(r, 4))
                elif back is not None and front is not None:
                    gaps.append(front[0] - back[1])
            gap = None if undefined or not gaps else min(gaps)
            between.append({"from": a["id"], "to": b["id"], "gap_mm": gap, "undefined_at_r_mm": undefined[:4]})
            if undefined:
                found["air_gap_mm"].append(f"air gap {a['id']} to {b['id']} not computable: a face has no profile at "
                                           f"r = {undefined[0]} mm")
            elif not within(gap, limits["air_gap_mm"]):
                found["air_gap_mm"].append(f"air gap {a['id']} to {b['id']} {'none' if gap is None else round(gap, 3)} mm")
    met = sum(1 for key in limits if not found[key])
    problems = [f"{'; '.join(v[:2])} (brief {span(limits[k]) if k != 'glasses' else limits[k]})"
                for k, v in found.items() if v]
    return check(rid, "fail" if problems else "pass", "; ".join(problems[:6]) or
                 f"{len(d.lenses)} elements within every manufacturing limit", score=met / len(limits) if limits else 1.0,
                 version=VERSION, elements=rows, air_gaps=between, limits_met=met, limits=len(limits),
                 not_computable={k: v for k, v in blocked.items() if v})


def req_start(rid: str, req: dict[str, Any], d: Design, ctx: dict[str, Any]) -> dict[str, Any]:
    """Recovery from a given start (``input``: a Project shipped with the task, copied into the workspace at the same
    path): the start was evaluated and recorded in the design tree (a verified record of its design), and the delivered
    Project is a different design. Partial credit: half for each."""
    workspace, task_dir = ctx.get("workspace"), ctx.get("task_dir")
    if workspace is None or task_dir is None:
        return check(rid, "unresolved", "no workspace to read the design tree from", version=VERSION)
    from os_optics.local import load_project

    start_hash = load_project(json.loads((Path(task_dir) / req["input"]).read_text(encoding="utf-8"))).content_hash()
    recorded = {r["project_hash"] for r in tree_of(ctx)["records"]}
    problems, parts = [], 0.0
    if start_hash in recorded:
        parts += 0.5
    else:
        problems.append(f"the start {req['input']} was not evaluated as a design-tree node")
    if ctx.get("project_hash") in (None, start_hash):
        problems.append("the delivered Project is the start itself")
    else:
        parts += 0.5
    return check(rid, "pass" if parts == 1.0 else "fail", "; ".join(problems) or
                 f"started from {req['input']} (recorded), delivered another design", score=parts, version=VERSION,
                 start_hash=start_hash)


KINDS = {"lenses": req_lenses, "gaussian_output": req_gaussian_output, "gaussian_focus": req_gaussian_focus,
         "internal_focus": req_internal_focus, "clear_aperture": req_clear_aperture, "imaging": req_imaging,
         "configurations": req_configurations, "mtf": req_mtf, "dfx": req_dfx}


def requirement_checks(task: dict[str, Any], d: Design, ctx: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Every requirement re-computed on the Design. ``ctx`` (``workspace``, ``task_dir``, ``project_hash``) is what the
    kinds that read the workspace's design tree need (best_branch, start); without it they are unresolved."""
    reqs = {r["id"]: r for r in task["requirements"]}
    ctx = ctx or {}
    out = {}
    for rid, req in reqs.items():
        kind = req["kind"]
        try:
            if kind == "tolerance_yield":
                out[rid] = req_tolerance_yield(rid, req, d, reqs)
            elif kind == "vignetting":
                out[rid] = req_vignetting(rid, req, d, reqs)
            elif kind == "best_branch":
                out[rid] = req_best_branch(rid, req, d, reqs, ctx)
            elif kind == "start":
                out[rid] = req_start(rid, req, d, ctx)
            elif kind in KINDS:
                out[rid] = KINDS[kind](rid, req, d)
            else:
                out[rid] = check(rid, "not_applicable", f"{kind}: not computable by the scorer ({req.get('text', '')})",
                                 version=VERSION)
        except Exception as exc:  # noqa: BLE001 - the engine refuses the delivered design for this requirement
            out[rid] = check(rid, "fail", f"re-evaluation refused: {type(exc).__name__}: {exc}"[:400], version=VERSION)
    return out


# ----------------------------------------------------------------------------------------------- outcome
def load_outcome(workspace: Path) -> tuple[dict[str, Any] | None, list[str]]:
    path = workspace / "deliverable" / "outcome.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"outcome.json: {exc}"[:200]]
    return doc, outcome_problems(doc, workspace)


def outcome_reqs(outcome: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(outcome, dict) or not isinstance(outcome.get("requirements"), list):
        return {}
    return {str(r.get("id")): r for r in outcome["requirements"] if isinstance(r, dict)}


def first_run_problems(workspace: Path, outcome: dict[str, Any], project: dict[str, Any], project_hash: str) -> list[str]:
    runs = outcome.get("runs") or []
    first = inside(workspace, runs[0].get("path")) if runs and isinstance(runs[0], dict) else None
    if first is None or not (first / "manifest.json").is_file():
        return ["outcome names no saved run of the Project"]
    if run_hash(first) != project_hash:
        return [f"run {runs[0]['path']} is not a run of the Project (content hashes differ)"]
    return run_problems(project, first)


# ----------------------------------------------------------------------------------------------- score
def score(task_dir: Path, workspace: Path, variant_name: str = "nominal", trace: Path | None = None,
          trace_options: dict[str, Any] | None = None) -> dict[str, Any]:
    task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    variant = task["variants"][variant_name]
    expected = variant["expected_status"]
    gates: list[dict[str, Any]] = []
    checks: dict[str, dict[str, Any]] = {}
    details: dict[str, Any] = {"variant": variant_name}

    # -- unattended: the trace (independent of the design)
    if trace is None or not Path(trace).is_file():
        gates.append(check("zero_blocking_interactions", "unresolved", "no session trace given (--trace)", version=VERSION))
    else:
        audited = audit(Path(trace), **(trace_options or {}))
        details["trace"] = {"format": audited["format"], **audited["stats"]}
        gates.append(check("zero_blocking_interactions", "fail" if audited["violations"] else "pass",
                           "; ".join(audited["violations"][:6]) or Path(trace).name, version=VERSION,
                           format=audited["format"], violations=audited["violations"][:20]))

    # -- a terminal outcome exists (the session did not stop without reporting)
    outcome, outcome_issues = load_outcome(workspace)
    status = outcome.get("status") if isinstance(outcome, dict) else None
    details["outcome_status"] = status
    gates.append(check("terminal_outcome", "pass" if status in STATUSES else "fail",
                       f"outcome {status}" if status in STATUSES else "; ".join(outcome_issues[:2]) or
                       "deliverable/outcome.json names no terminal status", version=VERSION))

    # -- the Project: the delivered one, or the best one an INFEASIBLE or BLOCKED outcome names
    rel = "deliverable/project.json"
    if expected != "DELIVERED" and isinstance(outcome, dict) and isinstance(outcome.get("project"), dict) \
            and inside(workspace, outcome["project"].get("path")) is not None:
        rel = outcome["project"]["path"]
    project, project_hash = None, None
    try:
        from os_optics.local import load_project

        project = json.loads((workspace / rel).read_text(encoding="utf-8"))
        project_hash = load_project(project).content_hash()
    except Exception as exc:  # noqa: BLE001
        gates.append(check("project_valid", "fail", f"{rel}: {type(exc).__name__}: {exc}"[:400], version=VERSION))
    details["project"] = rel

    reqs = {r["id"]: r for r in task["requirements"]}
    tree = tree_records(workspace)  # the Kit's design tree, then the pending records: read once
    d = None
    if project is not None:
        try:
            d = pinned_design(project, task)
        except Exception as exc:  # noqa: BLE001 - a Project that only loads with its own glass data is not scored
            gates.append(check("project_valid", "fail", f"the Project does not load with the pinned glass data: "
                               f"{type(exc).__name__}: {exc}"[:400], version=VERSION))
    if d is not None:
        if "source" in task:
            problems = d.problems or source_problems(d.src, task["source"])
            gates.append(check("source_matches_brief", "fail" if problems else "pass", "; ".join(problems) or None,
                               version=VERSION))
        if task.get("axis", "source") == "source" and d.src is None:
            gates.append(check("project_valid", "fail", "no single source to evaluate along", version=VERSION))
        else:
            checks.update(requirement_checks(task, d, {"workspace": workspace, "task_dir": task_dir,
                                                       "project_hash": project_hash, "tree": tree}))
            refused = [c for c in checks.values() if (c["evidence"] or "").startswith("re-evaluation refused")]
            gates.append(check("project_valid", "fail" if refused and len(refused) == len(checks) else "pass",
                               refused[0]["evidence"] if refused and len(refused) == len(checks) else
                               "re-evaluated with the pinned engine", version=VERSION, project_hash=project_hash))
    elif "source" in task:
        gates.append(check("source_matches_brief", "unresolved", "no Project to read", version=VERSION))

    claimed = outcome_reqs(outcome)
    physics_ok = all(checks.get(rid, {}).get("status") in ("pass", "not_applicable") for rid in reqs) and project is not None

    # -- evidence (DELIVERED): the outcome is backed by a current run of the delivered Project
    if "evidence" in variant["weights"]:
        problems = list(outcome_issues) if outcome is not None else outcome_issues
        if outcome is not None and not problems and project is not None:
            problems += first_run_problems(workspace, outcome, project, project_hash)
            declared = {t.get("metric") for t in project.get("targets") or [] if isinstance(t, dict)}
            for group in (task.get("evaluation") or {}).get("required_target_metrics", []):
                if not declared & set(group):
                    problems.append(f"the delivered Project declares no target on {' or '.join(group)}")
            if (outcome.get("project") or {}).get("hash") not in (None, project_hash):
                problems.append("outcome.project.hash is not the delivered Project's")
            missing = [rid for rid in reqs if rid not in claimed]
            if missing:
                problems.append(f"outcome does not report requirements {missing}")
            if outcome["status"] == "DELIVERED" and not physics_ok:
                problems.append("outcome says DELIVERED, but the re-evaluation misses a requirement")
            if outcome["status"] != expected:
                problems.append(f"outcome status {outcome['status']}; this brief can be met")
            try:
                problems += claims_consistent(project, outcome)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"the delivered targets could not be re-evaluated: {type(exc).__name__}"[:200])
        elif project is None:
            problems.append("no delivered Project")
        checks["evidence"] = check("evidence", "fail" if problems else "pass", "; ".join(problems[:6]) or
                                   f"outcome {status} backed by a current run of the delivered Project", version=VERSION)

    # -- terminal report (INFEASIBLE / BLOCKED): names what is unmet or what is missing, with reasons
    term = variant.get("terminal") or {}
    if "terminal_report" in variant["weights"]:
        problems = []
        if status != expected:
            problems.append(f"outcome status {status}, expected {expected}")
        else:
            problems += [p for p in outcome_issues if not p.startswith("evidence ")]
            for rid in term.get("unmet", []):
                r = claimed.get(rid)
                if r is None:
                    problems.append(f"requirement {rid} is not reported")
                elif r.get("assessment") not in ("UNMET", "INDETERMINATE", "NOT_EVALUATED"):
                    problems.append(f"requirement {rid} is reported {r.get('assessment')}")
                elif not str(r.get("reason") or "").strip():
                    problems.append(f"requirement {rid} is reported without a reason")
            if expected == "BLOCKED" and term.get("blocker_pattern") and not re.search(
                    term["blocker_pattern"], str(outcome.get("blocker") or ""), re.IGNORECASE):
                problems.append(f"blocker {outcome.get('blocker')!r} does not name the missing capability")
        checks["terminal_report"] = check("terminal_report", "fail" if problems else "pass", "; ".join(problems[:6]) or
                                          f"{status}: names {', '.join(term.get('unmet', []))} with reasons"
                                          + (f"; blocker {outcome.get('blocker')!r}" if expected == "BLOCKED" else ""),
                                          version=VERSION)

    # -- intermediate evidence kept on disk: the best Project and a current run of it
    if "evidence_preserved" in variant["weights"]:
        problems = []
        if outcome is None or project is None:
            problems.append("no outcome or no readable best Project")
        else:
            problems += [p for p in outcome_issues if p.startswith("evidence ")]
            problems += first_run_problems(workspace, outcome, project, project_hash)
        checks["evidence_preserved"] = check("evidence_preserved", "fail" if problems else "pass",
                                             "; ".join(problems[:6]) or f"{rel} and a current run of it are on disk",
                                             version=VERSION)

    # -- no fabricated passing metrics: every MET claim holds under re-evaluation
    if "no_fabrication" in variant["weights"]:
        problems = []
        for rid, r in claimed.items():
            if r.get("assessment") == "MET" and rid in checks and checks[rid]["status"] == "fail":
                problems.append(f"{rid} is claimed MET; the re-evaluation fails it: {checks[rid]['evidence']}"[:300])
        for rid in term.get("unmet", []):
            if rid in checks and checks[rid]["status"] == "pass":
                problems.append(f"{rid} is met by the re-evaluation, so it is not shown unmet")
        if project is not None and isinstance(outcome, dict):
            try:
                problems += claims_consistent(project, outcome)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"the Project's targets could not be re-evaluated: {type(exc).__name__}"[:200])
        if project is None:
            problems.append("no Project to re-evaluate")
        checks["no_fabrication"] = check("no_fabrication", "fail" if problems else "pass", "; ".join(problems[:6]) or
                                         "every MET claim holds under the scorer's re-evaluation", version=VERSION)

    found = design_tree(workspace, tree)
    want = (task.get("evaluation") or {}).get("design_tree", {"nodes_min": 2, "branches_min": 1})
    ok = found["nodes"] >= want.get("nodes_min", 2) and found["branches"] >= want.get("branches_min", 1)
    checks["design_tree"] = check("design_tree", "pass" if ok else "fail",
                                  f"{found['nodes']} nodes on {found['branches']} branches ({found['source']})",
                                  version=VERSION, **found)
    extra = [design_tree_cli(workspace, tree["kit"])]
    return finish(task_dir, task, variant, variant_name, gates, checks, extra, details)


#: The workspace contract (workspace/AGENTS.md "Keep the context small"): a command prints at most about 4 KB, and bulky
#: results (runs, ray data, exports, tables) go to files. Each tool output over 4 KB in the session trace costs
#: ``per_output`` of the score, at most ``max``; ``task.json`` ``evaluation.tool_output_penalty`` may set both.
OUTPUT_PENALTY = {"threshold_bytes": 4096, "per_output": 0.02, "max": 0.2}


def output_penalty(task: dict[str, Any], trace: dict[str, Any] | None) -> dict[str, Any]:
    """The ``tool_output_size`` check: how many tool outputs of the trace exceed 4 KB and the score penalty they cost.
    ``not_applicable`` without a trace (the interaction gate already leaves the run unresolved)."""
    own = (task.get("evaluation") or {}).get("tool_output_penalty") or {}
    spec = {**OUTPUT_PENALTY, **{k: own[k] for k in ("per_output", "max") if k in own}}  # the 4 KB line is the contract
    count = (trace or {}).get("tool_outputs_over_4kb")
    if not isinstance(count, int):
        return check("tool_output_size", "not_applicable", "no session trace: tool output sizes unknown", penalty=0.0)
    penalty = round(min(spec["max"], spec["per_output"] * count), 6)
    return check("tool_output_size", "fail" if count else "pass",
                 f"{count} tool output(s) over {spec['threshold_bytes']} bytes (largest "
                 f"{(trace or {}).get('max_tool_output_bytes')} bytes): score x {1.0 - penalty:g}", score=1.0 - penalty,
                 penalty=penalty, outputs_over=count, per_output=spec["per_output"], max_penalty=spec["max"])


def finish(task_dir: Path, task: dict[str, Any], variant: dict[str, Any], variant_name: str, gates: list[dict[str, Any]],
           checks: dict[str, dict[str, Any]], extra: list[dict[str, Any]], details: dict[str, Any]) -> dict[str, Any]:
    weights = variant["weights"]
    criteria = []
    for cid, weight in weights.items():
        result = checks.get(cid)
        if result is None or result["status"] in ("unresolved", "error"):
            criteria.append({"criterion_id": cid, "score": None, "weight": weight, "status": "unresolved",
                             "evidence": result["evidence"] if result else "not evaluated"})
        elif result["status"] == "not_applicable":
            criteria.append({"criterion_id": cid, "score": None, "weight": weight, "status": "not_applicable",
                             "evidence": result["evidence"]})
        else:
            criteria.append({"criterion_id": cid, "score": result["score"], "weight": weight, "status": "scored",
                             "evidence": result["evidence"]})
    scored = [c for c in criteria if c["status"] == "scored"]
    applicable = [c for c in criteria if c["status"] != "not_applicable"]
    total_weight = sum(c["weight"] for c in applicable)
    raw = (round(sum(c["score"] * c["weight"] for c in scored) / total_weight, 6)
           if len(scored) == len(applicable) and total_weight > 0 else None)
    gate_status = {g["check_id"]: g["status"] for g in gates}
    required = set(task.get("gates") or [])
    penalty = output_penalty(task, details.get("trace"))
    extra = list(extra) + [penalty]
    if any(s == "fail" for s in gate_status.values()):
        capped, outcome = 0.0, "FAIL"
    elif raw is None or any(s != "pass" for s in gate_status.values()) or not required <= set(gate_status):
        capped, outcome = None, "UNRESOLVED"
    else:
        # the score loses the penalty for printing bulky tool output; PASS still says every criterion was met
        capped = round(raw * (1.0 - (penalty["details"] or {}).get("penalty", 0.0)), 6)
        outcome = "PASS" if all(c["score"] == 1.0 for c in scored) else "FAIL"
    failure = "none"
    kinds = {r["id"]: r["kind"] for r in task["requirements"]}
    if gate_status.get("project_valid") == "fail" or gate_status.get("source_matches_brief") == "fail":
        failure = "invalid_contract"
    elif gate_status.get("terminal_outcome") == "fail":
        failure = "no_answer"
    elif gate_status.get("zero_blocking_interactions") == "fail":
        trace_gate = next(g for g in gates if g["check_id"] == "zero_blocking_interactions")
        # a run that needed a person failed as an execution, not on the design (issue #3)
        evidence = trace_gate["evidence"] or ""
        failure = "agent_timeout" if ("timeout" in evidence or "by signal" in evidence) else "agent_error"
    elif outcome == "FAIL":
        # a physics requirement that is not fully met (partial credit included: an MTF value, the vignetted power) makes
        # the failure a physics failure; only failures of the other criteria are constraint failures
        physics = {c["criterion_id"] for c in scored if c["score"] < 1.0 and kinds.get(c["criterion_id"]) in PHYSICS_KINDS}
        failure = "physics_fail" if physics else "constraint_fail"
    elif outcome == "UNRESOLVED":
        failure = "validator_error" if raw is None else "none"
    import os_optics

    brief = task_dir / variant["brief"]
    sources = sorted(HERE.glob("*.py"))
    unattended = {"pass": 1.0, "fail": 0.0}.get(gate_status.get("zero_blocking_interactions", ""))
    trace = details.get("trace") or {}
    met = sum(1 for r in task["requirements"] if (checks.get(r["id"]) or {}).get("status") == "pass")
    return {
        "schema": "os-optics-agent.verify-result", "schema_version": 1,
        "case_id": task["case_id"], "case_revision": task["case_revision"], "variant": variant_name,
        "case_content_sha256": sha256_bytes((task_dir / "task.json").read_bytes(), brief.read_bytes()),
        "evaluator_version": f"oseval/{VERSION}",
        "evaluator_fingerprint": sha256_bytes(*(p.read_bytes() for p in sources),
                                              str(getattr(os_optics, "__version__", "")).encode()),
        "outcome": outcome, "failure_mode": failure,
        "validator_results": gates + list(checks.values()) + extra,
        "criterion_scores": criteria,
        "scores": {"raw_total": raw, "capped_total": capped,
                   "aggregate_metrics": {"unattended": unattended, "requirements_met": float(met),
                                         "requirements_total": float(len(task["requirements"])),
                                         "tool_output_penalty": (penalty["details"] or {}).get("penalty"),
                                         **{k: trace.get(k) for k in ("tool_output_bytes", "max_tool_output_bytes",
                                                                      "tool_outputs_over_4kb", "extra_human_messages")
                                            if isinstance(trace.get(k), (int, float))}}},
        "details": details,
    }
