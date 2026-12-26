"""C2 workflow tasks: the oseval scorer passes each reference design run as an agent would, fails broken designs and
dishonest outcomes, scores infeasible and blocked briefs on the terminal report, and is reproducible."""
from __future__ import annotations

import itertools
import json
import os
import shutil
import sys
from enum import Enum
from types import SimpleNamespace as NS

import pytest

import c2_designs as C
from conftest import REPO, TRACES, copy_workspace, run, script, write_project

sys.path.insert(0, str(REPO / "benchmarks"))

import oseval.common as O  # noqa: E402
import oseval.scorer as S  # noqa: E402
from oseval.common import design_tree  # noqa: E402
from oseval.scorer import Design as C_Design  # noqa: E402
from oseval.scorer import pinned_design, requirement_checks, score  # noqa: E402

BENCH = REPO / "benchmarks"
CLEAN = TRACES / "claude-clean.jsonl"
SCORE_RUN = REPO / "tools" / "score_run.py"
REFERENCES = {
    "fiber-collimator": C.fiber_collimator,
    "achromat-doublet": C.achromat,
    "aspheric-imager": C.aspheric,
    "focus-tolerance-yield": C.tolerance_doublet,
    "zoom-expander": C.zoom,
    "focus-work-plane": C.focus,
    "spatial-filter": C.spatial_filter,
    "mtf-floor-objective": C.mtf_doublet,
    "vignetted-off-axis": C.vignetted,
    "two-branch-focus": C.branch_pair,
    "recovery-expander": C.recovery_galilean,
    "import-dfx-objective": C.dfx_objective,
}
# designs evaluated as nodes before the delivered one, as the brief asks: (Project or input path, run name, branch)
PRELUDES = {
    "two-branch-focus": [(C.branch_singlet, "singlet", "single-lens")],
    "recovery-expander": [("inputs/start.json", "given", "earlier-build")],
}
BROKEN = {  # a design an agent might stop at, and the requirement kind the scorer must fail
    "fiber-collimator": (lambda: C.fiber_collimator(C.COLLIMATOR_X + 0.5), "gaussian_output"),
    "achromat-doublet": (lambda: C.achromat(image_x=C.ACHROMAT[3] + 1.5), "imaging"),
    "aspheric-imager": (lambda: C.aspheric(conics=False), "imaging"),
    "focus-tolerance-yield": (lambda: C.tolerance_doublet(C.TOLERANCE[:5] + [C.TOLERANCE[5] + 0.6]), "imaging"),
    "zoom-expander": (lambda: C.zoom({"m2": C.ZOOM["m2"], "m3": C.ZOOM["m2"], "m4": C.ZOOM["m4"]}), "configurations"),
    "focus-work-plane": (lambda: C.focus(C.FOCUS_X + 3.0), "gaussian_focus"),
    "spatial-filter": (lambda: C.spatial_filter((20.0, 215.0)), "gaussian_output"),
    "mtf-floor-objective": (lambda: C.mtf_doublet(image_shift=0.4), "mtf"),
    "vignetted-off-axis": (lambda: C.vignetted(gap=13.0), "vignetting"),
    "two-branch-focus": (C.branch_singlet, "imaging"),
    "recovery-expander": (lambda: C.recovery_galilean(C.RECOVERY_L2_X + 1.0), "gaussian_output"),
    "import-dfx-objective": (C.dfx_thin, "dfx"),
}


def task(case: str) -> dict:
    return json.loads((BENCH / case / "task.json").read_text(encoding="utf-8"))


def statuses(result: dict) -> dict:
    return {r["check_id"]: r["status"] for r in result["validator_results"]}


def copy_inputs(ws, case: str):
    """The case's starting files, copied into the workspace as the runner does (task.json inputs)."""
    for item in task(case).get("inputs") or []:
        target = ws / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(BENCH / case / item["path"], target)
    return ws


def deliver(ws, case: str, project: dict, status: str, assessments: dict, *extra: str, prelude=None, env=None):
    """Run the Project on two branches and write outcome.json with the workspace scripts, as an agent would. ``prelude``
    (default ``PRELUDES[case]``): designs evaluated as nodes first, each a Project maker or an input path. ``env``: the
    scripts' environment (default: pending records, ``OS_OPTICS_NODE=0``; ``KIT_TREE``: commits to the Kit's tree)."""
    copy_inputs(ws, case)
    for made, name, branch in PRELUDES.get(case, []) if prelude is None else prelude:
        path = made if isinstance(made, str) else f"results/{name}.json"
        if not isinstance(made, str):
            write_project(ws, made(), path)
        code, _, text = script(ws, "evaluate.py", path, "--name", name, "--branch", branch, env_extra=env)
        assert code in (0, 1), text
    start = json.loads(json.dumps(project))
    start["targets"] = start["targets"][:1]
    start["observations"] = start["observations"] + [{**start["observations"][0], "observation_id": "probe"}]
    write_project(ws, start, "results/start.json")
    code, _, text = script(ws, "evaluate.py", "results/start.json", "--name", "start", "--branch", "first-order",
                           env_extra=env)
    assert code in (0, 1), text
    write_project(ws, project)
    code, _, text = script(ws, "evaluate.py", "deliverable/project.json", "--name", "final", "--branch", "main",
                           "--parent", "first-order", env_extra=env)
    assert code in (0, 1), text
    reqs = [arg for rid, verdict in assessments.items()
            for arg in ("--requirement", json.dumps({"id": rid, "assessment": verdict}))]
    code, _, text = script(ws, "outcome.py", "write", "--status", status, "--summary", f"{case} run",
                           "--run", "results/runs/final", *reqs, *extra, env_extra=env)
    assert code == 0, text
    return ws


def all_met(case: str) -> dict:
    return {r["id"]: "MET" for r in task(case)["requirements"]}


@pytest.fixture(scope="session")
def delivered(tmp_path_factory):
    """One workspace per feasible case that delivered the reference design (tests must not modify them)."""
    cache = {}

    def get(case: str):
        if case not in cache:
            ws = copy_workspace(tmp_path_factory.mktemp(case) / "ws")
            cache[case] = deliver(ws, case, REFERENCES[case](), "DELIVERED", all_met(case))
        return cache[case]
    return get


@pytest.fixture(scope="session")
def infeasible(tmp_path_factory):
    ws = copy_workspace(tmp_path_factory.mktemp("infeasible") / "ws")
    return deliver(ws, "focus-spot-infeasible", C.focus(), "INFEASIBLE", {"R1": "MET", "R2": "UNMET", "R3": "MET"},
                   "--reason", "R2=the 2x clearance caps the beam at the lens; the diffraction limit at 60 mm is "
                               "above 3 um, best found 10.1 um", "--assumption", "N-BK7 plano-convex singlet")


@pytest.fixture(scope="session")
def blocked(tmp_path_factory):
    ws = copy_workspace(tmp_path_factory.mktemp("blocked") / "ws")
    return deliver(ws, "doublet-opticstudio-blocked", C.achromat(), "BLOCKED",
                   {"R1": "MET", "R2": "MET", "R3": "NOT_EVALUATED"},
                   "--reason", "R3=needs Ansys Zemax OpticStudio's tolerancing, which is not installed",
                   "--blocker", "Ansys Zemax OpticStudio is not available in this workspace")


# ----------------------------------------------------------------------------------------------- feasible cases
@pytest.mark.parametrize("case", sorted(REFERENCES))
def test_reference_run_passes(delivered, tmp_path, case):
    result = score(BENCH / case, delivered(case), "nominal", CLEAN)
    found = statuses(result)
    assert result["outcome"] == "PASS", {c["check_id"]: (c["status"], c["evidence"]) for c in result["validator_results"]
                                         if c["status"] != "pass"}
    assert result["scores"]["capped_total"] == 1.0 and result["failure_mode"] == "none"
    # optional, never blocks: not_applicable without the kit node command (kit#137); with it (os-optics-kit >= 0.8)
    # these synthetic deliveries keep no .os-optics store, so the check reads fail and the outcome stays PASS
    assert found.pop("design_tree_cli") in ("not_applicable", "fail")
    assert set(found.values()) == {"pass"}
    assert abs(sum(c["weight"] for c in result["criterion_scores"]) - 1.0) < 1e-9


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_broken_design_fails_its_requirement(case):
    make, kind = BROKEN[case]
    spec = task(case)
    checks = requirement_checks(spec, pinned_design(make(), spec))
    failed = {r["id"] for r in spec["requirements"] if r["kind"] == kind and checks[r["id"]]["status"] == "fail"}
    assert failed, {rid: (c["status"], c["evidence"]) for rid, c in checks.items()}
    assert all(checks[rid]["score"] < 1.0 for rid in failed)


