"""The release model (os-optics-agent, 2026-12-15): versions.lock.json says what can be built (platforms) and what a
release ships (release.portable, release.desktop); the plan derives the CI matrices from it; the draft is exactly the
selection; docs and notices follow the lock. Every expectation is derived from the lock or from a consistent change
of it, never from a literal of today's versions or targets."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402
import oso_smoke  # noqa: E402

LOCK = oso_bundle.load_lock()
HOSTS = oso_bundle.load_hosts()
#: A version no release will ever have: every pin moved to it together must still pass.
MOVED = "9.9.9-rc.1"


def released(lock: dict) -> dict:
    """The lock of a release commit: its own official skill marked released (lock-refresh --mark-released), which a
    tag check and the draft require."""
    lock = copy.deepcopy(lock)
    oso_bundle.add_released_skill(lock, lock["skill"]["history_sha256"])
    return lock


#: The committed lock as its release commit would have it.
RELEASED = released(LOCK)


def copy_repo(tmp_path: Path) -> Path:
    """The repository files the lock names, the notices, the documents with generated blocks."""
    repo = tmp_path / "repo"
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES, *oso_bundle.DOC_FILES,
                oso_bundle.HOSTS_FILE.relative_to(REPO).as_posix()):
        src, dest = REPO / rel, repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
    return repo


def write_json(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def repin(lock: dict, repo: Path) -> dict:
    """lock-refresh --repo-files: the SHA-256 pins of the edited repository files."""
    for key, (_, actual) in oso_bundle.repo_file_refresh(lock, repo).items():
        oso_bundle.set_dotted(lock, key, actual)
    return lock


def move_versions(lock: dict, repo: Path, *, dsh: str | None = None, node: str | None = None,
                  python: str | None = None, product: str | None = None) -> dict:
    """Move pinned versions the way a re-pin does: every place that states the version moves together, then
    `notices --write` and `lock-refresh --repo-files --write`."""
    lock = copy.deepcopy(lock)
    if dsh:
        npm = lock["dsh"]["npm"]
        manifest_path, lockfile_path = repo / lock["dsh"]["manifest"], repo / lock["dsh"]["lockfile"]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["dependencies"][npm] = dsh
        write_json(manifest_path, manifest)
        lockfile = json.loads(lockfile_path.read_text(encoding="utf-8"))
        lockfile["packages"][""]["dependencies"][npm] = dsh
        lockfile["packages"][f"node_modules/{npm}"]["version"] = dsh
        write_json(lockfile_path, lockfile)
        overlay_path = repo / lock["identity"]["overlay"]
        overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
        overlay["dsh_version"] = dsh
        write_json(overlay_path, overlay)
        lock["dsh"]["version"] = dsh
    if node:
        old = lock["node"]["version"]
        lock["node"]["archives"] = {t: a.replace(f"node-v{old}-", f"node-v{node}-") for t, a in lock["node"]["archives"].items()}
        lock["node"]["version"] = node
    if python:
        hashes_path = repo / lock["wheels"]["hashes"]
        hashes = json.loads(hashes_path.read_text(encoding="utf-8"))
        hashes["python"] = python
        write_json(hashes_path, hashes)
        lock["python"]["version"] = python
    if product:
        lock["product"]["version"] = product
    write_notices(lock, repo)
    return repin(lock, repo)


def write_notices(lock: dict, repo: Path) -> None:
    """notices --write: the notices follow the lock, the constraints and the app lockfile."""
    rendered, problems = oso_bundle.render_notices(lock, repo)
    assert problems == [], problems
    (repo / oso_bundle.NOTICES).write_text(rendered, encoding="utf-8")


# ------------------------------------------------------------------------------------------------- moving versions

def test_a_consistent_version_change_passes_check_lock(tmp_path):
    """The pins move with the project (owner, 2026-12-15): a runtime, Node.js, Python and product version that all
    places state together is accepted; there is no rule that the runtime is a Node 24 or a Python 3.12 release."""
    repo = copy_repo(tmp_path)
    assert oso_bundle.check_lock(RELEASED, repo, strict=True) == []
    major = int(LOCK["node"]["version"].split(".")[0])
    py_minor = int(LOCK["python"]["version"].split(".")[1])
    lock = move_versions(RELEASED, repo, dsh=MOVED, node=f"{major + 2}.1.0", python=f"3.{py_minor + 1}.9",
                         product=MOVED)
    assert oso_bundle.check_lock(lock, repo, strict=True, version=f"v{MOVED}") == []


@pytest.mark.parametrize("break_it, message", [
    # the app manifest asks for another runtime than the lock pins (its SHA-256 re-pinned: only the content is wrong)
    (lambda lock, repo: _edit_json(repo / lock["dsh"]["manifest"],
                                   lambda d: d["dependencies"].__setitem__(lock["dsh"]["npm"], "9.9.8")),
     "does not depend on"),
    # the npm lockfile resolves another runtime
    (lambda lock, repo: _edit_json(repo / lock["dsh"]["lockfile"],
                                   lambda d: d["packages"][f"node_modules/{lock['dsh']['npm']}"].__setitem__("version", "9.9.8")),
     "resolves"),
    # the identity overlay was written for another runtime
    (lambda lock, repo: _edit_json(repo / lock["identity"]["overlay"], lambda d: d.__setitem__("dsh_version", "9.9.8")),
     "is for dsh 9.9.8"),
    # the wheels were chosen for another Python
    (lambda lock, repo: _edit_json(repo / lock["wheels"]["hashes"], lambda d: d.__setitem__("python", "3.0.0")),
     "the wheels were chosen for Python 3.0.0"),
    # the shipped notices still name the old runtime
    (lambda lock, repo: (repo / oso_bundle.NOTICES).write_text(
        (repo / oso_bundle.NOTICES).read_text(encoding="utf-8").replace(f"` {MOVED}", "` 9.9.8"), encoding="utf-8"),
     "the npm-runtime block differs"),
])
def test_each_mismatch_of_a_moved_version_fails(tmp_path, break_it, message):
    repo = copy_repo(tmp_path)
    lock = move_versions(LOCK, repo, dsh=MOVED, python="3.99.1")
    break_it(lock, repo)
    lock = repin(lock, repo)
    found = oso_bundle.check_lock(lock, repo, strict=False)
    assert any(message in p for p in found), found


def _edit_json(path: Path, change) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    write_json(path, doc)


def test_an_edited_file_without_its_new_hash_fails(tmp_path):
    repo = copy_repo(tmp_path)
    lock = move_versions(LOCK, repo, dsh=MOVED)
    manifest = repo / lock["dsh"]["manifest"]
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert any("dsh.manifest_sha256" in p for p in oso_bundle.check_lock(lock, repo, strict=False))


@pytest.mark.parametrize("installed_offset", ["", ".other"])
def test_the_build_compares_the_installed_runtime_with_the_lock(tmp_path, monkeypatch, installed_offset):
    """dsh --version of the installed app is the lock's (whatever that version is)."""
    lock = copy.deepcopy(LOCK)
    lock["dsh"]["version"] = MOVED

    class FakeRuntimes:
        node = Path("node")

        def npm(self, args, cwd, env=None, capture=False):
            if args[0] == "ci":  # what the build checks of the install: the launcher's npm packages
                for name in oso_bundle.LAUNCHER_NPM_PACKAGES:
                    (Path(cwd) / "node_modules" / name).mkdir(parents=True)
                    (Path(cwd) / "node_modules" / name / "package.json").write_text("{}", encoding="utf-8")

        def node_env(self, extra=None):
            return {}

    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.work, builder.lock, builder.computed = tmp_path / "stage", tmp_path, lock, {}
    builder.stage.mkdir()
    builder.runtimes = FakeRuntimes()
    monkeypatch.setattr(oso_bundle, "run", lambda *a, **k: types.SimpleNamespace(stdout=MOVED + installed_offset))
    monkeypatch.setattr(builder, "identity_overlay", lambda app: None, raising=False)
    if installed_offset:
        with pytest.raises(oso_bundle.BuildError, match="dsh --version"):
            builder.node_app()
    else:
        builder.node_app()


def published_wheel(lock: dict, name: str) -> dict:
    """The lock as it would be with ``name`` switched back to its published wheel (builds.<name> deleted)."""
    lock = copy.deepcopy(lock)
    (lock.get("builds") or {}).pop(name, None)
    return lock


SMOKE_LOCKS = {"as-committed": LOCK, "published-engine": published_wheel(LOCK, "os-optics")}


@pytest.mark.parametrize("which", sorted(SMOKE_LOCKS))
@pytest.mark.parametrize("wrong", [None, "python", "node", "dsh", "os-optics-lens", "os-optics", "os-optics-kit",
                                   "bin/os-optics", "published"])
def test_the_smoke_compares_installed_versions_with_the_bundles_lock(tmp_path, wrong, which):
    """The smoke test's versions check passes for any consistent set of versions and fails on each mismatch: the
    installed os-optics and os-optics-kit are compared with the lock's whole version (a git build's local version),
    so the published wheel installed in place of a git build (``published``: same release, no local part) fails."""
    lock = copy.deepcopy(SMOKE_LOCKS[which])
    lock["dsh"]["version"], lock["node"]["version"], lock["python"]["version"] = MOVED, "99.0.0", "3.99.1"
    versions = oso_smoke.tool_versions(lock)
    assert versions == oso_bundle.tool_versions(lock)  # the smoke reads the lock as the build does
    installed = {**versions, "python": lock["python"]["version"], "node": f"v{lock['node']['version']}",
                 "dsh": lock["dsh"]["version"]}
    bin_versions = dict(versions)
    if wrong == "published":
        built = oso_bundle.git_builds(lock)
        if not built:
            pytest.skip("this lock builds nothing from git")
        for name in built:  # the published wheel of the same release: the version without its local part
            installed[name] = bin_versions[name] = lock["wheels"][name]
    elif wrong and wrong.startswith("bin/"):
        bin_versions[wrong[4:]] += "1"  # 0.17.0+git.x1 or 0.17.01: a longer version, not the lock's
    elif wrong:
        installed[wrong] += ".0"
        if wrong in bin_versions:
            bin_versions[wrong] = installed[wrong]

    def run(argv, *, env=None, cwd=None, timeout=600, offline=False):
        text = " ".join(str(a) for a in argv)
        tool = str(argv[0]).removesuffix(".cmd")  # Windows: the .cmd beside the .exe too
        if text.endswith("--version") and tool in ("os-optics", "os-optics-kit"):
            out = f"{tool} {bin_versions[tool]}"
        elif "importlib.metadata" in text:
            out = json.dumps({n: installed[n] for n in ("os-optics", "os-optics-kit", "os-optics-lens")})
        elif "python_version" in text:
            out = installed["python"]
        elif argv[-1] == "-v":
            out = installed["node"]
        else:
            out = installed["dsh"]
        return types.SimpleNamespace(stdout=out + "\n", stderr="", returncode=0)

    smoke = object.__new__(oso_smoke.Smoke)
    smoke.lock, smoke.results, smoke.scratch = lock, [], tmp_path
    smoke.python, smoke.node, smoke.dsh = "python", "node", "bin.js"
    smoke.run, smoke.bin, smoke.env = run, (lambda name: [name]), (lambda extra=None: {})
    smoke.check_versions()
    [result] = smoke.results
    assert result["status"] == ("FAIL" if wrong else "PASS"), result
    if wrong == "published":
        assert set(oso_bundle.git_builds(lock)) <= set(result["detail"])
    elif wrong:
        assert wrong in result["detail"]
        assert {name.removesuffix(".cmd") for name in result["detail"]} <= {wrong, f"bin/{wrong}"}


