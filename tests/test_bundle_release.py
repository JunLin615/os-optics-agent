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


def copy_repo(tmp_path: Path) -> Path:
    """The repository files the lock names, the notices, the documents with generated blocks."""
    repo = tmp_path / "repo"
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES, *oso_bundle.DOC_FILES):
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
    assert oso_bundle.check_lock(LOCK, repo, strict=True) == []
    major = int(LOCK["node"]["version"].split(".")[0])
    py_minor = int(LOCK["python"]["version"].split(".")[1])
    lock = move_versions(LOCK, repo, dsh=MOVED, node=f"{major + 2}.1.0", python=f"3.{py_minor + 1}.9", product=MOVED)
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
            pass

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


@pytest.mark.parametrize("wrong", [None, "python", "node", "dsh", "os-optics-lens"])
def test_the_smoke_compares_installed_versions_with_the_bundles_lock(tmp_path, wrong):
    """The smoke test's versions check passes for any consistent set of versions and fails on each mismatch."""
    lock = copy.deepcopy(LOCK)
    lock["dsh"]["version"], lock["node"]["version"], lock["python"]["version"] = MOVED, "99.0.0", "3.99.1"
    kit = (lock.get("builds", {}).get("os-optics-kit") or {}).get("version") or lock["wheels"]["os-optics-kit"]
    installed = {"os-optics": lock["wheels"]["os-optics"], "os-optics-kit": kit,
                 "os-optics-lens": lock["wheels"]["os-optics-lens"], "python": lock["python"]["version"],
                 "node": f"v{lock['node']['version']}", "dsh": lock["dsh"]["version"]}
    if wrong:
        installed[wrong] += ".0"

    def run(argv, *, env=None, cwd=None, timeout=600, offline=False):
        text = " ".join(str(a) for a in argv)
        if text.endswith("--version") and argv[0] in ("os-optics", "os-optics-kit"):
            out = f"{argv[0]} {installed[argv[0]]}"
        elif "os-optics-lens" in text:
            out = installed["os-optics-lens"]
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
    if wrong:
        assert list(result["detail"]) == [wrong]


# ------------------------------------------------------------------------------------------------- the plan

def example_lock(desktop=("win-x64", "darwin-arm64", "darwin-x64")) -> dict:
    """The owner's direction as a selection: portable archives for every buildable platform, the desktop app for
    Windows and macOS only (Linux desktop deferred), as if the harness's desktop build existed."""
    lock = copy.deepcopy(LOCK)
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


@pytest.mark.parametrize("lock", [LOCK, example_lock()], ids=["committed", "with-desktop"])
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


@pytest.mark.parametrize("lock", [LOCK, example_lock()], ids=["committed", "with-desktop"])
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
    lock_file = lock_file_of(tmp_path, LOCK)
    dist = fake_dist(tmp_path, LOCK, lock_file)
    spoil(dist, LOCK, oso_bundle.release_artifacts(LOCK)[0])
    with pytest.raises(oso_bundle.BuildError, match=message):
        oso_bundle.release_assets(LOCK, dist, f"v{LOCK['product']['version']}", lock_file)


def test_the_draft_refuses_another_tag(tmp_path):
    lock_file = lock_file_of(tmp_path, LOCK)
    with pytest.raises(oso_bundle.BuildError, match="is not product.version"):
        oso_bundle.release_assets(LOCK, fake_dist(tmp_path, LOCK, lock_file), "v0.0.0-other", lock_file)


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
        oso_bundle.desktop_record(LOCK, target, out, tmp_path / "dest4", lock_file)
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


# ------------------------------------------------------------------------------------------------- docs and notices

def test_the_generated_documents_are_the_lock():
    assert oso_bundle.docs_problems(LOCK) == []


def test_the_documents_follow_a_changed_version_and_selection(tmp_path):
    lock = copy.deepcopy(LOCK)
    lock["product"]["version"] = MOVED
    dropped = lock["release"]["portable"].pop(1)
    repo = copy_repo(tmp_path)
    rendered, problems = oso_bundle.render_docs(lock, repo)
    assert problems == []
    readme = rendered["README.md"]
    base = f"{lock['product']['repository']}/releases/download/v{MOVED}"
    for artifact in oso_bundle.release_artifacts(lock):
        assert f"[{artifact['file']}]({base}/{artifact['file']})" in readme
    assert f"-{dropped}." not in readme and f"{base}/SHA256SUMS" in readme
    label = lock["platforms"][dropped]["label"]
    assert label["en"] in rendered["docs/en/limitations.md"].split("Not available yet:")[1]
    assert label["zh-CN"] in rendered["docs/zh-CN/install.md"].split("暂不提供：")[1]
    assert oso_bundle.docs_problems(lock, repo)  # the committed documents are now stale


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


def test_the_python_packages_keep_their_licences_and_a_new_one_must_be_filled_in(tmp_path):
    """The PyPI licences are hand data: a moved version keeps its licence; a new package fails check-lock until a
    person fills in its licence."""
    repo = copy_repo(tmp_path)
    constraints = repo / LOCK["wheels"]["constraints"]
    pins = {n: v for n, v in oso_bundle.read_pins(constraints).items() if n not in oso_bundle.TOOLS}
    moved = sorted(pins)[0]
    before = (repo / oso_bundle.NOTICES).read_text(encoding="utf-8")
    licence = re.search(rf"(?m)^\| {re.escape(moved)} \| [^|]+ \| (.+?) \|$", before).group(1)
    text = constraints.read_text(encoding="utf-8")
    text = re.sub(rf"(?mi)^{re.escape(moved)}==\S+", f"{moved}=={MOVED}", text) + "zz-new-wheel==1.0\n"
    constraints.write_text(text, encoding="utf-8")

    rendered, problems = oso_bundle.render_notices(LOCK, repo)
    assert f"| {moved} | {MOVED} | {licence} |" in rendered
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