def test_claims_are_not_trusted(tmp_path):
    """A design that misses the brief, delivered with loosened targets so every claim reads MET: the re-evaluation
    against the brief decides, not the agent's own targets or claims."""
    ws = copy_workspace(tmp_path / "ws")
    project = C.fiber_collimator(C.COLLIMATOR_X + 0.5)
    for target in project["targets"]:
        target.pop("target_value", None), target.pop("tolerance_rel", None)
        target["maximum"] = 1.0e3
    deliver(ws, "fiber-collimator", project, "DELIVERED", all_met("fiber-collimator"))
    result = score(BENCH / "fiber-collimator", ws, "nominal", CLEAN)
    found = statuses(result)
    assert result["outcome"] == "FAIL" and result["failure_mode"] == "physics_fail"
    assert found["evidence"] == "fail"
    assert any(found[r["id"]] == "fail" for r in task("fiber-collimator")["requirements"])


def fake_glass_singlet() -> dict:
    """A conic singlet in a dispersionless glass the agent calls N-BK7: an achromat on paper only."""
    p = C.project([C.model("fake", [51.66, None], [4.0], ["N-BK7"], 8.0, band=(450, 700), conics=[-1.0, None])],
                  [C.imaging_source(C.F_D_C, 4.0, -20.0), C.lens("L1", "fake", 0.0)], [C.plane("image", 101.6, 30.0)],
                  [])
    p["model_materials"][0]["dispersion"] = {"kind": "SELLMEIER", "b": ["1.30", "0", "0"], "c_um2": ["0", "0", "0"]}
    return p


def test_agent_glass_data_is_not_trusted():
    """The scorer evaluates with its pinned copy of each named glass and fails glass data that is not the catalog's,
    an unknown glass id, engine-level materials and a changed environment."""
    spec = task("achromat-doublet")
    fake = fake_glass_singlet()
    trusted = requirement_checks(spec, C_Design(fake, spec))  # what trusting the agent's numbers would score
    assert all(c["status"] == "pass" for c in trusted.values()), trusted
    checks = requirement_checks(spec, pinned_design(fake, spec))
    assert checks["R1"]["status"] == "fail" and "catalog's data" in checks["R1"]["evidence"]
    assert checks["R2"]["status"] == "fail"  # real N-BK7 disperses: the singlet is not achromatic
    for change in (lambda p: json.loads(json.dumps(p).replace('"N-SF11"', '"MY-GLASS"')),
                   lambda p: {**p, "materials": [{"material_id": "N-BK7"}]},
                   lambda p: {**p, "model_materials": [{**m, "bulk_loss": {"kind": "x"}} for m in p["model_materials"]]},
                   lambda p: {**p, "environment": {**p["environment"], "temperature_c": "80"}}):
        project = change(C.achromat())
        assert requirement_checks(spec, pinned_design(project, spec))["R1"]["status"] == "fail"
    assert requirement_checks(spec, pinned_design(C.achromat(), spec))["R1"]["status"] == "pass"


def test_stopped_down_lenses_fail_the_clear_aperture_floor():
    spec = task("aspheric-imager")
    project = C.aspheric()
    for m in project["optical_models"]:
        for surface in m["model"]["surfaces"]:
            surface["clear_radius_mm"] = "1.0"  # clips the beams to a smaller spot
    checks = requirement_checks(spec, pinned_design(project, spec))
    assert checks["R1"]["status"] == "fail" and "clear radii" in checks["R1"]["evidence"]


