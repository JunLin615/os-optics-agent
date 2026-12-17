"""verify.py: re-evaluates the delivered Project, checks evidence and the session trace, scores like the bench."""
import json
import shutil

import pytest

import designs
from conftest import REPO, TRACES, copy_workspace, deliver, script, verify, write_project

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


def test_claude_trace_without_a_brief_echo_passes(delivered, tmp_path):
    """`claude -p` does not echo the prompt; sub-agent prompts carry parent_tool_use_id and are not human input."""
    code, result = verify(delivered, "--trace", str(TRACES / "claude-no-echo.jsonl"), out=tmp_path / "v.json")
    assert code == 0, statuses(result)
    assert result["details"]["trace"]["extra_human_messages"] == 0


def test_normalized_trace_passes(delivered, tmp_path):
    code, result = verify(delivered, "--trace", str(TRACES / "normalized-clean.jsonl"), out=tmp_path / "v.json")
    assert code == 0 and result["outcome"] == "PASS"


def test_verifier_is_deterministic(delivered, tmp_path):
    _, first = verify(delivered, "--trace", CLEAN, out=tmp_path / "a.json")
    _, second = verify(delivered, "--trace", CLEAN, out=tmp_path / "b.json")
    assert first == second


@pytest.mark.parametrize("trace", ["claude-ask-user", "claude-second-message", "claude-permission-denied",
                                   "claude-no-echo-second-message", "normalized-approval"])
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


def test_keplerian_focus_between_the_lenses_is_found(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, designs.keplerian())
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    galilean = next(r for r in result["validator_results"] if r["check_id"] == "galilean")
    assert galilean["details"]["internal_waists_mm"] and galilean["details"]["min_internal_radius_mm"] < 0.05


def test_a_beam_that_is_not_collimated_fails_even_within_the_divergence_limit(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, designs.galilean(l2_x=designs.GALILEAN_L2_X + 0.05))  # converging slightly
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    collimation = next(r for r in result["validator_results"] if r["check_id"] == "collimation")
    assert collimation["status"] == "fail"
    assert all(d <= 1e-4 for d in collimation["details"]["divergence_rad"])  # the divergence alone would pass
    assert all(abs(g) > 0.005 for g in collimation["details"]["radius_change_rel"])


def test_a_forged_run_fails_evidence(delivered, tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    forged = ws / "results" / "runs" / "forged"
    forged.mkdir(parents=True)
    shutil.copy(ws / "deliverable" / "project.json", forged / "project.json")
    (forged / "manifest.json").write_text("{}", encoding="utf-8")
    outcome = json.loads((ws / "deliverable" / "outcome.json").read_text(encoding="utf-8"))
    outcome["runs"][0]["path"] = "results/runs/forged"
    (ws / "deliverable" / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    evidence = next(r for r in result["validator_results"] if r["check_id"] == "evidence")
    assert code == 1 and evidence["status"] == "fail" and "engine cannot read the run" in evidence["evidence"]


def test_evidence_outside_the_workspace_fails(delivered, tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    outcome = json.loads((ws / "deliverable" / "outcome.json").read_text(encoding="utf-8"))
    outcome["evidence"].append(str(ws.parent))
    (ws / "deliverable" / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    assert statuses(result)["evidence"] == "fail"


def test_pending_records_that_point_at_nothing_do_not_count(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, designs.galilean())
    pending = ws / "results" / "pending-nodes.jsonl"
    lines = pending.read_text(encoding="utf-8").splitlines()
    fake = [json.dumps({"status": "PENDING_KIT_NODE", "project": "results/none.json", "project_hash": "x",
                        "branch": f"b{i}"}) for i in range(3)]
    pending.write_text("\n".join(lines[:1] + fake) + "\n", encoding="utf-8")  # one real milestone, three made up
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    tree = next(r for r in result["validator_results"] if r["check_id"] == "design_tree")
    assert tree["status"] == "fail" and tree["details"]["rejected_records"] == 3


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
        load_public_catalog(catalog_version=json.loads((REPO / "versions.lock.json").read_text(encoding="utf-8"))
                            ["catalog"]["release"])
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"catalog not available here: {exc}")
    from importlib.resources import files

    case = files("os_optics_kit").joinpath("_data", "cases", "beam-expander", "project.json")
    if not case.is_file():
        pytest.skip("kit case data not installed")
    ws = copy_workspace(tmp_path / "ws")
    project = json.loads(case.read_text(encoding="utf-8"))
    project["environment"]["pressure_pa"] = "101325"  # the brief's air (the kit case is in vacuum)
    (ws / "deliverable" / "project.json").write_text(json.dumps(project), encoding="utf-8")
    code, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    found = statuses(result)
    assert code == 1
    assert found["source_matches_brief"] == "fail"  # 780 nm
    assert found["real_lenses"] == "pass" and found["galilean"] == "fail"


def test_pending_records_without_a_run_do_not_count(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    deliver(ws, designs.galilean())
    pending = ws / "results" / "pending-nodes.jsonl"
    real_hash = json.loads(pending.read_text(encoding="utf-8").splitlines()[-1])["project_hash"]
    fake = [json.dumps({"status": "PENDING_KIT_NODE", "project": "deliverable/project.json", "project_hash": real_hash,
                        "branch": b}) for b in ("a", "b")]
    pending.write_text("\n".join(fake) + "\n", encoding="utf-8")
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    tree = next(r for r in result["validator_results"] if r["check_id"] == "design_tree")
    assert tree["status"] == "fail" and tree["details"]["rejected_records"] == 2


def test_editing_one_project_file_between_milestones_counts_both(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, designs.galilean(l2_x=100.0))
    script(ws, "evaluate.py", "deliverable/project.json", "--name", "start", "--branch", "first-order")
    write_project(ws, designs.galilean())  # the same file, edited in place
    script(ws, "evaluate.py", "deliverable/project.json", "--name", "final", "--branch", "main",
           "--parent", "first-order")
    _, result = verify(ws, "--trace", CLEAN, out=tmp_path / "v.json")
    tree = next(r for r in result["validator_results"] if r["check_id"] == "design_tree")
    assert tree["status"] == "pass", tree


def test_process_facts_fail_the_interaction_gate(delivered, tmp_path):
    """A run killed at the timeout or by a signal did not end on its own: an execution failure, not a design one."""
    for name, meta in (("t", {"timed_out": True}), ("s", {"signal": "SIGKILL"})):
        facts = tmp_path / f"{name}.json"
        facts.write_text(json.dumps(meta), encoding="utf-8")
        code, result = verify(delivered, "--trace", CLEAN, "--run-meta", str(facts), out=tmp_path / f"{name}-v.json")
        assert statuses(result)["zero_blocking_interactions"] == "fail"
        assert result["failure_mode"] == "agent_timeout" and result["scores"]["capped_total"] == 0.0