def test_the_build_compares_the_installed_engine_assets_with_its_wheel(tmp_path):
    """build-info.json's engine_viewer_assets: the installed Viewer files are the engine wheel's, byte for byte (the
    theme-capable viewer.js of a git build cannot be shadowed by another engine's)."""
    prefix = oso_bundle.ENGINE_ASSETS
    files = {"viewer.js": b"themeSupport", "viewer.css": b"a{}"}
    wheel = tmp_path / "os_optics-1+git.a-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        for name, data in files.items():
            zf.writestr(prefix + name, data)
        zf.writestr("os_optics/other.py", b"")
    site = tmp_path / "site"
    (site / prefix).mkdir(parents=True)
    for name, data in files.items():
        (site / prefix / name).write_bytes(data)
    assert oso_bundle.engine_asset_problems(wheel, site) == []
    (site / prefix / "viewer.js").write_bytes(b"old viewer")
    (site / prefix / "stray.js").write_bytes(b"")
    (site / prefix / "viewer.css").unlink()
    found = oso_bundle.engine_asset_problems(wheel, site)
    assert any("viewer.js differs" in p for p in found) and any("not in" in p and "stray.js" in p for p in found)
    assert any(p.startswith("missing") and "viewer.css" in p for p in found)
    empty = tmp_path / "empty.whl"
    with zipfile.ZipFile(empty, "w") as zf:
        zf.writestr("os_optics/other.py", b"")
    assert oso_bundle.engine_asset_problems(empty, site) == [f"empty.whl has no {prefix}"]


@pytest.mark.parametrize("change", [None, "edited", "missing", "extra", "other-wheel"])
def test_the_smoke_compares_the_installed_engine_assets_with_the_shipped_wheel(tmp_path, change):
    """engine-assets: the Viewer assets the installed engine serves are those of the os-optics wheel in wheels/ (the
    one the lock names: a git build's or the published one), whatever their content."""
    lock = copy.deepcopy(LOCK)
    version = oso_bundle.tool_versions(lock)["os-optics"]
    root = tmp_path / "bundle"
    (root / "wheels").mkdir(parents=True)
    files = {"viewer.js": b"viewer();\n", "viewer.css": b":root{}\n", "vendor/three.js": b"three\n"}
    wheel_version = "0.0.1" if change == "other-wheel" else version
    with zipfile.ZipFile(root / "wheels" / f"os_optics-{wheel_version}-py3-none-any.whl", "w") as zf:
        for rel, data in files.items():
            zf.writestr(oso_smoke.ENGINE_ASSETS + rel, data)
        zf.writestr("os_optics/__init__.py", b"")
    installed = {rel: oso_smoke.hashlib.sha256(data).hexdigest() for rel, data in files.items()}
    if change == "edited":
        installed["viewer.js"] = "0" * 64
    elif change == "missing":
        installed.pop("viewer.css")
    elif change == "extra":
        installed["stale.js"] = "1" * 64

    smoke = object.__new__(oso_smoke.Smoke)
    smoke.lock, smoke.results, smoke.root, smoke.python = lock, [], root, "python"
    smoke.run = lambda argv, **k: types.SimpleNamespace(stdout=json.dumps(installed) + "\n", stderr="", returncode=0)
    smoke.check_engine_assets()
    [result] = smoke.results
    assert result["check"] == "engine-assets"
    assert result["status"] == ("FAIL" if change else "PASS"), result
    if change is None:
        assert result["detail"]["files"] == len(files)
    assert "engine-assets" in oso_smoke.CHECKS


def import_helper_answer(root: Path, header: dict, paths: list[str], change: str | None) -> dict:
    """What the import-helper check's probe prints for the bundle at ``root``, as the launcher's run_import_helper
    answers (its tools are the bundle's own)."""
    route = {"baseUrl": "http://127.0.0.1:9/v1", "models": ["smoke-model"]}
    again = {**route, "models": []} if change == "alias" else route
    headers = {path: header for path in paths}
    if change == "zstd":
        headers[paths[-1]] = None
    tools = [root / "runtime" / "node" / "bin" / "node", root / "app" / "launcher" / "oso_import_helper.cjs",
             root / "app" / "node_modules" / "yaml"]
    return {"tools": [str(tool) for tool in tools],
            "profiles": {"smoke": {"ok": True, "entries": [
                {"id": "llm-pi-ai", "value": {"id": "llm-pi-ai", "config": {"providers": {"smoke": route,
                                                                                         "again": again}}}}]}},
            "headers": headers, "paths": paths}


@pytest.mark.parametrize("change", [None, "helper", "alias", "zstd", "node"])
def test_the_smoke_runs_the_launchers_import_helper_on_the_bundled_node(tmp_path, change):
    """import-helper: the launcher shipped in the bundle resolves its import tools and its helper answers on the bundled
    Node.js; a bundle the launcher finds no helper (or yaml, or Node.js) in, an unresolved alias or an unread zstd
    Session header fails the smoke."""
    root = tmp_path / "bundle"
    (root / "app" / "node_modules" / "yaml").mkdir(parents=True)
    (root / "app" / "node_modules" / "yaml" / "package.json").write_text('{"version": "2.9.1"}', encoding="utf-8")
    smoke = object.__new__(oso_smoke.Smoke)
    smoke.results, smoke.root, smoke.scratch, smoke.python, smoke.node = [], root, tmp_path / "s", "python", "node"
    smoke.scratch.mkdir()
    calls = []

    def run(argv, **k):
        calls.append(argv)
        if argv[0] == "node":
            return types.SimpleNamespace(stdout="", stderr="no zstd", returncode=1 if change == "node" else 0)
        if change == "helper":
            return types.SimpleNamespace(stdout=json.dumps({"missing": ["helper"]}) + "\n", stderr="", returncode=0)
        work = Path(argv[argv.index("-c") + 3])
        header = json.loads((work / "plain.jsonl").read_text(encoding="utf-8"))
        paths = [str(work / "plain.jsonl"), str(work / "packed.jsonl.zst")]
        answer = import_helper_answer(root, header, paths, change)
        return types.SimpleNamespace(stdout=json.dumps(answer) + "\n", stderr="", returncode=0)

    smoke.run = run
    smoke.check_import_helper()
    [result] = smoke.results
    assert result["check"] == "import-helper"
    assert result["status"] == ("FAIL" if change else "PASS"), result
    if not change:
        assert result["detail"]["helper"] == "app/launcher/oso_import_helper.cjs"
    if change == "helper":
        assert "helper" in result["detail"]
    if change != "node":
        probe = calls[-1]
        assert probe[0] == "python" and Path(probe[probe.index("-c") + 2]) == root  # the bundle's own launcher
    assert oso_smoke.CHECKS.index("import-helper") < oso_smoke.CHECKS.index("launch")


PAYLOAD = os.environ.get("OSO_TEST_PAYLOAD")


@pytest.mark.skipif(not PAYLOAD, reason="OSO_TEST_PAYLOAD names no unpacked OS Optics bundle")
@pytest.mark.parametrize("helper", [True, False])
def test_the_import_helper_smoke_on_a_real_payload(tmp_path, helper):
    """The import-helper check on a real bundle (its Python, Node.js, yaml and launcher): PASS; the same bundle without
    app/launcher/oso_import_helper.cjs: FAIL naming the helper."""
    payload = Path(PAYLOAD)
    if not (payload / "app" / "launcher" / "oso_launcher.py").is_file():
        pytest.skip("OSO_TEST_PAYLOAD has no app/launcher/oso_launcher.py")
    root = tmp_path / "OSO payload 光学"
    (root / "app" / "launcher").mkdir(parents=True)
    for rel in ("runtime", "app/node_modules", "app/composition", "versions.lock.json", "build-info.json"):
        os.symlink(payload / rel, root / rel, target_is_directory=(payload / rel).is_dir())
    names = ["oso_launcher.py"] + (["oso_import_helper.cjs"] if helper else [])
    for name in names:  # copies: the launcher finds its helper beside its own resolved path
        shutil.copy2(payload / "app" / "launcher" / name, root / "app" / "launcher" / name)
    smoke = oso_smoke.Smoke(root, "off")
    try:
        smoke.check_import_helper()
    finally:
        shutil.rmtree(smoke.scratch, ignore_errors=True)
    [result] = smoke.results
    assert result["status"] == ("PASS" if helper else "FAIL"), result
    if helper:
        assert result["detail"]["helper"] == "app/launcher/oso_import_helper.cjs"
    else:
        assert "helper" in result["detail"]


# ------------------------------------------------------------------------------------------------- the plan

def example_lock(desktop=("win-x64", "darwin-arm64", "darwin-x64")) -> dict:
    """The owner's direction as a selection: portable archives for every buildable platform, the desktop app for
    Windows and macOS only (Linux desktop deferred), as if the harness's desktop build existed."""
    lock = copy.deepcopy(RELEASED)
    lock["release"]["portable"] = list(oso_bundle.TARGETS)
    for target in desktop:
        lock["platforms"][target]["desktop"]["status"] = "available"
    lock["release"]["desktop"] = list(desktop)
    return lock


def test_the_committed_selection_plans_its_matrices():
    planned = oso_bundle.plan(LOCK, HOSTS)
    portable = LOCK["release"]["portable"]
    assert [e["target"] for e in planned["build"]] == portable
    assert {e["target"] for e in planned["smoke"]} == set(portable)
    assert {e["target"] for e in planned["gui"]} <= set(portable)
    assert [e["target"] for e in planned["desktop"]] == LOCK["release"]["desktop"]
    assert planned["assets"] == [a["file"] for a in oso_bundle.release_artifacts(LOCK)]
    assert planned["ci_python"] == [".".join(LOCK["python"]["version"].split(".")[:2])]
    assert planned["harness_commit"] == LOCK["harness"]["commit"]
    assert LOCK["harness"]["repo"].removesuffix(".git").endswith(planned["harness_repository"])
    py = HOSTS["tools"]["python"].replace(".", "")
    for entry in planned["build"] + planned["smoke"]:
        assert entry["runner"] and "note" not in entry
        assert entry.get("container_python", f"/opt/python/cp{py}-cp{py}/bin") == f"/opt/python/cp{py}-cp{py}/bin"
    for name in {e["name"] for e in planned["smoke"]}:
        assert sum(e["name"] == name for e in planned["smoke"]) == 1  # the smoke artifacts are told apart by name


