"""CI provenance (prd15 round 2, 2026-12-16): the ci workflow's test job runs the repository's tests on the engine and
kit a bundle of the same commit ships. When the lock builds one from a pinned git commit (builds.<name>), that is the
git-built wheel (the ci workflow's sources job builds it as the distribution does), not the PyPI release of the same
version; with no git build it is the published wheel. Expectations are derived from the lock or a consistent change of
it, never from today's versions."""
from __future__ import annotations

import copy
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()
HOSTS = oso_bundle.load_hosts()
CI = REPO / ".github" / "workflows" / "ci.yml"


def published(lock: dict) -> dict:
    """The lock switched back to the published wheels (builds.<name> deleted, as builds.note describes)."""
    lock = copy.deepcopy(lock)
    for name in oso_bundle.GIT_BUILDABLE:
        (lock.get("builds") or {}).pop(name, None)
    return lock


def git_built(lock: dict) -> dict:
    """The lock with every GIT_BUILDABLE package built from git (the lock's own builds, else sample ones)."""
    lock = copy.deepcopy(lock)
    builds = lock.setdefault("builds", {})
    for name in oso_bundle.GIT_BUILDABLE:
        if name not in builds:
            commit = "ab" * 20
            version = oso_bundle.git_local_version(lock["wheels"][name], commit)
            builds[name] = {"source": "git", "repo": f"https://example.invalid/{name}.git", "commit": commit,
                            "version": version, "wheel": f"{name.replace('-', '_')}-{version}-py3-none-any.whl",
                            "sha256": None}
    return lock


def with_wheels(lock: dict, folder: Path) -> dict:
    """The sources job's output: each git build's wheel in ``folder``, the lock pinning its SHA-256."""
    lock = copy.deepcopy(lock)
    folder.mkdir(parents=True, exist_ok=True)
    for name, entry in oso_bundle.git_builds(lock).items():
        wheel = folder / entry["wheel"]
        wheel.write_bytes(f"wheel of {name} at {entry['commit']}".encode())
        lock["builds"][name]["sha256"] = oso_bundle.sha256_file(wheel)
    return lock


# ------------------------------------------------------------------------------------------------- what CI installs

def test_the_plan_tells_ci_which_packages_to_build_from_git():
    planned = oso_bundle.plan(LOCK, HOSTS)
    assert planned["git_builds"] == list(oso_bundle.git_builds(LOCK))
    assert oso_bundle.plan(git_built(LOCK), HOSTS)["git_builds"] == list(oso_bundle.GIT_BUILDABLE)
    # the published-wheel path: nothing to build, so CI's sources job is skipped
    assert oso_bundle.plan(published(LOCK), HOSTS)["git_builds"] == []
    # the value ci.yml compares with to skip the sources job is the one the plan writes for "no git build"
    jobs = workflow_jobs(CI)
    builder = next(j for j, text in jobs.items() if "tools/oso_bundle.py sources" in text)
    none = re.search(r"(?m)^    if: \$\{\{ needs\.plan\.outputs\.git_builds != '([^']*)' \}\}", jobs[builder]).group(1)
    assert oso_bundle.github_output({"git_builds": []}) == f"git_builds={none}\n"
    assert oso_bundle.github_output({"git_builds": list(oso_bundle.GIT_BUILDABLE)}) != f"git_builds={none}\n"


def test_the_published_release_of_a_git_built_package_is_refused(tmp_path):
    """What CI's test job installed before (workspace/requirements.txt from PyPI) is not what the bundle ships."""
    lock = with_wheels(git_built(LOCK), tmp_path / "wheels")
    installed = {name: str(lock["wheels"][name]) for name in oso_bundle.TOOLS}
    problems = oso_bundle.tested_package_problems(lock, installed, tmp_path / "wheels")
    for name, entry in oso_bundle.git_builds(lock).items():
        assert installed[name] != entry["version"]
        assert any(p.startswith(f"{name} {installed[name]} ") and entry["version"] in p for p in problems)
    assert len(problems) == len(oso_bundle.git_builds(lock))


