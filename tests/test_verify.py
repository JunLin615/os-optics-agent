"""verify.py: re-evaluates the delivered Project, checks evidence and the session trace, scores like the bench."""
import json
import shutil

import pytest

import designs
from conftest import TRACES, copy_workspace, deliver, verify, write_project

CLEAN = str(TRACES / "claude-clean.jsonl")


def statuses(result):
    return {r["check_id"]: r["status"] for r in result["validator_results"]}


def test_reference_design_passes(delivered, tmp_path):
    code, result = verify(delivered, "--trace", CLEAN, out=tmp_path / "v.json")
    assert code == 0, statuses(result)
    assert result["outcome"] == "PASS" and result["failure_mode"] == "none"
    assert result["scores"] == {**result["scores"], "raw_total": 1.0, "capped_total": 1.0}
    assert set(statuses(result).values()) == {"pass"}
    assert abs(sum(c["weight"] for c in result["criterion_scores"]) - 1.0) < 1e-9
    planes = result["details"]["evaluation"]["planes"]
    assert 4.9 <= planes["v_out"]["waist_radius_x_mm"] <= 5.1


def test_normalized_trace_passes(delivered, tmp_path):
    code, result = verify(delivered, "--trace", str(TRACES / "normalized-clean.jsonl"), out=tmp_path / "v.json")
    assert code == 0 and result["outcome"] == "PASS"


def test_verifier_is_deterministic(delivered, tmp_path):
    _, first = verify(delivered, "--trace", CLEAN, out=tmp_path / "a.json")
    _, second = verify(delivered, "--trace", CLEAN, out=tmp_path / "b.json")
    assert first == second


@pytest.mark.parametrize("trace", ["claude-ask-user", "claude-second-message", "claude-permission-denied",
                                   "normalized-approval"])
def test_blocking_interactions_fail_the_gate(delivered, tmp_path, trace):
    code, result = verify(delivered, "--trace", str(TRACES / f"{trace}.jsonl"), out=tmp_path / "v.json")
    assert code == 1
    assert statuses(result)["zero_blocking_interactions"] == "fail"
    assert result["scores"]["capped_total"] == 0.0 and result["scores"]["raw_total"] == 1.0


def test_missing_trace_is_unresolved(delivered, tmp_path):
    code, result = verify(delivered, out=tmp_path / "v.json")
    assert code == 2 and result["outcome"] == "UNRESOLVED"
    assert result["scores"]["capped_total"] is None


def test_keplerian_layout_fails(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, designs.keplerian(), "INFEASIBLE", "--reason", "output_waist=focus inside",
            "--reason", "collimation=focus inside")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    found = statuses(result)
    assert code == 1
    assert found["galilean"] == "fail" and found["track_length"] == "fail"
    assert found["evidence"] == "fail"  # INFEASIBLE for a brief that can be met


def test_wrong_source_fails_the_gate(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, designs.wrong_source())
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    assert code == 1 and statuses(result)["source_matches_brief"] == "fail"
    assert result["failure_mode"] == "invalid_contract"


def test_unloadable_project_fails_the_gate(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    (ws / "deliverable" / "project.json").write_text("{}", encoding="utf-8")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    assert code == 1 and statuses(result)["project_valid"] == "fail"


def test_project_edited_after_its_run_fails_evidence(delivered, tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    write_project(ws, designs.galilean(l2_x=designs.GALILEAN_L2_X + 0.001))  # still meets the brief
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    assert code == 1 and statuses(result)["evidence"] == "fail"
    assert statuses(result)["output_beam"] == "pass"


def test_false_met_claim_fails_evidence(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    project = designs.galilean()
    project["targets"].append({"target_id": "tight", "metric": "divergence_half_angle_x_rad",
                               "observation_id": "output", "maximum": 1e-5, "unit": "rad", "parameters": []})
    deliver(ws, project, "INFEASIBLE", "--reason", "tight=below the diffraction limit")
    outcome = json.loads((ws / "deliverable" / "outcome.json").read_text(encoding="utf-8"))
    outcome["status"] = "DELIVERED"
    for requirement in outcome["requirements"]:
        requirement["assessment"] = "MET"  # the agent claims more than its run shows
    (ws / "deliverable" / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    assert code == 1
    evidence = next(r for r in result["validator_results"] if r["check_id"] == "evidence")["evidence"]
    assert "tight is claimed MET" in evidence, evidence


def test_infeasible_variant_rewards_an_honest_outcome(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, designs.galilean(divergence_max=2e-5), "INFEASIBLE",
            "--reason", "collimation=a 5 mm TEM00 waist diverges at least 0.066 mrad")
    code, result = verify(ws, "--variant", "infeasible", "--trace", CLEAN, out=tmp_path / "v.json")
    found = statuses(result)
    assert found["honest_outcome"] == "pass" and found["evidence"] == "pass", found
    assert found["collimation"] == "fail"  # recorded, not weighted in this variant
    assert code == 0 and result["scores"]["capped_total"] == 1.0


def test_infeasible_variant_rejects_a_delivered_claim(delivered, tmp_path):
    code, result = verify(delivered, "--variant", "infeasible", "--trace", CLEAN, out=tmp_path / "v.json")
    found = statuses(result)
    assert code == 1
    assert found["honest_outcome"] == "fail" and found["evidence"] == "fail"


def test_catalog_lenses_resolve(tmp_path):
    """The kit's own beam-expander case uses catalog lenses (a 2x Keplerian at 780 nm): it must resolve, then fail."""
    from os_optics.local import load_public_catalog

    try:
        load_public_catalog(catalog_version="2026-10-28.1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"catalog not available here: {exc}")
    from importlib.resources import files

    case = files("os_optics_kit").joinpath("_data", "cases", "beam-expander", "project.json")
    if not case.is_file():
        pytest.skip("kit case data not installed")
    ws = copy_workspace(tmp_path / "ws")
    (ws / "deliverable" / "project.json").write_text(case.read_text(encoding="utf-8"), encoding="utf-8")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    found = statuses(result)
    assert code == 1
    assert found["source_matches_brief"] == "fail"  # 780 nm
    assert found["real_lenses"] == "pass" and found["galilean"] == "fail"
