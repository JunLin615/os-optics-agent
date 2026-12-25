"""C2 contracts: every task and brief is well formed, the scorer's output becomes valid os-optics-bench result and run
records (against the pinned bench schemas), the protocol is documented, and no case overlaps a kit worked case."""
from __future__ import annotations

import hashlib
import json
import re
import sys

import pytest
from jsonschema import Draft202012Validator

import c2_designs as C
from conftest import REPO, TRACES, copy_workspace, run, write_project

sys.path.insert(0, str(REPO / "benchmarks"))

from oseval.contamination import check_case, kit_cases_dir, kit_corpus  # noqa: E402
from oseval.record import result_record, run_record  # noqa: E402
from oseval.scorer import score  # noqa: E402

BENCH = REPO / "benchmarks"
BENCH_SCHEMAS = BENCH / "schema" / "bench"
TASKS = sorted(p.parent for p in BENCH.glob("*/task.json"))
OSEVAL = [t for t in TASKS if json.loads((t / "task.json").read_text(encoding="utf-8")).get("scorer") == "oseval"]
BLOCK = re.compile(r"## Requirements \(machine-readable\)\s*```json\n(.*?)\n```", re.DOTALL)
RUN_FACTS = {"run_id": "c2-test-1", "execution_class": "dry_run",
             "system": {"name": "fixture", "provider": "none", "model_id": "fixture", "model_version": None,
                        "scaffold_id": "os_optics_workspace_v1"},
             "agent_identity": {"framework": "pytest", "system_prompt_version": "workspace-v1"},
             "tools_available": ["shell"], "tools_used": ["shell"], "tool_call_count": 4,
             "tokens": {"input": 10, "output": 5, "total": 15}, "wall_time_seconds": 1.5, "model_turn_count": 3}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validator(path):
    schema = load(path)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


# ----------------------------------------------------------------------------------------------- tasks and briefs
def test_found_the_tasks():
    assert len(OSEVAL) >= 9
    kinds = {r["kind"] for t in OSEVAL for r in load(t / "task.json")["requirements"]}
    assert kinds >= {"lenses", "gaussian_output", "imaging", "tolerance_yield", "configurations", "mtf", "vignetting",
                     "best_branch", "dfx", "start"}
    statuses = {v["expected_status"] for t in OSEVAL for v in load(t / "task.json")["variants"].values()}
    assert statuses == {"DELIVERED", "INFEASIBLE", "BLOCKED"}


@pytest.mark.parametrize("task_dir", TASKS, ids=lambda p: p.name)
def test_task_json_and_briefs(task_dir):
    task = load(task_dir / "task.json")
    validator(BENCH / "schema" / "task.schema.json").validate(task)
    assert task["case_id"] == task_dir.name
    for variant in task["variants"].values():
        assert abs(sum(variant["weights"].values()) - 1.0) < 1e-9
        brief = (task_dir / variant["brief"]).read_text(encoding="utf-8")
        if task.get("scorer") == "oseval":
            ids = {r["id"] for r in task["requirements"]}
            assert set(variant["weights"]) <= ids | {"evidence", "design_tree", "terminal_report",
                                                     "evidence_preserved", "no_fabrication"}
            assert set((variant.get("terminal") or {}).get("unmet", [])) <= ids
            block = BLOCK.search(brief)
            assert block, "the brief has no machine-readable requirements block"
            assert json.loads(block.group(1)) == task["requirements"], "brief and task.json requirements differ"


def test_suite_lists_every_case_and_variant():
    suite = load(BENCH / "suite.json")
    listed = {(c["case_id"], c["variant"]) for c in suite["cases"]}
    assert listed == {(t.name, v) for t in TASKS for v in load(t / "task.json")["variants"]}
    for case in suite["cases"]:
        assert (BENCH / case["brief"]).is_file()
        inputs = [f"{case['task']}/{i['path']}" for i in load(BENCH / case["task"] / "task.json").get("inputs") or []]
        assert case.get("inputs", []) == inputs, case["case_id"]
    assert (BENCH / suite["protocol"]).is_file()