def test_portable_everywhere_and_desktop_for_windows_and_macos_plans_no_linux_desktop():
    lock = example_lock()
    assert oso_bundle.release_problems(lock) == [] and oso_bundle.platform_problems(lock) == []
    planned = oso_bundle.plan(lock, HOSTS)
    assert [e["target"] for e in planned["build"]] == list(oso_bundle.TARGETS)
    assert [e["target"] for e in planned["desktop"]] == ["win-x64", "darwin-arm64", "darwin-x64"]
    for entry in planned["desktop"]:
        spec = lock["platforms"][entry["target"]]["desktop"]
        assert entry["artifact"] == spec["artifact"].format(version=lock["product"]["version"], target=entry["target"])
        assert entry["runner"] == HOSTS["platforms"][entry["target"]]["desktop"]["runner"]
    kinds = [(a["kind"], a["target"]) for a in oso_bundle.release_artifacts(lock)]
    assert len(kinds) == len(oso_bundle.TARGETS) + 3 and ("desktop", "linux-x64") not in kinds


@pytest.mark.parametrize("change, message", [
    (lambda lock: lock["release"]["desktop"].append("linux-x64"), "desktop build is deferred"),
    (lambda lock: lock["release"]["portable"].remove("darwin-x64"), "without its portable archive"),
])
def test_a_selection_that_cannot_ship_is_refused_by_the_plan(change, message):
    lock = example_lock()
    change(lock)
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.plan(lock, HOSTS)


def test_a_selected_platform_without_a_host_is_refused_and_an_unselected_one_is_not_planned():
    hosts = copy.deepcopy(HOSTS)
    target = LOCK["release"]["portable"][-1]
    del hosts["platforms"][target]
    with pytest.raises(oso_bundle.BuildError, match=f"{target} is selected"):
        oso_bundle.plan(LOCK, hosts)
    lock = copy.deepcopy(LOCK)
    lock["release"]["portable"].remove(target)
    planned = oso_bundle.plan(lock, hosts)
    assert target not in {e["target"] for key in ("build", "smoke", "gui", "desktop") for e in planned[key]}


def test_the_plan_command_writes_workflow_outputs(tmp_path, capsys):
    lock_file = tmp_path / "versions.lock.json"
    lock_file.write_text(json.dumps(example_lock()), encoding="utf-8")
    output = tmp_path / "github-output"
    assert oso_bundle.main(["plan", "--lock", str(lock_file), "--github-output", str(output)]) == 0
    values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert [e["target"] for e in json.loads(values["desktop"])] == ["win-x64", "darwin-arm64", "darwin-x64"]
    assert values["version"] == LOCK["product"]["version"] and json.loads(values["build"])
    assert json.loads(capsys.readouterr().out)["desktop"] == json.loads(values["desktop"])


#: The desktop build interface (spec D3, os-optics-harness desktop/scripts/lib/targets.mjs): the app of a platform is
#: the portable archive's base name with this suffix, by operating system.
DESKTOP_SUFFIX = {"win32": "-setup.exe", "darwin": ".dmg"}


def test_the_desktop_jobs_build_each_selected_app_under_its_interface_name_on_its_own_host():
    lock = example_lock()
    version = lock["product"]["version"]
    planned = oso_bundle.plan(lock, HOSTS)
    assert [e["target"] for e in planned["build"]] == lock["release"]["portable"] == list(oso_bundle.TARGETS)
    assert [e["target"] for e in planned["desktop"]] == lock["release"]["desktop"]
    for entry in planned["desktop"]:
        target = entry["target"]
        os_name = lock["platforms"][target]["os"]
        assert entry["artifact"] == oso_bundle.archive_base(lock, version, target) + DESKTOP_SUFFIX[os_name]
        assert entry == {"target": target, **{k: v for k, v in HOSTS["platforms"][target]["desktop"].items()
                                              if k != "note"}, "artifact": entry["artifact"]}
    # the draft's asset list is the portable archives and exactly these apps
    desktop_assets = [a for a in planned["assets"] if a not in {e["file"] for e in oso_bundle.release_artifacts(lock)
                                                               if e["kind"] == "portable"}]
    assert desktop_assets == [e["artifact"] for e in planned["desktop"]]


def linux_desktop_targets(lock: dict) -> list[str]:
    return [t for t, spec in lock["platforms"].items() if isinstance(spec, dict) and spec.get("os") == "linux"
            and spec.get("status") == "available"]


@pytest.mark.parametrize("flip_status", [False, True], ids=["as-committed", "status-flipped-to-available"])
def test_a_linux_desktop_app_is_never_planned(flip_status):
    """Linux desktop is not a release target (owner, 2026-12-15): selecting it is refused with the lock's reason, and
    even a lock that marks it available finds no desktop host to build it on."""
    targets = linux_desktop_targets(LOCK)
    assert targets
    for target in targets:
        lock = example_lock()
        reason = lock["platforms"][target]["desktop"]["reason"]
        assert lock["platforms"][target]["desktop"]["status"] != "available" and reason
        if flip_status:
            lock["platforms"][target]["desktop"]["status"] = "available"
        lock["release"]["desktop"].append(target)
        with pytest.raises(oso_bundle.BuildError) as raised:
            oso_bundle.plan(lock, HOSTS)
        message = str(raised.value)
        assert f"{target} is selected (release.desktop) and has no desktop runner" in message
        if not flip_status:
            assert f"release.desktop selects {target}, whose desktop build is" in message and reason in message


# ------------------------------------------------------------------------------------------------- the draft release

def fake_dist(tmp_path: Path, lock: dict, lock_file: Path) -> Path:
    """What the draft job downloads: every artifact of the selection with its .sha256 and build record."""
    dist = tmp_path / "dist"
    dist.mkdir(parents=True)
    version = lock["product"]["version"]
    for artifact in oso_bundle.release_artifacts(lock):
        path = dist / artifact["file"]
        path.write_bytes(artifact["file"].encode())
        digest = oso_bundle.sha256_file(path)
        (dist / f"{artifact['file']}.sha256").write_text(f"{digest}  {artifact['file']}\n", encoding="utf-8")
        if artifact["kind"] == "portable":
            name = oso_bundle.archive_base(lock, version, artifact["target"])
            write_json(dist / f"{name}.build-info.json", {
                "name": name, "target": artifact["target"], "release_grade": True, "computed": {},
                "lock_sha256": oso_bundle.sha256_file(lock_file)})
        else:
            write_json(dist / f"{artifact['file']}.desktop-build-info.json",
                       desktop_info(lock, artifact["target"], digest, oso_bundle.sha256_file(lock_file)))
    return dist


#: The Windows profile-name requirement of a fixture record (desktop/product.json windowsProfileNameBudget there).
REQUIRED_PROFILE_NAME = 30


def desktop_info(lock: dict, target: str, digest: str, lock_sha: str, **changes) -> dict:
    """A desktop-build-info.json as os-optics-harness desktop/scripts/build.mjs writes it for a release build of
    ``target``: from a fresh, verified extract of the portable archive of this lock (shape observed on harness
    desktop/ at the dsh-v0.3.0-rc.2 pin)."""
    version = lock["product"]["version"]
    windows = lock["platforms"][target]["os"] == "win32"
    info = {
        "schema": oso_bundle.DESKTOP_INFO_SCHEMA, "schema_version": 1, "product": lock["product"]["name"],
        "version": version, "target": target, "unsigned": True, "interim_payload": False,
        "upstream": {"repository": "https://example.invalid/upstream", "tag": "dsh-vX", "commit": "0" * 40},
        "electron": "0.0.0", "app_id": "example.app",
        "artifact": next(a["file"] for a in oso_bundle.release_artifacts(lock)
                         if a["kind"] == "desktop" and a["target"] == target),
        "sha256": digest,
        "payload": {"name": oso_bundle.archive_base(lock, version, target), "version": version, "target": target,
                    "agent_commit": "1" * 40, "harness_commit": lock["harness"]["commit"], "release_grade": True,
                    "build_info_sha256": "2" * 64, "lock_sha256": lock_sha, "sha256sums_sha256": "3" * 64,
                    "sums_verified": True, "files": 3, "interim": False, "interim_note": None},
        "windows_paths": {"max_path": 259, "payload_deepest": 140, "app_deepest": 170, "binding": "app",
                          "max_profile_name": REQUIRED_PROFILE_NAME + 1, "required_profile_name": REQUIRED_PROFILE_NAME,
                          "fits": True} if windows else None,
        "patches": [],
    }
    for dotted, value in changes.items():
        oso_bundle.set_dotted(info, dotted, value)
    return info


def lock_file_of(tmp_path: Path, lock: dict) -> Path:
    path = tmp_path / "versions.lock.json"
    path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("lock", [RELEASED, example_lock()], ids=["committed", "with-desktop"])
def test_the_draft_is_exactly_the_selection_with_sums_over_every_asset(tmp_path, lock):
    lock_file = lock_file_of(tmp_path, lock)
    dist = fake_dist(tmp_path, lock, lock_file)
    tag = f"v{lock['product']['version']}"
    assets = oso_bundle.release_assets(lock, dist, tag, lock_file)
    names = {p.name for p in assets}
    files = [a["file"] for a in oso_bundle.release_artifacts(lock)]
    assert names == {*files, *(f"{f}.sha256" for f in files), "versions.lock.json", "release-manifest.json",
                     "SHA256SUMS"}
    sums = dict(reversed(line.split("  ")) for line in (dist / "SHA256SUMS").read_text(encoding="utf-8").splitlines())
    assert set(sums) == names - {"SHA256SUMS"}
    assert all(sums[n] == oso_bundle.sha256_file(dist / n) for n in sums)
    manifest = json.loads((dist / "release-manifest.json").read_text(encoding="utf-8"))
    assert [a["filename"] for a in manifest["artifacts"]] == files
    assert manifest["components"]["dsh"] == lock["dsh"]["version"] and manifest["tag"] == tag
    assert manifest["selection"] == {kind: lock["release"][kind] for kind in oso_bundle.RELEASE_KINDS}
    # a rerun on the same folder finds the files it wrote and accepts them
    assert {p.name for p in oso_bundle.release_assets(lock, dist, tag, lock_file)} == names


