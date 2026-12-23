"""The agent-run smoke check (tools/oso_smoke.py): a headless task through the launcher, the runtime, the bundled Kit and
the engine. What it accepts and refuses is checked here on recorded shapes; the real chain needs a built bundle."""
from __future__ import annotations

import copy
import json
import shlex
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_mock_model  # noqa: E402
import oso_smoke  # noqa: E402

DIGEST, ENGINE = "a" * 64, "0.18.0+git.abcdef0"
CONFIRMED = json.dumps({"status": "COMPLETED", "farema": {"sha256": DIGEST}})
REFUSED = '{"status": "ERROR", "problems": [{"code": "PROJECT_INVALID"}]}\n[exit code: 65]'


def run_record() -> dict:
    results = [CONFIRMED, '{\n "status": "PASS"\n}', REFUSED]
    return {"code": 0,
            "events": [{"type": "tool_result", "status": "completed", "result": r} for r in results]
            + [{"type": "final", "reason": {"kind": "completed"}}],
            "requests": [{"farema": DIGEST}, {"farema": DIGEST, "step_results": results}],
            "manifests": [{"engine_run": {"engine_version": ENGINE}, "status": {"simulation_status": "PASS"}}]}


def fail_step(record: dict, step: int, marker: str) -> None:
    record["events"][step]["result"] += f"\n{marker}"
    record["requests"][-1]["step_results"][step] += f"\n{marker}"


def test_a_complete_chain_passes():
    assert oso_smoke.agent_run_problems(**run_record(), engine=ENGINE) == []


@pytest.mark.parametrize("break_it, message", [
    (lambda r: r.update(code=1), "ended with exit 1"),
    (lambda r: r["events"][-1].update(reason={"kind": "error"}), "ended with exit 0"),
    (lambda r: r["requests"][0].update(farema="b" * 64), "the model was given"),
    (lambda r: [q.update(farema=None) for q in r["requests"]], "the model was given"),
    (lambda r: r["events"][0].update(result="os-optics-kit: command not found"), "confirms the assignment None"),
    (lambda r: r["manifests"].clear(), "not one PASS run"),
    (lambda r: r["manifests"][0]["engine_run"].update(engine_version="0.18.0"), "not one PASS run"),
    (lambda r: r["requests"][-1]["step_results"].__setitem__(2, REFUSED.replace("65", "0")), "did not reach the model"),
    (lambda r: r["requests"][-1]["step_results"].__setitem__(2, "bash: os-optics: not found\n[exit code: 127]"),
     "did not reach the model"),
    (lambda r: r["requests"][-1].pop("step_results"), "0 at the model"),
    # the work is done, but the command failed in the agent's shell
    (lambda r: fail_step(r, 0, "[exit code: 1]"), "the Kit command reached the model as [exit code: 1]"),
    (lambda r: fail_step(r, 1, "[exit code: 1]"), "the engine run reached the model as [exit code: 1]"),
    (lambda r: fail_step(r, 1, "[killed by signal: SIGKILL]"), "the engine run reached the model as [killed"),
])
def test_a_broken_link_is_named(break_it, message):
    record = copy.deepcopy(run_record())
    break_it(record)
    problems = oso_smoke.agent_run_problems(**record, engine=ENGINE)
    assert len(problems) == 1 and message in problems[0], problems


def test_the_commands_name_the_paths_as_they_are():
    """A shell does not decode JSON escapes: a workspace under a non-ASCII or spaced folder stays readable."""
    folder = Path("/tmp/工作 bench é")
    commands = oso_smoke.agent_run_commands(folder / "project.json", folder / "refused.json")
    assert [shlex.split(c)[3:4] for c in commands[1:]] == [["/tmp/工作 bench é/project.json"],
                                                           ["/tmp/工作 bench é/refused.json"]]


def test_a_launcher_failure_needs_an_exit_code_and_its_reason():
    error = [{"type": "error", "message": "OS_OPTICS_FAREMA: invalid value"}]
    ended = [{"type": "session"}, {"type": "final", "reason": {"kind": "error", "error": {"code": "TRANSPORT"}}}]
    assert oso_smoke.launcher_failure_problems("x", 1, error, "OS_OPTICS_FAREMA") == []
    assert oso_smoke.launcher_failure_problems("x", 1, ended, "TRANSPORT") == []
    done = [{"type": "final", "reason": {"kind": "completed"}, "text": "TRANSPORT"}]
    assert oso_smoke.launcher_failure_problems("x", 0, ended, "TRANSPORT")
    for code, events in ((1, error), (1, []), (1, done), (1, ended[:1])):
        assert oso_smoke.launcher_failure_problems("x", code, events, "TRANSPORT")


def test_the_mock_model_logs_the_assignment_of_the_system_prompt():
    text = f"Role.\nOS Optics FAREMA assignment {DIGEST}. Apply these controls."
    for role, expected in (("system", DIGEST), ("developer", DIGEST), ("user", None)):
        assert oso_mock_model.farema_assignment({"messages": [{"role": role, "content": text}]}) == expected
    assert oso_mock_model.farema_assignment(None) is None
