"""tools/oso_mains.py (the development check on the current mains): it changes only its own copy, names the commits it
tests, and refuses a bundle that runs other files than those commits hold. The full run needs the network and is run by
hand (docs/install.md)."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import zipfile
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


def test_the_copys_lock_passes_check_lock_also_with_an_engine_outside_the_range(tmp_path):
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
    # the version main states is release metadata: the copy's range follows it, and the lock's own does not
    assert packages(problems(**{"os-optics": "99.3.0"})) == []
    moved = moved_lock(**{"os-optics": "99.3.0"})
    assert moved["engine_range"] == "os-optics>=99.3,<99.4" and LOCK["engine_range"] != moved["engine_range"]
    # a release refuses what only a development check may leave behind (this lock is itself such a check's copy when
    # oso_mains runs these tests)
    released = copy.deepcopy(LOCK)
    for entry in oso_bundle.git_builds(released).values():
        entry.pop("first_party", None)
    (tmp_path / "hashes.json").write_text("{}", encoding="utf-8")
    released["wheels"]["hashes"] = "hashes.json"
    assert oso_bundle.development_problems(released, tmp_path) == []
    assert any("first_party" in p for p in oso_bundle.development_problems(moved))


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


def change_file(folder: Path, change: str | None) -> None:
    """``change``: "+file" adds one, "-file" removes it, "file" appends a line to it."""
    if not change:
        return
    path = folder / change.lstrip("+-")
    if change[0] == "-":
        path.unlink()
    else:
        path.write_text(("" if change[0] == "+" else path.read_text(encoding="utf-8")) + "X = 2\n", encoding="utf-8")


@needs_git
@pytest.mark.parametrize("change, messages", [
    (None, []),
    ("engine.py", ["differ from the wheel", "differ from the commit"]),
    ("data.json", ["differ from the wheel", "differ from the commit"]),
    ("_version.py", ["differ from the wheel", "differ from the commit"]),  # more than its version line
    ("-engine.py", ["of the wheel built from the commit are missing", "of the commit are missing"]),
    ("-data.json", ["of the wheel built from the commit are missing", "of the commit are missing"]),
    ("_data/index.json", ["differ from the wheel"]),  # generated by the build: not in the commit
    ("-_data/index.json", ["of the wheel built from the commit are missing"]),
    ("+_data/extra.py", ["are not in the wheel"]),
    ("+extra.txt", ["are not in the wheel"]),
])
def test_the_bundle_holds_the_files_of_the_commit(tmp_path, monkeypatch, change, messages):
    """Same version string, other files: only the comparison with the commit and its wheel tells."""
    built, stage, mirrors, wheels = staged_package(tmp_path, monkeypatch)
    change_file(stage / "site" / "os_optics", change)
    # -P and -s keep PYTHONPATH, so this interpreter imports the staged package
    record, problems = oso_mains.package_origins(Path(sys.executable), built, stage, mirrors, wheels)
    assert record["os-optics"]["imported_from"] == "site/os_optics"
    assert len(problems) == len(messages) and all(m in p for m, p in zip(messages, problems, strict=True)), problems


@needs_git
def test_a_wheel_that_is_not_the_commits_is_refused(tmp_path, monkeypatch):
    """The bundle and the wheel agree with each other but not with the commit."""
    built, stage, mirrors, wheels = staged_package(tmp_path, monkeypatch, change="engine.py")
    _, problems = oso_mains.package_origins(Path(sys.executable), built, stage, mirrors, wheels)
    assert len(problems) == 1 and "differ from the commit: engine.py" in problems[0], problems


def staged_package(tmp_path: Path, monkeypatch, change: str | None = None):
    """A commit, the wheel built from it (its local version, a generated file; ``change`` made on the way) and a
    bundle folder with that wheel installed: the arguments of package_origins."""
    source = tmp_path / "clone"
    package = source / "src" / "os_optics"
    package.mkdir(parents=True)
    for name, text in {"__init__.py": "", "engine.py": "X = 1\n", "data.json": "{}\n",
                       "_version.py": '__version__ = "1.0"\n'}.items():
        (package / name).write_text(text, encoding="utf-8", newline="\n")
    run_git(source, "init", "-q")
    run_git(source, "-c", "core.autocrlf=false", "add", ".")
    run_git(source, "commit", "-qm", "one")
    stage = tmp_path / "stage"
    installed = stage / "site" / "os_optics"
    shutil.copytree(package, installed)
    (installed / "_version.py").write_text('__version__ = "1.0+git.x"\n', encoding="utf-8", newline="\n")
    (installed / "_data").mkdir()
    (installed / "_data" / "index.json").write_text("{}\n", encoding="utf-8")
    change_file(installed, change)
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    with zipfile.ZipFile(wheels / "engine.whl", "w") as archive:
        for path in installed.rglob("*"):
            archive.write(path, f"os_optics/{path.relative_to(installed).as_posix()}")
    monkeypatch.setattr(oso_bundle, "clean_env", lambda: {**oso_bundle.os.environ, "PYTHONPATH": str(stage / "site")})
    commit = run_git(source, "rev-parse", "HEAD").strip()
    return ({"os-optics": {"commit": commit, "version": "1.0+git.x", "wheel": "engine.whl"}}, stage,
            {"os-optics": source}, wheels)


def test_a_package_from_elsewhere_is_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere" / "os_optics"
    elsewhere.mkdir(parents=True)
    (elsewhere / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(oso_bundle, "clean_env", lambda: {**oso_bundle.os.environ, "PYTHONPATH": str(elsewhere.parent)})
    _, problems = oso_mains.package_origins(Path(sys.executable), {"os-optics": {}}, tmp_path / "stage", {},
                                             tmp_path)
    assert len(problems) == 1 and "not from the bundle" in problems[0]


@pytest.mark.parametrize("folder", ["inside", "used"])
def test_the_work_folder_is_new_and_outside_the_repository(tmp_path, monkeypatch, folder, capsys):
    monkeypatch.setattr(oso_mains, "Check", None)  # never starts a check in a folder it should refuse
    (tmp_path / "file").write_text("mine", encoding="utf-8")
    work = REPO / "build" / "mains" if folder == "inside" else tmp_path
    with pytest.raises(SystemExit):
        oso_mains.main(["--work", str(work)])
    assert "new or empty folder" in capsys.readouterr().err
    assert (tmp_path / "file").read_text(encoding="utf-8") == "mine"


def run_check(tmp_path: Path, monkeypatch, *args, **steps) -> tuple[int, dict]:
    """main() with every step of the check replaced: ``steps`` names what a step does instead of passing."""
    for name in ("prepare", "build", "origins", "smoke", "tests"):
        def step(self, *_, name=name):
            return steps[name](self) if name in steps else self.note(name, True, 0.0)
        monkeypatch.setattr(oso_mains.Check, name, step)
    code = oso_mains.main(["--work", str(tmp_path / "w"), *args])
    return code, json.loads((tmp_path / "w" / "mains-report.json").read_text(encoding="utf-8"))


def fails(error: Exception):
    def step(_):
        raise error
    return step


def command(code: int, required: bool):
    def step(self):
        self.agent.mkdir(exist_ok=True)
        self.run("command", [sys.executable, "-c", f"print('its output'); raise SystemExit({code})"], required=required)
    return step


def test_a_check_whose_steps_pass_passes_and_names_what_it_skipped(tmp_path, monkeypatch, capsys):
    code, report = run_check(tmp_path, monkeypatch, "--skip", "tests", origins=command(0, True))
    assert (code, report["result"], report["skipped"]) == (0, "PASS", ["tests"])
    assert [s["step"] for s in report["steps"]] == ["prepare", "build", "command", "smoke"]
    assert "PASS (skipped: tests): " in capsys.readouterr().out


@pytest.mark.parametrize("step", ["prepare", "build", "origins", "smoke", "tests"])
@pytest.mark.parametrize("error", [oso_mains.CheckError("it broke"), oso_bundle.BuildError("it broke"), KeyError("it broke")])
def test_an_error_in_any_step_fails_the_check(tmp_path, monkeypatch, step, error):
    code, report = run_check(tmp_path, monkeypatch, **{step: fails(error)})
    assert code == 1 and report["result"] == "FAIL" and "it broke" in report["error"]


@pytest.mark.parametrize("step", ["origins", "smoke", "tests"])
def test_a_failed_command_fails_the_check_and_a_required_one_ends_it(tmp_path, monkeypatch, step):
    code, report = run_check(tmp_path, monkeypatch, **{step: command(3, step == "origins")})
    [failed] = [s for s in report["steps"] if not s["ok"]]
    assert code == 1 and report["result"] == "FAIL" and failed["exit"] == 3 and "its output" in failed["detail"]
    assert ("smoke" in [s["step"] for s in report["steps"]]) == (step == "tests")


@needs_git
def test_main_is_read_from_the_repository_of_the_lock_and_not_from_a_named_clone(tmp_path, monkeypatch):
    """A clone given with --engine-repo is behind: its own main is never what gets tested."""
    urls, stale = {}, tmp_path / "stale"
    for name in oso_mains.COMPONENTS:
        urls[name] = str(tmp_path / name)
        Path(urls[name]).mkdir()
        run_git(Path(urls[name]), "init", "-q", "-b", "main")
        run_git(Path(urls[name]), "commit", "-q", "--allow-empty", "-m", "one")
    run_git(tmp_path, "clone", "-q", urls["os-optics"], str(stale))
    old = run_git(stale, "rev-parse", "HEAD").strip()
    run_git(Path(urls["os-optics"]), "commit", "-q", "--allow-empty", "-m", "two")
    live = run_git(Path(urls["os-optics"]), "rev-parse", "HEAD").strip()
    monkeypatch.setattr(oso_mains, "repositories", lambda lock: urls)

    def resolved(work: str, *args):
        got = {}
        run_check(tmp_path / work, monkeypatch, *args, prepare=lambda self: got.update(self.resolve({})))
        report = json.loads((tmp_path / work / "w" / "mains-report.json").read_text(encoding="utf-8"))
        return got.get("os-optics"), report

    assert resolved("a")[0] == live != old
    commit, report = resolved("b", "--engine-repo", str(stale))
    assert commit is None and report["result"] == "FAIL" and live in report["error"]
    monkeypatch.chdir(tmp_path)  # a relative clone is the caller's, not one beside the cache
    commit, report = resolved("c", "--engine-repo", "stale", "--engine-commit", old)
    assert commit == old and report["commits"]["os-optics"]["from"] == "--commit"

    # a selection made earlier, such as the report of that run, decides every commit; main is not read again
    selection = tmp_path / "c" / "w" / "mains-report.json"
    commit, again = resolved("d", "--sources", str(selection))
    assert commit == old and {n: e["commit"] for n, e in again["commits"].items()} == \
        {n: e["commit"] for n, e in report["commits"].items()}
    document = json.loads(selection.read_text(encoding="utf-8"))
    document["commits"]["os-optics-kit"]["local_edits"] = ["a.py"]
    selection.write_text(json.dumps(document), encoding="utf-8")
    commit, report = resolved("e", "--sources", str(selection))
    assert commit is None and "os-optics-kit was selected with local edits" in report["error"]
    del document["commits"]["os-optics-kit"]
    selection.write_text(json.dumps(document), encoding="utf-8")
    commit, report = resolved("f", "--sources", str(selection))
    assert commit is None and "no commit of os-optics-kit" in report["error"]
    selection.write_text('{"commits": {}}', encoding="utf-8")
    commit, report = resolved("g", "--sources", str(selection))
    assert commit is None and "no commit of os-optics" in report["error"]
