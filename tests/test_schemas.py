"""Every schema is valid, and every document we write validates against its schema."""
import json

import pytest
from jsonschema import Draft202012Validator

from conftest import REPO, TRACES, verify

SCHEMAS = sorted(REPO.glob("**/schema*/*.schema.json"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validator(name):
    path = next(p for p in SCHEMAS if p.name == name)
    return Draft202012Validator(load(path))


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_schema_is_valid(path):
    Draft202012Validator.check_schema(load(path))


def test_found_the_schemas():
    assert {p.name for p in SCHEMAS} >= {"outcome.v1.schema.json", "task.schema.json", "verify-result.schema.json"}


def test_task_json():
    task = load(REPO / "benchmarks" / "beam-expander" / "task.json")
    validator("task.schema.json").validate(task)
    for variant in task["variants"].values():
        assert abs(sum(variant["weights"].values()) - 1.0) < 1e-9
        assert (REPO / "benchmarks" / "beam-expander" / variant["brief"]).is_file()


def test_outcome_document(delivered):
    validator("outcome.v1.schema.json").validate(load(delivered / "deliverable" / "outcome.json"))


def test_verify_result(delivered, tmp_path):
    _, result = verify(delivered, "--trace", str(TRACES / "claude-clean.jsonl"), out=tmp_path / "v.json")
    validator("verify-result.schema.json").validate(json.loads(json.dumps(result, default=str)))
    _, result = verify(delivered, out=tmp_path / "u.json")
    validator("verify-result.schema.json").validate(json.loads(json.dumps(result, default=str)))


def test_json_files_parse():
    for path in REPO.glob("**/*.json"):
        if ".git" not in path.parts:
            load(path)