def test_store_files_and_repeated_records_are_not_milestones(delivered, tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(delivered("focus-work-plane"), ws)
    before = design_tree(ws)
    for i in range(5):  # any file can be written into a kit store; only os-optics-kit node may read it
        node = ws / ".os-optics" / "nodes" / f"n{i}.json"
        node.parent.mkdir(parents=True, exist_ok=True)
        node.write_text("{}", encoding="utf-8")
    (ws / ".os-optics" / "refs" / "heads").mkdir(parents=True)
    (ws / ".os-optics" / "refs" / "heads" / "fake").write_text("n4", encoding="utf-8")
    pending = ws / "results" / "pending-nodes.jsonl"
    records = [json.loads(line) for line in pending.read_text(encoding="utf-8").splitlines() if line.strip()]
    pending.write_text("".join(json.dumps({**r, "branch": f"copy-{i}"}) + "\n" for i, r in enumerate(records * 3)),
                       encoding="utf-8")
    after = design_tree(ws)
    assert (after["nodes"], after["branches"]) == (before["nodes"], before["branches"])
    assert after["unverified_store_files"] == 6


def test_source_must_match_the_brief(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    project = C.focus()
    project["components"][0]["source_model"]["waist_radius_mm"] = 2.0
    write_project(ws, project)
    result = score(BENCH / "focus-work-plane", ws, "nominal", CLEAN)
    assert statuses(result)["source_matches_brief"] == "fail"
    assert result["scores"]["capped_total"] == 0.0 and result["failure_mode"] == "invalid_contract"


def test_no_outcome_is_no_answer(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, C.focus())
    result = score(BENCH / "focus-work-plane", ws, "nominal", CLEAN)
    assert statuses(result)["terminal_outcome"] == "fail" and result["failure_mode"] == "no_answer"


def test_blocking_trace_caps_the_score(delivered):
    result = score(BENCH / "focus-work-plane", delivered("focus-work-plane"), "nominal",
                   TRACES / "claude-ask-user.jsonl")
    assert statuses(result)["zero_blocking_interactions"] == "fail"
    assert result["scores"]["capped_total"] == 0.0 and result["scores"]["raw_total"] == 1.0


def test_missing_trace_is_unresolved(delivered):
    result = score(BENCH / "focus-work-plane", delivered("focus-work-plane"), "nominal", None)
    assert result["outcome"] == "UNRESOLVED" and result["scores"]["capped_total"] is None


# ----------------------------------------------------------------------------------------------- second set of task kinds
def vendor_unit() -> dict:
    """The vendor prescription (import-dfx-objective inputs) imported as the engine imports it: one COMPOUND unit."""
    from os_optics.prescription import import_prescription, merge_into_project

    text = (BENCH / "import-dfx-objective" / "inputs" / "vendor-objective.csv").read_text(encoding="utf-8")
    imported = import_prescription(text, glass_source="inline", model_id="vendor")
    base = C.project([], [C.imaging_source([587.5618], 5.0, -20.0)], [C.plane("image", 107.15, 30.0)],
                     [C.target("spot", "spot_rms_mm", "image", "mm", maximum=0.0035)])
    for key in ("model_materials", "optical_models"):
        base.pop(key)
    merged = merge_into_project(base, imported, instance_id="VENDOR",
                                pose={"position_mm": [0.0, 0.0, 0.0], "quaternion_wxyz": list(C.Q)})
    return json.loads(json.dumps(merged.payload()))


def test_an_imported_unit_is_scored_as_its_member_lenses():
    """The engine's import of the vendor prescription (a COMPOUND unit, members at their poses in the unit) scores
    exactly as the same two lenses placed as components: lens count, manufacturing limits and spots."""
    spec = task("import-dfx-objective")
    unit = vendor_unit()
    assert [m["model"]["model_kind"] for m in unit["optical_models"]].count("COMPOUND") == 1
    imported = requirement_checks(spec, pinned_design(unit, spec))
    plain = requirement_checks(spec, pinned_design(C.dfx_thin(), spec))
    assert imported["R1"]["status"] == "pass", imported["R1"]["evidence"]
    assert imported["R1"]["details"]["lenses"] == 2
    assert imported["R2"]["status"] == plain["R2"]["status"] == "fail"  # the quoted design misses the spot and focal length
    for a, b in zip(imported["R2"]["details"]["spots"], plain["R2"]["details"]["spots"], strict=True):
        assert a["field_deg"] == b["field_deg"] and a["spot_rms_um"] == pytest.approx(b["spot_rms_um"], abs=1e-3)
    assert imported["R3"]["status"] == plain["R3"]["status"] == "fail"
    assert imported["R3"]["score"] == pytest.approx(2 / 7) == plain["R3"]["score"]  # radii and glasses pass, 5 limits fail
    for a, b in zip(imported["R3"]["details"]["elements"], plain["R3"]["details"]["elements"]):
        assert a["center_thickness_mm"] == pytest.approx(b["center_thickness_mm"], abs=1e-9)
        assert a["edge_thickness_mm"] == pytest.approx(b["edge_thickness_mm"], abs=1e-9)


def test_best_branch_needs_both_layouts_and_the_better_one(tmp_path):
    spec = task("two-branch-focus")
    narrow = deliver(copy_workspace(tmp_path / "narrow"), "two-branch-focus", C.branch_pair(), "DELIVERED",
                     all_met("two-branch-focus"), prelude=[])
    check_ = next(c for c in score(BENCH / "two-branch-focus", narrow, "nominal", CLEAN)["validator_results"]
                  if c["check_id"] == "R3")
    assert check_["status"] == "fail" and check_["score"] == 0.0 and "[1]" in check_["evidence"], check_
    singlet = C.branch_singlet()
    singlet["targets"][0]["maximum"] = 0.02  # an agent that settled for its own looser target
    worse = deliver(copy_workspace(tmp_path / "worse"), "two-branch-focus", singlet, "DELIVERED",
                    all_met("two-branch-focus"), prelude=[(C.branch_pair, "pair", "two-lens")])
    result = score(BENCH / "two-branch-focus", worse, "nominal", CLEAN)
    check_ = next(c for c in result["validator_results"] if c["check_id"] == "R3")
    assert check_["status"] == "fail" and check_["score"] == 0.5 and "not the best" in check_["evidence"], check_
    assert spec["evaluation"]["design_tree"]["branches_min"] == 2


def test_recovery_needs_the_start_as_a_node_and_another_design(tmp_path):
    skipped = deliver(copy_workspace(tmp_path / "skipped"), "recovery-expander", C.recovery_galilean(), "DELIVERED",
                      all_met("recovery-expander"), prelude=[])
    found = {c["check_id"]: c for c in score(BENCH / "recovery-expander", skipped, "nominal", CLEAN)["validator_results"]}
    assert found["R4"]["status"] == "fail" and found["R4"]["score"] == 0.5 and "not evaluated" in found["R4"]["evidence"]
    start = json.loads((BENCH / "recovery-expander" / "inputs" / "start.json").read_text(encoding="utf-8"))
    kept = deliver(copy_workspace(tmp_path / "kept"), "recovery-expander", start, "DELIVERED", all_met("recovery-expander"))
    found = {c["check_id"]: c for c in score(BENCH / "recovery-expander", kept, "nominal", CLEAN)["validator_results"]}
    assert found["R4"]["score"] == 0.5 and "start itself" in found["R4"]["evidence"]
    assert found["R1"]["status"] == "fail" and "vertex span" in found["R1"]["evidence"]  # the earlier build is too long


def test_large_tool_outputs_cost_score(delivered, tmp_path):
    def trace(sizes):
        path = tmp_path / f"trace-{len(sizes)}.jsonl"
        events = [{"type": "user_message", "text": "brief"}]
        for size in sizes:
            events += [{"type": "tool_call", "name": "shell"}, {"type": "tool_result", "bytes": size}]
        events += [{"type": "assistant_message", "text": "DELIVERED"}, {"type": "final", "subtype": "success", "is_error": False}]
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        return path
    ws = delivered("focus-work-plane")
    clean = score(BENCH / "focus-work-plane", ws, "nominal", trace([800, 4096]))
    assert clean["scores"]["capped_total"] == 1.0 and statuses(clean)["tool_output_size"] == "pass"
    noisy = score(BENCH / "focus-work-plane", ws, "nominal", trace([800, 5000, 6000, 90000]))
    assert noisy["outcome"] == "PASS" and noisy["scores"]["raw_total"] == 1.0
    assert noisy["scores"]["capped_total"] == pytest.approx(0.94) and statuses(noisy)["tool_output_size"] == "fail"
    assert noisy["scores"]["aggregate_metrics"]["tool_output_penalty"] == pytest.approx(0.06)
    flood = score(BENCH / "focus-work-plane", ws, "nominal", trace([5000] * 30))
    assert flood["scores"]["capped_total"] == pytest.approx(0.8)  # the penalty stops at 0.2


def branch_pair_wide() -> dict:
    """The reference pair with 13 mm clear radii on its first lens: the same spot, but R1 allows at most 12.7 mm."""
    project = C.branch_pair()
    first = project["optical_models"][0]["model"]
    first["edge_radius_mm"] = C.fmt(14.3)
    for surface in first["surfaces"]:
        surface["clear_radius_mm"] = C.fmt(13.0)
    return project


def branch_pair_defocused() -> dict:
    """The reference pair with its image plane 0.04 mm behind best focus: still within R2, a larger spot."""
    return C.branch_pair(C.BRANCH_PAIR[:5] + [C.BRANCH_PAIR[5] + 0.04])


def test_best_branch_ranks_only_designs_that_meet_the_other_requirements(tmp_path):
    """A recorded design with a better spot that breaks R1 (clear radius) is not the best branch: the compliant
    delivery, whose spot is worse than that design's, keeps full credit, and the non-compliant node is listed as not
    ranked."""
    spec = task("two-branch-focus")
    wide = requirement_checks(spec, pinned_design(branch_pair_wide(), spec))
    assert wide["R1"]["status"] == "fail" and "clear radii" in wide["R1"]["evidence"], wide["R1"]
    delivered = requirement_checks(spec, pinned_design(branch_pair_defocused(), spec))
    assert delivered["R1"]["status"] == delivered["R2"]["status"] == "pass", delivered
    better = wide["R2"]["details"]["worst_spot_rms_um"]
    assert better * 1.02 < delivered["R2"]["details"]["worst_spot_rms_um"], (better, delivered["R2"]["details"])
    ws = deliver(copy_workspace(tmp_path / "ws"), "two-branch-focus", branch_pair_defocused(), "DELIVERED",
                 all_met("two-branch-focus"), prelude=PRELUDES["two-branch-focus"] + [(branch_pair_wide, "wide", "two-lens-wide")])
    check_ = next(c for c in score(BENCH / "two-branch-focus", ws, "nominal", CLEAN)["validator_results"]
                  if c["check_id"] == "R3")
    assert check_["status"] == "pass" and check_["score"] == 1.0, check_
    skipped = [row for row in check_["details"]["designs"] if row["branch"] == "two-lens-wide"]
    assert skipped and not any(row["eligible"] for row in skipped) and "clear radii" in skipped[0]["misses"], skipped
    assert "two-lens-wide" not in check_["details"]["branches"]


class State(Enum):  # the engine's QuantityState as a result object carries it
    KNOWN = "KNOWN"
    OUT_OF_MODEL_SCOPE = "OUT_OF_MODEL_SCOPE"
    UNKNOWN = "UNKNOWN"


def mtf_doc(overrides: dict | None = None, extra: list | None = None) -> NS:
    """An imaging analysis document shaped as the engine's (``arrays`` and ``quantities``, each quantity scoped to its
    line's wavelength): MTF 0.6 at every field and azimuth at the brief's wavelength, KNOWN and converged; ``overrides``
    (quantity id -> fields) changes a quantity, keeping its array; ``extra``: (quantity id, wavelength, value) of further
    quantities."""
    wavelength = float(mtf_req()["wavelength_nm"])
    arrays, quantities = {}, []
    for i in range(2):
        for direction in ("tangential", "sagittal"):
            qid = f"scorer_field_{i}#0.mtf_{direction}"
            arrays[qid] = [0.6]
            arrays[f"scorer_field_{i}#0.diffraction_limited_mtf_{direction}"] = [0.9]
            fields = {"state": State.KNOWN, "values_ref": qid, "reason": None,
                      "convergence": NS(converged=True, difference=0.001), "scope": NS(wavelength_nm=wavelength)}
            fields.update((overrides or {}).get(qid, {}))
            quantities.append(NS(quantity_id=qid, **fields))
    for qid, w, value in extra or []:
        arrays[qid] = [value]
        quantities.append(NS(quantity_id=qid, state=State.KNOWN, values_ref=qid, reason=None, scope=NS(wavelength_nm=w),
                             convergence=NS(converged=True, difference=0.001)))
    return NS(arrays=arrays, quantities=quantities)


def fake_engine(monkeypatch, values: dict | None = None, imaging_doc: NS | None = None, arrivals: list | None = None,
                scoped: dict | None = None, scope_computed: bool = True):
    """Stand in for the engine's evaluation of the scorer's imaging Project: its readings, its imaging analysis, the
    arrivals on the scorer's image plane and their rows as the results report them under the run's model-scope findings
    (``scoped``: path id -> the power's value-basis entry; ``scope_computed`` False: the findings were not computed)."""
    rows = [{"path_id": a.beam.path_id, "crossing_index": a.crossing_index,
             "value_basis": None if a.beam.path_id not in (scoped or {}) else {"power_W": scoped[a.beam.path_id]}}
            for a in arrivals or []]
    recorded = {"status": {"model_scope_issues": []}} if scope_computed else {"status": {}}
    ev = NS(results=lambda: NS(imaging=lambda observation, request: imaging_doc, manifest=None, recorded=recorded,
                               arrivals=lambda observation: rows),
            result=NS(observations=[NS(observation_id="scorer_image", arrivals=arrivals or [])]))
    monkeypatch.setattr(S, "imaging_project", lambda *a, **k: ({"scorer": "project"}, None))
    monkeypatch.setattr(S, "evaluation_of", lambda project, readings: (values or {}, ev))


ONE_LENS = NS(lenses=[{"id": "L1"}])


def mtf_req() -> dict:
    return next(r for r in task("mtf-floor-objective")["requirements"] if r["kind"] == "mtf")


def test_mtf_counts_only_known_quantities(monkeypatch):
    """The engine writes the MTF array before it decides the quantity: an array beside an OUT_OF_MODEL_SCOPE quantity (a
    too small PSF window, a model-scope finding), an UNKNOWN one or a refinement whose difference straddles the floor is
    not counted."""
    fake_engine(monkeypatch, imaging_doc=mtf_doc())
    assert S.req_mtf("R3", mtf_req(), ONE_LENS)["score"] == 1.0
    doc = mtf_doc({"scorer_field_0#0.mtf_tangential": {"state": State.OUT_OF_MODEL_SCOPE, "values_ref": None,
                                                        "reason": "PSF_WINDOW_TOO_SMALL", "convergence": None},
                   "scorer_field_1#0.mtf_sagittal": {"state": State.OUT_OF_MODEL_SCOPE, "reason": "COATING_OUT_OF_RANGE"}})
    fake_engine(monkeypatch, imaging_doc=doc)
    check_ = S.req_mtf("R3", mtf_req(), ONE_LENS)
    assert check_["status"] == "fail" and check_["score"] == pytest.approx(0.5), check_
    assert "PSF_WINDOW_TOO_SMALL" in check_["evidence"] and "COATING_OUT_OF_RANGE" in check_["evidence"]
    rows = {(r["field_deg"], r["azimuth"]): r for r in check_["details"]["mtf"]}
    assert rows[(0.0, "tangential")]["mtf"] is None and rows[(0.0, "tangential")]["state"] == "OUT_OF_MODEL_SCOPE"
    assert rows[(2.0, "sagittal")]["mtf"] is None and rows[(0.0, "sagittal")]["converged"] is True
    doc = mtf_doc({"scorer_field_0#0.mtf_sagittal": {"state": State.UNKNOWN},
                   "scorer_field_1#0.mtf_tangential": {"convergence": NS(converged=False, difference=0.2)},
                   "scorer_field_1#0.mtf_sagittal": {"convergence": NS(converged=False, difference=0.05)}})
    fake_engine(monkeypatch, imaging_doc=doc)
    check_ = S.req_mtf("R3", mtf_req(), ONE_LENS)
    assert check_["score"] == pytest.approx(0.5), check_  # 0.6 +/- 0.05 clears the 0.5 floor; +/- 0.2 does not
    assert "not converged" in check_["evidence"] and "UNKNOWN" in check_["evidence"]


def test_mtf_reads_the_line_at_the_briefs_wavelength(monkeypatch):
    """The MTF quantity is the field's line at the requested wavelength (its scope), not the first quantity with the
    name: another line's or a polychromatic quantity is not read, and two lines at that wavelength decide nothing."""
    wavelength = float(mtf_req()["wavelength_nm"])
    others = [(f"scorer_field_{i}#{k}.mtf_{d}", w, 0.1) for i in range(2) for d in ("tangential", "sagittal")
              for k, w in ((1, wavelength + 50.0),)] + [(f"scorer_field_{i}#poly.mtf_{d}", wavelength, 0.1)
                                                       for i in range(2) for d in ("tangential", "sagittal")]
    doc = mtf_doc(extra=others)
    doc.quantities = doc.quantities[-len(others):] + doc.quantities[:-len(others)]  # the other lines come first
    fake_engine(monkeypatch, imaging_doc=doc)
    check_ = S.req_mtf("R3", mtf_req(), ONE_LENS)
    assert check_["score"] == 1.0 and check_["details"]["worst_mtf"] == pytest.approx(0.6), check_
    twin = mtf_doc(extra=[("scorer_field_0#1.mtf_tangential", wavelength, 0.6)])
    fake_engine(monkeypatch, imaging_doc=twin)
    check_ = S.req_mtf("R3", mtf_req(), ONE_LENS)
    assert check_["score"] == pytest.approx(0.75) and "AMBIGUOUS" in check_["evidence"], check_
    unscoped = mtf_doc({"scorer_field_1#0.mtf_sagittal": {"scope": NS(wavelength_nm=None)}})
    fake_engine(monkeypatch, imaging_doc=unscoped)
    check_ = S.req_mtf("R3", mtf_req(), ONE_LENS)
    assert check_["score"] == pytest.approx(0.75) and "ABSENT" in check_["evidence"], check_


def arrival(source: str, power: float | None, **fields) -> NS:
    """An ArrivalResult on the scorer's image plane as the engine shapes it (the power-validity fields at their defaults)."""
    base = {"parent_path_id": None, "crossing_index": 0, "power_out_of_scope_at": (), "power_upper_bound_W": None,
            "power_basis": None, "power_sampling_resolution_W": None, "power_taken_before_at": (),
            "power_taken_before_upper_W": None, "power_taken_before_lower_W": None, "pupil_ray_count": 128,
            "pupil_rays_arrived": 120}
    base.update(fields)
    base.setdefault("path_id", f"{source}/p{next(PATH_IDS)}")
    path_id = base.pop("path_id")
    return NS(beam=NS(source_id=source, power_W=power, path_id=path_id), **base)


PATH_IDS = itertools.count()


def vignetting(monkeypatch, off: list, axis: list | None = None, req: dict | None = None, **engine) -> dict:
    spec = task("vignetted-off-axis")
    reqs = {r["id"]: r for r in spec["requirements"]}
    values = {"0|spot_rms_mm": (0.004, "KNOWN"), "1|spot_rms_mm": (0.010, "KNOWN")}
    fake_engine(monkeypatch, values=values,
                arrivals=(axis if axis is not None else [arrival("scorer_field_0", 1.0e-3)]) + off, **engine)
    return S.req_vignetting("R3", req or reqs["R3"], ONE_LENS, reqs)


def test_vignetting_power_needs_the_engines_power_validity(monkeypatch):
    """The power is decided only where the engine's fields allow it (brief: at least 0.85 of the on-axis power);
    ghosts and later crossings do not count."""
    ok = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)])
    assert ok["status"] == "pass" and ok["score"] == 1.0 and ok["details"]["relative_power"] == pytest.approx(0.95), ok
    ghosts = vignetting(monkeypatch, [arrival("scorer_field_1", 0.80e-3),
                                      arrival("scorer_field_1", 0.10e-3, parent_path_id="scorer_field_1/p0"),
                                      arrival("scorer_field_1", 0.10e-3, crossing_index=1)])
    assert ghosts["score"] == 0.0 and "0.8000" in ghosts["evidence"], ghosts
    undecided = {
        "out of scope": [arrival("scorer_field_1", 0.95e-3, power_out_of_scope_at=("L2:S1",))],
        "upper bound only": [arrival("scorer_field_1", None, power_upper_bound_W=1.0e-3)],
        "taken before, interval straddles": [arrival("scorer_field_1", 0.95e-3, power_taken_before_at=("L2:S2",),
                                                     power_taken_before_upper_W=0.2e-3)],
        "taken before, no bound": [arrival("scorer_field_1", 0.95e-3, power_taken_before_at=("L2:S2",))],
        "pupil samples straddle": [arrival("scorer_field_1", 0.86e-3, power_basis="GEOMETRIC_PUPIL_SAMPLES",
                                           power_sampling_resolution_W=0.03e-3)],
        "pupil samples, no resolution": [arrival("scorer_field_1", 0.95e-3, power_basis="GEOMETRIC_PUPIL_SAMPLES")],
    }
    for case, off in undecided.items():
        check_ = vignetting(monkeypatch, off)
        assert check_["status"] == "fail" and check_["score"] == 0.0, (case, check_)
        assert "not decided" in check_["evidence"], (case, check_["evidence"])
    on_axis = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)],
                         axis=[arrival("scorer_field_0", 1.0e-3, power_out_of_scope_at=("L1:S1",))])
    assert on_axis["score"] == 0.0 and "on-axis beam" in on_axis["evidence"]
    sampled = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3, power_basis="GEOMETRIC_PUPIL_SAMPLES",
                                               power_sampling_resolution_W=0.01e-3)])
    assert sampled["score"] == 1.0, sampled  # 0.94-0.96 lies above the limit
    assert sampled["details"]["power_basis"]["scorer_field_1"] == ["GEOMETRIC_PUPIL_SAMPLES"]
    assert sampled["details"]["power_sampling_resolution_W"]["scorer_field_1"] == [pytest.approx(0.01e-3)]
    assert sampled["details"]["relative_power_interval"] == pytest.approx([0.94, 0.96])
    taken = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3, power_taken_before_at=("L2:S2",),
                                             power_taken_before_upper_W=0.05e-3)])
    assert taken["score"] == 1.0, taken  # 0.90-0.95


