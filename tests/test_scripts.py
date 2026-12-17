"""The starter helpers against the pinned engine and kit: one JSON line each, results under results/."""
import json

import pytest

import designs
from conftest import REPO, script, write_project


@pytest.fixture(autouse=True)
def _no_host_conversation(monkeypatch):
    """outcome.py judges reviews for the conversation the agent host names in the environment; a test runs with none
    unless it sets one (the suite may itself run in an agent host's shell)."""
    for variable in ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID"):
        monkeypatch.delenv(variable, raising=False)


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
    schema = json.loads((tmp_path / "ws3" / "schemas" / "outcome.v2.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)

    # a hand-written outcome that stores a working choice as a requirement does not check
    doc["requirements"].append({"id": "cfg/assumed_rms_spot", "target": None, "value": 0.01, "unit": "mm",
                                "assessment": "UNMET", "reason": "y"})
    assert any(chosen["id"] in p for p in mod.problems_of(doc))


# --- review block (outcome v2): independent reviews are reported apart from the physics status --------------------

LEAD = {"session": "lead-1", "preset": "os-optics-lead", "context": "root"}


def _review(rid, kind, *, stage="final", independent=True, problems=(), since=0, mandate=()):
    reviewer = {"session": f"st-{rid}", "preset": "os-optics-staff", "context": "fresh"} if independent else LEAD
    return {"id": rid, "kind": kind, "stage": stage, "started_by": LEAD, "reviewer": reviewer,
            "sequence": "start>initial>history>final", "independent": independent, "problems": list(problems),
            "commits_since_start": since, "mandate_changes_since_start": len(mandate), "mandate_changes": list(mandate)}


def _fake_kit(module, monkeypatch, *, reviews=None, status=None, branches=(), ledger=()):
    """Answer the kit calls outcome.py makes: team status, node log --all, team ledger list."""
    calls = []

    def kit(*args, **kw):
        calls.append(args)
        if args[:2] == ("team", "status"):
            if status is not None:
                return 0, status, ""
            if reviews is None:
                return 4, None, "TEAM_NOT_FOUND"
            return 0, {"status": "COMPLETED", "observations": {"reviews": reviews}}, ""
        if args[:2] == ("node", "log"):
            return 0, {"status": "COMPLETED", "nodes": [{"node_id": b, "refs": [b]} for b in branches]}, ""
        if args[:3] == ("team", "ledger", "list"):
            return 0, {"status": "COMPLETED", "entries": list(ledger)}, ""
        return 4, None, "unexpected"

    monkeypatch.setattr(module, "kit", kit)
    monkeypatch.setattr(module, "node_available", lambda: True)
    return calls


def _with_team(ws):
    journal = ws / ".os-optics" / "team" / "journal.jsonl"
    journal.parent.mkdir(parents=True)
    journal.write_text("{}\n", encoding="utf-8")


def _written(ws, capsys):
    line = json.loads(capsys.readouterr().out)
    return line, json.loads((ws / "deliverable" / "outcome.json").read_text(encoding="utf-8"))


MET = [{"id": "output_waist", "value": 2.0, "unit": "mm", "assessment": "MET"}]
BASE = ["--summary", "x", "--run", "results/runs/final"]


def test_review_not_required_for_a_simple_design(tmp_path, monkeypatch, capsys):
    import jsonschema

    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    _fake_kit(mod, monkeypatch, branches=["main"])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    line, doc = _written(ws, capsys)
    assert doc["schema_version"] == 2 and doc["status"] == "DELIVERED"
    assert doc["review"] == {"status": "NOT_REQUIRED", "required_because": [], "reviews": [], "unreviewed_scope": [],
                             "waiver_source": None}
    assert line["review"] == "NOT_REQUIRED"
    jsonschema.validate(doc, json.loads((ws / "schemas" / "outcome.v2.schema.json").read_text(encoding="utf-8")))


def test_review_required_but_missing_never_changes_the_physics_status(tmp_path, monkeypatch, capsys):
    """Routes or a team make reviews required; without them the design is still DELIVERED (physics), and the outcome
    says plainly what nobody reviewed."""
    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    _fake_kit(mod, monkeypatch, branches=["kep", "gal"])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    line, doc = _written(ws, capsys)
    assert doc["status"] == "DELIVERED"
    assert doc["review"]["status"] == "UNREVIEWED" and line["review"] == "UNREVIEWED"
    assert any("2 design branches" in b for b in doc["review"]["required_because"])
    assert doc["review"]["unreviewed_scope"] == ["no optical review", "no mission review"]
    assert line["unreviewed_scope"] == doc["review"]["unreviewed_scope"]

    # the host's observation alone also makes it required
    monkeypatch.setenv("DSH_OSO_REVIEW_EXPECTED", "1")
    ws2 = tmp_path / "ws2"
    mod = _outcome_module(ws2, monkeypatch, [{**MET[0], "assessment": "UNMET"}])
    _fake_kit(mod, monkeypatch, branches=["main"])
    assert mod.main(["write", "--status", "INFEASIBLE", *BASE, "--reason", "output_waist=bound"]) == 0
    _, doc = _written(ws2, capsys)
    assert doc["status"] == "INFEASIBLE" and doc["review"]["status"] == "UNREVIEWED"
    assert any("host saw substantive design work" in b for b in doc["review"]["required_because"])


def test_review_status_follows_the_teams_reviews(tmp_path, monkeypatch, capsys):
    import jsonschema

    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    cases = [
        ([], "UNREVIEWED", ["no optical review", "no mission review"]),
        ([_review("R1", "optical"), _review("R2", "mission")], "REVIEWED", []),
        ([_review("R1", "optical", since=3), _review("R2", "mission")], "PARTIAL",
         ["3 design commit(s) after optical review R1"]),
        ([_review("R1", "optical"), _review("R2", "mission", stage="initial")], "PARTIAL",
         ["mission review R2 not finished (initial)"]),
        # a self-review or a forked reviewer is recorded, never counted as independent
        ([_review("R1", "optical", independent=False, problems=["self-review"]),
          _review("R2", "mission", independent=False, problems=["inherited-context"])], "UNREVIEWED",
         ["optical review R1 not independent (self-review)", "mission review R2 not independent (inherited-context)"]),
        ([_review("R1", "optical", independent=None, problems=["unattested"]), _review("R2", "mission")], "PARTIAL",
         ["optical review R1: the record lacks the evidence of who wrote it (unattested)"]),
        # a requirement-class change after the reviews: they no longer cover the mandate, with no new design commit
        ([_review("R1", "optical", mandate=["L7"]), _review("R2", "mission", mandate=["L7"])], "PARTIAL",
         ["the mandate changed after optical review R1 (1 requirement, user change, constraint or criterion: L7)",
          "the mandate changed after mission review R2 (1 requirement, user change, constraint or criterion: L7)"]),
        # a kit that reports independence but not the mandate changes (the December 17 team-record kit) never counts
        ([{k: v for k, v in _review("R1", "optical").items() if not k.startswith("mandate")},
          {k: v for k, v in _review("R2", "mission").items() if not k.startswith("mandate")}], "UNREVIEWED",
         [f"{kind} review {rid}: the team record lacks the evidence that it covers this design and mandate (no count "
          "of design commits and mandate changes since it started; a newer os-optics-kit reports them)"
          for kind, rid in (("optical", "R1"), ("mission", "R2"))]),
    ]
    for n, (reviews, expected, scope) in enumerate(cases):
        ws = tmp_path / f"ws{n}"
        mod = _outcome_module(ws, monkeypatch, MET)
        _with_team(ws)
        _fake_kit(mod, monkeypatch, reviews=reviews, branches=["main"])
        assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0, n
        _, doc = _written(ws, capsys)
        assert doc["status"] == "DELIVERED", n
        assert (doc["review"]["status"], doc["review"]["unreviewed_scope"]) == (expected, scope), n
        assert doc["review"]["required_because"] == ["a design team record exists (.os-optics/team)"], n
        assert mod.problems_of(doc) == [], n
        jsonschema.validate(doc, json.loads((ws / "schemas" / "outcome.v2.schema.json").read_text(encoding="utf-8")))


def test_review_from_an_older_kit_is_never_counted_as_reviewed(tmp_path, monkeypatch, capsys):
    """A kit without observations.reviews reports only the last review of each kind: its writer is unknown."""
    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    _with_team(ws)
    status = {"status": "COMPLETED", "observations": {
        "last_review": {"optical": {"id": "R1", "stage": "final"}, "mission": {"id": "R2", "stage": "final"}},
        "commits_since_review": {"optical": 0, "mission": 0}}}
    _fake_kit(mod, monkeypatch, status=status)
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    _, doc = _written(ws, capsys)
    assert doc["review"]["status"] == "UNREVIEWED"
    assert [r["independent"] for r in doc["review"]["reviews"]] == [None, None]


def test_review_waiver_needs_the_users_recorded_decision(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    _with_team(ws)
    _fake_kit(mod, monkeypatch, reviews=[], ledger=[{"id": "L4", "kind": "user-change", "text": "no reviews"}])
    assert mod.main(["write", "--status", "DELIVERED", *BASE, "--review-waived", "the user said so"]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "REVIEW_WAIVER_UNRECORDED"
    assert not (ws / "deliverable" / "outcome.json").exists()
    assert mod.main(["write", "--status", "DELIVERED", *BASE, "--review-waived", "L4"]) == 0
    _, doc = _written(ws, capsys)
    assert doc["review"]["status"] == "WAIVED" and doc["review"]["waiver_source"] == "L4: no reviews"

    # without a team record the user's words are the source
    ws2 = tmp_path / "ws2"
    mod = _outcome_module(ws2, monkeypatch, MET)
    _fake_kit(mod, monkeypatch, branches=["a", "b"])
    assert mod.main(["write", "--status", "DELIVERED", *BASE, "--review-waived", "brief: skip reviews"]) == 0
    _, doc = _written(ws2, capsys)
    assert doc["review"]["status"] == "WAIVED" and doc["review"]["waiver_source"] == "brief: skip reviews"


def test_review_with_the_real_kit_team_record(tmp_path, monkeypatch, capsys):
    """Against the installed kit: a team record makes reviews required; with none done the outcome is UNREVIEWED."""
    import subprocess
    import sys

    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    for variable in ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_PRESET", "DSH_OSO_CONTEXT"):
        monkeypatch.delenv(variable, raising=False)
    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    monkeypatch.setattr(mod, "node_available", lambda: False)
    done = subprocess.run([sys.executable, "-m", "os_optics_kit", "team", "init", "--text", "a 5x expander",
                           "--workspace", str(ws)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    _, doc = _written(ws, capsys)
    assert doc["status"] == "DELIVERED" and doc["review"]["status"] == "UNREVIEWED"
    assert doc["review"]["unreviewed_scope"] == ["no optical review", "no mission review"]


def test_check_reads_v1_and_v2_outcomes(tmp_path, monkeypatch, capsys):
    import jsonschema

    ws = tmp_path / "ws"
    mod = _outcome_module(ws, monkeypatch, MET)
    _with_team(ws)
    _fake_kit(mod, monkeypatch, reviews=[_review("R1", "optical"), _review("R2", "mission")])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    _, doc = _written(ws, capsys)
    path = ws / "deliverable" / "outcome.json"
    assert mod.main(["check"]) == 0
    assert json.loads(capsys.readouterr().out)["review"] == "REVIEWED"

    # an outcome written before v2: valid, its review unknown
    legacy = {k: v for k, v in doc.items() if k != "review"} | {"schema_version": 1}
    jsonschema.validate(legacy, json.loads((ws / "schemas" / "outcome.v1.schema.json").read_text(encoding="utf-8")))
    path.write_text(json.dumps(legacy), encoding="utf-8")
    assert mod.main(["check"]) == 0
    assert json.loads(capsys.readouterr().out) | {"file": None} == {
        "status": "VALID", "file": None, "outcome": "DELIVERED", "review": "UNKNOWN", "problems": []}

    # a review block that claims more than it holds does not check
    for review, needle in (({**doc["review"], "reviews": [_review("R1", "optical", independent=False)]},
                            "final, independent optical review"),
                           ({**doc["review"], "reviews": [_review("R1", "optical", mandate=["L3"]),
                                                           _review("R2", "mission")]},
                            "no mandate change after it started"),
                           ({**doc["review"], "reviews": [
                               {k: v for k, v in _review("R1", "optical").items() if not k.startswith("mandate")},
                               _review("R2", "mission")]}, "final, independent optical review"),
                           ({**doc["review"], "status": "PARTIAL"}, "unreviewed scope"),
                           ({**doc["review"], "status": "WAIVED"}, "source of the user's decision"),
                           ({**doc["review"], "status": "PASS"}, "review.status")):
        path.write_text(json.dumps({**doc, "review": review}), encoding="utf-8")
        assert mod.main(["check"]) == 1
        out = json.loads(capsys.readouterr().out)
        assert any(needle in p for p in out["problems"]), (needle, out)
    path.write_text(json.dumps({k: v for k, v in doc.items() if k != "review"}), encoding="utf-8")
    assert mod.main(["check"]) == 1
    assert "missing field review" in json.loads(capsys.readouterr().out)["problems"]


# --- review block against the real kit: who reviewed, and for which mandate (owner's reproduction, December 17) ----

ACTOR = {"session": "DSH_SESSION_ID", "root": "DSH_OSO_ROOT_SESSION_ID", "parent": "DSH_OSO_PARENT_SESSION_ID",
         "preset": "DSH_OSO_PRESET", "name": "DSH_OSO_AGENT_NAME", "context": "DSH_OSO_CONTEXT"}
KIT_LEAD = ("lead-1", {"root": "lead-1", "preset": "os-optics-lead", "context": "root"})


def _staff(name, root="lead-1"):
    return name, {"root": root, "parent": root, "preset": "os-optics-staff", "name": name, "context": "fresh"}


class _Team:
    """A team record in an outcome workspace, written through the installed kit's own API as attested agents (the
    host's DSH_* environment of each command), as the OS Optics host does for every shell call."""

    def __init__(self, ws, monkeypatch):
        from os_optics_kit.team import api

        self.api, self.ws, self.mp, self.n = api, ws, monkeypatch, 0
        monkeypatch.setenv("OS_OPTICS_USER_SETTINGS", str(ws.parent / f"{ws.name}-settings.json"))
        monkeypatch.delenv("OS_OPTICS_DESIGN_MODE", raising=False)

    def act(self, who):
        for variable in ACTOR.values():
            self.mp.delenv(variable, raising=False)
        if who is not None:
            self.mp.setenv(ACTOR["session"], who[0])
            for field, value in who[1].items():
                self.mp.setenv(ACTOR[field], value)
        return self.api

    def file(self, text):
        self.n += 1
        path = self.ws.parent / f"{self.ws.name}-judgement-{self.n}.md"
        path.write_text(text, encoding="utf-8")
        return path

    def review(self, kind, reviewer, starter=KIT_LEAD):
        rid = self.act(starter).review_start(kind, workspace=self.ws)["id"]
        self.act(reviewer).review_submit(rid, self.file("first"), stage="initial", workspace=self.ws)
        self.api.review_history(rid, workspace=self.ws)
        self.api.review_submit(rid, self.file("second"), stage="final", workspace=self.ws)
        return rid


def _team_outcome(tmp_path, monkeypatch, name):
    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    ws = tmp_path / name
    mod = _outcome_module(ws, monkeypatch, MET)
    monkeypatch.setattr(mod, "node_available", lambda: False)
    team = _Team(ws, monkeypatch)
    team.act(KIT_LEAD).init(text="Design a 4x beam expander for 633 nm.", workspace=ws)
    return mod, team


def _block(mod, team):
    team.act(None)  # outcome.py runs in the lead's shell; the block must not depend on who asks
    block = mod.review_block(None)
    assert mod.review_problems(block) == [], block
    return block


def test_real_kit_two_fresh_staff_reviews_are_reviewed_and_self_review_is_not(tmp_path, monkeypatch):
    mod, team = _team_outcome(tmp_path, monkeypatch, "good")
    team.review("optical", _staff("st-1"))
    team.review("mission", _staff("st-2"))
    block = _block(mod, team)
    assert (block["status"], block["unreviewed_scope"]) == ("REVIEWED", [])
    assert [(r["independent"], r["mandate_changes_since_start"]) for r in block["reviews"]] == [(True, 0), (True, 0)]

    mod, team = _team_outcome(tmp_path, monkeypatch, "self")
    team.review("optical", KIT_LEAD)
    team.review("mission", KIT_LEAD)
    block = _block(mod, team)
    assert block["status"] == "UNREVIEWED"
    assert all("self-review" in r["problems"] and r["independent"] is False for r in block["reviews"])


def test_real_kit_reviews_by_the_wrong_reviewers_are_never_reviewed(tmp_path, monkeypatch):
    """Counterexamples 1-3: another root conversation, a commander, or the optical reviewer reused for the mission
    review. Each gave REVIEWED before; the kit now names the problem and the outcome never says REVIEWED."""
    other_lead = ("lead-2", {"root": "lead-2", "preset": "os-optics-lead", "context": "root"})
    commander = ("cmd", {**_staff("cmd")[1], "preset": "os-optics-commander"})
    cases = {
        "other-conversation": ((other_lead, other_lead), "UNREVIEWED",
                               {"optical": "other-conversation", "mission": "other-conversation"}),
        "commander": ((commander, commander), "UNREVIEWED",
                      {"optical": "not-staff-reviewer", "mission": "reviewer-not-fresh"}),
        "reused": ((_staff("st-1"), _staff("st-1")), "PARTIAL", {"mission": "reviewer-not-fresh"}),
    }
    for name, ((optical, mission), expected, needles) in cases.items():
        mod, team = _team_outcome(tmp_path, monkeypatch, name)
        team.review("optical", optical)
        team.review("mission", mission)
        block = _block(mod, team)
        assert block["status"] == expected, (name, block)
        for kind, needle in needles.items():
            assert any(line.startswith(f"{kind} review") and "not independent" in line and needle in line
                       for line in block["unreviewed_scope"]), (name, kind, block["unreviewed_scope"])


def test_real_kit_a_new_requirement_is_not_covered_by_earlier_reviews(tmp_path, monkeypatch):
    """Counterexample 4: valid reviews, then another lead records a user change in the same workspace, with no design
    commit after it. The old approvals do not cover the new mandate."""
    mod, team = _team_outcome(tmp_path, monkeypatch, "changed")
    team.review("optical", _staff("st-1"))
    team.review("mission", _staff("st-2"))
    change = team.act(("lead-2", {"root": "lead-2", "preset": "os-optics-lead", "context": "root"})).ledger_add(
        "user-change", "Replace the 4x goal with 12x and use a different wavelength.", source="synthetic spec update",
        workspace=team.ws)["id"]
    block = _block(mod, team)
    assert block["status"] == "PARTIAL"
    assert block["unreviewed_scope"] == [
        f"the mandate changed after {kind} review {rid} (1 requirement, user change, constraint or criterion: {change})"
        for kind, rid in (("optical", "R1"), ("mission", "R2"))]
    assert [r["independent"] for r in block["reviews"]] == [True, True]


def test_real_kit_same_design_continuations_keep_their_reviews(tmp_path, monkeypatch):
    """A rewound or resumed lead continuing the same design (no design commit, no mandate change) keeps the reviews,
    and so does a review a commander opened for a fresh staff reviewer of the same conversation."""
    mod, team = _team_outcome(tmp_path, monkeypatch, "continued")
    team.review("optical", _staff("st-1"))
    commander = ("cmd-1", {"root": "lead-1", "parent": "lead-1", "preset": "os-optics-commander", "context": "fresh"})
    team.review("mission", ("st-2", {**_staff("st-2")[1], "parent": "cmd-1"}), starter=commander)
    api = team.act(("lead-1r", {"root": "lead-1r", "preset": "os-optics-lead", "context": "root"}))
    api.ledger_add("assumption", "N-BK7 only", workspace=team.ws)
    api.route_open("kep", intent="two positive groups", workspace=team.ws)
    api.review_history("R1", workspace=team.ws)
    block = _block(mod, team)
    assert (block["status"], block["unreviewed_scope"]) == ("REVIEWED", [])


def test_real_kit_host_run_reviews_count_and_older_records_do_not(tmp_path, monkeypatch):
    """Lane B's contract: the host opens each review with the lead's attested identity (DSH_SESSION_ID = root lead,
    preset os-optics-lead, context root), after `team init --text` when there was no record, and a fresh
    os-optics-staff child of the lead does the three steps. A host that attested only the session (an older host or
    journal) never gives REVIEWED."""
    import subprocess
    import sys

    ws = tmp_path / "host"
    mod = _outcome_module(ws, monkeypatch, MET)
    monkeypatch.setattr(mod, "node_available", lambda: False)
    monkeypatch.delenv("DSH_OSO_REVIEW_EXPECTED", raising=False)
    team = _Team(ws, monkeypatch)
    team.act(KIT_LEAD)
    done = subprocess.run([sys.executable, "-m", "os_optics_kit", "team", "init", "--text",
                           "Design a 4x beam expander for 633 nm.", "--workspace", str(ws)],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    team.review("optical", _staff("oso-review-optical"))
    team.review("mission", _staff("oso-review-mission"))
    block = _block(mod, team)
    assert (block["status"], block["unreviewed_scope"]) == ("REVIEWED", [])

    mod, team = _team_outcome(tmp_path, monkeypatch, "session-only")
    team.review("optical", ("st-1", {}), starter=("lead-1", {}))
    team.review("mission", ("st-2", {}), starter=("lead-1", {}))
    block = _block(mod, team)
    assert block["status"] == "UNREVIEWED"
    assert [r["independent"] for r in block["reviews"]] == [None, None]
    assert all("attestation-incomplete" in line for line in block["unreviewed_scope"]), block["unreviewed_scope"]


# --- review block for the conversation that delivers: a shared workspace holds several conversations' reviews -------

LEAD_2 = ("lead-2", {"root": "lead-2", "preset": "os-optics-lead", "context": "root"})
#: the focus the host gives a review it starts for a conversation whose request another conversation recorded
OWNER_FOCUS = "Conversation lead-2 asks for an independent assessment of a new 12x system at a different wavelength."


def _block_for(mod, team, who):
    """The review block outcome.py writes in ``who``'s shell, whose host identity names its conversation, after the
    host saw substantive design work there (DSH_OSO_REVIEW_EXPECTED=1)."""
    team.act(who)
    team.mp.setenv("DSH_OSO_REVIEW_EXPECTED", "1")
    block = mod.review_block(None)
    assert mod.review_problems(block) == [], block
    return block


def _kit_reports_conversations(block):
    """Whether the installed kit reports the attested conversation (root) of a review's starter."""
    return all(r["started_by"] is None or "root" in r["started_by"] for r in block["reviews"])


def _finish(team, rid, reviewer):
    api = team.act(reviewer)
    api.review_submit(rid, team.file("first"), stage="initial", workspace=team.ws)
    api.review_history(rid, workspace=team.ws)
    api.review_submit(rid, team.file("second"), stage="final", workspace=team.ws)


def test_real_kit_another_conversations_reviews_never_certify_this_one(tmp_path, monkeypatch, capsys):
    """Owner's reproduction (December 17, round 3): design A of lead-1 has valid optical and mission reviews by
    different fresh staff. lead-2, a new root conversation in the same workspace, gets a host-started optical review
    with its own focus. Its outcome must not borrow A's reviews; once lead-2's own fresh staff review its design, it
    is reviewed, and lead-1 keeps its own reviews."""
    mod, team = _team_outcome(tmp_path, monkeypatch, "shared")
    r1 = team.review("optical", _staff("st-1"))
    r2 = team.review("mission", _staff("st-2"))
    block = _block_for(mod, team, KIT_LEAD)
    rooted = _kit_reports_conversations(block)
    if rooted:
        assert (block["status"], block["unreviewed_scope"], block["conversation"]) == ("REVIEWED", [], "lead-1")
        assert [r["started_by"]["root"] for r in block["reviews"]] == ["lead-1", "lead-1"]
    else:  # a kit that does not name the starter's conversation: provenance unknown, honestly not reviewed
        assert block["status"] == "UNREVIEWED"
        assert all("unknown conversation; not counted" in line for line in block["unreviewed_scope"]), block

    # lead-2, as the host does it: the review starts in lead-2's shell with this conversation's focus
    started = team.act(LEAD_2).review_start("optical", focus=OWNER_FOCUS, workspace=team.ws)
    assert (started["id"], started["reused"]) == ("R3", False)
    block = _block_for(mod, team, LEAD_2)
    assert block["status"] == "UNREVIEWED", block
    if not rooted:
        pytest.skip("the installed os-optics-kit does not report started_by.root; pin a kit that does")
    assert block["conversation"] == "lead-2"
    assert block["unreviewed_scope"] == [
        f"optical review {r1} belongs to another conversation (lead-1); not counted",
        "optical review R3 not finished (pending)",
        f"mission review {r2} belongs to another conversation (lead-1); not counted"]

    # positive control: lead-2's own fresh staff finish R3 and a mission review lead-2 opens
    _finish(team, "R3", _staff("st-3", root="lead-2"))
    r4 = team.review("mission", _staff("st-4", root="lead-2"), starter=LEAD_2)
    block = _block_for(mod, team, LEAD_2)
    assert (block["status"], block["unreviewed_scope"]) == ("REVIEWED", []), block
    assert [(r["id"], r["started_by"]["root"]) for r in block["reviews"]] == [
        (r1, "lead-1"), (r2, "lead-1"), ("R3", "lead-2"), (r4, "lead-2")]
    # lead-1 still has its own reviews; R3 and R4 are lead-2's and change nothing for it
    block = _block_for(mod, team, KIT_LEAD)
    assert (block["status"], block["unreviewed_scope"], block["conversation"]) == ("REVIEWED", [], "lead-1")

    # the delivery record lead-2 writes keeps the provenance, and holds to the schema
    team.act(LEAD_2)
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0
    line, doc = _written(team.ws, capsys)
    assert line["review"] == "REVIEWED" and doc["review"]["conversation"] == "lead-2"
    assert doc["review"]["reviews"][2]["started_by"] == {"session": "lead-2", "root": "lead-2",
                                                         "preset": "os-optics-lead", "context": "root"}
    import jsonschema

    schema = json.loads((team.ws / "schemas" / "outcome.v2.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)
    # a block that claims REVIEWED for lead-2 with lead-1's reviews alone does not check
    borrowed = {**doc["review"], "reviews": doc["review"]["reviews"][:2]}
    assert any("started in conversation lead-2" in p for p in mod.review_problems(borrowed))
    # with no conversation named (generic kit or CLI use) every review of the workspace counts, as before
    team.act(None)
    block = mod.review_block(None)
    assert (block["status"], "conversation" in block) == ("REVIEWED", False)


def test_real_kit_the_same_conversation_keeps_its_reviews(tmp_path, monkeypatch):
    """Same-root continuation: a restarted root lead keeps its conversation id, and its commander or staff share it;
    a review a commander of the conversation opened counts. A rewind is its own conversation (the host gives it a
    new root), so it does not inherit the reviews."""
    mod, team = _team_outcome(tmp_path, monkeypatch, "same-root")
    team.review("optical", _staff("st-1"))
    commander = ("cmd-1", {"root": "lead-1", "parent": "lead-1", "preset": "os-optics-commander", "context": "fresh"})
    team.review("mission", ("st-2", {**_staff("st-2")[1], "parent": "cmd-1"}), starter=commander)
    if not _kit_reports_conversations(_block_for(mod, team, KIT_LEAD)):
        pytest.skip("the installed os-optics-kit does not report started_by.root; pin a kit that does")
    for who in (KIT_LEAD, commander, ("st-9", {**_staff("st-9")[1]})):
        block = _block_for(mod, team, who)
        assert (block["status"], block["unreviewed_scope"], block["conversation"]) == ("REVIEWED", [], "lead-1"), who
    # a host that names only the calling agent's session: the root lead's own session is its conversation
    block = _block_for(mod, team, ("lead-1", {}))
    assert (block["status"], block["conversation"]) == ("REVIEWED", "lead-1")
    block = _block_for(mod, team, ("lead-1r", {"root": "lead-1r", "preset": "os-optics-lead", "context": "root"}))
    assert block["status"] == "UNREVIEWED"
    assert all("belongs to another conversation (lead-1)" in line for line in block["unreviewed_scope"]), block


def test_real_kit_reviews_of_unknown_conversation_never_count(tmp_path, monkeypatch):
    """Uncertain provenance: a review whose start the host attested without the conversation (session only), or did
    not attest at all, is not this conversation's, even when its reviewers are fresh staff of it; the outcome stays
    honestly unreviewed or partial. With no conversation named, the old workspace-wide reading is unchanged."""
    mod, team = _team_outcome(tmp_path, monkeypatch, "unknown")
    team.review("optical", _staff("st-1"))
    team.review("mission", _staff("st-2"), starter=("lead-1", {}))
    block = _block_for(mod, team, KIT_LEAD)
    assert block["status"] != "REVIEWED"
    if not _kit_reports_conversations({"reviews": block["reviews"][:1]}):
        pytest.skip("the installed os-optics-kit does not report started_by.root; pin a kit that does")
    assert block["status"] == "PARTIAL"
    assert block["unreviewed_scope"] == ["mission review R2 was started by an unknown conversation; not counted"]

    mod, team = _team_outcome(tmp_path, monkeypatch, "unattested")
    team.review("optical", _staff("st-1"), starter=None)
    team.review("mission", _staff("st-2"), starter=None)
    block = _block_for(mod, team, KIT_LEAD)
    assert block["status"] == "UNREVIEWED"
    assert block["unreviewed_scope"] == [f"{kind} review {rid} was started by an unknown conversation; not counted"
                                         for kind, rid in (("optical", "R1"), ("mission", "R2"))]
    # no conversation named: the kit's facts decide as before (an unattested start is never independent)
    team.act(None)
    block = mod.review_block(None)
    assert block["status"] == "UNREVIEWED" and "conversation" not in block
    assert all("unattested" in line for line in block["unreviewed_scope"]), block
