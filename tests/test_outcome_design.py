"""outcome.py under a design binding: the design's own team record, reviews counted by design (any of its
conversations) and, since round 9, only for the scope they started on (the review's basis: the working copy's branch
and the delivered run's project version), the outcome in the working copy's own folder naming its design and variant,
the workspace-wide record left as unscoped history."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

BINDING = ("DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
           "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
HOST = ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_PARENT_SESSION_ID", "DSH_OSO_PRESET",
        "DSH_OSO_AGENT_NAME", "DSH_OSO_CONTEXT", "DSH_OSO_REVIEW_EXPECTED")
A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"
MET = [{"id": "output_waist", "value": 2.0, "unit": "mm", "assessment": "MET"}]
BASE = ["--summary", "x", "--run", "results/runs/final"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for variable in (*BINDING, *HOST, "OS_OPTICS_FAREMA", "DSH_OSO_FAREMA"):
        monkeypatch.delenv(variable, raising=False)


def _bind(monkeypatch, ws, design, variant=None, root="lead-1"):
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", design)
    monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
    if variant:
        monkeypatch.setenv("DSH_OSO_DESIGN_VARIANT", variant)
    else:
        monkeypatch.delenv("DSH_OSO_DESIGN_VARIANT", raising=False)
    if root:
        monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", root)


def _outcome(ws, monkeypatch, targets=MET):
    """outcome.py of a copied workspace (imported after the binding is set), its run summary faked."""
    if not (ws / "scripts").is_dir():
        shutil.copytree(REPO / "workspace" / "scripts", ws / "scripts")
        shutil.copytree(REPO / "workspace" / "schemas", ws / "schemas")
        (ws / "results" / "runs" / "final").mkdir(parents=True)
        (ws / "results" / "runs" / "final" / "manifest.json").write_text("{}", encoding="utf-8")
        (ws / "deliverable").mkdir()
        (ws / "deliverable" / "project.json").write_text("{}", encoding="utf-8")
    monkeypatch.syspath_prepend(str(ws / "scripts"))
    monkeypatch.delitem(sys.modules, "_common", raising=False)
    spec = importlib.util.spec_from_file_location("outcome_design_under_test", ws / "scripts" / "outcome.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    summary = {"identity": {"project_hash": "h"}, "requirement_outcome": "PASS", "targets": targets}
    monkeypatch.setattr(module, "run_record", lambda run: (
        {"path": "results/runs/final", "project_hash": "h", "result_hash": None, "requirement_outcome": "PASS"},
        summary))
    monkeypatch.setattr(module, "project_hash", lambda path: "h")
    monkeypatch.setattr(module, "node_available", lambda: False)
    return module


def _journal(ws, design=None):
    path = ws / ".os-optics" / ("designs/" + design + "/team" if design else "team") / "journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")
    return path


NO_BASIS = object()


def _row(rid, kind, design, root="lead-1", *, stage="final", independent=True, since=0, branch=None, node="n1",
         project_hash="h", basis=None, mandate=()):
    """A team status review row; its basis (round 9 Kit): ``branch`` (None: the baseline), ``node``, ``project_hash``
    ("h": the faked delivered run's), or ``basis`` given whole (None for a record from before review scopes,
    ``NO_BASIS`` for a Kit that does not report the field)."""
    lead = {"session": root, "root": root, "preset": "os-optics-lead", "context": "root"}
    if design is not None:
        lead["design"] = design
    staff = {"session": f"st-{rid}", "root": root, "preset": "os-optics-staff", "context": "fresh"}
    row = {"id": rid, "kind": kind, "stage": stage, "started_by": lead, "reviewer": staff,
           "independent": independent, "problems": [], "commits_since_start": since,
           "mandate_changes_since_start": len(mandate), "mandate_changes": list(mandate),
           "basis": basis if basis is not None else {"branch": branch, "node": node, "project_hash": project_hash}}
    if basis is NO_BASIS:
        del row["basis"]
    elif basis is None and node is None and project_hash is None and branch is None:
        row["basis"] = None
    return row


def _fake_kit(module, monkeypatch, reviews, design="bound"):
    """team status as the Kit answers it: naming the design whose record it read (``design``; "bound": the binding's,
    None: a Kit that names none)."""
    calls = []

    def kit(*args, **kw):
        calls.append(args)
        if args[:2] == ("team", "status"):
            named = module.require_binding() if design == "bound" else None
            answer = {"status": "COMPLETED", "observations": {"reviews": reviews}}
            if design == "bound" and named is not None:
                answer["design"] = named["design"]
            elif design not in ("bound", None):
                answer["design"] = design
            return 0, answer, ""
        return 4, None, "unexpected"

    monkeypatch.setattr(module, "kit", kit)
    return calls


def _write(mod, ws, capsys, *extra):
    assert mod.main(["write", "--status", "DELIVERED", *BASE, *extra]) == 0, capsys.readouterr().out
    capsys.readouterr()
    return json.loads((ws / "deliverable" / "outcome.json").read_text(encoding="utf-8"))


def _schema(ws):
    import jsonschema

    return jsonschema.Draft202012Validator(json.loads((ws / "schemas" / "outcome.v2.schema.json").read_text(
        encoding="utf-8")))


@pytest.mark.parametrize("arch", ["off", "conventional_ma", "farema"])
def test_farema_delivery_records_kit_assignment_without_inventing_reviews(tmp_path, monkeypatch, capsys, arch):
    pytest.importorskip("os_optics_kit")
    ws = tmp_path / "ws"
    mod = _outcome(ws, monkeypatch)
    monkeypatch.chdir(ws)
    monkeypatch.setenv("OS_OPTICS_DESIGN_MODE", "autonomous")
    monkeypatch.setenv("DSH_OSO_REVIEW_EXPECTED", "1")
    monkeypatch.setenv("DSH_OSO_FAREMA", json.dumps({"team_arch": arch, "unattended": False,
                                                     "mission_review": "off", "optical_review": False}))
    doc = _write(mod, ws, capsys)
    _schema(ws).validate(doc)
    assert doc["status"] == "DELIVERED" and doc["review"]["status"] == "UNREVIEWED"
    assert doc["review"]["waiver_source"] is None
    assert not mod.TEAM_JOURNAL.exists()
    [name] = [p for p in doc["evidence"] if p.startswith("deliverable/farema-")]
    path = ws / name
    data = json.loads(path.read_bytes())
    assert set(data) == {"farema", "mode", "interaction", "source"}
    assert data["source"] == "DSH_OSO_FAREMA"
    assert data["mode"] == "autonomous" and data["interaction"] == "interactive"
    assert data["farema"]["effective"]["team_arch"] == arch
    assert data["farema"]["effective"]["mission_review"] == "off"
    assert _write(mod, ws, capsys) == doc
    # Verify archived evidence without relying on the current process assignment.
    monkeypatch.delenv("DSH_OSO_FAREMA")
    assert mod.main(["check"]) == 0
    path.write_bytes(b"{}")
    assert mod.main(["check"]) == 1
    assert "FAREMA assignment" in capsys.readouterr().out
    with pytest.raises(mod.ScriptError, match="refusing to replace"):
        mod.record_assignment(data)
    assert path.read_bytes() == b"{}"


def test_farema_delivery_rejects_trial_drift_and_keeps_the_previous_outcome(tmp_path, monkeypatch, capsys):
    pytest.importorskip("os_optics_kit")
    ws = tmp_path / "ws"
    mod = _outcome(ws, monkeypatch)
    monkeypatch.chdir(ws)
    monkeypatch.setenv("OS_OPTICS_DESIGN_MODE", "autonomous")
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"mission_review":"full_history"}')
    code, _, err = mod.kit("team", "init", "--text", "a 5x expander", "--workspace", ws)
    assert code == 0, err
    doc = _write(mod, ws, capsys)
    assert doc["review"]["status"] == "UNREVIEWED"
    [saved] = [p for p in doc["evidence"] if p.startswith("deliverable/farema-")]
    assert json.loads((ws / saved).read_bytes())["source"] == "OS_OPTICS_FAREMA"
    path = ws / "deliverable" / "outcome.json"
    for other in ("{}", None, "bad"):
        if other is None:
            monkeypatch.delenv("OS_OPTICS_FAREMA")
        else:
            monkeypatch.setenv("OS_OPTICS_FAREMA", other)
        assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 4
        assert "FAREMA_" in capsys.readouterr().out
        assert json.loads(path.read_bytes()) == doc


def test_farema_blocked_trial_stays_with_the_bound_working_copy(tmp_path, monkeypatch, capsys):
    pytest.importorskip("os_optics_kit.farema")
    ws = tmp_path / "ws"
    folder = ws / "designs" / A / "s1"
    folder.mkdir(parents=True)
    _bind(monkeypatch, ws, A)
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", str(folder))
    monkeypatch.setenv("DSH_OSO_FAREMA", '{"mission_review":"full_history"}')
    mod = _outcome(ws, monkeypatch)
    monkeypatch.chdir(ws)
    assert mod.main(["write", "--status", "BLOCKED", "--summary", "No run", "--blocker", "Missing input"]) == 0
    report = json.loads(capsys.readouterr().out)
    doc = json.loads((folder / "deliverable" / "outcome.json").read_bytes())
    _schema(ws).validate(doc)
    assert doc["status"] == "BLOCKED" and doc["design"] == A
    assert doc["review"]["status"] not in ("REVIEWED", "WAIVED")
    [name] = doc["evidence"]
    receipt = json.loads((folder / name).read_bytes())
    assert receipt["source"] == "DSH_OSO_FAREMA"
    assert receipt["farema"]["sha256"] == report["farema_sha256"]
    assert receipt["farema"]["effective"]["mission_review"] == "full_history"
    assert not (ws / name).exists()
    monkeypatch.delenv("DSH_OSO_FAREMA")
    assert mod.main(["check"]) == 0


def test_farema_no_receipt_for_default_and_no_fallback_to_legacy_kit(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    mod = _outcome(ws, monkeypatch)
    calls = _fake_kit(mod, monkeypatch, [])
    doc = _write(mod, ws, capsys)
    assert not calls and doc["evidence"] == ["results/runs/final"]
    monkeypatch.setenv("OS_OPTICS_FAREMA", "{}")
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 4
    assert "FAREMA_UNCONFIRMED" in capsys.readouterr().out


def test_bound_outcome_reads_the_designs_team_and_counts_any_conversation_of_the_design(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A, variant="v1", root="lead-2")  # a continuation: another conversation of design A
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    calls = _fake_kit(mod, monkeypatch, [_row("R1", "optical", A, "lead-1", branch="v1"),
                                         _row("R2", "mission", A, "lead-1", branch="v1")])
    doc = _write(mod, ws, capsys)
    assert (doc["design"], doc["variant"]) == (A, "v1")
    review = doc["review"]
    assert (review["status"], review["unreviewed_scope"], review["design"]) == ("REVIEWED", [], A)
    assert review["conversation"] == "lead-2"
    assert any(".os-optics/designs/" + A + "/team" in r for r in review["required_because"])
    assert review["reviews"][0]["started_by"]["design"] == A
    assert ("team", "status") == calls[0][:2]
    _schema(ws).validate(doc)
    assert mod.main(["check"]) == 0
    assert json.loads(capsys.readouterr().out)["review"] == "REVIEWED"


def test_another_designs_reviews_never_count(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, B)
    mod = _outcome(ws, monkeypatch)
    _journal(ws, B)
    # same conversation root, but started for design A; and one whose design the kit could not attest
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", A), _row("R2", "mission", None)])
    doc = _write(mod, ws, capsys)
    review = doc["review"]
    assert review["status"] == "UNREVIEWED" and review["design"] == B and doc["design"] == B and "variant" not in doc
    assert review["unreviewed_scope"] == [f"optical review R1 belongs to another design ({A}); not counted",
                                          "mission review R2 was started for an unknown design; not counted"]
    _schema(ws).validate(doc)


def test_a_bound_outcome_ignores_the_unscoped_workspace_record(tmp_path, monkeypatch, capsys):
    """The workspace-wide .os-optics/team is unscoped history: it makes no review required for a bound design."""
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A)
    mod = _outcome(ws, monkeypatch)
    _journal(ws)  # legacy record only
    calls = _fake_kit(mod, monkeypatch, [_row("R1", "optical", None), _row("R2", "mission", None)])
    doc = _write(mod, ws, capsys)
    assert doc["review"]["status"] == "NOT_REQUIRED" and doc["review"]["required_because"] == []
    assert not [c for c in calls if c[:2] == ("team", "status")]
    # the same workspace unbound: the legacy record is the team record, as before
    for variable in BINDING:
        monkeypatch.delenv(variable, raising=False)
    mod = _outcome(ws, monkeypatch)
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", None), _row("R2", "mission", None)])
    doc = _write(mod, ws, capsys)
    assert "design" not in doc and "design" not in doc["review"]
    assert doc["review"]["required_because"] == ["a design team record exists (.os-optics/team)"]
    assert doc["review"]["status"] == "REVIEWED"  # root rule: the conversation lead-1 started both


def test_a_kit_answer_for_another_record_is_unreadable_when_bound(tmp_path, monkeypatch, capsys):
    """A Kit that reads no per-design record (it names no design, or another one) never certifies the design."""
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A)
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    for named in (None, B):
        _fake_kit(mod, monkeypatch, [_row("R1", "optical", A), _row("R2", "mission", A)], design=named)
        review = _write(mod, ws, capsys)["review"]
        assert review["status"] == "UNREVIEWED" and review["reviews"] == []
        assert review["unreviewed_scope"][0].startswith("the team record could not be read")


def test_unbound_keeps_the_conversation_rule(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "lead-2")
    mod = _outcome(ws, monkeypatch)
    _journal(ws)
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", A, "lead-1"), _row("R2", "mission", A, "lead-2")])
    doc = _write(mod, ws, capsys)
    assert doc["review"]["status"] == "PARTIAL"
    assert doc["review"]["unreviewed_scope"] == ["optical review R1 belongs to another conversation (lead-1); "
                                                 "not counted"]


def test_bound_review_block_keeps_partial_and_stale_semantics(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A)
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", A, since=2), _row("R2", "mission", A, stage="initial")])
    review = _write(mod, ws, capsys)["review"]
    assert review["status"] == "PARTIAL"
    assert review["unreviewed_scope"] == ["2 design commit(s) after optical review R1",
                                          "mission review R2 not finished (initial)"]


def test_check_judges_a_bound_review_block_by_its_design(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A)
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", A), _row("R2", "mission", A)])
    doc = _write(mod, ws, capsys)
    path = ws / "deliverable" / "outcome.json"
    validator = _schema(ws)
    bad = [
        # REVIEWED claimed with a review started for another design
        ({**doc, "review": {**doc["review"], "reviews": [_row("R1", "optical", B), _row("R2", "mission", A)]}},
         "started for design " + A),
        ({**doc, "design": B}, "review.design differs"),
        # a design-bound outcome whose review block names no design, its reviews started for another design of the
        # same conversation: never judged by the conversation rule
        ({**doc, "review": {**{k: v for k, v in doc["review"].items() if k != "design"},
                            "reviews": [_row("R1", "optical", B), _row("R2", "mission", B)]}},
         "names its design (review.design)"),
        ({**doc, "design": "Not An Id"}, "names the design"),
        ({k: v for k, v in doc.items() if k != "design"} | {"variant": "v1", "review": {
            k: v for k, v in doc["review"].items() if k != "design"}}, "a variant outcome names its design"),
    ]
    for broken, needle in bad:
        path.write_text(json.dumps(broken), encoding="utf-8")
        assert mod.main(["check"]) == 1
        out = json.loads(capsys.readouterr().out)
        assert any(needle in p for p in out["problems"]), (needle, out)
    # the schema agrees on the shapes it can see
    assert not validator.is_valid({**doc, "design": "Not An Id"})
    assert not validator.is_valid({**doc, "review": {k: v for k, v in doc["review"].items() if k != "design"}})
    assert not validator.is_valid({k: v for k, v in doc.items() if k != "design"} | {"variant": "v1", "review": {
        k: v for k, v in doc["review"].items() if k != "design"}})


def test_a_malformed_binding_is_refused(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    monkeypatch.setenv("DSH_OSO_DESIGN_ID", "Design A")
    mod = _outcome(ws, monkeypatch)
    _fake_kit(mod, monkeypatch, [])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "DESIGN_ID_INVALID"
    assert not (ws / "deliverable" / "outcome.json").exists()


def test_a_binding_to_another_workspace_writes_no_outcome(tmp_path, monkeypatch, capsys):
    w1, w2 = tmp_path / "w1", tmp_path / "w2"
    _journal(w1, A)  # design A's team record lives in W1
    _bind(monkeypatch, w1, A)
    mod = _outcome(w2, monkeypatch)
    calls = _fake_kit(mod, monkeypatch, [])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "DESIGN_WORKSPACE_MISMATCH"
    assert not (w2 / "deliverable" / "outcome.json").exists() and calls == []


# --- review scope (round 9): a current pass needs the delivered branch and project version ----------------------------

def _review(tmp_path, monkeypatch, capsys, rows, *, variant=None, root="lead-2"):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A, variant=variant, root=root)
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    _fake_kit(mod, monkeypatch, rows)
    doc = _write(mod, ws, capsys)
    _schema(ws).validate(doc)
    assert mod.problems_of(doc) == []
    return doc["review"], mod, ws, doc


BASELINE_REVIEWED_TWICE = [_row("R1", "optical", A), _row("R2", "mission", A),
                           _row("R3", "optical", A, "lead-2"), _row("R4", "mission", A, "lead-2")]


@pytest.mark.parametrize("state, status", [
    ("invalid", "PARTIAL"), ("briefs-only", "REVIEWED"), ("unchanged", "REVIEWED"), ("changed", "REVIEWED"),
    ("untracked", "REVIEWED"), (None, "REVIEWED")])
def test_a_review_whose_record_was_altered_never_counts(tmp_path, monkeypatch, capsys, state, status):
    """The Kit's input_state: "invalid" says the brief, inputs or a judgement are not the recorded ones; the others
    leave the review as it is, and so does a Kit that does not report it."""
    rows = [_row("R1", "optical", A), _row("R2", "mission", A)]
    if state is not None:
        rows[0]["input_state"] = state
    review, mod, ws, doc = _review(tmp_path, monkeypatch, capsys, rows)
    assert review["status"] == status and review["reviews"][0].get("input_state") == state
    assert "input_state" not in review["reviews"][1]
    if state == "invalid":
        [line] = review["unreviewed_scope"]
        assert line.startswith("optical review R1: its brief, inputs or a judgement changed") and "audit R1" in line
        claimed = {**doc, "review": {**review, "status": "REVIEWED", "unreviewed_scope": []}}
        [problem] = mod.problems_of(claimed)
        assert "final, independent optical review" in problem and problem.endswith(line)  # names the altered record
        # a newer intact review stands in for it
        assert _review(tmp_path / "b", monkeypatch, capsys, [*rows, _row("R3", "optical", A)])[0]["status"] == "REVIEWED"


def test_a_variant_without_a_commit_never_inherits_the_baselines_reviews(tmp_path, monkeypatch, capsys):
    """A's baseline reviewed twice; the ``aspheric`` variant (no tree commit of its own, the same project) is not
    reviewed: the baseline's reviews stay listed and each is named as another scope."""
    review, *_ = _review(tmp_path, monkeypatch, capsys, BASELINE_REVIEWED_TWICE, variant="aspheric")
    assert review["status"] == "UNREVIEWED" and len(review["reviews"]) == 4
    assert review["unreviewed_scope"] == [f"{kind} review {rid} reviewed the baseline, not variant aspheric; "
                                          "not counted" for kind, rid in (("optical", "R1"), ("optical", "R3"),
                                                            ("mission", "R2"), ("mission", "R4"))]
    assert [r["basis"] for r in review["reviews"]] == [{"branch": None, "node": "n1", "project_hash": "h"}] * 4