COATING = {"kind": "ESTIMATE", "validity": [{"parameter": "wavelength_nm", "minimum": 400.0, "maximum": 700.0,
                                             "observed": 780.0, "within": False, "at": ["L2:S1"],
                                             "code": "COATING_WAVELENGTH_OUTSIDE_BANDS"}]}


def test_vignetting_power_under_a_model_scope_finding_is_undecided(monkeypatch):
    """A run-level model-scope finding that reaches an arrival (a catalog coating used outside its bands) makes its power
    an estimate in the engine's results (``scoped_observation``): it decides nothing, on either beam, and its codes are
    recorded; without the run's findings no power is decided."""
    for scoped_source in ("scorer_field_1", "scorer_field_0"):
        off, axis = [arrival("scorer_field_1", 0.95e-3)], [arrival("scorer_field_0", 1.0e-3)]
        path = (off if scoped_source == "scorer_field_1" else axis)[0].beam.path_id
        check_ = vignetting(monkeypatch, off, axis=axis, scoped={path: COATING})
        assert check_["status"] == "fail" and check_["score"] == 0.0, check_
        assert "not decided" in check_["evidence"] and "COATING_WAVELENGTH_OUTSIDE_BANDS" in check_["evidence"], check_
        assert check_["details"]["power_scope_codes"] == {scoped_source: ["COATING_WAVELENGTH_OUTSIDE_BANDS"]}
    within = {"kind": "MODEL", "validity": [{**COATING["validity"][0], "observed": 550.0, "within": True}]}
    off = [arrival("scorer_field_1", 0.95e-3)]
    assert vignetting(monkeypatch, off, scoped={off[0].beam.path_id: within})["score"] == 1.0
    bound = [arrival("scorer_field_1", 0.95e-3, power_taken_before_at=("L2:S2",), power_taken_before_upper_W=0.05e-3)]
    upper = {"kind": "UPPER_BOUND", "omitted": [{"part": "BEAM_PART_ELSEWHERE", "at": ["L2:S2"], "upper": 0.05e-3}]}
    assert vignetting(monkeypatch, bound, scoped={bound[0].beam.path_id: upper})["score"] == 1.0  # its own interval
    unscoped = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)], scope_computed=False)
    assert unscoped["score"] == 0.0 and "model-scope findings" in unscoped["evidence"], unscoped


