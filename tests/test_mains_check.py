"""tools/oso_mains.py (the development check on the current mains): it changes only its own copy, names the commits it
tests, and refuses a bundle that runs other files than those commits hold. The full run needs the network and is run by
hand (docs/install.md)."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_mains  # noqa: E402

LOCK = oso_bundle.load_lock()
COMMITS = {name: digit * 40 for name, digit in zip(oso_mains.COMPONENTS, "1234", strict=True)}
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def moved_lock(**versions) -> dict:
    current = {name: LOCK["wheels"][name] for name in oso_bundle.TOOLS}
    return oso_mains.mains_lock(LOCK, COMMITS, current | versions, {"name": "@os-optics/plugin", "version": "9.8.7"})


def test_the_copy_builds_every_component_from_its_commit():
    before = copy.deepcopy(LOCK)
    lock = moved_lock()
    assert LOCK == before, "the lock it starts from is not changed"
    assert set(oso_bundle.git_builds(lock)) == set(oso_bundle.TOOLS)
    for name, version in oso_bundle.tool_versions(lock).items():
        assert version == oso_bundle.git_local_version(LOCK["wheels"][name], COMMITS[name])
    assert lock["harness"]["commit"] == COMMITS["os-optics-harness"]
    assert lock["harness"]["plugin"]["tarball"] == "os-optics-plugin-9.8.7.tgz"
    # nothing computed for other inputs survives; the replaced skill stays one the launcher recognises
    pins = [entry["sha256"] for entry in oso_bundle.git_builds(lock).values()]
    pins += [lock["harness"]["plugin_sha256"], lock["harness"]["templates_sha256"], lock["skill"]["history_sha256"]]
    assert pins == [None] * len(pins)
    assert LOCK["skill"]["history_sha256"] in (lock["skill"]["unreleased_history_sha256"]
                                               + lock["skill"]["released_history_sha256"])
    # what the mains must fit is not adjusted to them
    for key in ("product", "release", "platforms", "python", "node", "dsh", "engine_range", "catalog", "identity"):
        assert lock[key] == LOCK[key], key


def test_the_copys_lock_passes_check_lock_and_an_engine_outside_the_range_does_not(tmp_path):
    def problems(**versions) -> list[str]:
        lock = moved_lock(**versions)
        repo = tmp_path / str(len(list(tmp_path.iterdir())))
        for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if (REPO / rel).is_dir() else shutil.copy2)(REPO / rel, repo / rel)
        path = repo / lock["wheels"]["constraints"]
        path.write_text(oso_mains.without_pins(path.read_text(encoding="utf-8"), set(oso_bundle.TOOLS)), "utf-8")
        path = repo / "workspace" / "requirements.txt"
        path.write_text(oso_mains.with_versions(path.read_text(encoding="utf-8"), lock["wheels"]), "utf-8")
        for key, (_, actual) in oso_bundle.repo_file_refresh(lock, repo).items():
            oso_bundle.set_dotted(lock, key, actual)
        (repo / oso_bundle.NOTICES).write_text(oso_bundle.render_notices(lock, repo)[0], encoding="utf-8")
        return oso_bundle.check_lock(lock, repo, strict=False, runtime_wheels=False)

    # platform_problems also reads the hosts file and the launcher of a repository: only the packages matter here
    def packages(found):
        return [p for p in found if any(name in p for name in oso_bundle.TOOLS)]
    assert packages(problems()) == []
    outside = packages(problems(**{"os-optics": "99.0.0"}))
    assert outside and all("engine_range" in p for p in outside)


def test_constraints_and_requirements_follow():
    text = "# os-optics-lens is a comment\nos-optics-lens==0.3.0\nnumpy==2.5.5\n"
    assert oso_mains.without_pins(text, {"os-optics-lens"}) == "# os-optics-lens is a comment\nnumpy==2.5.5\n"
    assert oso_mains.with_versions("os-optics==1.0\nos-optics-kit==1.0  # c\n", {"os-optics": "2.0", "os-optics-kit": "3.0"}) \
        == "os-optics==2.0\nos-optics-kit==3.0  # c\n"
    with pytest.raises(oso_mains.CheckError):
        oso_mains.stated_version('VERSION = "1"\n', "x")


def run_git(folder: Path, *args) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                           "commit.gpgsign=false", *args], cwd=folder, check=True, capture_output=True, text=True).stdout


@needs_git
def test_the_copy_holds_local_edits_and_leaves_the_repository_alone(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(repo, "init", "-q")
    for name in ("kept", "edited", "removed"):
        (repo / name).write_text("committed\n", encoding="utf-8")
    run_git(repo, "add", ".")
    run_git(repo, "commit", "-qm", "one")
    (repo / "edited").write_text("local\n", encoding="utf-8")
    (repo / "removed").unlink()
    (repo / "new file").write_text("local\n", encoding="utf-8")
    status = run_git(repo, "status", "--porcelain")
    monkeypatch.setattr(oso_mains, "REPO", repo)
    record = oso_mains.copy_repository(tmp_path / "copy")
    assert record == {"commit": run_git(repo, "rev-parse", "HEAD").strip(), "local_edits": ["edited", "new file", "removed"]}
    assert {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "copy").iterdir() if p.is_file()} == {
        "kept": "committed\n", "edited": "local\n", "new file": "local\n"}
    assert run_git(repo, "status", "--porcelain") == status


@needs_git
@pytest.mark.parametrize("change, message", [(None, None), ("engine.py", "differ from the commit"),
                                             ("extra.py", "are not in the commit"), ("gone", "are missing")])
def test_the_bundle_runs_the_files_of_the_commit(tmp_path, monkeypatch, change, message):
    """Same version string, other files: only the comparison with the commit tells."""
    source = tmp_path / "clone"
    package = source / "src" / "os_optics"
    package.mkdir(parents=True)
    for name, text in {"__init__.py": "", "engine.py": "X = 1\n", "_version.py": '__version__ = "1.0"\n'}.items():
        (package / name).write_text(text, encoding="utf-8", newline="\n")
    run_git(source, "init", "-q")
    run_git(source, "add", ".")
    run_git(source, "-c", "core.autocrlf=false", "commit", "-qm", "one")
    commit = run_git(source, "rev-parse", "HEAD").strip()
    stage = tmp_path / "stage"
    installed = stage / "site" / "os_optics"
    shutil.copytree(package, installed)
    (installed / "_version.py").write_text('__version__ = "1.0+git.x"\n', encoding="utf-8")
    if change == "gone":
        (installed / "engine.py").unlink()
    elif change:
        (installed / change).write_text("X = 2\n", encoding="utf-8")
    monkeypatch.setattr(oso_bundle, "clean_env", lambda: {**oso_bundle.os.environ, "PYTHONPATH": str(stage / "site")})
    built = {"os-optics": {"commit": commit, "version": "1.0+git.x"}}
    # -P and -s keep PYTHONPATH, so this interpreter imports the staged package
    record, problems = oso_mains.package_origins(Path(sys.executable), built, stage, {"os-optics": source})
    assert record["os-optics"]["imported_from"] == "site/os_optics"
    assert (problems == []) if message is None else (len(problems) == 1 and message in problems[0]), problems


def test_a_package_from_elsewhere_is_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere" / "os_optics"
    elsewhere.mkdir(parents=True)
    (elsewhere / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(oso_bundle, "clean_env", lambda: {**oso_bundle.os.environ, "PYTHONPATH": str(elsewhere.parent)})
    _, problems = oso_mains.package_origins(Path(sys.executable), {"os-optics": {}}, tmp_path / "stage", {})
    assert len(problems) == 1 and "not from the bundle" in problems[0]


@pytest.mark.parametrize("folder", ["inside", "used"])
def test_the_work_folder_is_new_and_outside_the_repository(tmp_path, folder, capsys):
    (tmp_path / "file").write_text("mine", encoding="utf-8")
    work = REPO / "build" / "mains" if folder == "inside" else tmp_path
    with pytest.raises(SystemExit):
        oso_mains.main(["--work", str(work)])
    assert "new or empty folder" in capsys.readouterr().err
    assert (tmp_path / "file").read_text(encoding="utf-8") == "mine"


def test_a_failed_step_fails_the_check(tmp_path, monkeypatch):
    def prepare(self):
        self.note("resolve", True, 0.0)
        raise oso_mains.CheckError("sources failed")
    monkeypatch.setattr(oso_mains.Check, "prepare", prepare)
    assert oso_mains.main(["--work", str(tmp_path / "w")]) == 1
    report = json.loads((tmp_path / "w" / "mains-report.json").read_text(encoding="utf-8"))
    assert report["result"] == "FAIL" and report["error"] == "sources failed"