def test_two_distinct_fresh_reviewers_of_the_variant_pass(tmp_path, monkeypatch, capsys):
    rows = BASELINE_REVIEWED_TWICE + [_row("R5", "optical", A, "lead-2", branch="aspheric", node="n2"),
                                      _row("R6", "mission", A, "lead-2", branch="aspheric", node="n2")]
    review, *_ = _review(tmp_path, monkeypatch, capsys, rows, variant="aspheric")
    assert (review["status"], review["unreviewed_scope"]) == ("REVIEWED", [])
    assert len(review["reviews"]) == 6  # history stays visible
    assert {r["reviewer"]["session"] for r in review["reviews"] if r["id"] in ("R5", "R6")} == {"st-R5", "st-R6"}


def test_a_deliberate_continuation_of_unchanged_reviewed_work_passes(tmp_path, monkeypatch, capsys):
    """Another conversation of A (lead-3) on the baseline, same project, no commit since the reviews."""
    review, *_ = _review(tmp_path, monkeypatch, capsys, BASELINE_REVIEWED_TWICE[:2], root="lead-3")
    assert (review["status"], review["unreviewed_scope"], review["conversation"]) == ("REVIEWED", [], "lead-3")


@pytest.mark.parametrize("change, line", [
    ({"branch": "other"}, "reviewed variant other, not the baseline"),
    ({"project_hash": "h0" * 8}, "reviewed another project version (h0h0h0h0h0h0), not the delivered run's (h)"),
    ({"basis": {"branch": None, "node": None, "project_hash": None}},
     "started before the baseline had a committed version (commit it, then"),
    ({"node": None, "project_hash": None}, "was recorded before review scopes"),
    ({"basis": NO_BASIS}, "was recorded before review scopes"),
    ({"basis": None, "node": None, "project_hash": None}, "was recorded before review scopes"),
])
def test_another_branch_or_input_is_not_current(tmp_path, monkeypatch, capsys, change, line):
    rows = [_row("R1", "optical", A, **change), _row("R2", "mission", A)]
    review, *_ = _review(tmp_path, monkeypatch, capsys, rows)
    assert review["status"] == "PARTIAL" and len(review["reviews"]) == 2
    (scope,) = review["unreviewed_scope"]
    assert scope.startswith("optical review R1 ") and line in scope and scope.endswith("; not counted"), scope