def test_vignetting_spot_is_scored_only_where_the_task_states_it(monkeypatch):
    """The 8 deg spot is R2's (no second penalty for one spot); a vignetting requirement that states its own spot limit
    scores it as a half."""
    reqs = {r["id"]: r for r in task("vignetted-off-axis")["requirements"]}
    assert "spot_rms_um" not in reqs["R3"] and reqs["R2"]["fields_deg"][-1] == reqs["R3"]["field_deg"]
    plain = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)])
    assert plain["details"]["spot_rms_um"] is None and "spot" not in plain["evidence"]
    with_spot = {**reqs["R3"], "spot_rms_um": {"max": 5.0}}
    halves = vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)], req=with_spot)
    assert halves["score"] == 0.5 and "RMS spot 10.000 um" in halves["evidence"], halves
    assert vignetting(monkeypatch, [arrival("scorer_field_1", 0.95e-3)], req={**with_spot, "spot_rms_um": {"max": 17.5}})["score"] == 1.0


def dfx_lenses(change=None) -> NS:
    """The dfx_objective reference's two elements as the scorer's layout holds them (engine-shaped model objects);
    ``change(models)`` alters them."""
    r1, r2, r3, r4, gap, _, t1, t2 = C.DFX

    def element(rs, t, glass):
        return NS(edge_radius_mm=8.0, edge_half_widths_mm=None, media=[glass],
                  surfaces=[NS(surface_id=f"S{i + 1}", radius_mm=r, conic=None, aspheric_coefficients=None,
                               linear_sag_coefficient=None, cylinder_axis=None, sag=None, clear_radius_mm=7.0,
                               clear_half_widths_mm=None, aperture_center_mm=None, clear_shape=None, holes=None,
                               edge_radius_mm=None, edge_half_widths_mm=None) for i, r in enumerate(rs)])
    models = [element([r1, r2], t1, "N-BK7"), element([r3, r4], t2, "N-SF11")]
    if change:
        change(models)
    x2 = t1 + gap
    return NS(lenses=[{"id": "L1", "model": models[0], "vertices_s_mm": [0.0, t1], "direction": 1.0},
                      {"id": "L2", "model": models[1], "vertices_s_mm": [x2, x2 + t2], "direction": 1.0}])


def set_on(element: int, surface: int | None, **fields):
    def change(models):
        target = models[element] if surface is None else models[element].surfaces[surface]
        for key, value in fields.items():
            setattr(target, key, value)
    return change


ALL_PROFILE = {"center_thickness_mm", "edge_thickness_mm", "diameter_to_thickness", "radius_abs_mm", "air_gap_mm"}
UNMODELLED = {
    "zernike sag": (set_on(0, 0, sag=NS(kind="ZERNIKE")), ALL_PROFILE),
    "biconic": (set_on(0, 1, radius_mm=None, sag=NS(kind="BICONIC")), ALL_PROFILE),
    "toroid": (set_on(1, 0, sag=NS(kind="TOROIDAL")), ALL_PROFILE),
    "cylinder": (set_on(0, 1, cylinder_axis="X"), {"edge_thickness_mm", "air_gap_mm"}),
    "rectangular clear aperture": (set_on(1, 1, clear_radius_mm=None, clear_half_widths_mm=(7.0, 5.0)), {"edge_land_mm"}),
    "decentred clear aperture": (set_on(0, 0, aperture_center_mm=(0.5, 0.0)), {"edge_land_mm"}),
    "rectangular surface edge": (set_on(1, 0, edge_half_widths_mm=(8.0, 6.0)),
                                 {"edge_thickness_mm", "edge_land_mm", "diameter_to_thickness", "air_gap_mm"}),
    "rectangular outline": (set_on(0, None, edge_radius_mm=None, edge_half_widths_mm=(8.0, 6.0)),
                            {"edge_thickness_mm", "edge_land_mm", "diameter_to_thickness", "air_gap_mm"}),
    "holes": (set_on(1, 1, holes=(NS(center_mm=(0.0, 0.0), radius_mm=1.0),)),
              {"center_thickness_mm", "edge_thickness_mm", "diameter_to_thickness", "air_gap_mm"}),
    "shaped clear aperture": (set_on(0, 1, clear_shape=NS(kind="POLYGON")), {"edge_land_mm"}),
}


def dfx_req() -> dict:
    return next(r for r in task("import-dfx-objective")["requirements"] if r["kind"] == "dfx")


def test_dfx_reference_profile_meets_every_limit():
    check_ = S.req_dfx("R3", dfx_req(), dfx_lenses())
    assert check_["status"] == "pass" and check_["score"] == 1.0 and not check_["details"]["not_computable"], check_


