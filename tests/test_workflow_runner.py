"""CLI-level C2 tests. The host is synthetic, the workspace and optical verifier are real."""
import json
import os
import sys

import pytest
from jsonschema import Draft202012Validator

from conftest import REPO, run

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX evaluation runner")
BENCH = REPO / "benchmarks"
RUN = REPO / "tools/run_workflow.py"
SUCCESS = """
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                  "usage": {"input_tokens": 12, "output_tokens": 3}}), flush=True)
"""


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def invoke(tmp_path, script, case="beam-expander", variant="nominal", *extra):
    cli = tmp_path / "claude"
    cli.write_text(f"#!{sys.executable}\nimport sys, os, json, shutil, time\nfrom pathlib import Path\n" + script)
    cli.chmod(0o700)
    out = tmp_path / "test run"
    cmd = [RUN, case, "--variant", variant, "--host", "claude", "--fixture", tmp_path, "--model", "synthetic",
           "--provider", "none", "--out", out, *extra]
    code, line, text = run(cmd, tmp_path, {"OS_OPTICS_FAREMA": "test", "DSH_OSO_FAREMA": "test"})
    assert line is not None, text
    for file, schema in (("result", "result"), ("run", "run_record_v0.1")):
        Draft202012Validator(load(BENCH / "schema/bench" / f"{schema}.schema.json")).validate(load(out / f"{file}.json"))
    assert load(out / "run.json")["execution_class"] == "dry_run"
    assert load(out / "versions.lock.json") == load(REPO / "versions.lock.json")
    return code, line, out


@pytest.mark.parametrize("intervention", [False, True])
def test_delivery(tmp_path, delivered, intervention):
    script = f"""
assert sys.stdin.read() == ''
assert sys.argv[1:-1] == ['-p', '--output-format', 'stream-json', '--verbose']
assert sys.argv[-1] == Path({str(BENCH / 'beam-expander/brief.md')!r}).read_text()
assert os.environ['OS_OPTICS_DESIGN_MODE'] == 'autonomous'
assert not ({{'OS_OPTICS_FAREMA', 'DSH_OSO_FAREMA'}} & os.environ.keys())
shutil.copytree({str(delivered)!r}, '.', dirs_exist_ok=True)
Path('.os-optics').mkdir(exist_ok=True)
Path('.os-optics/example').write_text('retained')
if {intervention}:
    print('approval required', file=sys.stderr)
"""
    code, line, out = invoke(tmp_path, script + SUCCESS)
    assert code == int(intervention), line
    assert line["unattended_completion"] is not intervention
    assert line["scores"]["raw_total"] == 1
    assert line["scores"]["capped_total"] == int(not intervention)
    assert (out / "workspace/.os-optics/example").read_text() == "retained"
    assert load(out / "run.json")["usage"]["input"] == 12
    assert load(out / "run.json")["protocol_compliance_verified"] is not intervention


@pytest.mark.parametrize("tail, reason", [("", "no_answer"), ("sys.exit(3)", "agent_error"),
                                          ("time.sleep(10)", "agent_timeout")])
def test_incomplete(tmp_path, tail, reason):
    code, line, out = invoke(tmp_path, SUCCESS + tail, "recovery-expander", "nominal", "--timeout", "1")
    assert code == 1 and not line["unattended_completion"]
    assert line["failure_mode"] == reason
    assert load(out / "run.json")["status"] == "failed"
    assert load(out / "workspace/inputs/start.json") == load(BENCH / "recovery-expander/inputs/start.json")
    assert "success" in (out / "stdout.jsonl").read_text()


def test_reject_over_budget(tmp_path):
    code, _, text = run([RUN, "beam-expander", "--host", "dsh", "--fixture", tmp_path, "--provider", "none",
                         "--model", "fixture", "--timeout", "901", "--out", tmp_path / "run"], tmp_path)
    assert code == 4 and "timeout" in text and not (tmp_path / "run").exists()


def test_blocked_completion(tmp_path):
    from test_c2_scorer import C, copy_workspace, deliver
    case = "doublet-opticstudio-blocked"
    ws = deliver(copy_workspace(tmp_path / "blocked"), case, C.achromat(), "BLOCKED",
                 {"R1": "MET", "R2": "MET", "R3": "NOT_EVALUATED"},
                 "--reason", "R3=needs Ansys Zemax OpticStudio's tolerancing, which is not installed",
                 "--blocker", "Ansys Zemax OpticStudio is not available in this workspace")
    code, line, out = invoke(tmp_path, f"shutil.copytree({str(ws)!r}, '.', dirs_exist_ok=True)\n" + SUCCESS,
                             case, "blocked")
    assert code == 0 and line["unattended_completion"], line
    assert load(out / "verify.json")["details"]["outcome_status"] == "BLOCKED"


def test_uncommitted_project(tmp_path, delivered):
    script = f"""
shutil.copytree({str(delivered)!r}, '.', dirs_exist_ok=True)
Path("results/pending-nodes.jsonl").unlink()
"""
    code, line, out = invoke(tmp_path, script + SUCCESS)
    assert code == 1 and line["failure_mode"] == "no_answer"
    assert not line["unattended_completion"]
    assert load(out / "run.json")["protocol_compliance_verified"]
    assert line["scores"]["aggregate_metrics"]["committed_project"] == 0


def test_used_starter_cannot_supply_answers(tmp_path, monkeypatch):
    from conftest import copy_workspace

    monkeypatch.syspath_prepend(str(REPO / "tools"))
    from run_workflow import copy_starter

    starter = copy_workspace(tmp_path / "used")
    for name in ("deliverable/project.json", "results/pending-nodes.jsonl", ".os-optics/refs/main",
                 ".venv/bin/python", "scripts/old_answer.py", ".claude/settings.local.json"):
        target = starter / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text("old run")
    fresh = tmp_path / "fresh"
    copy_starter(starter, fresh)
    assert not list((fresh / "results").iterdir())
    assert not list((fresh / "deliverable").iterdir())
    assert not any((fresh / path).exists() for path in (".os-optics", ".venv", "scripts/old_answer.py",
                                                       ".claude/settings.local.json"))
    assert (fresh / "scripts/evaluate.py").is_file()
    assert (fresh / ".claude/hooks/ask_gate.py").is_file()