@pytest.mark.parametrize("lock", [RELEASED, example_lock()], ids=["committed", "with-desktop"])
def test_dropping_any_selected_artifact_fails_the_draft(tmp_path, lock):
    lock_file = lock_file_of(tmp_path, lock)
    for index, artifact in enumerate(oso_bundle.release_artifacts(lock)):
        dist = fake_dist(tmp_path / str(index), lock, lock_file)
        (dist / artifact["file"]).unlink()
        with pytest.raises(oso_bundle.BuildError, match=f"missing {artifact['kind']} {artifact['target']}"):
            oso_bundle.release_assets(lock, dist, f"v{lock['product']['version']}", lock_file)


@pytest.mark.parametrize("spoil, message", [
    (lambda dist, lock, a: (dist / "OSO-0.0.1-dev-linux-x64.tar.gz").write_bytes(b"x"), "does not name"),
    (lambda dist, lock, a: (dist / f"{a['file']}.sha256").write_text(f"{'0' * 64}  {a['file']}\n"), "does not match"),
    (lambda dist, lock, a: (dist / f"{a['file']}.sha256").unlink(), "does not match"),
    (lambda dist, lock, a: _edit_json(dist / f"{oso_bundle.archive_base(lock, lock['product']['version'], a['target'])}"
                                             ".build-info.json", lambda d: d.__setitem__("lock_sha256", "0" * 64)),
     "from this versions.lock.json"),
    (lambda dist, lock, a: _edit_json(dist / f"{oso_bundle.archive_base(lock, lock['product']['version'], a['target'])}"
                                             ".build-info.json", lambda d: d.__setitem__("release_grade", False)),
     "is not a release build"),
])
def test_a_stray_or_unverifiable_artifact_fails_the_draft(tmp_path, spoil, message):
    lock_file = lock_file_of(tmp_path, RELEASED)
    dist = fake_dist(tmp_path, RELEASED, lock_file)
    spoil(dist, RELEASED, oso_bundle.release_artifacts(RELEASED)[0])
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.release_assets(RELEASED, dist, f"v{RELEASED['product']['version']}", lock_file)


def test_the_draft_refuses_another_tag(tmp_path):
    lock_file = lock_file_of(tmp_path, RELEASED)
    with pytest.raises(oso_bundle.BuildError, match="is not product.version"):
        oso_bundle.release_assets(RELEASED, fake_dist(tmp_path, RELEASED, lock_file), "v0.0.0-other", lock_file)


def test_the_draft_refuses_a_lock_whose_skill_is_not_marked_released(tmp_path):
    """A repin pins the candidate's skill without claiming a release (owner, 2026-12-16): the tag's draft, which is
    that release, needs the release commit to have marked it (lock-refresh --mark-released)."""
    lock = copy.deepcopy(RELEASED)
    lock["skill"]["released_history_sha256"].remove(lock["skill"]["history_sha256"])
    lock_file = lock_file_of(tmp_path, lock)
    with pytest.raises(oso_bundle.BuildError, match="ships the skill"):
        oso_bundle.release_assets(lock, fake_dist(tmp_path, lock, lock_file), f"v{lock['product']['version']}",
                                  lock_file)


def desktop_build_out(tmp_path: Path, lock: dict, target: str, lock_file: Path, **changes) -> Path:
    """build.mjs --out: the app and its desktop-build-info.json."""
    out = tmp_path / "out"
    out.mkdir(parents=True)
    expected = next(a["file"] for a in oso_bundle.release_artifacts(lock)
                    if a["kind"] == "desktop" and a["target"] == target)
    (out / expected).write_bytes(f"app {target}".encode())
    info = desktop_info(lock, target, oso_bundle.sha256_file(out / expected), oso_bundle.sha256_file(lock_file),
                        **changes)
    write_json(out / "desktop-build-info.json", info)
    return out


@pytest.mark.parametrize("target", example_lock()["release"]["desktop"])
def test_a_desktop_build_of_a_fresh_verified_payload_is_recorded(tmp_path, target):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    out = desktop_build_out(tmp_path, lock, target, lock_file)
    app = oso_bundle.desktop_record(lock, target, out, tmp_path / "dest", lock_file)
    info = json.loads((out / "desktop-build-info.json").read_text(encoding="utf-8"))
    assert app.name == info["artifact"]
    assert sorted(p.name for p in app.parent.iterdir()) == sorted(
        [app.name, f"{app.name}.sha256", f"{app.name}.desktop-build-info.json"])
    assert (app.parent / f"{app.name}.sha256").read_text(encoding="utf-8") == f"{info['sha256']}  {app.name}\n"
    summary = oso_bundle.desktop_summary(info)
    assert app.name in summary and info["payload"]["name"] in summary
    windows = lock["platforms"][target]["os"] == "win32"
    assert (f"up to {REQUIRED_PROFILE_NAME + 1} characters" in summary) == windows


WINDOWS_DESKTOP = next(t for t in example_lock()["release"]["desktop"] if LOCK["platforms"][t]["os"] == "win32")
MAC_DESKTOP = next(t for t in example_lock()["release"]["desktop"] if LOCK["platforms"][t]["os"] == "darwin")