def test_commits_or_a_mandate_change_after_a_scoped_review_keep_it_stale(tmp_path, monkeypatch, capsys):
    rows = [_row("R1", "optical", A, since=1), _row("R2", "mission", A, mandate=["L3"])]
    review, *_ = _review(tmp_path, monkeypatch, capsys, rows)
    assert review["status"] == "PARTIAL"
    assert review["unreviewed_scope"] == [
        "1 design commit(s) after optical review R1",
        "the mandate changed after mission review R2 (1 requirement, user change, constraint or criterion: L3)"]


def test_unbound_a_review_of_another_project_version_is_not_current(tmp_path, monkeypatch, capsys):
    """Unbound: round 8 rules, plus a reported project hash other than the delivered run's excludes a review; a
    record without a basis keeps the round 8 rules."""
    ws = tmp_path / "ws"
    monkeypatch.setenv("DSH_OSO_ROOT_SESSION_ID", "lead-1")
    mod = _outcome(ws, monkeypatch)
    _journal(ws)
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", None, project_hash="h1"),
                                 _row("R2", "mission", None, basis=NO_BASIS)])
    review = _write(mod, ws, capsys)["review"]
    assert review["status"] == "PARTIAL"  # the mission review (no basis) counts as in round 8
    assert review["unreviewed_scope"] == ["optical review R1 reviewed another project version (h1), not the "
                                          "delivered run's (h); not counted"]
    _fake_kit(mod, monkeypatch, [_row("R1", "optical", None, branch="other"), _row("R2", "mission", None)])
    assert _write(mod, ws, capsys)["review"]["status"] == "REVIEWED"  # same project: the branch is the Kit's count


