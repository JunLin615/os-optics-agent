"""outcome.py under a design binding (round 8): the design's own team record, reviews counted by design (any of its
conversations), the outcome naming its design and variant, the workspace-wide record left as unscoped history."""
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
           "DSH_OSO_DESIGN_SOURCE")
HOST = ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", "DSH_OSO_PARENT_SESSION_ID", "DSH_OSO_PRESET",
        "DSH_OSO_AGENT_NAME", "DSH_OSO_CONTEXT", "DSH_OSO_REVIEW_EXPECTED")
A, B = "d-aaaaaaaaaaaa", "d-bbbbbbbbbbbb"
MET = [{"id": "output_waist", "value": 2.0, "unit": "mm", "assessment": "MET"}]
BASE = ["--summary", "x", "--run", "results/runs/final"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for variable in (*BINDING, *HOST):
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


def _row(rid, kind, design, root="lead-1", *, stage="final", independent=True, since=0):
    lead = {"session": root, "root": root, "preset": "os-optics-lead", "context": "root"}
    if design is not None:
        lead["design"] = design
    staff = {"session": f"st-{rid}", "root": root, "preset": "os-optics-staff", "context": "fresh"}
    return {"id": rid, "kind": kind, "stage": stage, "started_by": lead, "reviewer": staff,
            "independent": independent, "problems": [], "commits_since_start": since,
            "mandate_changes_since_start": 0, "mandate_changes": []}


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


def test_bound_outcome_reads_the_designs_team_and_counts_any_conversation_of_the_design(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    _bind(monkeypatch, ws, A, variant="v1", root="lead-2")  # a continuation: another conversation of design A
    mod = _outcome(ws, monkeypatch)
    _journal(ws, A)
    calls = _fake_kit(mod, monkeypatch, [_row("R1", "optical", A, "lead-1"), _row("R2", "mission", A, "lead-1")])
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
    ws = tmp_path / "ws"
    mod = _outcome(ws, monkeypatch)
    from os_optics_kit.team import api

    monkeypatch.setenv("OS_OPTICS_USER_SETTINGS", str(tmp_path / "settings.json"))
    n = iter(range(100))

    def act(who, design):
        for variable in (*ACTOR.values(), *BINDING):
            monkeypatch.delenv(variable, raising=False)
        monkeypatch.setenv("DSH_OSO_DESIGN_ID", design)
        monkeypatch.setenv("DSH_OSO_DESIGN_WORKSPACE", str(ws))
        if who is not None:
            monkeypatch.setenv(ACTOR["session"], who[0])
            for field, value in who[1].items():
                monkeypatch.setenv(ACTOR[field], value)
        return api

    def note(text):
        path = tmp_path / f"judgement-{next(n)}.md"
        path.write_text(text, encoding="utf-8")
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
    review("optical", A, lead1, staff("st-1", "lead-1"))
    review("mission", A, lead1, staff("st-2", "lead-1"))
    # A, continued by another conversation: its reviews are A's
    act(("lead-3", {"root": "lead-3", "preset": "os-optics-lead", "context": "root"}), A)
    block = mod.review_block(None, mod.require_binding())
    assert (block["status"], block["design"], block["unreviewed_scope"]) == ("REVIEWED", A, [])
    # B, in the same workspace: none of A's reviews
    act(lead2, B)
    block = mod.review_block(None, mod.require_binding())
    assert block["status"] == "UNREVIEWED" and block["design"] == B
    assert block["unreviewed_scope"] == ["no optical review", "no mission review"]