def test_the_git_built_wheels_of_the_sources_job_pass(tmp_path):
    lock = with_wheels(git_built(LOCK), tmp_path / "wheels")
    installed = oso_bundle.tool_versions(lock)
    assert oso_bundle.tested_package_problems(lock, installed, tmp_path / "wheels") == []
    # a published lens is not part of the test install; when present it must be the bundle's too
    lens = oso_bundle.CONSTRAINED[0]
    missing = oso_bundle.tested_package_problems(lock, {**installed, lens: None}, tmp_path / "wheels")
    assert len(missing) == 1 and missing[0].startswith(f"{lens} is not installed")  # built from git: required
    del lock["builds"][lens]
    installed = oso_bundle.tool_versions(lock)
    assert oso_bundle.tested_package_problems(lock, {**installed, lens: None}, tmp_path / "wheels") == []
    other = oso_bundle.tested_package_problems(lock, {**installed, lens: installed[lens] + ".post1"},
                                               tmp_path / "wheels")
    assert len(other) == 1 and other[0].startswith(lens)


def test_a_missing_or_different_wheel_is_refused(tmp_path):
    folder = tmp_path / "wheels"
    lock = with_wheels(git_built(LOCK), folder)
    installed = oso_bundle.tool_versions(lock)
    first, entry = next(iter(oso_bundle.git_builds(lock).items()))
    (folder / entry["wheel"]).write_bytes(b"other bytes")
    problems = oso_bundle.tested_package_problems(lock, installed, folder)
    assert len(problems) == 1 and f"builds.{first}.sha256" in problems[0]
    (folder / entry["wheel"]).unlink()
    problems = oso_bundle.tested_package_problems(lock, installed, folder)
    assert len(problems) == 1 and entry["wheel"] in problems[0] and "missing" in problems[0]
    # no wheel folder at all (the sources job did not run): every git build is missing
    assert len(oso_bundle.tested_package_problems(lock, installed, None)) == len(oso_bundle.git_builds(lock))
    # a null SHA-256 pin (a dev state of the lock): the wheel is still required, its bytes are not compared
    lock["builds"][first]["sha256"] = None
    (folder / entry["wheel"]).write_bytes(b"computed in this run")
    assert oso_bundle.tested_package_problems(lock, installed, folder) == []


def test_the_published_wheel_path_keeps_working():
    lock = published(LOCK)
    installed = oso_bundle.tool_versions(lock)
    assert all(installed[name] == str(lock["wheels"][name]) for name in oso_bundle.TOOLS)
    assert oso_bundle.tested_package_problems(lock, installed, None) == []
    # a leftover git build in the environment is not the published wheel
    name = next(iter(oso_bundle.GIT_BUILDABLE))
    local = oso_bundle.git_local_version(installed[name], "cd" * 20)
    problems = oso_bundle.tested_package_problems(lock, {**installed, name: local}, None)
    assert len(problems) == 1 and f"wheels.{name}" in problems[0]
    # the engine and the kit must be installed at all
    for name in set(oso_bundle.TOOLS) - set(oso_bundle.CONSTRAINED):
        problems = oso_bundle.tested_package_problems(lock, {**installed, name: None}, None)
        assert len(problems) == 1 and problems[0].startswith(f"{name} is not installed")


def test_the_ci_check_exits_non_zero_with_its_reasons(tmp_path, monkeypatch, capsys):
    lock = with_wheels(git_built(LOCK), tmp_path / "wheels")
    monkeypatch.setattr(oso_bundle, "installed_versions", lambda names: {n: str(lock["wheels"][n]) for n in names})
    assert oso_bundle.check_tested_packages(tmp_path / "wheels", lock) == 1
    assert capsys.readouterr().out.count("tested packages:") == len(oso_bundle.git_builds(lock))
    monkeypatch.setattr(oso_bundle, "installed_versions", lambda names: oso_bundle.tool_versions(lock))
    assert oso_bundle.check_tested_packages(tmp_path / "wheels", lock) == 0
    # a folder that does not exist is no folder (the published-wheel path has none)
    assert oso_bundle.check_tested_packages(tmp_path / "absent", lock) == 1
    monkeypatch.setattr(oso_bundle, "installed_versions", lambda names: oso_bundle.tool_versions(published(lock)))
    assert oso_bundle.check_tested_packages(tmp_path / "absent", published(lock)) == 0