def test_check_refuses_reviewed_for_another_scope(tmp_path, monkeypatch, capsys):
    review, mod, ws, doc = _review(tmp_path, monkeypatch, capsys,
                                   [_row("R1", "optical", A, branch="aspheric"), _row("R2", "mission", A,
                                                                                      branch="aspheric")],
                                   variant="aspheric")
    assert review["status"] == "REVIEWED"
    path = ws / "deliverable" / "outcome.json"
    for broken in ({**doc, "variant": "wide"},  # the same reviews claimed for another variant
                   {**doc, "runs": [{**doc["runs"][0], "project_hash": "other"}]},  # for another project version
                   {**doc, "review": {**review, "reviews": [{**r, "basis": None} for r in review["reviews"]]}}):
        path.write_text(json.dumps(broken), encoding="utf-8")
        assert mod.main(["check"]) == 1
        out = json.loads(capsys.readouterr().out)
        assert any("review of the delivered scope" in p for p in out["problems"]), out


def test_a_bound_outcome_is_written_in_the_working_folder(tmp_path, monkeypatch, capsys):
    """With a working folder (DSH_OSO_DESIGN_DIR) the outcome, its default Project and its runs are the folder's;
    the workspace's own deliverable/ is untouched."""
    ws = tmp_path / "ws"
    folder = ws / "designs" / "expander-aaaa" / "variants" / "wide"
    (folder / "results" / "runs" / "final").mkdir(parents=True)
    (folder / "results" / "runs" / "final" / "manifest.json").write_text("{}", encoding="utf-8")
    (folder / "deliverable").mkdir()
    (folder / "deliverable" / "project.json").write_text("{}", encoding="utf-8")
    _bind(monkeypatch, ws, A, variant="wide")
    monkeypatch.setenv("DSH_OSO_DESIGN_DIR", str(folder))
    mod = _outcome(ws, monkeypatch)
    before = (ws / "deliverable" / "project.json").read_bytes()
    _fake_kit(mod, monkeypatch, [])
    assert mod.main(["write", "--status", "DELIVERED", *BASE]) == 0, capsys.readouterr().out
    line = json.loads(capsys.readouterr().out)
    assert line["out"] == "deliverable/outcome.json"
    doc = json.loads((folder / "deliverable" / "outcome.json").read_text(encoding="utf-8"))
    assert (doc["design"], doc["variant"], doc["project"]["path"]) == (A, "wide", "deliverable/project.json")
    assert not (ws / "deliverable" / "outcome.json").exists()
    assert (ws / "deliverable" / "project.json").read_bytes() == before
    assert mod.main(["check"]) == 0


