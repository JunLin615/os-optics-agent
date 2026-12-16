"""The starter helpers against the pinned engine and kit: one JSON line each, results under results/."""
import json

import designs
from conftest import REPO, script, write_project


def test_evaluate_runs_and_records_a_pending_node(workspace):
    write_project(workspace, designs.galilean(), "results/p.json")
    code, out, text = script(workspace, "evaluate.py", "results/p.json", "--branch", "main", "-m", "first",
                             "--parent", "HEAD", "--artifact", "layout=results/p.json")
    assert code == 0, text
    assert out["status"] == "PASS" and out["targets"]["output_waist"]["assessment"] == "MET"
    assert out["node"]["status"] == "PENDING_KIT_NODE"
    record = json.loads((workspace / "results" / "pending-nodes.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    # The call kit#137 plans: node commit P.json [--branch B] [--parent REF]... [-m MSG] [--run RUN] [--artifact R=F]
    assert record["argv"] == ["os-optics-kit", "node", "commit", "results/p.json", "--branch", "main", "--parent", "HEAD",
                              "-m", "first", "--run", "results/runs/p", "--artifact", "layout=results/p.json"]
    assert record["project_hash"]
    assert (workspace / "results" / "runs" / "p" / "manifest.json").is_file()


def test_evaluate_without_node_env_still_falls_back(workspace):
    """The pinned kit has no 'node' command yet: detection, not the env switch, must keep the helper working."""
    write_project(workspace, designs.galilean(), "results/p.json")
    code, out, text = script(workspace, "evaluate.py", "results/p.json", env_extra={"OS_OPTICS_NODE": "auto"})
    assert code == 0, text
    assert out["node"]["status"] in ("PENDING_KIT_NODE", "COMMITTED")


def test_evaluate_refuses_a_missing_project(workspace):
    code, out, _ = script(workspace, "evaluate.py", "results/missing.json")
    assert code == 4 and out["status"] == "ERROR"


def test_evaluate_reports_unmet_targets(workspace):
    write_project(workspace, designs.galilean(l2_x=110.0), "results/p.json")
    code, out, _ = script(workspace, "evaluate.py", "results/p.json", "--no-commit")
    assert code == 1
    assert out["targets"]["output_waist"]["assessment"] != "MET"
    assert "node" not in out


def test_sweep_compact_result(workspace):
    write_project(workspace, designs.galilean(l2_x=100.0), "results/start.json")
    spec = {"base_project": "start.json", "max_evaluations": 3,
            "parameters": [{"name": "l2_x", "unit": "mm", "range": {"start": 97, "stop": 99, "count": 3},
                            "ops": [{"op": "set_component_pose", "instance_id": "L2",
                                     "position_mm": ["$value", 0.0, 0.0]}]}],
            "targets": ["output_waist", "collimation"],
            "objective": {"column": "target:collimation", "sense": "minimize"}}
    (workspace / "results" / "sweep.json").write_text(json.dumps(spec), encoding="utf-8")
    code, out, text = script(workspace, "sweep.py", "results/sweep.json", "--branch", "sweep")
    assert code == 0, text
    assert out["requested"] == 3
    best = out["best"]["parameters"]["l2_x"]
    assert (best["value"] if isinstance(best, dict) else best) == 98.0
    assert out["node"]["status"] == "PENDING_KIT_NODE"


def test_merit_staged_optimization(workspace):
    write_project(workspace, designs.galilean(l2_x=100.0), "results/start.json")
    spec = {"schema": "os-optics-agent.merit-spec", "schema_version": 1, "project": "start.json",
            "variables": [{"name": "l2_x", "unit": "mm", "nominal": 100, "bounds": [90, 110],
                           "ops": [{"op": "set_component_pose", "instance_id": "L2",
                                    "position_mm": ["$value", 0.0, 0.0]}]}],
            "objectives": [{"name": "waist", "source": {"target": "output_waist"}, "goal": 5.0, "scale": 0.01}],
            "constraints": [{"name": "collimated", "source": {"target": "collimation"}, "maximum": 1e-4,
                             "scale": 1e-5}],
            "stages": [{"name": "spacing", "variables": ["l2_x"], "method": "bounded", "max_evaluations": 25}]}
    (workspace / "results" / "merit.json").write_text(json.dumps(spec), encoding="utf-8")
    code, out, text = script(workspace, "merit.py", "results/merit.json", "--branch", "merit")
    assert code == 0, text
    assert out["feasible"] is True and out["requirement_outcome"] == "PASS"
    assert abs(out["best"]["l2_x"] - designs.GALILEAN_L2_X) < 0.05
    assert (workspace / "results" / "merit" / "merit" / "history.jsonl").is_file()


def test_merit_refuses_a_bad_spec(workspace):
    (workspace / "results" / "bad.json").write_text('{"schema": "nope"}', encoding="utf-8")
    code, out, _ = script(workspace, "merit.py", "results/bad.json")
    assert code == 4 and out["error"]["code"] == "SPEC_INVALID"


def test_post_writes_evidence(workspace):
    write_project(workspace, designs.galilean(), "results/p.json")
    script(workspace, "evaluate.py", "results/p.json", "--no-commit")
    code, out, text = script(workspace, "post.py", "results/runs/p", "--views", "iso")
    assert code in (0, 1), text
    roles = dict(item.split("=", 1) for item in out["artifacts"])
    assert {"summary", "monitors"} <= set(roles)
    manifest = json.loads((workspace / "results" / "post" / "p" / "manifest.json").read_text(encoding="utf-8"))
    assert all(len(entry["sha256"]) == 64 for entry in manifest["files"])


def test_outcome_refuses_an_inconsistent_claim(workspace):
    write_project(workspace, designs.galilean(l2_x=110.0))
    script(workspace, "evaluate.py", "deliverable/project.json", "--name", "final", "--no-commit")
    code, out, _ = script(workspace, "outcome.py", "write", "--status", "DELIVERED", "--summary", "x",
                          "--run", "results/runs/final")
    assert code == 4 and out["error"]["code"] == "OUTCOME_INCONSISTENT"
    code, out, _ = script(workspace, "outcome.py", "write", "--status", "INFEASIBLE", "--summary", "x",
                          "--run", "results/runs/final", "--reason", "output_waist=spacing out of range",
                          "--reason", "collimation=spacing out of range")
    assert code == 0, out
    code, out, _ = script(workspace, "outcome.py", "check")
    assert code == 0 and out["status"] == "VALID"


def test_outcome_check_catches_a_stale_run(delivered, tmp_path):
    import shutil

    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    project = json.loads((ws / "deliverable" / "project.json").read_text(encoding="utf-8"))
    project["components"][2]["nominal_pose"]["position_mm"][0] += 1.0  # edited after the run
    write_project(ws, project)
    code, out, _ = script(ws, "outcome.py", "check")
    assert code == 1 and out["status"] == "INVALID"
    assert any("changed after" in problem for problem in out["problems"])


def test_outcome_refuses_a_reason_without_an_id(workspace):
    code, out, _ = script(workspace, "outcome.py", "write", "--status", "BLOCKED", "--summary", "x",
                          "--blocker", "no engine", "--reason", "no equals sign here")
    assert code == 4 and out["error"]["code"] == "BAD_ARGUMENT"


def test_outcome_check_rejects_evidence_outside_the_workspace(delivered, tmp_path):
    import shutil

    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    path = ws / "deliverable" / "outcome.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["evidence"].append("../outside.json")
    doc["assumptions"] = "not a list"
    path.write_text(json.dumps(doc), encoding="utf-8")
    code, out, _ = script(ws, "outcome.py", "check")
    assert code == 1 and out["status"] == "INVALID"
    assert any("inside the workspace" in p for p in out["problems"]) and any("must be a list" in p for p in out["problems"])


def test_post_into_an_existing_empty_folder(workspace):
    write_project(workspace, designs.galilean(), "results/p.json")
    script(workspace, "evaluate.py", "results/p.json", "--no-commit")
    (workspace / "results" / "post" / "p").mkdir(parents=True)
    code, out, text = script(workspace, "post.py", "results/runs/p", "--no-snapshot")
    assert code in (0, 1) and out["status"] in ("DONE", "PARTIAL"), text


def test_outcome_tolerates_bad_values(delivered, tmp_path):
    import shutil

    ws = tmp_path / "ws"
    shutil.copytree(delivered, ws)
    code, out, _ = script(ws, "outcome.py", "write", "--status", "BLOCKED", "--summary", "x", "--blocker", "y",
                          "--requirement", "[1]", "--out", "results/o.json")
    assert code == 4 and out["error"]["code"] == "REQUIREMENT_INVALID"
    path = ws / "deliverable" / "outcome.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["status"] = "INFEASIBLE"
    doc["requirements"] = [{"id": "output_waist", "assessment": "UNMET", "reason": 5}]
    doc["project"]["path"] = 5
    path.write_text(json.dumps(doc), encoding="utf-8")
    code, out, _ = script(ws, "outcome.py", "check")
    assert code in (0, 1) and out["status"] in ("VALID", "INVALID")
    doc["status"] = "DELIVERED"
    path.write_text(json.dumps(doc), encoding="utf-8")
    code, out, _ = script(ws, "outcome.py", "check")
    assert code == 1 and out["status"] == "INVALID"


def _outcome_module(ws, monkeypatch, targets):
    """outcome.py of a copied workspace, its run summary replaced by a fake one (no engine needed)."""
    import importlib.util
    import shutil
    import sys

    shutil.copytree(REPO / "workspace" / "scripts", ws / "scripts")
    shutil.copytree(REPO / "workspace" / "schemas", ws / "schemas")
    (ws / "results" / "runs" / "final").mkdir(parents=True)
    (ws / "results" / "runs" / "final" / "manifest.json").write_text("{}", encoding="utf-8")
    (ws / "deliverable").mkdir()
    (ws / "deliverable" / "project.json").write_text("{}", encoding="utf-8")
    monkeypatch.syspath_prepend(str(ws / "scripts"))
    monkeypatch.delitem(sys.modules, "_common", raising=False)  # each copy resolves its own workspace
    spec = importlib.util.spec_from_file_location("outcome_under_test", ws / "scripts" / "outcome.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    summary = {"identity": {"project_hash": "h"}, "requirement_outcome": "PASS", "targets": targets}
    monkeypatch.setattr(module, "run_record", lambda run: (
        {"path": "results/runs/final", "project_hash": "h", "result_hash": None, "requirement_outcome": "PASS"},
        summary))
    monkeypatch.setattr(module, "project_hash", lambda path: "h")
    return module


def test_outcome_keeps_agent_chosen_targets_out_of_the_requirements(tmp_path, monkeypatch, capsys):
    """Item 8 (2026-12-16): a threshold the agent chose (target id `assumed_...`) never becomes a requirement of the
    outcome, and a Project that still carries one is not delivered."""
    import jsonschema

    user = {"id": "output_waist", "value": 2.0, "unit": "mm", "assessment": "MET"}
    chosen = {"id": "assumed_rms_spot", "value": 0.01, "unit": "mm", "assessment": "MET"}
    base = ["--summary", "x", "--run", "results/runs/final"]

    # every target MET, but the delivered Project still carries the working choice: not delivered
    mod = _outcome_module(tmp_path / "ws", monkeypatch, [user, chosen])
    assert mod.main(["write", "--status", "DELIVERED", *base]) == 4
    refused = json.loads(capsys.readouterr().out)
    assert refused["error"]["code"] == "WORKING_CHOICE_DELIVERED" and chosen["id"] in refused["error"]["targets"]
    assert not (tmp_path / "ws" / "deliverable" / "outcome.json").exists()

    # an unmet working choice is no reason for INFEASIBLE while the user's requirements are met
    mod = _outcome_module(tmp_path / "ws2", monkeypatch, [user, {**chosen, "assessment": "UNMET"}])
    assert mod.main(["write", "--status", "INFEASIBLE", *base]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "OUTCOME_INCONSISTENT"

    # INFEASIBLE on the user's requirement: the working choice is listed as an assumption, never a requirement
    mod = _outcome_module(tmp_path / "ws3", monkeypatch, [{**user, "assessment": "UNMET"}, chosen])
    assert mod.main(["write", "--status", "INFEASIBLE", *base, "--reason", "output_waist=bound"]) == 0
    capsys.readouterr()
    doc = json.loads((tmp_path / "ws3" / "deliverable" / "outcome.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in doc["requirements"]] == [user["id"]]
    assert any(chosen["id"] in a and str(chosen["value"]) in a for a in doc["assumptions"])
    schema = json.loads((tmp_path / "ws3" / "schemas" / "outcome.v1.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)

    # a hand-written outcome that stores a working choice as a requirement does not check
    doc["requirements"].append({"id": "cfg/assumed_rms_spot", "target": None, "value": 0.01, "unit": "mm",
                                "assessment": "UNMET", "reason": "y"})
    assert any(chosen["id"] in p for p in mod.problems_of(doc))
