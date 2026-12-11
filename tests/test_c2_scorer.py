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

from oseval.scorer import Design, requirement_checks, score  # noqa: E402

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
}
BROKEN = {  # a design an agent might stop at, and the requirement kind the scorer must fail
    "fiber-collimator": (lambda: C.fiber_collimator(C.COLLIMATOR_X + 0.5), "gaussian_output"),
    "achromat-doublet": (lambda: C.achromat(image_x=C.ACHROMAT[3] + 1.5), "imaging"),
    "aspheric-imager": (lambda: C.aspheric(conics=False), "imaging"),
    "focus-tolerance-yield": (lambda: C.tolerance_doublet(C.TOLERANCE[:5] + [C.TOLERANCE[5] + 0.6]), "imaging"),
    "zoom-expander": (lambda: C.zoom({"m2": C.ZOOM["m2"], "m3": C.ZOOM["m2"], "m4": C.ZOOM["m4"]}), "configurations"),
    "focus-work-plane": (lambda: C.focus(C.FOCUS_X + 3.0), "gaussian_focus"),
    "spatial-filter": (lambda: C.spatial_filter((20.0, 215.0)), "gaussian_output"),
}


def task(case: str) -> dict:
    return json.loads((BENCH / case / "task.json").read_text(encoding="utf-8"))


def statuses(result: dict) -> dict:
    return {r["check_id"]: r["status"] for r in result["validator_results"]}


def deliver(ws, case: str, project: dict, status: str, assessments: dict, *extra: str):
    """Run the Project on two branches and write outcome.json with the workspace scripts, as an agent would."""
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
    assert result["outcome"] == "PASS", {k: v for k, v in found.items() if v != "pass"}
    assert result["scores"]["capped_total"] == 1.0 and result["failure_mode"] == "none"
    assert found.pop("design_tree_cli") == "not_applicable"  # kit#137 is not in the pinned kit: never blocks
    assert set(found.values()) == {"pass"}
    assert abs(sum(c["weight"] for c in result["criterion_scores"]) - 1.0) < 1e-9


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_broken_design_fails_its_requirement(case):
    make, kind = BROKEN[case]
    spec = task(case)
    checks = requirement_checks(spec, Design(make(), spec))
    failed = {r["id"] for r in spec["requirements"] if r["kind"] == kind and checks[r["id"]]["status"] == "fail"}
    assert failed, {rid: (c["status"], c["evidence"]) for rid, c in checks.items()}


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