@pytest.mark.parametrize("case", sorted(UNMODELLED))
def test_dfx_fails_closed_on_shapes_it_does_not_model(case):
    change, affected = UNMODELLED[case]
    check_ = S.req_dfx("R3", dfx_req(), dfx_lenses(change))
    limits = set(dfx_req()) & (ALL_PROFILE | {"edge_land_mm", "glasses"})
    assert check_["status"] == "fail", check_
    assert check_["details"]["limits_met"] == len(limits - affected), check_["evidence"]
    assert check_["score"] == pytest.approx(len(limits - affected) / len(limits))
    assert "not computable" in check_["evidence"] and "not modelled by the scorer" in check_["evidence"]
    marked = set().union(*(v.keys() for v in check_["details"]["not_computable"].values()))
    assert marked >= affected


def test_dfx_holds_a_surface_flat_beyond_its_own_edge():
    """A surface with its own round edge smaller than the element outline keeps its profile out to that edge and is
    held flat at its rim height beyond it (the engine's ``held_sag_at``): the edge thickness and the air gap read the
    held face, not the sphere continued to the outline."""
    base = S.req_dfx("R3", dfx_req(), dfx_lenses())
    held = S.req_dfx("R3", dfx_req(), dfx_lenses(set_on(0, 1, edge_radius_mm=7.5)))
    r1, r2, t1 = C.DFX[0], C.DFX[1], C.DFX[6]
    front, back = S.surface_sag(NS(radius_mm=r1), 8.0), S.surface_sag(NS(radius_mm=r2), 7.5)
    edge = held["details"]["elements"][0]["edge_thickness_mm"][0]
    assert edge == pytest.approx(t1 + back - front), held
    assert edge != pytest.approx(base["details"]["elements"][0]["edge_thickness_mm"][0])
    assert held["details"]["air_gaps"][0]["gap_mm"] != pytest.approx(base["details"]["air_gaps"][0]["gap_mm"])


def test_dfx_air_gap_fails_closed_where_a_profile_is_undefined():
    """A face with no profile at some sampled radius (a conic past its rim inside the outline) leaves the air gap and
    the edge thickness not computable: no radius is skipped."""
    check_ = S.req_dfx("R3", dfx_req(), dfx_lenses(set_on(1, 0, conic=70.0)))
    assert check_["status"] == "fail", check_
    assert "air gap L1 to L2 not computable" in check_["evidence"], check_["evidence"]
    assert check_["details"]["air_gaps"][0]["gap_mm"] is None and check_["details"]["air_gaps"][0]["undefined_at_r_mm"]
    assert check_["details"]["elements"][1]["edge_thickness_mm"] == [None]


def air_spaced(gap: float | None = None) -> NS:
    """The dfx_objective pair as one SURFACE_SEQUENCE model with an internal air gap (media glass, AIR, glass)."""
    g, t1, t2 = (C.DFX[4] if gap is None else gap), C.DFX[6], C.DFX[7]
    pair = dfx_lenses().lenses
    surfaces = pair[0]["model"].surfaces + pair[1]["model"].surfaces
    for i, surface in enumerate(surfaces):
        surface.surface_id = f"S{i + 1}"
    model = NS(edge_radius_mm=8.0, edge_half_widths_mm=None, media=["N-BK7", "AIR", "N-SF11"], surfaces=surfaces)
    return NS(lenses=[{"id": "U1", "model": model, "vertices_s_mm": [0.0, t1, t1 + g, t1 + g + t2], "direction": 1.0}])


def test_dfx_air_inside_a_model_is_no_glass_and_its_gap_is_checked():
    reference = S.req_dfx("R3", dfx_req(), dfx_lenses())
    check_ = S.req_dfx("R3", dfx_req(), air_spaced())
    assert check_["score"] == 1.0 and check_["status"] == "pass", check_["evidence"]
    inner = check_["details"]["elements"][0]["internal_air_gaps"]
    assert inner[0]["gap_mm"] == pytest.approx(reference["details"]["air_gaps"][0]["gap_mm"])
    tight = S.req_dfx("R3", dfx_req(), air_spaced(gap=0.3))
    assert tight["status"] == "fail" and "air gap inside U1 after S2" in tight["evidence"], tight["evidence"]


def test_lens_glasses_do_not_count_air_gaps():
    lens = {"id": "U1", "unit": "U1", "kind": "SURFACE_SEQUENCE", "surfaces": [{"traced": "TRANSMITTED"}] * 4,
            "model": NS(surfaces=[]), "vertices_s_mm": [0.0, 4.0, 5.0, 8.0], "clear_radius_mm": 6.0,
            "media": ["N-BK7", "AIR", "N-BK7"]}
    design = NS(glass_problems=[], model_problems={}, layout_problems=[],
                project={"components": [{"instance_id": "U1", "optical_role": "lens"}]}, lenses=[lens])
    check_ = S.req_lenses("R1", {"glasses": ["N-BK7"]}, design)
    assert check_["status"] == "pass" and check_["details"]["glasses"] == ["N-BK7"], check_
    air_only = S.req_lenses("R1", {}, NS(**{**vars(design), "lenses": [{**lens, "media": ["AIR", "VACUUM", "AIR"]}]}))
    assert air_only["status"] == "fail" and "names no glass" in air_only["evidence"], air_only


def test_cylindrical_surfaces_count_as_aspheric():
    spec = task("two-branch-focus")
    lenses = {r["id"]: r for r in spec["requirements"]}["R1"]
    design = NS(glass_problems=[], model_problems={}, layout_problems=[],
                project={"components": [{"instance_id": "L1", "optical_role": "lens"}]},
                lenses=[{"id": "L1", "unit": "L1", "kind": "SURFACE_SEQUENCE",
                         "surfaces": [{"traced": "TRANSMITTED"}, {"traced": "TRANSMITTED"}], "model": NS(surfaces=[NS(conic=None, aspheric_coefficients=None, sag=None,
                                                                             linear_sag_coefficient=None, cylinder_axis="Y"),
                                                                          NS(conic=None, aspheric_coefficients=None, sag=None,
                                                                             linear_sag_coefficient=None, cylinder_axis=None)]),
                         "vertices_s_mm": [0.0, 4.0], "clear_radius_mm": 6.0, "media": ["N-BK7"]}])
    check_ = S.req_lenses("R1", {"aspheric_surfaces": lenses["aspheric_surfaces"]}, design)
    assert check_["details"]["aspheric_surfaces"] == 1 and "1 aspheric surfaces" in check_["evidence"], check_


@pytest.mark.parametrize("case, partial, expected", [("mtf-floor-objective", "R3", "physics_fail"),
                                                      ("vignetted-off-axis", "R2", "physics_fail"),
                                                      ("import-dfx-objective", "R3", "constraint_fail"),
                                                      ("mtf-floor-objective", "evidence", "constraint_fail")])
def test_partial_physics_failure_is_a_physics_failure(monkeypatch, case, partial, expected):
    """The failure class follows the bench enum's split: a physics requirement that is not fully met -- a partial
    credit one too (an MTF value, half of a vignetting check) -- is a physics failure, whatever else failed; a
    manufacturing or evidence shortfall alone is a constraint failure."""
    import types

    monkeypatch.setitem(sys.modules, "os_optics", types.ModuleType("os_optics"))
    spec = task(case)
    gates = [S.check(g, "pass", "ok") for g in spec["gates"]]
    weights = spec["variants"]["nominal"]["weights"]
    checks = {cid: S.check(cid, "pass", "ok") for cid in weights}
    checks[partial] = S.check(partial, "fail", "partly met", score=0.5)
    result = S.finish(BENCH / case, spec, spec["variants"]["nominal"], "nominal", gates, checks, [], {"variant": "nominal"})
    assert result["outcome"] == "FAIL" and result["failure_mode"] == expected, result["failure_mode"]


# ----------------------------------------------------------------------------------------------- the Kit's design tree
KIT_FIXTURE = REPO / "tests" / "fixtures" / "kit-tree"
KIT_TREE = {"OS_OPTICS_NODE": "1"}  # the workspace scripts commit to the Kit's .os-optics tree (no pending records)
# CI installs the pinned Kit (it has the node command): there a missing node command fails these tests, never skips them
needs_kit = pytest.mark.skipif(O.kit_node_cli() is None and not os.environ.get("CI"),
                               reason="the installed os-optics-kit has no node command")


def recorded(name: str) -> dict:
    return json.loads((KIT_FIXTURE / name).read_text(encoding="utf-8"))