@pytest.mark.parametrize("target, changes, message", [
    (MAC_DESKTOP, {"interim_payload": True}, "interim payload"),
    (MAC_DESKTOP, {"payload.interim": True}, "interim payload"),
    (MAC_DESKTOP, {"interim_payload": None}, "interim payload"),
    (MAC_DESKTOP, {"payload.version": MOVED}, "its payload is"),
    (MAC_DESKTOP, {"payload.target": WINDOWS_DESKTOP}, "its payload is"),
    (MAC_DESKTOP, {"version": MOVED}, "the record is for"),
    (MAC_DESKTOP, {"payload.sums_verified": False}, "SHA256SUMS"),
    (MAC_DESKTOP, {"payload.lock_sha256": "0" * 64}, "another versions.lock.json"),
    (MAC_DESKTOP, {"artifact": "OSO-other.dmg"}, "the lock expects"),
    (WINDOWS_DESKTOP, {"windows_paths.fits": False}, "path budget"),
    (WINDOWS_DESKTOP, {"windows_paths.max_profile_name": REQUIRED_PROFILE_NAME - 1}, "path budget"),
    (WINDOWS_DESKTOP, {"windows_paths": None}, "path budget"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_a_desktop_build_that_is_not_releasable_is_refused(tmp_path, target, changes, message):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    out = desktop_build_out(tmp_path, lock, target, lock_file, **changes)
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.desktop_record(lock, target, out, tmp_path / "dest", lock_file)
    assert not (tmp_path / "dest").exists()


def test_the_desktop_record_must_name_the_expected_app(tmp_path):
    lock = example_lock()
    target = lock["release"]["desktop"][0]
    lock_file = lock_file_of(tmp_path, lock)
    out = desktop_build_out(tmp_path, lock, target, lock_file)
    info = json.loads((out / "desktop-build-info.json").read_text(encoding="utf-8"))
    write_json(out / "desktop-build-info.json", {**info, "sha256": "0" * 64})
    with pytest.raises(oso_bundle.BuildError, match="differs from the SHA-256"):
        oso_bundle.desktop_record(lock, target, out, tmp_path / "dest3", lock_file)
    with pytest.raises(oso_bundle.BuildError, match="not in release.desktop"):
        oso_bundle.desktop_record({**LOCK, "release": {**LOCK["release"], "desktop": []}}, target, out,
                                  tmp_path / "dest4", lock_file)
    (out / "desktop-build-info.json").unlink()
    with pytest.raises(oso_bundle.BuildError, match="wrote no record"):
        oso_bundle.desktop_record(lock, target, out, tmp_path / "dest5", lock_file)


def test_the_desktop_record_command_writes_the_summary(tmp_path, capsys):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    out = desktop_build_out(tmp_path, lock, WINDOWS_DESKTOP, lock_file)
    summary = tmp_path / "summary.md"
    argv = ["desktop-record", "--lock", str(lock_file), "--target", WINDOWS_DESKTOP, "--build-out", str(out),
            "--dest", str(tmp_path / "dest"), "--summary", str(summary)]
    assert oso_bundle.main(argv) == 0
    info = json.loads((out / "desktop-build-info.json").read_text(encoding="utf-8"))
    assert capsys.readouterr().out.strip().endswith(info["artifact"])
    assert summary.read_text(encoding="utf-8") == oso_bundle.desktop_summary(info)


# the draft with desktop apps: the set is the selection, each app is a releasable build

DESKTOP_SPOILS = {
    # an app of a platform the selection does not name (Linux desktop is a harness smoke build only)
    "extra-linux-app": lambda dist, lock: (dist / (oso_bundle.archive_base(lock, lock["product"]["version"],
                                                                          linux_desktop_targets(lock)[0]) + ".AppImage")
                                           ).write_bytes(b"x"),
    # an interim build of a selected platform, under build.mjs's interim name
    "extra-interim-app": lambda dist, lock: (
        dist / (oso_bundle.archive_base(lock, lock["product"]["version"], WINDOWS_DESKTOP)
                + f"-interim{DESKTOP_SUFFIX['win32']}")).write_bytes(b"x"),
}


@pytest.mark.parametrize("spoil", sorted(DESKTOP_SPOILS))
def test_an_extra_desktop_app_fails_the_draft(tmp_path, spoil):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    dist = fake_dist(tmp_path, lock, lock_file)
    DESKTOP_SPOILS[spoil](dist, lock)
    with pytest.raises(oso_bundle.BuildError, match="does not name"):
        oso_bundle.release_assets(lock, dist, f"v{lock['product']['version']}", lock_file)


@pytest.mark.parametrize("target, changes, message", [
    (MAC_DESKTOP, {"interim_payload": True}, "interim payload"),
    (MAC_DESKTOP, {"payload.sums_verified": False}, "SHA256SUMS"),
    (MAC_DESKTOP, {"payload.release_grade": False}, "not a release build"),
    (MAC_DESKTOP, {"payload.lock_sha256": "0" * 64}, "another versions.lock.json"),
    (MAC_DESKTOP, {"sha256": "0" * 64}, "another SHA-256"),
    (WINDOWS_DESKTOP, {"windows_paths.fits": False}, "path budget"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_a_desktop_app_that_is_not_releasable_fails_the_draft(tmp_path, target, changes, message):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    dist = fake_dist(tmp_path, lock, lock_file)
    file = next(a["file"] for a in oso_bundle.release_artifacts(lock)
                if a["kind"] == "desktop" and a["target"] == target)
    record = dist / f"{file}.desktop-build-info.json"
    info = json.loads(record.read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        oso_bundle.set_dotted(info, dotted, value)
    write_json(record, info)
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.release_assets(lock, dist, f"v{lock['product']['version']}", lock_file)


def test_the_draft_records_the_desktop_builds_in_its_manifest_and_notes(tmp_path):
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    dist = fake_dist(tmp_path, lock, lock_file)
    tag = f"v{lock['product']['version']}"
    oso_bundle.release_assets(lock, dist, tag, lock_file)
    manifest = json.loads((dist / "release-manifest.json").read_text(encoding="utf-8"))
    desktop = {a["target"]: a for a in manifest["artifacts"] if a["kind"] == "desktop"}
    assert list(desktop) == lock["release"]["desktop"]
    for target, entry in desktop.items():
        build = entry["desktop_build"]
        assert build["artifact"] == entry["filename"] and build["sha256"] == entry["sha256"]
        assert build["payload"]["target"] == target and build["payload"]["interim"] is False
        windows = lock["platforms"][target]["os"] == "win32"
        expected_limit = REQUIRED_PROFILE_NAME + 1 if windows else None
        assert (build["windows_paths"] or {}).get("max_profile_name") == expected_limit
    assert all("desktop_build" not in a for a in manifest["artifacts"] if a["kind"] == "portable")
    # the release command's notes read each kind's own record (a desktop record has no Python packages)
    notes = tmp_path / "notes.md"
    assert oso_bundle.main(["release", "--lock", str(lock_file), "--dist", str(dist), "--tag", tag,
                            "--notes", str(notes)]) == 0
    text = notes.read_text(encoding="utf-8")
    assert "## Desktop apps" in text and all(entry["filename"] in text for entry in desktop.values())
    assert f"up to {REQUIRED_PROFILE_NAME + 1} characters ({REQUIRED_PROFILE_NAME} required)" in text


def test_unpack_gives_the_bundle_folder(tmp_path):
    root = tmp_path / "OSO-x"
    (root / "runtime" / "node" / "bin").mkdir(parents=True)
    (root / "runtime" / "node" / "bin" / "node").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "runtime" / "node" / "bin" / "node").chmod(0o755)
    oso_bundle.write_tar_gz(root, tmp_path / "a.tar.gz", 1_700_000_000)
    oso_bundle.write_zip(root, tmp_path / "a.zip", 1_700_000_000)
    for name in ("a.tar.gz", "a.zip"):
        bundle = oso_bundle.unpack(tmp_path / name, tmp_path / f"out-{name}")
        assert bundle.name == "OSO-x" and (bundle / "runtime" / "node" / "bin" / "node").is_file()


# ------------------------------------------------------------------------------------------------- desktop candidates

WORKFLOW = REPO / ".github" / "workflows" / "distribution.yml"


def test_installed_windows_smoke_is_opt_in_and_uses_the_validated_installer():
    text = WORKFLOW.read_text(encoding="utf-8")
    option = text.split("      desktop_smoke:", 1)[1].split("      desktop_candidates:", 1)[0]
    assert "type: boolean" in option and "default: false" in option
    before, draft = text.split("\n  draft-release:", 1)
    desktop = before.split("\n  desktop:", 1)[1]
    after_validation = desktop.split("python tools/oso_bundle.py desktop-record", 1)[1]
    guard = "github.event_name == 'workflow_dispatch' && inputs.desktop_smoke && matrix.target == 'win-x64'"
    smoke = after_validation.split(f"if: {guard}", 1)[1].split(f"if: always() && {guard}", 1)[0]
    assert "OSO_SETUP: desktop-dist/${{ matrix.artifact }}" in smoke
    assert "node harness/desktop/smoke/run-smoke.mjs --executable" in smoke
    assert "desktop_smoke" not in draft and "desktop-smoke-evidence" not in draft


def workflow_candidate_options() -> list[str]:
    text = WORKFLOW.read_text(encoding="utf-8")
    block = text.split("desktop_candidates:", 1)[1].split("options:", 1)[1]
    options = []
    for line in block.splitlines()[1:]:
        found = re.fullmatch(r"\s+- (\S+)", line)
        if not found:
            break
        options.append(found.group(1))
    return options


def test_the_candidate_platforms_are_derived_from_the_lock_and_the_hosts():
    """Unsigned desktop candidates (owner item 10, 2026-12-16): a selected portable archive (the payload), a desktop
    entry and a desktop host, and not already a release app. Linux has no desktop host, so it is never one."""
    allowed = oso_bundle.desktop_candidate_targets(LOCK, HOSTS)
    assert allowed
    for target in allowed:
        assert target in LOCK["release"]["portable"] and target not in LOCK["release"]["desktop"]
        assert HOSTS["platforms"][target]["desktop"]["runner"]
    assert not set(allowed) & set(linux_desktop_targets(LOCK))
    # a platform that becomes a release app is no longer a candidate; one without a desktop host never is
    lock = example_lock(desktop=(allowed[0],))
    assert allowed[0] not in oso_bundle.desktop_candidate_targets(lock, HOSTS)
    hosts = copy.deepcopy(HOSTS)
    del hosts["platforms"][allowed[-1]]["desktop"]
    assert allowed[-1] not in oso_bundle.desktop_candidate_targets(LOCK, hosts)


def test_the_workflow_offers_every_combination_of_the_candidate_platforms():
    import itertools
    allowed = oso_bundle.desktop_candidate_targets(LOCK, HOSTS)
    options = workflow_candidate_options()
    assert options[0] == oso_bundle.NO_CANDIDATES
    combos = {",".join(c) for n in range(1, len(allowed) + 1) for c in itertools.combinations(allowed, n)}
    assert len(options) == len(set(options)) and set(options[1:]) == combos
    for option in options:
        names = oso_bundle.parse_desktop_candidates(option, LOCK, HOSTS, dev=True)
        assert ",".join(names) == ("" if option == oso_bundle.NO_CANDIDATES else option)


@pytest.mark.parametrize("text, message", [
    ("linux-x64", "is not a desktop candidate platform"),
    ("win-x64,win-x64", "named twice"),
    ("win-x64,,darwin-arm64", "is not a desktop candidate platform"),
    ("nowhere", "is not a desktop candidate platform"),
])
def test_an_unknown_or_repeated_candidate_is_refused(text, message):
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.parse_desktop_candidates(text, LOCK, HOSTS, dev=True)


def test_candidates_are_refused_outside_a_dev_run(tmp_path):
    target = oso_bundle.desktop_candidate_targets(LOCK, HOSTS)[0]
    assert oso_bundle.parse_desktop_candidates(None, LOCK, HOSTS, dev=False) == []
    with pytest.raises(oso_bundle.BuildError, match="only in a dev run"):
        oso_bundle.parse_desktop_candidates(target, LOCK, HOSTS, dev=False)
    assert oso_bundle.main(["plan", "--desktop-candidates", target]) != 0
    output = tmp_path / "out"
    assert oso_bundle.main(["plan", "--dev", "--desktop-candidates", target, "--github-output", str(output)]) == 0


def test_a_candidate_plan_adds_dev_named_apps_and_leaves_the_release_alone():
    allowed = oso_bundle.desktop_candidate_targets(LOCK, HOSTS)
    before = copy.deepcopy(LOCK)
    plain = oso_bundle.plan(LOCK, HOSTS)
    planned = oso_bundle.plan(LOCK, HOSTS, candidates=allowed)
    assert LOCK == before
    assert {k: v for k, v in planned.items() if k != "desktop"} == {k: v for k, v in plain.items() if k != "desktop"}
    candidates = [e for e in planned["desktop"] if e.get("candidate")]
    assert [e["target"] for e in candidates] == allowed
    release_files = set(planned["assets"])
    version = LOCK["product"]["version"]
    for entry in candidates:
        target = entry["target"]
        dev_base = oso_bundle.archive_base(LOCK, f"{version}-dev", target)
        assert entry["artifact"] == dev_base + DESKTOP_SUFFIX[LOCK["platforms"][target]["os"]]
        assert entry["artifact"] not in release_files and entry["runner"] == HOSTS["platforms"][target]["desktop"]["runner"]


def test_a_dev_plan_names_the_selected_desktop_apps_as_the_desktop_build_does():
    """In a dev run the payload is not release grade, and the harness names every app of such a payload with -dev
    (os-optics-harness desktop/scripts/lib/targets.mjs): the plan's matrix.artifact, which the desktop job checks for,
    is that name for the release.desktop platforms too; a tag/release_grade plan keeps the release names."""
    lock = example_lock()
    assert lock["release"]["desktop"]
    release_plan = oso_bundle.plan(lock, HOSTS)
    dev_plan = oso_bundle.plan(lock, HOSTS, dev=True)
    assert [e["target"] for e in dev_plan["desktop"]] == [e["target"] for e in release_plan["desktop"]]
    assert dev_plan["assets"] == release_plan["assets"]
    for released, dev in zip(release_plan["desktop"], dev_plan["desktop"]):
        assert released["artifact"] in release_plan["assets"]
        assert dev["artifact"] == oso_bundle.candidate_artifact(lock, dev["target"]) != released["artifact"]
        assert {k: v for k, v in dev.items() if k != "artifact"} == {k: v for k, v in released.items() if k != "artifact"}


@pytest.mark.parametrize("target", example_lock()["release"]["desktop"])
def test_a_dev_run_records_the_dev_named_app_of_a_selected_platform(tmp_path, target):
    """The desktop job of an ordinary dev dispatch: the app of a release.desktop platform built from the dev payload
    has the dev name and is recorded; the release name from a dev payload, or the dev app in a draft, is refused."""
    lock = example_lock()
    lock_file = lock_file_of(tmp_path, lock)
    version = lock["product"]["version"]
    dev_name = oso_bundle.candidate_artifact(lock, target)
    out = desktop_build_out(tmp_path, lock, target, lock_file)
    info = json.loads((out / "desktop-build-info.json").read_text(encoding="utf-8"))
    release_name = info["artifact"]
    (out / release_name).rename(out / dev_name)
    info["artifact"] = dev_name
    info["payload"].update({"release_grade": False, "name": oso_bundle.archive_base(lock, f"{version}-dev", target)})
    write_json(out / "desktop-build-info.json", info)
    app = oso_bundle.desktop_record(lock, target, out, tmp_path / "dest", lock_file)
    assert app.name == dev_name == oso_bundle.plan(lock, HOSTS, dev=True)["desktop"][
        lock["release"]["desktop"].index(target)]["artifact"]
    found = oso_bundle.desktop_info_problems(lock, target, info, release=True)
    assert found and release_name in found[0]  # a dev app never passes for the release's
    write_json(out / "desktop-build-info.json", {**info, "artifact": release_name})
    with pytest.raises(oso_bundle.BuildError, match="the lock expects " + re.escape(dev_name)):
        oso_bundle.desktop_record(lock, target, out, tmp_path / "dest2", lock_file)


def candidate_build_out(tmp_path: Path, lock: dict, target: str, lock_file: Path, **changes) -> Path:
    out = tmp_path / "out"
    out.mkdir(parents=True)
    artifact = oso_bundle.candidate_artifact(lock, target)
    (out / artifact).write_bytes(f"candidate {target}".encode())
    version = lock["product"]["version"]
    # the shape of a release app's record (desktop_info: of a lock that selects this app), from the dev payload
    info = desktop_info(example_lock(desktop=(target,)), target, oso_bundle.sha256_file(out / artifact),
                        oso_bundle.sha256_file(lock_file))
    info.update({"artifact": artifact, "version": version})
    info["payload"].update({"release_grade": False, "version": version,
                            "name": oso_bundle.archive_base(lock, f"{version}-dev", target)})
    for dotted, value in changes.items():
        oso_bundle.set_dotted(info, dotted, value)
    write_json(out / "desktop-build-info.json", info)
    return out


@pytest.mark.parametrize("target", oso_bundle.desktop_candidate_targets(LOCK, HOSTS))
def test_a_candidate_app_from_a_dev_payload_is_recorded(tmp_path, target):
    lock_file = lock_file_of(tmp_path, LOCK)
    out = candidate_build_out(tmp_path, LOCK, target, lock_file)
    app = oso_bundle.desktop_record(LOCK, target, out, tmp_path / "dest", lock_file, candidate=True)
    assert app.name == oso_bundle.candidate_artifact(LOCK, target)
    with pytest.raises(oso_bundle.BuildError, match="not in release.desktop"):  # never recorded as a release app
        oso_bundle.desktop_record(LOCK, target, out, tmp_path / "dest2", lock_file)


@pytest.mark.parametrize("changes, message", [
    ({"payload.release_grade": True}, "dev payload"),
    ({"payload.release_grade": None}, "dev payload"),
    ({"artifact": "release-name"}, "the lock expects"),
    ({"interim_payload": True}, "interim payload"),
    ({"payload.sums_verified": False}, "SHA256SUMS"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_a_candidate_that_could_pass_for_a_release_is_refused(tmp_path, changes, message):
    target = oso_bundle.desktop_candidate_targets(LOCK, HOSTS)[0]
    lock_file = lock_file_of(tmp_path, LOCK)
    if changes.get("artifact") == "release-name":
        changes = {"artifact": oso_bundle.archive_base(LOCK, LOCK["product"]["version"], target)
                   + DESKTOP_SUFFIX[LOCK["platforms"][target]["os"]]}
    out = candidate_build_out(tmp_path, LOCK, target, lock_file, **changes)
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.desktop_record(LOCK, target, out, tmp_path / "dest", lock_file, candidate=True)
    assert not (tmp_path / "dest").exists()


def test_a_release_app_is_never_a_candidate():
    lock = example_lock()
    target = lock["release"]["desktop"][0]
    found = oso_bundle.desktop_info_problems(lock, target, {}, candidate=True)
    assert found and "release.desktop" in found[0]


def test_candidate_apps_never_reach_the_draft():
    """The draft downloads the workflow artifacts matching its pattern; a candidate's upload name never matches."""
    import fnmatch
    text = WORKFLOW.read_text(encoding="utf-8")
    pattern = re.search(r"pattern: (\S+)", text.split("draft-release:", 1)[1]).group(1)
    upload = re.search(r"name: \$\{\{ matrix.candidate && '([^']+)' \|\| '([^']+)' \}\}-\$\{\{ matrix.target \}\}",
                       text)
    assert upload, "the desktop job's upload name"
    candidate, release = upload.groups()
    for target in oso_bundle.TARGETS:
        assert fnmatch.fnmatch(f"{release}-{target}", pattern)
        assert not fnmatch.fnmatch(f"{candidate}-{target}", pattern)


# ------------------------------------------------------------------------------------------------- docs and notices

def test_the_generated_documents_are_the_lock():
    assert oso_bundle.docs_problems(LOCK) == []


@pytest.mark.parametrize("lang", ["en", "zh-CN"])
def test_the_appearance_limitation_follows_the_engine_the_lock_installs(lang):
    """Whether the classic page's 3D scene follows the theme is the installed engine's: a git build's declaration
    (builds.os-optics.viewer_theme), else the published version (os-optics 0.18.0 and later theme it, 0.17.0 does
    not). Switching between them changes what the limitations say, and only that, so a docs --write after a switch
    never leaves the wrong statement behind."""
    def published_engine(version: str) -> dict:
        lock = published_wheel(LOCK, "os-optics")
        lock["wheels"]["os-optics"] = version
        return lock

    theming = copy.deepcopy(LOCK)
    theming.setdefault("builds", {}).setdefault("os-optics", {})["viewer_theme"] = True
    not_theming = copy.deepcopy(theming)
    not_theming["builds"]["os-optics"]["viewer_theme"] = False
    assert oso_bundle.engine_viewer_theme(theming) and not oso_bundle.engine_viewer_theme(not_theming)
    on, off = (oso_bundle.doc_block(lock, "appearance", lang) for lock in (theming, not_theming))
    assert on != off
    for version in ("0.16.2", "0.17.0", "0.17.9"):
        assert not oso_bundle.engine_viewer_theme(published_engine(version)), version
        assert oso_bundle.doc_block(published_engine(version), "appearance", lang) == off
    for version in ("0.18.0", "0.18.3", "0.19.0", "1.0.0"):
        assert oso_bundle.engine_viewer_theme(published_engine(version)), version
        assert oso_bundle.doc_block(published_engine(version), "appearance", lang) == on
    # a git build that declares nothing follows the published version it is built on
    undeclared = published_engine("0.17.0")
    undeclared.setdefault("builds", {})["os-optics"] = {"version": "0.17.0+git.abc1234"}
    assert not oso_bundle.engine_viewer_theme(undeclared)
    undeclared["wheels"]["os-optics"] = "0.18.0"
    assert oso_bundle.engine_viewer_theme(undeclared)
    for name in ("limitations", "platforms"):
        assert oso_bundle.doc_block(theming, name, lang) == oso_bundle.doc_block(not_theming, name, lang)


def test_the_published_engine_the_lock_installs_themes_the_viewer_scene():
    """OS Optics 1.1 ships the published os-optics 0.18.0, whose viewer themes its 3D scene (themeSupport 1, which the
    packaged-GUI check's engine-classic step requires): the lock never says otherwise."""
    if "os-optics" in oso_bundle.git_builds(LOCK):
        pytest.skip("this lock builds the engine from git")
    assert oso_bundle.engine_viewer_theme(LOCK)
    assert oso_bundle.release_tuple(LOCK["wheels"]["os-optics"]) >= oso_bundle.ENGINE_VIEWER_THEME_SINCE


@pytest.mark.parametrize("change", [lambda lock: lock["builds"]["os-optics"].__setitem__("viewer_theme", "yes"),
                                    lambda lock: lock["builds"]["os-optics-kit"].__setitem__("viewer_theme", True)],
                         ids=["not-a-bool", "not-the-engine"])
def test_only_the_engine_build_declares_viewer_theme(change):
    lock = copy.deepcopy(LOCK)
    for name in ("os-optics", "os-optics-kit"):  # a lock on the published wheels: a git build of each, at some commit
        if name not in oso_bundle.git_builds(lock):
            commit = "ab" * 20
            version = oso_bundle.git_local_version(str(lock["wheels"][name]), commit)
            lock.setdefault("builds", {})[name] = {"source": "git", "commit": commit, "version": version}
    assert not any("viewer_theme" in p for p in oso_bundle.check_lock(lock, strict=False))
    change(lock)
    assert any("viewer_theme" in p for p in oso_bundle.check_lock(lock, strict=False))


def test_the_guides_follow_a_changed_selection_and_the_readme_keeps_the_published_release(tmp_path):
    """The README's downloads are the last published release's files (product.published), never the candidate's
    (product.version), whose files do not exist until it is published (owner, 2026-12-16)."""
    lock = copy.deepcopy(LOCK)
    lock["product"]["version"] = MOVED
    dropped = lock["release"]["portable"].pop(1)
    repo = copy_repo(tmp_path)
    rendered, problems = oso_bundle.render_docs(lock, repo)
    assert problems == []
    readme = rendered["README.md"]
    assert readme == (REPO / "README.md").read_text(encoding="utf-8")  # a new candidate or selection: no change
    assert MOVED not in readme and lock["product"]["version"] not in readme
    label = lock["platforms"][dropped]["label"]
    assert label["en"] in rendered["docs/en/limitations.md"].split("Not available yet:")[1]
    assert label["zh-CN"] in rendered["docs/zh-CN/install.md"].split("暂不提供：")[1]
    assert oso_bundle.docs_problems(lock, repo)  # the committed guides are now stale


def test_the_readme_downloads_are_the_published_release(tmp_path):
    published = LOCK["product"]["published"]
    readme = oso_bundle.doc_block(LOCK, "downloads", "en")
    base = f"{LOCK['product']['repository']}/releases/download/{published['tag']}"
    assert f"{base}/SHA256SUMS" in readme and LOCK["product"]["version"] not in readme
    for artifact in published["artifacts"]:
        assert f"[{artifact['file']}]({base}/{artifact['file']})" in readme
        spec = {"os": LOCK["platforms"][artifact["target"]]["os"], "floor": artifact["floor"]}
        assert oso_bundle.floor_text(spec, "en", examples=False) in readme
    # publishing a release moves the README to it, with that release's own minimum systems
    lock = copy.deepcopy(LOCK)
    target = published["artifacts"][0]["target"]
    key = oso_bundle.FLOOR_KEYS[lock["platforms"][target]["os"]]
    lock["product"]["published"] = {
        "version": MOVED, "tag": f"v{MOVED}",
        "artifacts": [{"kind": "portable", "target": target, "file": f"OSO-{MOVED}-{target}.x", "sha256": "a" * 64,
                       "floor": {key: [99, 1]}}]}
    moved = oso_bundle.doc_block(lock, "downloads", "en")
    assert f"releases/download/v{MOVED}/OSO-{MOVED}-{target}.x" in moved and "99.1" in moved
    assert published["version"] not in moved.replace(MOVED, "")


def test_the_install_guide_names_the_gui_hosts_of_the_selection(tmp_path):
    """Where the packaged-GUI check runs is the hosts file's (selected platforms with a gui host), never hand-written
    text that drifts from it (owner, 2026-12-16)."""
    gui = oso_bundle.gui_targets(LOCK, HOSTS)
    assert gui == [e["target"] for e in oso_bundle.plan(LOCK, HOSTS)["gui"]]
    for rel, lang in (("docs/install.md", "en"), ("docs/zh-CN/install.md", "zh-CN")):
        text = (REPO / rel).read_text(encoding="utf-8")
        block = text.split("oso-release:gui-hosts begin", 1)[1].split("oso-release:gui-hosts end", 1)[0]
        for target in LOCK["release"]["portable"]:
            assert (oso_bundle.platform_label(LOCK, target, lang) in block) is (target in gui), (rel, target)
    repo = copy_repo(tmp_path)
    hosts_file = repo / oso_bundle.HOSTS_FILE.relative_to(REPO)
    hosts = copy.deepcopy(HOSTS)
    dropped = gui[-1]
    del hosts["platforms"][dropped]["gui"]
    hosts_file.write_text(json.dumps(hosts), encoding="utf-8")
    rendered, problems = oso_bundle.render_docs(LOCK, repo)
    assert problems == []
    block = rendered["docs/install.md"].split("oso-release:gui-hosts begin", 1)[1].split("end -->", 1)[0]
    assert oso_bundle.platform_label(LOCK, dropped) not in block
    assert any("docs/install.md" in p for p in oso_bundle.docs_problems(LOCK, repo))
    hosts_file.unlink()
    assert any("gui-hosts" in p for p in oso_bundle.render_docs(LOCK, repo)[1])


def test_the_hand_written_guides_name_no_release_version():
    """The documents describe main: a version appears only in generated blocks (product.published's downloads) and
    in file-name patterns, so a new candidate or release leaves no stale "for 1.0.0" behind (owner, 2026-12-16)."""
    versions = {LOCK["product"]["version"], LOCK["product"]["published"]["version"]}
    for rel in ("README.md", "docs/install.md", "docs/zh-CN/install.md", "docs/en/troubleshooting.md",
                "docs/zh-CN/troubleshooting.md", "docs/en/limitations.md", "docs/zh-CN/limitations.md"):
        text = (REPO / rel).read_text(encoding="utf-8")
        text = re.sub(r"<!-- oso-release:(\S+) begin.*?<!-- oso-release:\1 end -->", "", text, flags=re.S)
        for version in versions:
            assert not re.search(rf"(?<![\w.+-]){re.escape(version)}(?![\w+-]|\.\d)", text), (rel, version)


def test_a_document_without_its_generated_block_is_reported(tmp_path):
    repo = copy_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("oso-release:downloads end", "x"), encoding="utf-8")
    assert any("README.md: needs one block" in p for p in oso_bundle.docs_problems(LOCK, repo))


def test_the_minimum_systems_in_the_documents_come_from_the_floors():
    for target in LOCK["release"]["portable"]:
        spec = LOCK["platforms"][target]
        version = ".".join(str(x) for x in next(iter(spec["floor"].values())))
        for lang in oso_bundle.DOC_LANGUAGES:
            assert version in oso_bundle.floor_text(spec, lang)


def test_the_launchers_check_the_lock_floors():
    """launch.sh refuses a system older than the platform's floor; its messages name the lock's versions."""
    text = (REPO / "packaging" / "launcher" / "launch.sh").read_text(encoding="utf-8")
    for target in LOCK["release"]["portable"]:
        spec = LOCK["platforms"][target]
        if spec["os"] == "win32":
            continue
        key = oso_bundle.FLOOR_KEYS[spec["os"]]
        version = ".".join(str(x) for x in spec["floor"][key])
        assert f"{'glibc' if key == 'glibc' else 'macOS'} {version} or newer" in text, (target, version)


def test_the_committed_notices_are_generated_from_the_lock():
    rendered, problems = oso_bundle.render_notices(LOCK)
    assert problems == [] and rendered == (REPO / oso_bundle.NOTICES).read_text(encoding="utf-8")


@pytest.mark.parametrize("change, message", [
    (lambda text: text.replace(f"CPython {LOCK['python']['version']}", "CPython 0.0.1"), "the runtimes block differs"),
    (lambda text: text.replace(f"Node.js {LOCK['node']['version']}", "Node.js 0.0.1"), "the runtimes block differs"),
    (lambda text: text.replace(f"os-optics-kit {LOCK['wheels']['os-optics-kit']}", "os-optics-kit 0.0.1"),
     "the components block differs"),
    (lambda text: re.sub(r"(?m)^\| numpy \| [^ |]+ \|", "| numpy | 0.0.1 |", text), "the python-packages block differs"),
    (lambda text: text.replace(f"{LOCK['dsh']['npm']}@{LOCK['dsh']['version']}, ", "", 1), "the npm-packages block differs"),
    (lambda text: text.replace("oso-notices:npm-packages end", "x"), "needs one block"),
])
def test_the_notices_name_what_ships(tmp_path, change, message):
    repo = copy_repo(tmp_path)
    assert oso_bundle.notices_problems(LOCK, repo) == []
    notices = repo / oso_bundle.NOTICES
    notices.write_text(change(notices.read_text(encoding="utf-8")), encoding="utf-8")
    found = oso_bundle.notices_problems(LOCK, repo)
    assert any(message in p for p in found), found
    assert any(message in p for p in oso_bundle.check_lock(LOCK, repo)), "check-lock (and every build) refuses it"


def _npm_section(text: str, licence: str) -> list[str]:
    match = re.search(rf"(?m)^### {re.escape(licence)} \((\d+)\)\n\n(.+)$", text)
    assert match, licence
    entries = match.group(2).split(", ")
    assert int(match.group(1)) == len(entries)
    return entries


def test_the_notices_follow_a_changed_dependency_tree(tmp_path):
    """A runtime re-pin changes many npm packages at once (dropped, added, new licences): `notices --write`
    regenerates the list from the app lockfile, with nothing to rewrite by hand."""
    repo = copy_repo(tmp_path)
    lockfile_path = repo / LOCK["dsh"]["lockfile"]
    lockfile = json.loads(lockfile_path.read_text(encoding="utf-8"))
    packages = lockfile["packages"]
    shipped = [k for k, e in packages.items() if k and not e.get("dev")]
    dropped = shipped[-5:]
    for key in dropped:
        del packages[key]
    bumped = shipped[0]
    packages[bumped]["version"] = MOVED
    packages["node_modules/zz-new-package"] = {"version": "1.2.3", "license": "Zz-Licence-1.0"}
    packages["node_modules/zz-new-package/node_modules/zz-nested"] = {"version": "0.0.1", "license": "MIT"}
    packages["node_modules/zz-dev-only"] = {"version": "1.0.0", "license": "MIT", "dev": True}
    write_json(lockfile_path, lockfile)
    stale = oso_bundle.notices_problems(LOCK, repo)
    assert any("the npm-packages block differs" in p for p in stale), stale
    assert any("the npm-runtime block differs" in p for p in stale), stale  # the package count moved

    write_notices(LOCK, repo)
    assert oso_bundle.notices_problems(LOCK, repo) == []
    text = (repo / oso_bundle.NOTICES).read_text(encoding="utf-8")
    assert _npm_section(text, "Zz-Licence-1.0") == ["zz-new-package@1.2.3"]
    assert "zz-nested@0.0.1" in _npm_section(text, "MIT")
    assert "zz-dev-only@" not in text
    name = bumped.rsplit("node_modules/", 1)[-1]
    assert f"{name}@{MOVED}" in _npm_section(text, packages[bumped]["license"])
    remaining = {k.rsplit("node_modules/", 1)[-1] for k, e in packages.items() if k and not e.get("dev")}
    for key in dropped:
        gone = key.rsplit("node_modules/", 1)[-1]
        if gone not in remaining:
            assert not re.search(rf"(?<![\w/@-]){re.escape(gone)}@", text), gone
    count = len({(k.rsplit("node_modules/", 1)[-1], e["version"]) for k, e in packages.items() if k and not e.get("dev")})
    assert f"## npm packages ({count})" in text


def test_an_npm_package_without_a_declared_licence_is_reported(tmp_path):
    repo = copy_repo(tmp_path)
    lockfile_path = repo / LOCK["dsh"]["lockfile"]
    lockfile = json.loads(lockfile_path.read_text(encoding="utf-8"))
    lockfile["packages"]["node_modules/zz-unlicensed"] = {"version": "1.0.0"}
    write_json(lockfile_path, lockfile)
    _, problems = oso_bundle.render_notices(LOCK, repo)
    assert any("declares no licence for zz-unlicensed@1.0.0" in p for p in problems), problems


def test_ocp_notices_follow_wheel_metadata_and_preserve_native_licences(tmp_path):
    repo = copy_repo(tmp_path)
    site = tmp_path / "installed"
    site.mkdir()
    table = {name: entry for name, entry in oso_bundle.wheel_hash_table(LOCK, "runtime", "win-x64").items()
             if name in ("cadquery-ocp-novtk", "cadquery-ocp-proxy")}
    assert len(table) == 2
    for name, entry in table.items():
        with zipfile.ZipFile(tmp_path / entry["file"], "w") as wheel:
            if name == "cadquery-ocp-novtk":
                metadata = "License: old\nLicense-Expression: Apache-2.0 AND LGPL-2.1-only WITH OCCT-exception-1.0\n"
                for path in ("LICENSE", "NOTICE", "BUILD-MANIFEST.txt", "THIRD-PARTY-NOTICES.txt",
                             "CORRESPONDING-SOURCE.txt", "licenses/OpenCASCADE-OCCT/LICENSE_LGPL_21.txt",
                             "licenses/OpenCASCADE-OCCT/OCCT_LGPL_EXCEPTION.txt", "licenses/another/COPYING"):
                    wheel.writestr("cadquery_ocp_novtk/" + path, "original")
            else:
                metadata = "License: Apache-2.0\n"
            wheel.writestr(f"{name}.dist-info/METADATA", metadata)
            wheel.extractall(site)

    oso_bundle.verify_ocp_notices(tmp_path, table, site, repo)
    for path in ("LICENSE", "NOTICE", "CORRESPONDING-SOURCE.txt", "licenses/OpenCASCADE-OCCT/OCCT_LGPL_EXCEPTION.txt",
                 "licenses/another/COPYING"):
        installed = site / "cadquery_ocp_novtk" / path
        installed.write_text("altered", encoding="utf-8")
        with pytest.raises(oso_bundle.BuildError, match="differs from wheel"):
            oso_bundle.verify_ocp_notices(tmp_path, table, site, repo)
        installed.unlink()
        with pytest.raises(oso_bundle.BuildError, match="missing or empty OCP notice"):
            oso_bundle.verify_ocp_notices(tmp_path, table, site, repo)
        installed.write_text("original", encoding="utf-8")
    notices = repo / oso_bundle.NOTICES
    text = notices.read_text(encoding="utf-8")
    for name in table:
        stale = re.sub(rf"(?m)^(\| {name} \| [^|]+ \| ).+$", r"\1Apache Software License |", text)
        notices.write_text(stale, encoding="utf-8")
        with pytest.raises(oso_bundle.BuildError, match="differs from wheel metadata"):
            oso_bundle.verify_ocp_notices(tmp_path, table, site, repo)


def test_new_and_changed_python_package_licences_require_review(tmp_path):
    """A patch release can correct a licence. Keep the hand data only for unchanged versions."""
    repo = copy_repo(tmp_path)
    constraints = repo / LOCK["wheels"]["constraints"]
    pins = {n: v for n, v in oso_bundle.read_pins(constraints).items() if n not in oso_bundle.TOOLS}
    moved = sorted(pins)[0]
    unchanged = sorted(pins)[1]
    before = (repo / oso_bundle.NOTICES).read_text(encoding="utf-8")
    original = next(line for line in before.splitlines() if line.startswith(f"| {unchanged} | "))
    text = constraints.read_text(encoding="utf-8")
    text = re.sub(rf"(?mi)^{re.escape(moved)}==\S+", f"{moved}=={MOVED}", text) + "zz-new-wheel==1.0\n"
    constraints.write_text(text, encoding="utf-8")

    rendered, problems = oso_bundle.render_notices(LOCK, repo)
    assert original in rendered
    assert f"| {moved} | {MOVED} | {oso_bundle.LICENCE_TODO} |" in rendered
    assert any(f"fill in the PyPI licence of {moved} {MOVED}" in p for p in problems), problems
    assert any("fill in the PyPI licence of zz-new-wheel 1.0" in p for p in problems), problems
    (repo / oso_bundle.NOTICES).write_text(rendered, encoding="utf-8")  # notices --write writes it, and fails
    assert any("fill in the PyPI licence of zz-new-wheel" in p for p in oso_bundle.check_lock(LOCK, repo))

    notices = repo / oso_bundle.NOTICES
    notices.write_text(notices.read_text(encoding="utf-8").replace(oso_bundle.LICENCE_TODO, "MIT"), encoding="utf-8")
    assert oso_bundle.notices_problems(LOCK, repo) == []


# ------------------------------------------------------------------------------------------------- the harness commit

def harness_tree(tmp_path: Path, lock: dict, *, dsh: str | None = None, engines_dsh: str | None = None,
                 node_floor: str = ">=0.0.1", plugin_version: str | None = None, runtime: str | None = None) -> Path:
    """The files of an os-optics-harness commit that state the runtime it was written for."""
    root = tmp_path / "harness"
    npm = lock["dsh"]["npm"]
    (root / "dsh").mkdir(parents=True)
    write_json(root / "dsh" / "package.json", {"dependencies": {npm: dsh or lock["dsh"]["version"]}})
    plugin_dir = root / lock["harness"]["plugin"]["package_dir"]
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_json(plugin_dir / "package.json", {"version": plugin_version or lock["harness"]["plugin"]["version"],
                                             "engines": {"dsh": engines_dsh or lock["dsh"]["version"],
                                                         "node": node_floor}})
    composition = root / lock["harness"]["templates"]
    composition.mkdir(parents=True, exist_ok=True)
    write_json(composition / "launcher-environment.json", {"runtime": runtime or f"{npm}@{lock['dsh']['version']}"})
    return root


def test_a_harness_commit_for_the_moved_runtime_passes(tmp_path):
    lock = copy.deepcopy(LOCK)
    lock["dsh"]["version"], lock["node"]["version"] = MOVED, "99.1.0"
    assert oso_bundle.harness_pin_problems(lock, harness_tree(tmp_path, lock, node_floor="^99.0.0 || >=100.2.0")) == []


@pytest.mark.parametrize("kwargs, message", [
    ({"dsh": "9.9.8"}, "dsh/package.json pins"),
    ({"engines_dsh": "9.9.8"}, "the workbench plugin needs dsh"),
    ({"node_floor": ">=100.0.0"}, "the workbench plugin needs Node.js"),
    ({"plugin_version": "9.9.8"}, "the workbench plugin is version"),
    ({"runtime": "@deepseek-ai/dsh@9.9.8"}, "launcher-environment.json was written for"),
])
def test_a_harness_commit_for_another_runtime_is_refused_before_the_build(tmp_path, kwargs, message):
    lock = copy.deepcopy(LOCK)
    lock["dsh"]["version"], lock["node"]["version"] = MOVED, "99.1.0"
    found = oso_bundle.harness_pin_problems(lock, harness_tree(tmp_path, lock, **kwargs))
    assert any(message in p for p in found), found


def runtime_lockfiles(lock: dict) -> tuple[dict, dict]:
    """A harness dsh/package-lock.json and an app lockfile that install the same runtime tree: the runtime and a
    nested package of its scope, a shared third-party package; only the app has its own tool, only the harness a
    dev-only test tool."""
    npm, version = lock["dsh"]["npm"], MOVED
    scope = npm.split("/", 1)[0]

    def entry(v: str, tag: str) -> dict:
        return {"version": v, "resolved": f"https://registry.invalid/{tag}-{v}.tgz", "integrity": f"sha512-{tag}{v}"}

    shared = {f"node_modules/{npm}": entry(version, "runtime"),
              f"node_modules/{scope}/zz-runtime-part": entry(version, "part"),
              f"node_modules/{scope}/zz-runtime-part/node_modules/{scope}/zz-nested": entry("1.0.0", "nested"),
              "node_modules/zz-third-party": entry("2.0.0", "third")}
    harness = {"packages": {"": {"name": "harness"}, **copy.deepcopy(shared),
                            "node_modules/zz-test-tool": {**entry("3.0.0", "tool"), "dev": True}}}
    app = {"packages": {"": {"name": "app"}, **copy.deepcopy(shared), "node_modules/zz-app-tool": entry("4.0.0", "app")}}
    return harness, app


def tree_problems(lock: dict, harness: dict, app: dict) -> list[str]:
    return oso_bundle.runtime_tree_problems(harness, app, lock["dsh"]["npm"], lock["dsh"]["lockfile"])


def test_the_app_lockfile_installs_the_runtime_tree_the_harness_tests():
    harness, app = runtime_lockfiles(LOCK)
    assert tree_problems(LOCK, harness, app) == []
    # a dev-only harness package at an install path the app uses for another version is not shipped: not compared
    harness["packages"]["node_modules/zz-app-tool"] = {"version": "0.0.1", "integrity": "sha512-other", "dev": True}
    assert tree_problems(LOCK, harness, app) == []


def _set(doc: dict, key: str, field: str, value) -> None:
    doc["packages"][key][field] = value


@pytest.mark.parametrize("change, message", [
    (lambda npm, s, h, a: _set(a, f"node_modules/{npm}", "integrity", "sha512-x"), "resolves node_modules/"),
    (lambda npm, s, h, a: _set(a, f"node_modules/{s}/zz-runtime-part", "version", "9.9.8"), "zz-runtime-part to 9.9.8"),
    (lambda npm, s, h, a: _set(h, "node_modules/zz-third-party", "version", "2.0.1"), "zz-third-party to 2.0.0"),
    (lambda npm, s, h, a: a["packages"].pop(f"node_modules/{s}/zz-runtime-part/node_modules/{s}/zz-nested"),
     "lacks node_modules/"),
    (lambda npm, s, h, a: a["packages"].__setitem__(f"node_modules/{s}/zz-extra", {"version": "1.0.0"}),
     "zz-extra 1.0.0, which the harness"),
])
def test_a_runtime_tree_the_harness_did_not_test_is_refused(change, message):
    harness, app = runtime_lockfiles(LOCK)
    npm = LOCK["dsh"]["npm"]
    change(npm, npm.split("/", 1)[0], harness, app)
    found = tree_problems(LOCK, harness, app)
    assert any(message in p for p in found), found


def test_the_harness_check_compares_the_lockfiles_of_the_pinned_commit(tmp_path):
    """harness_pin_problems (run on the harness export before any build) reads the harness's dsh/package-lock.json
    and the repository's app lockfile; a harness commit without a lockfile is not compared."""
    lock = copy.deepcopy(LOCK)
    lock["dsh"]["version"], lock["node"]["version"] = MOVED, "99.1.0"
    root = harness_tree(tmp_path, lock, node_floor="^99.0.0")
    repo = tmp_path / "repo"
    harness, app = runtime_lockfiles(lock)
    (repo / lock["dsh"]["lockfile"]).parent.mkdir(parents=True)
    write_json(repo / lock["dsh"]["lockfile"], app)
    assert oso_bundle.harness_pin_problems(lock, root, repo) == []
    write_json(root / "dsh" / "package-lock.json", harness)
    assert oso_bundle.harness_pin_problems(lock, root, repo) == []
    _set(harness, f"node_modules/{lock['dsh']['npm']}", "integrity", "sha512-other")
    write_json(root / "dsh" / "package-lock.json", harness)
    assert any("the harness's dsh/package-lock.json" in p for p in oso_bundle.harness_pin_problems(lock, root, repo))


def test_the_committed_app_lockfile_matches_the_pinned_harness_when_its_clone_is_at_hand():
    """The committed app lockfile against dsh/package-lock.json of the pinned harness commit, read from a local
    clone when one is configured (OSO_HARNESS_REPO, as the build's --harness-repo); the build runs the same check."""
    import os
    import subprocess
    clone = os.environ.get("OSO_HARNESS_REPO")
    if not clone:
        pytest.skip("OSO_HARNESS_REPO (a local os-optics-harness clone) is not set")
    shown = subprocess.run(["git", "-C", clone, "show", f"{LOCK['harness']['commit']}:dsh/package-lock.json"],
                           capture_output=True, text=True, encoding="utf-8")
    if shown.returncode != 0:
        pytest.skip(f"{clone} does not hold {LOCK['harness']['commit']}")
    app = json.loads((REPO / LOCK["dsh"]["lockfile"]).read_text(encoding="utf-8"))
    assert tree_problems(LOCK, json.loads(shown.stdout), app) == []


@pytest.mark.parametrize("version, spec, ok", [
    ("24.24.0", ">=24.9.0", True), ("24.20.0", "^24.22.3 || >=26.13.1", False),
    ("24.24.0", "^24.22.3 || >=26.13.1", True), ("25.0.0", "^24.22.3 || >=26.13.1", False),
    ("26.13.1", "^24.22.3 || >=26.13.1", True), ("9.9.9-rc.1", "9.9.9-rc.1", True), ("9.9.9-rc.2", "9.9.9-rc.1", False),
    ("0.3.1", "^0.3.0", True), ("0.4.0", "^0.3.0", False), ("1.2.9", "~1.2.3", True), ("1.3.0", "~1.2.3", False),
    ("1.0.0", ">=1.0.0 <2.0.0", True), ("2.0.0", ">=1.0.0 <2.0.0", False), ("3.1.4", "*", True),
])
def test_npm_ranges_of_engines(version, spec, ok):
    assert oso_bundle.satisfies(version, spec) is ok