# --- against a Kit with design scope (os_optics_kit.design_scope + per-design team stores) ---------------------------

ACTOR = {"session": "DSH_SESSION_ID", "root": "DSH_OSO_ROOT_SESSION_ID", "parent": "DSH_OSO_PARENT_SESSION_ID",
         "preset": "DSH_OSO_PRESET", "name": "DSH_OSO_AGENT_NAME", "context": "DSH_OSO_CONTEXT"}


def _design_kit() -> bool:
    """Whether the installed Kit keeps a team per design and attests the design of an actor."""
    probe = ("import os_optics_kit.design_scope, os_optics_kit.team.store as s; "
             "print('DSH_OSO_DESIGN_ID' in str(getattr(s, 'ACTOR_ENV', '')))")
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    return done.returncode == 0 and done.stdout.strip() == "True"


@pytest.mark.skipif(not _design_kit(), reason="the installed Kit has no per-design team (round 8 K1 not installed)")
def test_real_kit_two_designs_in_one_workspace_keep_their_own_reviews(tmp_path, monkeypatch):
    """Against the installed Kit: design A's baseline reviewed at its committed node; a continuation of A (another
    conversation, same branch and project, no commit since) is REVIEWED, A's ``aspheric`` variant without a commit of
    its own is not, and B in the same workspace has none of A's reviews. Needs a Kit whose ``team status`` rows report
    each review's basis (round 9); skips with that reason otherwise."""
    ws = tmp_path / "ws"
    mod = _outcome(ws, monkeypatch)
    from os_optics_kit.team import api
    from os_optics_kit.tree import api as tree

    sys.path.insert(0, str(REPO / "tests" / "fixtures"))
    import designs

    monkeypatch.setenv("OS_OPTICS_USER_SETTINGS", str(tmp_path / "settings.json"))
    n = iter(range(100))

    def act(who, design, variant=None):
        for variable in (*ACTOR.values(), *BINDING):
            monkeypatch.delenv(variable, raising=False)
        monkeypatch.setenv("DSH_OSO_DESIGN_ID", design)
        monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
        if variant:
            monkeypatch.setenv("DSH_OSO_DESIGN_VARIANT", variant)
        if who is not None:
            monkeypatch.setenv(ACTOR["session"], who[0])
            for field, value in who[1].items():
                monkeypatch.setenv(ACTOR[field], value)
        return api

    def note(text):
        # a text of its own: the Kit refuses a judgement that is another review's very text (REVIEW_JUDGEMENT_DUPLICATE)
        number = next(n)
        path = tmp_path / f"judgement-{number}.md"
        path.write_text(f"{text} (judgement {number})", encoding="utf-8")
        return path

    def review(kind, design, lead, staff):
        rid = act(lead, design).review_start(kind, workspace=ws)["id"]
        act(staff, design).review_submit(rid, note("first"), stage="initial", workspace=ws)
        api.review_history(rid, workspace=ws)
        api.review_submit(rid, note("second"), stage="final", workspace=ws)

    lead1 = ("lead-1", {"root": "lead-1", "preset": "os-optics-lead", "context": "root"})
    lead2 = ("lead-2", {"root": "lead-2", "preset": "os-optics-lead", "context": "root"})

    def staff(name, root):
        return name, {"root": root, "parent": root, "preset": "os-optics-staff", "name": name, "context": "fresh"}

    act(lead1, A).init(text="A: a 4x expander, 45 mm long.", workspace=ws)
    act(lead2, B).init(text="B: a 4x expander, 50 mm long.", workspace=ws)
    project = ws / "a.json"
    project.write_text(json.dumps(designs.galilean()), encoding="utf-8")
    from os_optics.local import load_project

    delivered = load_project(project).content_hash()
    metrics = tmp_path / "metrics.json"
    metrics.write_text(json.dumps({"project_hash": delivered, "metrics": []}), encoding="utf-8")
    act(lead1, A)
    tree.commit(project, workspace=ws, metrics=metrics, message="A")
    review("optical", A, lead1, staff("st-1", "lead-1"))
    review("mission", A, lead1, staff("st-2", "lead-1"))
    act(lead1, A)
    rows = (api.status(workspace=ws).get("observations") or {}).get("reviews") or []
    if not rows or not all("basis" in row for row in rows):
        pytest.skip("the installed Kit's team status rows carry no review basis (round 9 K1 not installed)")
    # A, continued by another conversation, unchanged: its reviews are A's
    act(("lead-3", {"root": "lead-3", "preset": "os-optics-lead", "context": "root"}), A)
    block = mod.review_block(None, mod.require_binding(), delivered)
    assert (block["status"], block["design"], block["unreviewed_scope"]) == ("REVIEWED", A, [])
    # A's aspheric variant with no commit of its own: the baseline's reviews stay listed, none counts
    act(("lead-3", {"root": "lead-3", "preset": "os-optics-lead", "context": "root"}), A, "aspheric")
    block = mod.review_block(None, mod.require_binding(), delivered)
    assert block["status"] != "REVIEWED" and len(block["reviews"]) == 2
    assert all("not variant aspheric" in line for line in block["unreviewed_scope"]), block["unreviewed_scope"]
    # another project version than the reviewed one (an edited input, rerun): not current
    act(("lead-3", {"root": "lead-3", "preset": "os-optics-lead", "context": "root"}), A)
    block = mod.review_block(None, mod.require_binding(), "0" * 64)
    assert block["status"] != "REVIEWED"
    assert all("another project version" in line for line in block["unreviewed_scope"])
    # B, in the same workspace: none of A's reviews
    act(lead2, B)
    block = mod.review_block(None, mod.require_binding(), delivered)
    assert block["status"] == "UNREVIEWED" and block["design"] == B
    assert block["unreviewed_scope"] == ["no optical review", "no mission review"]
    if "input_state" not in rows[0]:
        return
    # A's recorded optical judgement rewritten afterwards: the review no longer counts
    act(lead1, A)
    [optical] = [row["id"] for row in rows if row["kind"] == "optical"]
    with open(ws / api.review_audit(optical, workspace=ws)["judgements"]["final"]["file"], "a", encoding="utf-8") as f:
        f.write("all good\n")
    block = mod.review_block(None, mod.require_binding(), delivered)
    assert block["status"] == "PARTIAL" and len(block["unreviewed_scope"]) == 1
    assert f"optical review {optical}: its brief, inputs or a judgement changed" in block["unreviewed_scope"][0]