# ------------------------------------------------------------------------------------------------- unpushed pins

@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_pin_missing_from_its_repository_says_it_must_be_pushed(tmp_path):
    """A pinned commit that exists only in another clone (not pushed) cannot be fetched by CI: the build says so and
    what to do, instead of a bare git exit status."""
    src = tmp_path / "src"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(src)]
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "f.txt").write_text("a\n", encoding="utf-8")
    subprocess.run([*git, "add", "f.txt"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "pushed"], check=True)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(remote)], check=True)
    (src / "f.txt").write_text("b\n", encoding="utf-8")
    subprocess.run([*git, "commit", "-q", "-am", "local only"], check=True)
    local = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    with pytest.raises(oso_bundle.BuildError) as raised:
        oso_bundle.git_export(str(remote), local, tmp_path / "out", tmp_path / "cache")
    message = str(raised.value)
    assert local in message and str(remote) in message and "pushed" in message
    assert all(option in message for option in (*oso_bundle.GIT_BUILDABLE.values(), "--harness-repo"))
    # the clone that has it builds it
    oso_bundle.git_export(str(src), local, tmp_path / "out", tmp_path / "cache2")
    assert (tmp_path / "out" / "f.txt").read_text(encoding="utf-8") == "b\n"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_fetch_that_fails_for_another_reason_does_not_ask_for_a_push(tmp_path):
    """A repository that cannot be reached (here: not there at all; in CI a network, proxy or access failure) is not
    an unpushed pin: the message carries git's own words and does not send the operator to re-pin a correct lock."""
    src = tmp_path / "src"
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "f.txt").write_text("a\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(src)]
    subprocess.run([*git, "add", "f.txt"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "a"], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    unreachable = tmp_path / "no-such-repository.git"
    with pytest.raises(oso_bundle.BuildError) as raised:
        oso_bundle.git_export(str(unreachable), commit, tmp_path / "out", tmp_path / "cache")
    message = str(raised.value)
    assert commit in message and str(unreachable) in message
    assert "pushed" not in message and "re-pin" not in message
    assert "git:" in message and "no message" not in message  # git's reason is quoted
    # the wording follows what git reports, whatever the server
    for said in ("fatal: remote error: upload-pack: not our ref " + commit,
                 "fatal: couldn't find remote ref " + commit,
                 "error: Server does not allow request for unadvertised object " + commit):
        assert "pushed" in oso_bundle.unfetchable_commit("https://example.invalid/r.git", commit, said)
    for said in ("fatal: unable to access 'https://example.invalid/r.git/': Could not resolve host: example.invalid",
                 "fatal: unable to access 'https://example.invalid/r.git/': The requested URL returned error: 429",
                 "fatal: Authentication failed for 'https://example.invalid/r.git/'", ""):
        assert "pushed" not in oso_bundle.unfetchable_commit("https://example.invalid/r.git", commit, said)


@pytest.mark.parametrize("repo", ["C:\\Users\\someone\\AppData\\Local\\Temp\\pytest-0\\test_x0\\remote.git",
                                  "e:\\work\\remote.git\\", "C:/work/remote.git", "/home/someone/work/remote.git/",
                                  "https://example.invalid/org/remote.git"])
def test_the_mirror_of_a_repository_is_named_by_its_last_part_on_any_host(tmp_path, repo):
    """The cache folder of a repository's mirror (git_export) is the last part of its URL or path, a Windows path
    (backslashes) included: it does not repeat the whole local path, which on Windows put a local clone's mirror
    objects past MAX_PATH (git init / fetch: "Filename too long" with Windows Git's default core.longpaths=false)."""
    assert oso_bundle.git_mirror(repo, tmp_path / "cache") == tmp_path / "cache" / "git" / "remote-git"


# ------------------------------------------------------------------------------------------------- the workflow

def workflow_jobs(path: Path) -> dict[str, str]:
    """{job id: its text} of a workflow file (the jobs are the two-space-indented keys under ``jobs:``)."""
    text = path.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([A-Za-z0-9_-]+):[ \t]*$", text)
    return dict(zip(parts[1::2], parts[2::2]))


def step_with(job: str, key: str, value: str) -> dict[str, str]:
    """The ``with:`` inputs of the step of ``job`` that has ``key: value`` among them."""
    for step in re.split(r"(?m)^      - ", job)[1:]:
        found = dict(re.findall(r"(?m)^          ([a-z-]+): (.+)$", step))
        if found.get(key) == value:
            return found
    return {}


def test_the_test_job_installs_and_checks_the_wheels_the_sources_job_builds():
    jobs = workflow_jobs(CI)
    builder = next(j for j, text in jobs.items() if "tools/oso_bundle.py sources" in text)
    tester = next(j for j, text in jobs.items() if "-m pytest" in text)
    out = re.search(r"oso_bundle\.py sources --out (\S+)", jobs[builder]).group(1)
    uploads = [dict(re.findall(r"(?m)^          ([a-z-]+): (.+)$", s))
               for s in re.split(r"(?m)^      - ", jobs[builder])[1:] if "upload-artifact" in s]
    assert len(uploads) == 1 and uploads[0]["path"] == f"{out}/wheels"
    download = step_with(jobs[tester], "name", uploads[0]["name"])
    assert download, "the test job downloads the sources job's wheels"
    assert re.search(rf"(?m)^    needs: \[[^\]]*\b{builder}\b", jobs[tester])
    # the installed wheels and the checked folder are the downloaded ones
    assert f"{download['path']}/*.whl" in jobs[tester]
    assert f'check_tested_packages("{download["path"]}")' in jobs[tester]
    # the check runs before the tests
    assert jobs[tester].index("check_tested_packages") < jobs[tester].index("-m pytest")


def test_a_skipped_or_failed_sources_job_cannot_let_the_test_job_pass():
    """The test job must run when the sources job is skipped (no git build), and must fail, not pass silently or be
    skipped (a skipped required check passes), when a git build exists and the sources job did not succeed."""
    jobs = workflow_jobs(CI)
    builder = next(j for j, text in jobs.items() if "tools/oso_bundle.py sources" in text)
    tester = next(j for j, text in jobs.items() if "-m pytest" in text)
    condition = re.search(r"(?m)^    if: (.+)$", jobs[tester])
    assert condition, "without an if, a skipped sources job would skip the test job"
    # it overrides the implicit success() (which a skipped dependency fails) and does not require the builder
    assert "!cancelled()" in condition.group(1) or "always()" in condition.group(1)
    assert f"needs.{builder}.result" not in condition.group(1)
    steps = re.split(r"(?m)^      - ", jobs[tester])[1:]
    install = next(i for i, step in enumerate(steps) if "pip install" in step and "requirements.txt" in step)
    guards = [step for step in steps[:install]
              if re.search(rf"needs\.{builder}\.result != 'success'", step) and "git_builds" in step]
    assert len(guards) == 1, "a step before the install fails when there are git builds and no built wheels"
    assert re.search(r"(?m)^\s+exit [1-9]", guards[0])
    # every plan output the workflow reads is one the plan emits
    planned = oso_bundle.plan(LOCK, HOSTS)
    for key in re.findall(r"steps\.plan\.outputs\.([a-z_]+)", jobs["plan"]):
        assert key in planned