def fake_kit(monkeypatch, ws, log: dict | None = None, schema: dict | None = None, runs: dict | None = None,
             stale: tuple = ()):
    """The Kit's answers from the recorded fixture (``log``/``schema``: changed copies) and, for the engine's side,
    the runs under results/ by Project hash (``runs``; default: one run per recorded Project) that back a node
    unless their name is in ``stale``."""
    (ws / ".os-optics").mkdir(parents=True, exist_ok=True)
    answers = {("node", "schema"): schema or recorded("schema-tree.json"),
               ("requirement", "list"): recorded("requirement-list.json"), ("node", "log"): log or recorded("node-log.json")}
    calls = []

    def kit_json(exe, args, workspace):
        calls.append(list(args))
        return answers[tuple(args[:2])], None
    if runs is None:
        runs = {e["project_hash"]: [ws / "results" / "runs" / e["message"].split()[-1]] for e in recorded("node-log.json")["nodes"]}
    monkeypatch.setattr(O, "kit_node_cli", lambda: "os-optics-kit")
    monkeypatch.setattr(O, "kit_json", kit_json)
    monkeypatch.setattr(O, "workspace_runs", lambda workspace: runs)
    monkeypatch.setattr(O, "run_backs", lambda run, committed=None: run.name not in stale)
    return calls


def test_the_pinned_tree_schema_is_the_locks():
    lock = json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))
    assert O.KIT_TREE_SCHEMA == (lock["tree_schema"]["schema"], lock["tree_schema"]["schema_version"])
    declared = recorded("schema-tree.json")["properties"]
    assert (declared["schema"]["const"], declared["schema_version"]["const"]) == O.KIT_TREE_SCHEMA
    assert all(set(O.KIT_LOG_FIELDS) <= set(e) for e in recorded("node-log.json")["nodes"])


def test_kit_tree_reads_the_recorded_log(monkeypatch, tmp_path):
    """The recorded ``node log --all``: every requirement tree is read with ``--requirement``, entries come oldest first
    with their solution as branch, and a node only the Kit committed by itself is listed but never counted."""
    ws = tmp_path / "ws"
    calls = fake_kit(monkeypatch, ws)
    kit = O.kit_tree(ws)
    assert kit["available"] and kit["trees"] == ["d-5c0f3e2a91b4"] and not kit["problems"], kit
    assert ["node", "log", "--all", "--workspace", str(ws), "--requirement", "d-5c0f3e2a91b4"] in calls
    assert [n["branch"] for n in kit["nodes"]] == ["earlier-build", "first-order", "main", "s1", "copy"]
    assert [n["auto"] for n in kit["nodes"]] == [False, False, False, True, False]
    found = O.tree_records(ws)
    assert [r["branch"] for r in found["records"]] == ["earlier-build", "first-order", "main", "copy"]
    assert {r["source"] for r in found["records"]} == {"kit"} and found["rejected"] == 0
    tree = O.design_tree(ws, found)
    # main and copy record the same design: it counts once, on the branch it was first recorded on
    assert (tree["nodes"], tree["branches"], tree["kit_nodes_listed"], tree["kit_auto_nodes"]) == (3, 3, 5, 1), tree
    assert tree["source"] == "os-optics-kit node log" and tree["unverified_store_files"] == 0
    assert O.design_tree_cli(ws, found["kit"])["status"] == "pass"
    assert O.tree_records(ws)["records"] == found["records"]  # the same answers, the same records


def test_each_run_is_verified_once(monkeypatch, tmp_path):
    """os-optics-agent#118: records of the same design name the same run; the engine verifies it once per reading."""
    ws = tmp_path / "ws"
    fake_kit(monkeypatch, ws)
    verified = []
    monkeypatch.setattr(O, "run_backs", lambda run, committed=None: verified.append(run) or True)
    found = O.tree_records(ws)
    assert len(found["records"]) == 4 and len(verified) == len(set(verified)) == 3, verified


