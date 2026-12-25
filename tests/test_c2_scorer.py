"""C2 workflow tasks: the oseval scorer passes each reference design run as an agent would, fails broken designs and
dishonest outcomes, scores infeasible and blocked briefs on the terminal report, and is reproducible."""
from __future__ import annotations

import json
import shutil
import sys

import pytest

import c2_designs as C
from conftest import REPO, TRACES, copy_workspace, run, script, write_project

sys.path.insert(0, str(REPO / "benchmarks"))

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


def deliver(ws, case: str, project: dict, status: str, assessments: dict, *extra: str, prelude=None):
    """Run the Project on two branches and write outcome.json with the workspace scripts, as an agent would. ``prelude``
    (default ``PRELUDES[case]``): designs evaluated as nodes first, each a Project maker or an input path."""
    copy_inputs(ws, case)
    for made, name, branch in PRELUDES.get(case, []) if prelude is None else prelude:
        path = made if isinstance(made, str) else f"results/{name}.json"
        if not isinstance(made, str):
            write_project(ws, made(), path)
        code, _, text = script(ws, "evaluate.py", path, "--name", name, "--branch", branch)
        assert code in (0, 1), text
    start = json.loads(json.dumps(project))
    start["targets"] = start["targets"][:1]
    start["observations"] = start["observations"] + [{**start["observations"][0], "observation_id": "probe"}]
    write_project(ws, start, "results/start.json")
    code, _, text = script(ws, "evaluate.py", "results/start.json", "--name", "start", "--branch", "first-order")
    assert code in (0, 1), text
    write_project(ws, project)
    code, _, text = script(ws, "evaluate.py", "deliverable/project.json", "--name", "final", "--branch", "main",
                           "--parent", "first-order")
    assert code in (0, 1), text
    reqs = [arg for rid, verdict in assessments.items()
            for arg in ("--requirement", json.dumps({"id": rid, "assessment": verdict}))]
    code, _, text = script(ws, "outcome.py", "write", "--status", status, "--summary", f"{case} run",
                           "--run", "results/runs/final", *reqs, *extra)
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
    spots = [(r["field_deg"], r["spot_rms_um"]) for r in imported["R2"]["details"]["spots"]]
    assert spots == pytest.approx([(r["field_deg"], r["spot_rms_um"]) for r in plain["R2"]["details"]["spots"]], abs=1e-3)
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
    worse = deliver(copy_workspace(tmp_path / "worse"), "two-branch-focus", C.branch_singlet(), "DELIVERED",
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


def test_engine_values_of_the_second_set(delivered):
    """Diagnostic for CI (removed once the references are calibrated): the engine's values beside each target."""
    import warnings

    rows = {}
    for case in ("mtf-floor-objective", "vignetted-off-axis", "two-branch-focus", "recovery-expander", "import-dfx-objective"):
        spec = task(case)
        checks = requirement_checks(spec, pinned_design(REFERENCES[case](), spec))
        rows[case] = {rid: (c["status"], c["score"], c["evidence"]) for rid, c in checks.items()}
    spec = task("recovery-expander")
    for dx in (-0.03, 0.0, 0.03):
        c = requirement_checks(spec, pinned_design(C.recovery_galilean(C.RECOVERY_L2_X + dx), spec))["R2"]
        rows[f"recovery dx {dx}"] = c["details"]
    warnings.warn("C2-DIAG " + json.dumps(rows, default=str))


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
