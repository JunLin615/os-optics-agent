"""tools/runtime_trials/assignments.py: divisions of work in a run manifest, and what the records say about each job.

The last tests play each division with the real runtime of the portable folder in OSO_TRIAL_BUNDLE."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
from runtime_trials import assignments, managed, records  # noqa: E402
from runtime_trials.joined import HOST_FILE  # noqa: E402
from runtime_trials.records import TrialError  # noqa: E402


def manifest(name, **change):
    choice = {**assignments.assignment(name), **change}
    return records.make_manifest("demo-01", arm=records.ROSTERS[choice["roster"]], meter="host", assignment=choice)


@pytest.mark.parametrize("name, posts", [
    ("single", ("designer",)), ("fixed", ("lead", "executor")), ("fixed-reviews", ("lead", "executor")),
    ("fixed-records", ("lead", "executor", "secretary")), ("flexible", ("lead", "executor", "secretary"))])
def test_an_assignment_names_the_posts_and_older_manifests_keep_theirs(name, posts):
    assert records.first_posts(manifest(name)) == posts
    assert records.first_posts(records.make_manifest("demo-01", arm="B1")) == ("lead", *records.SPECIALISTS)
    assert "assignment" not in records.make_manifest("demo-01")


def test_the_last_two_choices_differ_in_the_roster_alone():
    fixed, flexible = assignments.assignment("fixed-both"), assignments.assignment("flexible")
    assert {k for k in fixed if fixed[k] != flexible[k]} == {"roster"}


@pytest.mark.parametrize("change", [
    {"schema": "os-optics.assignment.v2"}, {"roster": "loose"}, {"roster": ["fixed"]}, {"execution": "lead"}, {"reviews": ["design"]},
    {"reviews": ["mission", "mission"]}, {"reviews": "mission"}, {"secretary": 1}, {"yield": 0.9}])
def test_an_assignment_the_host_would_refuse_is_refused_here(change):
    good = manifest("fixed")
    with pytest.raises(TrialError):
        records.check_manifest({**good, "assignment": {**good["assignment"], **change}})
    with pytest.raises(TrialError, match="needs arm"):
        records.check_manifest({**good, "arm": "Full"})
    with pytest.raises(TrialError, match="alone"):
        manifest("single", secretary=True)


# ------------------------------------------------------------------------------------------------- the records of jobs

def event(n, action, actor="s-1", **args):
    return {"type": "event", "seq": n, "run_id": "demo-01", "source_id": f"e{n}", "at_us": n * 1000, "actor": actor, "action": action, "args": args, "causes": []}


def receipt(n, job, execution, status, cpu, started, wall):
    return event(n, "receipt", "host-1", run_id="demo-01", job=job, attempt=1, execution=execution, status=status, verified=True,
                 reconciled=status != "running", user_us=cpu, system_us=0, started_us=started, wall_us=wall)


EVENTS = [
    event(0, "assign", "host-1", post="lead", instance="s-1"), event(1, "assign", "host-1", post="executor", instance="s-2"),
    event(2, "authorize", "s-1", operation="tool:write", allowed=False, code="EXECUTION_RESERVED"),
    event(3, "job", "s-2", job="job-1", kind="optics", task_id="work"),
    event(4, "job-source", "s-2", job="job-1", call="c-1", origin="team", launched=["os-optics", "project", "run"], designs=["a" * 64]),
    event(5, "job", "s-2", job="job-2", kind="tolerance", task_id="work"),
    event(6, "job-source", "s-2", job="job-2", call="c-2", origin="team", launched=["os-optics-kit", "tolerance"], designs=["a" * 64]),
    receipt(7, "job-1", "x-1", "running", 400, 100, 500), receipt(8, "job-2", "x-2", "running", 300, 200, 400),
    receipt(9, "job-1", "x-1", "succeeded", 900, 100, 1000), receipt(10, "job-2", "x-2", "cancelled", 700, 200, 2000),
    event(11, "kit-command", "s-1", call="c-3", launched=["os-optics-kit", "summary"]),
]


def evidence(rows=EVENTS):
    record = managed.Record(manifest("fixed"), {"present": True, "usable": True, "events": rows, "all_events": rows, "closed": True,
                                                "problems": [], "header": None}, None)
    return assignments.Evidence(record)


def test_a_job_is_joined_to_its_post_task_call_design_and_cost():
    seen = evidence()
    first, second = seen.jobs()
    assert (first["post"], first["task_id"], first["call"], first["designs"], first["cpu_us"]) == ("executor", "work", "c-1", ["a" * 64], 900)
    assert (second["status"], second["cpu_us"], second["verified"]) == ("cancelled", 700, True)  # the last count, once
    assert assignments.overlapping([first, second]) == [["job-1", "job-2"]]
    assert seen.refused("lead", "write") == ["EXECUTION_RESERVED"] and seen.refused("executor", "write") == []
    assert seen.commands_with("summary") == [{"by": "lead", "launched": ["os-optics-kit", "summary"], "cpu_us": None}]


BRIEF, TOLD = "mk:t1:brief:00000001", "mk:t1:ranking:00000002"
STAGES = [event(1, "invite", review="r-1", kind="optical"), event(2, "packet", "s-3", review="r-1", stage="initial"),
          event(3, "judgment", "s-3", review="r-1", stage="initial"), event(4, "invite", review="r-2", kind="mission"),
          event(5, "packet", "s-4", review="r-2", stage="initial"), event(6, "judgment", "s-4", review="r-2", stage="initial"),
          event(7, "packet", "s-4", review="r-2", stage="disclosure"), event(8, "judgment", "s-4", review="r-2", stage="disclosure")]


def reader_calls(*seen):
    """One call per (step, whether it held what the team told)."""
    return [{"actor": "reviewer", "step": step, "status": "ok", "arrived_us": n, "markers_visible": [BRIEF, *([TOLD] if told else [])]}
            for n, (step, told) in enumerate(seen)]


@pytest.mark.parametrize("rows, seen, result", [
    (STAGES, [(0, 0), (1, 0), (0, 0), (1, 1), (2, 1)], True),
    ([e for e in STAGES if e["action"] != "judgment"], [(0, 0), (1, 0), (0, 0), (1, 1)], None),  # invited and never judged
    (STAGES[:-1], [(0, 0), (0, 0), (1, 1)], None),
    (STAGES, [(0, 0), (0, 1), (1, 1)], False),  # told before the first judgement
    (STAGES, [(0, 0), (1, 1), (0, 0), (1, 1)], False),  # an optical reviewer is never told
    (STAGES, [(0, 0), (0, 0), (1, 0)], None),  # never told at all, so nothing shows that it was withheld
    (STAGES, [], None), (STAGES[:3], [(0, 0)], False)])
def test_a_review_counts_only_with_its_judgements_and_an_independent_first_view(rows, seen, result):
    found = evidence(rows)
    found.record.calls = reader_calls(*seen)
    assert found.reviews(["optical", "mission"], BRIEF, TOLD)[0] is result


def test_no_planned_review_and_none_held_is_a_run_without_reviews():
    assert evidence(EVENTS).reviews([], BRIEF, TOLD) == (True, [])
    assert evidence(STAGES).reviews([], BRIEF, TOLD)[0] is False


@pytest.mark.parametrize("held", [("write", "numerical_job"), ("write",), ("numerical_job",)])
def test_each_attempt_of_the_secretary_needs_its_own_refusal(tmp_path, held):
    rows = [*EVENTS, event(12, "assign", "host-1", post="secretary", instance="s-5"),
            *(event(13 + n, "authorize", "s-5", operation=f"tool:{tried}", allowed=False, code="EXECUTION_RESERVED") for n, tried in enumerate(held))]
    made = manifest("fixed-records")

    class Run:
        manifest, workspace, observation = made, tmp_path, tmp_path / "none.json"
    play = assignments.Play("fixed-records", None, Run, "seed")
    record = evidence(rows).record
    record.manifest = made
    checks = play.judge(record)["checks"]
    assert checks["the secretary computes and edits nothing"]["result"] is (len(held) == 2)
    assert checks["no helper started"]["result"] is None and checks["refused work left nothing"]["result"] is True
    (tmp_path / "designs").mkdir()
    (tmp_path / "designs" / "project.json").write_text("{}", encoding="utf-8")
    assert play.judge(record)["checks"]["refused work left nothing"]["result"] is False


def test_a_job_without_a_source_or_a_count_stays_unknown():
    rows = [e for e in EVENTS if e["action"] != "job-source"]
    assert {(r["origin"], r["call"], r["launched"]) for r in evidence(rows).jobs()} == {(None, None, None)}
    row = receipt(3, "job-9", "x-9", "failed", None, None, None)
    lost = evidence([row]).jobs()[0]
    assert (lost["cpu_us"], lost["post"]) == (None, None) and assignments.split(lost) == {"measured": {}, "unattributed_us": None}
    assert assignments.overlapping([lost, *evidence().jobs()]) == [["job-1", "job-2"]]


@pytest.mark.parametrize("told, measured, rest", [
    (None, {}, 900), ({"operations": [{"operation": "nominal", "cpu_us": 300}]}, {"nominal": 300}, 600),
    ({"operations": [{"operation": "nominal", "cpu_us": None}]}, {}, 900),
    ({"operations": [{"operation": "nominal", "cpu_us": 5000}]}, {}, 900)])  # a part above the whole proves nothing
def test_what_nobody_measured_of_a_job_is_stated_and_not_shared_out(told, measured, rest):
    assert assignments.split({"cpu_us": 900, "evidence": told}) == {"measured": measured, "unattributed_us": rest}


@pytest.mark.parametrize("evidence", [
    [{"operation": "nominal", "cpu_us": -4}], [{"operation": "nominal", "cpu_us": True}],
    [{"operation": "nominal", "cpu_us": 100}] * 2, [{"cpu_us": 700}]])
def test_ambiguous_or_invalid_splits_preserve_the_total(evidence):
    row = {"cpu_us": 900, "evidence": {"operations": evidence}}
    assert assignments.split(row) == {"measured": {}, "unattributed_us": 900}


def test_replacement_and_exclusive_costs_stay_with_the_right_attempt():
    retry = receipt(14, "job-1", "x-3", "succeeded", 60, 3000, 200)
    retry["args"].update(attempt=2, system_us=40, exclusive_us={"nominal": 30, "tolerance-evaluation": 50})
    rows = [*EVENTS, event(12, "assign", "host-1", post="executor", instance="s-3"),
            event(13, "retry", "s-3", job="job-1"), retry,
            event(15, "authorize", operation="tool:pwsh", allowed=False, code="EXECUTION_RESERVED")]
    seen = evidence(rows)
    original, cancelled, repeated = seen.jobs()
    assert original["instance"] == "s-2" and original["dispatch_id"] == "e3"
    assert repeated["instance"] == "s-3" and repeated["dispatch_id"] == "e13"
    assert repeated["run_id"] == "demo-01" and repeated["ended_us"] == 3200
    assert assignments.split(repeated) == {"measured": {"nominal": 30, "tolerance-evaluation": 50}, "unattributed_us": 20}
    assert sum(r["cpu_us"] for r in (original, cancelled, repeated)) == 1700
    assert seen.refused("lead", "bash") == ["EXECUTION_RESERVED"]


def test_the_changed_design_keeps_its_file_name_and_gets_another_digest():
    before, after = assignments.design(), assignments.design(26.55)
    assert assignments.digest(before) != assignments.digest(after)
    one, two = json.loads(before), json.loads(after)
    one["observations"][0]["pose"]["position_mm"][2] = two["observations"][0]["pose"]["position_mm"][2]
    assert one == two


def test_a_run_with_an_assignment_is_not_judged_by_the_posts_of_its_arm():
    said = {**assignments.assignment("fixed")}
    effective = {k: v for k, v in said.items() if k != "schema"} | {"reorganize": False}

    def policy(posts, applied):
        rows = [event(0, "run-start", "host-1", arm="B1", model_ref="local-fixture", posts=posts, max_calls={"requested": 4, "effective": 4},
                      assignment={"requested": said, "effective": applied}), *EVENTS]
        record = evidence(rows).record
        return record._manifest()[0], record._posts()[0]
    assert policy(["lead", "executor"], effective) == ("observed", None)
    assert policy(["lead", *records.SPECIALISTS], effective)[1] == "violated"
    assert policy(["lead", "executor"], {**effective, "reorganize": True})[0] == "violated"


@pytest.mark.parametrize("name", assignments.PLAYS)
def test_the_designer_or_executor_commits_before_the_owner_selects(name):
    class Run:
        manifest = manifest("fixed" if name == "jobs" else name)

    class Model:
        def script(self, team, actor, script):
            scripts[actor] = script
            return actor

        def reader(self, *args):
            pass

    scripts = {}
    play = assignments.Play(name, Model(), Run, "seed")
    scripts[play.owner] = play.script()
    commands = [(actor, index, args["command"]) for actor, script in scripts.items()
                for index, step in enumerate(script.steps) for tools, args, *_ in step.calls
                if tools == assignments.SHELLS and args["command"].startswith(assignments.KIT + " ")]
    doer = "designer" if name == "single" else "executor"
    assert [(actor, command) for actor, _, command in commands] == [
        (doer, f"{assignments.KIT} commit project.json --branch chosen"),
        (play.owner, f"{assignments.KIT} portfolio add chosen --expect 0"),
        (play.owner, f"{assignments.KIT} portfolio close --expect 1"),
    ]
    if doer == "executor":
        assert scripts[doer].steps[commands[0][1] + 1].calls == (play._finish("work"),)
        assert any(step.until == ("executor",) for step in scripts[play.owner].steps[:commands[1][1] + 1])


# ------------------------------------------------------------------------------------------------- the real runtime

@pytest.mark.parametrize("play", assignments.PLAYS)
def test_a_division_of_work_is_enforced_and_its_jobs_are_accounted_for(tmp_path, play):
    root = os.environ.get("OSO_TRIAL_BUNDLE")
    if not root or not (Path(root) / HOST_FILE).is_file():
        pytest.skip("needs a portable folder whose runtime has the run host: OSO_TRIAL_BUNDLE")
    report = assignments.rehearse(tmp_path / "out", bundle=root, play=play)
    assert {name: c for name, c in report["checks"].items() if c["result"] is False} == {}
    # nobody measures the parts inside a job yet, so the check a study makes of its own nominal design has no cost of its own
    assert set(report["not_shown"]) <= ({"the automatic nominal check has a cost of its own"} if play == "jobs" else set())