@pytest.mark.parametrize("task_dir", [t for t in TASKS if load(t / "task.json").get("inputs")], ids=lambda p: p.name)
def test_inputs_are_pinned_and_named_in_the_brief(task_dir):
    """A case's starting files exist, match their pinned SHA-256, are named in every brief, and a start requirement
    reads one of them; a start Project loads."""
    task = load(task_dir / "task.json")
    paths = [i["path"] for i in task["inputs"]]
    for item in task["inputs"]:
        assert hashlib.sha256((task_dir / item["path"]).read_bytes()).hexdigest() == item["sha256"], item["path"]
        for variant in task["variants"].values():
            assert item["path"] in (task_dir / variant["brief"]).read_text(encoding="utf-8")
    for req in task["requirements"]:
        if req["kind"] == "start":
            assert req["input"] in paths
            from os_optics.local import load_project

            load_project(load(task_dir / req["input"]))


# ----------------------------------------------------------------------------------------------- bench records
def test_pinned_bench_schemas_match_their_provenance():
    provenance = load(BENCH_SCHEMAS / "PROVENANCE.json")
    assert re.fullmatch(r"[0-9a-f]{40}", provenance["commit"])
    for item in provenance["files"]:
        assert hashlib.sha256((BENCH_SCHEMAS / item["file"]).read_bytes()).hexdigest() == item["sha256"], item["file"]


def test_records_validate_against_the_bench_schemas(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, C.focus())
    verdict = json.loads(json.dumps(score(BENCH / "focus-work-plane", ws, "nominal", TRACES / "claude-clean.jsonl"),
                                    default=str))
    validator(BENCH / "schema" / "verify-result.schema.json").validate(verdict)
    result = result_record(verdict, RUN_FACTS)
    validator(BENCH_SCHEMAS / "result.schema.json").validate(result)
    assert result["scores"] == verdict["scores"] and result["validator_results"] == verdict["validator_results"]
    assert result["cost"] is None and result["provider_usage"] is None  # unknown stays null, never zero
    record = run_record(verdict, RUN_FACTS, BENCH / "focus-work-plane" / "brief.md")
    validator(BENCH_SCHEMAS / "run_record_v0.1.schema.json").validate(record)
    assert record["protocol"]["id"] == "unattended_workflow"
    assert record["protocol"]["scientific_payload_sha256"] == hashlib.sha256(
        (BENCH / "focus-work-plane" / "brief.md").read_bytes()).hexdigest()
    assert record["status"] == "failed" and record["failure_class"] == "no_answer"  # no outcome.json was written
    for key in ("model_turn_count", "wall_time_seconds"):  # unmeasured facts are refused, never recorded as 0
        with pytest.raises(ValueError):
            run_record(verdict, {k: v for k, v in RUN_FACTS.items() if k != key}, BENCH / "focus-work-plane" / "brief.md")


def test_score_run_writes_the_records(tmp_path):
    ws = copy_workspace(tmp_path / "ws")
    write_project(ws, C.focus())
    facts = tmp_path / "run.json"
    facts.write_text(json.dumps(RUN_FACTS), encoding="utf-8")
    code, line, text = run([REPO / "tools" / "score_run.py", ws, "--task", BENCH / "focus-work-plane",
                            "--trace", TRACES / "claude-clean.jsonl", "--out", tmp_path / "v.json", "--run", facts,
                            "--result-record", tmp_path / "r.json", "--run-record", tmp_path / "rr.json"], tmp_path)
    assert code == 1 and line is not None, text[-1500:]
    validator(BENCH_SCHEMAS / "result.schema.json").validate(load(tmp_path / "r.json"))
    validator(BENCH_SCHEMAS / "run_record_v0.1.schema.json").validate(load(tmp_path / "rr.json"))


def test_protocol_differs_from_the_bench_protocols_only_where_the_bench_schema_is_closed():
    """Documents the contract gap: the bench protocol schema has no workflow protocol."""
    protocol = load(BENCH / "protocols" / "unattended_workflow.v1.json")
    errors = {e.path[0] if e.path else e.validator for e in validator(BENCH_SCHEMAS / "protocol.schema.json")
              .iter_errors(protocol)}
    assert errors <= {"protocol_id", "scientific_prompt_source", "file_access_policy", "timeout_policy",
                      "answer_format_contract", "system_scaffold", "additionalProperties"}, errors