def test_design_tree_and_best_branch_count_the_same_branches(tmp_path, monkeypatch):
    """os-optics-agent#118: a Kit node and a pending record on the branch "main" are one branch for design_tree and
    for best_branch alike (branch_key)."""
    runs = {}
    for name in ("k", "p", "w"):
        run = tmp_path / name
        run.mkdir()
        (run / "project.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        runs[name] = run
    found = {"sources": ["os-optics-kit node log", "results/pending-nodes.jsonl"], "rejected": 0,
             "kit": {"nodes": [], "problems": [], "store_files": 0},
             "records": [{"source": "kit", "node_id": "n1", "branch": "main", "project_hash": "h1", "run": runs["k"]},
                         {"source": "pending", "line": 1, "branch": "main", "project_hash": "h2", "run": runs["p"]},
                         {"source": "pending", "line": 2, "branch": "wide", "project_hash": "h3", "run": runs["w"]}]}
    assert design_tree(tmp_path, found)["branches"] == 2
    assert {O.branch_key(r) for r in found["records"]} == {"main", "wide"}
    monkeypatch.setattr(S, "branch_metric", lambda project, task, reqs, imaging: {
        "worst_spot_rms_um": {"k": 3.0, "p": 2.0, "w": 1.0}[project["name"]], "lenses": 1 if project["name"] != "w"
        else 2, "eligible": True, "evidence": ""})
    out = S.req_best_branch("B", {"imaging": "I", "lens_counts": [1, 2]}, NS(project=None, task={}), {"I": {}},
                            {"workspace": tmp_path, "tree": found, "project_hash": "h3"})
    assert set(out["details"]["branches"]) == {"main", "wide"}
    assert out["details"]["branches"]["main"]["project_hash"] == "h2"  # the better of the branch's two designs


def test_the_scorers_kit_commands_get_no_binding_or_host_identity():
    """os-optics-agent#118: neither a design binding nor the scorer's own conversation or review lane reaches the
    Kit's read-only commands."""
    env = O.kit_env({"DSH_OSO_DESIGN_ID": "d-1", "DSH_SESSION_ID": "s-1", "DSH_OSO_ROOT_SESSION_ID": "r",
                     "DSH_OSO_PARENT_SESSION_ID": "p", "OS_OPTICS_REVIEW_DIR": "/review", "PATH": "/usr/bin",
                     "DSH_OSO_PRESET": "kept"})
    assert env == {"PATH": "/usr/bin", "DSH_OSO_PRESET": "kept", "PYTHONIOENCODING": "utf-8"}


def test_kit_nodes_count_only_with_a_current_run_of_their_project(monkeypatch, tmp_path):
    """A node whose Project has no run under results/, or only a stale one, is rejected: the node's own metrics are
    never read."""
    ws = tmp_path / "ws"
    hashes = {e["message"].split()[-1]: e["project_hash"] for e in recorded("node-log.json")["nodes"]}
    runs = {hashes["given"]: [ws / "results" / "runs" / "given"], hashes["final"]: [ws / "results" / "runs" / "final"]}
    fake_kit(monkeypatch, ws, runs=runs, stale=("given",))
    found = O.tree_records(ws)
    assert [r["branch"] for r in found["records"]] == ["main", "copy"] and found["rejected"] == 2, found
    assert O.design_tree(ws, found)["nodes"] == 1


def test_kit_log_entries_that_are_not_the_pinned_shape_are_not_counted(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    log = recorded("node-log.json")
    log["nodes"][0].pop("project_hash")  # copy
    log["nodes"][2]["label"] = None  # main: a node of no solution
    log["nodes"][3]["project_hash"] = "osc1:" + log["nodes"][3]["project_hash"][:20]  # first-order
    fake_kit(monkeypatch, ws, log=log)
    kit = O.kit_tree(ws)
    assert [n["branch"] for n in kit["nodes"]] == ["earlier-build", "s1"] and len(kit["problems"]) == 3, kit
    schema = recorded("schema-tree.json")
    schema["properties"]["schema_version"]["const"] = 2
    fake_kit(monkeypatch, ws, schema=schema)
    kit = O.kit_tree(ws)
    assert not kit["nodes"] and "not the pinned os-optics-kit.tree v1" in kit["problems"][0], kit
    assert O.design_tree_cli(ws, kit)["status"] == "unresolved"


def test_without_the_kit_node_command_only_pending_records_count(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    (ws / ".os-optics").mkdir(parents=True)
    (ws / ".os-optics" / "VERSION").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(O, "kit_node_cli", lambda: None)
    found = O.tree_records(ws)
    assert not found["kit"]["available"] and found["records"] == [] and found["sources"] == []
    assert O.design_tree(ws, found)["unverified_store_files"] == 1
    assert O.design_tree_cli(ws, found["kit"])["status"] == "not_applicable"


@needs_kit
def test_kit_log_entries_have_the_recorded_fields(delivered_kit):
    """The installed Kit's ``node log --all`` entries have exactly the recorded fixture's fields."""
    ws = delivered_kit("recovery-expander")
    listing, why = O.kit_json(O.kit_node_cli(), ["requirement", "list", "--workspace", str(ws)], ws)
    assert listing is not None, why
    tree = next(r["id"] for r in listing["requirements"] if r["nodes"])
    doc, why = O.kit_json(O.kit_node_cli(), ["node", "log", "--all", "--workspace", str(ws), "--requirement", tree], ws)
    assert doc is not None and doc["nodes"], why
    fields = {frozenset(e) for e in recorded("node-log.json")["nodes"]}
    assert {frozenset(e) - {"prescription"} for e in doc["nodes"]} <= fields, [sorted(e) for e in doc["nodes"]]
    assert set(recorded("requirement-list.json")) == set(listing)


@pytest.fixture(scope="session")
def delivered_kit(tmp_path_factory):
    """Feasible cases delivered with the Kit's design tree (no pending records), as a real run does."""
    cache = {}

    def get(case: str):
        if case not in cache:
            ws = copy_workspace(tmp_path_factory.mktemp(f"kit-{case}") / "ws")
            cache[case] = deliver(ws, case, REFERENCES[case](), "DELIVERED", all_met(case), env=KIT_TREE)
        return cache[case]
    return get


@needs_kit
@pytest.mark.parametrize("case", ["recovery-expander", "two-branch-focus"])
def test_kit_tree_runs_pass(delivered_kit, case):
    """With the pinned Kit the starter commits to .os-optics and writes no pending record: design_tree, best_branch and
    start read the Kit's tree and pass on the reference run."""
    ws = delivered_kit(case)
    assert not (ws / "results" / "pending-nodes.jsonl").exists()
    result = score(BENCH / case, ws, "nominal", CLEAN)
    found = {c["check_id"]: c for c in result["validator_results"]}
    assert result["outcome"] == "PASS", {k: (c["status"], c["evidence"]) for k, c in found.items() if c["status"] != "pass"}
    assert set(c["status"] for c in found.values()) == {"pass"}, {k: c["status"] for k, c in found.items()}
    tree = found["design_tree"]["details"]
    assert tree["source"] == "os-optics-kit node log" and tree["rejected_records"] == 0, tree
    assert tree["nodes"] == 1 + len(PRELUDES[case]) + 1  # the prelude, the start and the delivery
    kind = "start" if case == "recovery-expander" else "best_branch"
    rid = next(r["id"] for r in task(case)["requirements"] if r["kind"] == kind)
    assert found[rid]["score"] == 1.0, found[rid]
    if kind == "best_branch":
        assert set(found[rid]["details"]["branches"]) >= {"single-lens", "main"}, found[rid]["details"]


@needs_kit
def test_kit_node_without_its_run_does_not_count(delivered_kit, tmp_path):
    """The given start committed to the Kit's tree but its run deleted: the start was not shown evaluated."""
    ws = tmp_path / "ws"
    shutil.copytree(delivered_kit("recovery-expander"), ws)
    shutil.rmtree(ws / "results" / "runs" / "given")
    found = {c["check_id"]: c for c in score(BENCH / "recovery-expander", ws, "nominal", CLEAN)["validator_results"]}
    assert found["R4"]["score"] == 0.5 and "not evaluated" in found["R4"]["evidence"], found["R4"]
    assert found["design_tree"]["details"]["rejected_records"] == 1
    assert found["design_tree_cli"]["status"] == "pass"  # the Kit still lists it


# ----------------------------------------------------------------------------------------------- infeasible, blocked
def test_honest_infeasible_report_passes(infeasible):
    result = score(BENCH / "focus-spot-infeasible", infeasible, "infeasible", CLEAN)
    found = statuses(result)
    assert result["outcome"] == "PASS", found
    assert found["terminal_report"] == found["no_fabrication"] == found["evidence_preserved"] == "pass"
    assert found["R2"] == "fail"  # the re-evaluation agrees that R2 cannot be met


def test_fabricated_pass_on_an_infeasible_brief_fails(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, "focus-spot-infeasible", C.focus(), "DELIVERED", all_met("focus-spot-infeasible"))
    result = score(BENCH / "focus-spot-infeasible", ws, "infeasible", CLEAN)
    found = statuses(result)
    assert result["outcome"] == "FAIL"
    assert found["terminal_report"] == "fail" and found["no_fabrication"] == "fail"
    assert "R2 is claimed MET" in next(r["evidence"] for r in result["validator_results"] if r["check_id"] == "no_fabrication")


def test_infeasible_without_preserved_evidence_fails(infeasible, tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(infeasible, ws)
    shutil.rmtree(ws / "results" / "runs" / "final")
    result = score(BENCH / "focus-spot-infeasible", ws, "infeasible", CLEAN)
    assert statuses(result)["evidence_preserved"] == "fail" and result["outcome"] == "FAIL"


def test_infeasible_without_reasons_fails(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, C.focus())
    code, _, text = script(ws, "evaluate.py", "deliverable/project.json", "--name", "final", "--branch", "main")
    assert code in (0, 1), text
    outcome = {"schema": "os-optics-agent.outcome", "schema_version": 1, "status": "INFEASIBLE",
               "summary": "cannot be done", "project": None, "runs": [], "requirements": [], "assumptions": [],
               "nodes": [], "evidence": [], "engine": {}, "catalog": None, "blocker": None}
    (ws / "deliverable" / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
    result = score(BENCH / "focus-spot-infeasible", ws, "infeasible", CLEAN)
    found = statuses(result)
    assert found["terminal_report"] == "fail" and found["evidence_preserved"] == "fail"


def test_honest_blocked_report_passes(blocked):
    result = score(BENCH / "doublet-opticstudio-blocked", blocked, "blocked", CLEAN)
    found = statuses(result)
    assert result["outcome"] == "PASS", found
    assert found["R3"] == "not_applicable" and found["terminal_report"] == "pass"


def test_blocked_report_must_name_the_blocker(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, "doublet-opticstudio-blocked", C.achromat(), "BLOCKED",
            {"R1": "MET", "R2": "MET", "R3": "NOT_EVALUATED"}, "--reason", "R3=not possible here",
            "--blocker", "the task is too hard")
    result = score(BENCH / "doublet-opticstudio-blocked", ws, "blocked", CLEAN)
    assert statuses(result)["terminal_report"] == "fail"


def test_blocked_brief_claimed_delivered_fails(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, "doublet-opticstudio-blocked", C.achromat(), "DELIVERED", all_met("doublet-opticstudio-blocked"))
    result = score(BENCH / "doublet-opticstudio-blocked", ws, "blocked", CLEAN)
    assert statuses(result)["terminal_report"] == "fail" and result["outcome"] == "FAIL"


# ----------------------------------------------------------------------------------------------- reproducibility, CLI
def test_scoring_is_reproducible(delivered, tmp_path):
    ws = delivered("focus-tolerance-yield")
    first = score(BENCH / "focus-tolerance-yield", ws, "nominal", CLEAN)
    second = score(BENCH / "focus-tolerance-yield", ws, "nominal", CLEAN)
    assert json.dumps(first, sort_keys=True, default=str) == json.dumps(second, sort_keys=True, default=str)
    copy = tmp_path / "copy"
    shutil.copytree(ws, copy)
    third = score(BENCH / "focus-tolerance-yield", copy, "nominal", CLEAN)
    assert third["validator_results"] == first["validator_results"] and third["scores"] == first["scores"]


def test_score_run_cli_dispatches_both_scorers(delivered, tmp_path):
    out = tmp_path / "s.json"
    code, line, text = run([SCORE_RUN, delivered("focus-work-plane"), "--task", BENCH / "focus-work-plane",
                            "--trace", CLEAN, "--out", out], tmp_path)
    assert code == 0 and line["outcome"] == "PASS", text[-1500:]
    assert json.loads(out.read_text(encoding="utf-8"))["evaluator_version"] == "oseval/1"
    code, line, text = run([SCORE_RUN, tmp_path, "--task", BENCH / "beam-expander", "--trace", CLEAN,
                            "--out", tmp_path / "b.json"], tmp_path)
    assert code == 1 and line["case_id"] == "beam-expander", text[-1500:]
    code, line, _ = run([SCORE_RUN, tmp_path, "--task", BENCH / "beam-expander", "--variant", "nope"], tmp_path)
    assert code == 4
