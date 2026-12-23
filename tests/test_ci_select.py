"""tools/ci_select.py: what the ci workflow runs for a change, and its result job (docs/ci.md)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import ci_select  # noqa: E402

TESTS = ci_select.existing_tests()
LONG = sorted(ci_select.LONG)
CI = REPO / ".github" / "workflows" / "ci.yml"


def of(*files, **kwargs):
    return ci_select.plan(list(files), TESTS, **kwargs)


def test_prose_runs_the_docs_job_only():
    for files in (["README.md"], ["docs/install.md", "docs/zh-CN/install.md", "docs/en/quick-start.md"]):
        p = of(*files)
        assert (p["scope"], p["oses"], p["windows_tests"]) == ("docs", [], [])
        assert set(p["docs_tests"]) <= set(TESTS)
    # prose that ships, or that a test or a generated file reads, is not "docs"
    for shipped in ("workspace/README.md", "workspace/CLAUDE.md", "benchmarks/README.md", "templates/workspace-instructions.md",
                    "LICENSE", "THIRD_PARTY_NOTICES.md"):
        assert of(shipped)["scope"] != "docs", shipped


@pytest.mark.parametrize("path", ["versions.lock.json", "tools/oso_bundle.py", "tools/oso_smoke.py",
                                  "packaging/constraints.txt", "packaging/python/sitecustomize.py",
                                  "packaging/app/package.json", ".github/workflows/ci.yml",
                                  ".github/distribution-hosts.json", ".gitattributes", "workspace/requirements.txt",
                                  "tests/conftest.py", "tests/fixtures/designs.py", "tools/ci_select.py",
                                  "a/path/no/rule/names.txt", "tests/helper.py", "LICENSE", "THIRD_PARTY_NOTICES.md"])
def test_shipped_shared_and_unknown_paths_run_everything_on_both_platforms(path):
    p = of(path, "docs/install.md")
    assert p["scope"] == "full" and p["oses"] == [ci_select.LINUX, ci_select.WINDOWS]
    assert p["windows_tests"] == [] and p["windows_skipped"] == [], "an empty list is every test"


def test_a_narrow_change_runs_everything_on_linux_and_the_platform_tests_on_windows():
    for path in ("packaging/launcher/oso_launcher.py", "packaging/launcher/launch.cmd", "tools/oso_gui_check.py",
                 "tools/oso_mains.py", "tests/test_launcher_env.py", "tools/runtime_trials/launcher.py",
                 "tools/runtime_trials/data/measure.py", "tests/test_runtime_trials_hosts.py"):
        p = of(path)
        assert p["scope"] == "normal" and p["oses"] == [ci_select.LINUX, ci_select.WINDOWS], path
        assert sorted(p["windows_skipped"]) == LONG, path
        # startup, paths, CRLF, packaging and clean-install tests always run on Windows
        for kept in ("tests/test_launcher_env.py", "tests/test_cmd_scripts.py", "tests/test_bundle_layout.py",
                     "tests/test_bundle_sitecustomize.py", "tests/test_smoke.py", "tests/test_kit_launch_packaged.py",
                     "tests/test_scripts.py", "tests/test_templates.py", "tests/test_runtime_trials_hosts.py"):
            assert kept in p["windows_tests"], (path, kept)
        assert sorted(p["windows_tests"] + p["windows_skipped"]) == TESTS


def test_the_long_tests_run_on_windows_when_a_file_they_exercise_changes():
    assert of("workspace/scripts/evaluate.py")["windows_skipped"] == []
    assert of("benchmarks/beam-expander/verify.py")["windows_skipped"] == []
    p = of("tools/score_run.py")
    assert "tests/test_c2_scorer.py" in p["windows_tests"] and "tests/test_verify.py" in p["windows_skipped"]
    p = of("tests/test_verify.py")
    assert "tests/test_verify.py" in p["windows_tests"] and "tests/test_c2_scorer.py" in p["windows_skipped"]


def test_a_push_an_unreadable_change_or_a_rule_naming_a_missing_test_runs_everything():
    assert ci_select.plan(["README.md"], TESTS, event="push")["scope"] == "full"
    assert ci_select.plan(None, TESTS, problem="no base")["scope"] == "full"
    assert ci_select.plan([], TESTS)["scope"] == "full"
    gone = [t for t in TESTS if t != "tests/test_verify.py"]
    assert ci_select.plan(["packaging/launcher/launch.sh"], gone)["scope"] == "full"


def test_the_change_is_read_with_deletions_and_both_names_of_a_rename(tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "commit.gpgsign=false", *args], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("a\n" * 50, encoding="utf-8")
    (tmp_path / "gone.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("mv", "docs/a.md", "tools_moved.md")
    git("rm", "-q", "gone.py")
    git("commit", "-q", "-m", "change")
    files, problem = ci_select.changed_files("HEAD~1", tmp_path)
    assert problem is None and sorted(files) == ["docs/a.md", "gone.py", "tools_moved.md"]
    files, problem = ci_select.changed_files("no-such-ref", tmp_path)
    assert files is None and "no-such-ref" in problem
    # in CI the checkout is the pull request's merge commit; anything else has no known base
    files, problem = ci_select.changed_files("HEAD~1", tmp_path, merge=True)
    assert files is None and "merge commit" in problem
    git("checkout", "-q", "-b", "side", "HEAD~1")
    (tmp_path / "side.txt").write_text("s\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "side")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "merge", "side")
    files, problem = ci_select.changed_files("HEAD^1", tmp_path, merge=True)
    assert problem is None and files == ["side.txt"]


def needs(scope="normal", git_builds='["os-optics"]', plan="success", sources="success", test="success", docs="skipped"):
    return {"plan": {"result": plan, "outputs": {"scope": scope, "git_builds": git_builds}},
            "sources": {"result": sources}, "test": {"result": test}, "docs": {"result": docs}}


def test_the_result_fails_unless_each_chosen_job_passed_and_only_the_others_were_skipped():
    assert ci_select.gate(needs()) == []
    assert ci_select.gate(needs("full")) == []
    assert ci_select.gate(needs("docs", test="skipped", docs="success")) == []
    assert ci_select.gate(needs(git_builds="[]", sources="skipped")) == []
    for bad in ("failure", "cancelled", "skipped", None):
        assert ci_select.gate(needs(test=bad)), f"test {bad}"
        assert ci_select.gate(needs(sources=bad)), f"sources {bad}"
        assert ci_select.gate(needs(plan=bad)), f"plan {bad}"
        assert ci_select.gate(needs("docs", test="skipped", docs=bad)), f"docs {bad}"
    assert ci_select.gate(needs(docs="success")), "a job the plan did not choose ran"
    assert ci_select.gate(needs(git_builds="[]")), "sources ran with no git build"
    assert ci_select.gate(needs(scope=None)), "the plan said nothing"
    broken = needs()
    del broken["plan"]["outputs"]["git_builds"]
    assert ci_select.gate(broken)
    assert ci_select.gate({})
    run = lambda value: subprocess.run([sys.executable, str(REPO / "tools" / "ci_select.py"), "--gate"],
                                       env={**os.environ, "NEEDS": json.dumps(value)}, capture_output=True).returncode
    assert [run(needs()), run(needs(test="failure"))] == [0, 1]


def test_the_workflow_gives_the_result_every_job_and_reads_only_outputs_the_plan_writes():
    text = CI.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    jobs = re.findall(r"(?m)^  ([A-Za-z0-9_-]+):[ \t]*$", text)
    result = re.search(r"(?ms)^  result:\n(.*)", text).group(1)
    needed = re.search(r"(?m)^    needs: \[([^\]]+)\]", result).group(1).replace(" ", "").split(",")
    assert sorted(needed) == sorted(j for j in jobs if j != "result")
    assert re.search(r"(?m)^    if: \$\{\{ always\(\) \}\}$", result), "the result runs whatever happened before it"
    assert "ci_select.py --gate" in result
    written = set(re.findall(r"^(\w+)=", ci_select.github_output(of("packaging/launcher/launch.sh")), re.M))
    assert set(re.findall(r"steps\.select\.outputs\.(\w+)", text)) == written