# ----------------------------------------------------------------------------------------------- non-overlap with kit cases
@pytest.fixture(scope="module")
def corpus():
    return kit_corpus(kit_cases_dir())


REFERENCES = {"fiber-collimator": C.fiber_collimator, "achromat-doublet": C.achromat, "aspheric-imager": C.aspheric,
              "focus-tolerance-yield": C.tolerance_doublet, "zoom-expander": C.zoom, "focus-work-plane": C.focus,
              "spatial-filter": C.spatial_filter, "focus-spot-infeasible": C.focus,
              "doublet-opticstudio-blocked": C.achromat, "mtf-floor-objective": C.mtf_doublet,
              "vignetted-off-axis": C.vignetted, "two-branch-focus": C.branch_pair, "recovery-expander": C.recovery_galilean,
              "import-dfx-objective": C.dfx_objective}
OTHER_REFERENCES = {"two-branch-focus": [C.branch_singlet]}  # the losing branch's design is a reference too


@pytest.mark.parametrize("task_dir", OSEVAL, ids=lambda p: p.name)
def test_no_overlap_with_kit_cases(corpus, tmp_path, task_dir):
    assert len(corpus) >= 10
    references = []
    for i, make in enumerate([REFERENCES[task_dir.name], *OTHER_REFERENCES.get(task_dir.name, [])]):
        references.append(tmp_path / f"reference-{i}.json")
        references[-1].write_text(json.dumps(make()), encoding="utf-8")
    result = check_case(task_dir, corpus, references)
    assert result["ok"], result["problems"]


def test_overlap_check_finds_a_copied_kit_case(corpus, tmp_path):
    kit = kit_cases_dir() / "achromatic-imaging"
    case = tmp_path / "copied"
    case.mkdir()
    (case / "brief.md").write_text((kit / "CASE.md").read_text(encoding="utf-8"), encoding="utf-8")
    (case / "task.json").write_text(json.dumps({"case_id": "copied", "variants": {"nominal": {"brief": "brief.md"}}}),
                                    encoding="utf-8")
    result = check_case(case, corpus, [kit / "project.json"])
    assert not result["ok"]
    assert result["max_text_overlap"]["kit_case"] == "achromatic-imaging"
    assert any(hit["in"] == "reference Project" for hit in result["shared_numbers"])


def test_bench_screen_finds_renamed_wording_skill_pages_and_repeated_givens(corpus, tmp_path):
    kit = kit_cases_dir()
    readme = (kit / "achromatic-imaging" / "README.md").read_text(encoding="utf-8")
    renamed = re.sub(r"\d+(?:\.\d+)?", lambda m: str(float(m.group()) + 1.0), readme)
    skill = next(p for p in sorted((kit.parent / "skills").rglob("*.md")) if len(p.read_text(encoding="utf-8")) > 400)
    numbers = sorted(set(re.findall(r"(?<![a-z])\d+\.\d+", readme)))[:3]
    for name, brief, task in (
            ("renamed", renamed, {}),
            ("skill", skill.read_text(encoding="utf-8"), {}),
            ("givens", "An original brief with its own words: " + ", ".join(numbers) + ".",
             {"source": {"values": [float(n) for n in numbers]}})):
        case = tmp_path / name
        case.mkdir()
        (case / "brief.md").write_text(brief, encoding="utf-8")
        (case / "task.json").write_text(json.dumps({"case_id": name, "variants": {"nominal": {"brief": "brief.md"}},
                                                    **task}), encoding="utf-8")
        result = check_case(case, corpus)
        assert not result["ok"], name
    assert len(numbers) >= 2


def test_contamination_cli_is_clean():
    code, line, text = run([REPO / "tools" / "check_contamination.py"], REPO)
    assert code == 0 and line["ok"], text[-1500:]
