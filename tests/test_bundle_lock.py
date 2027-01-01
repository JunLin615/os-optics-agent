"""The distribution build refuses to run when versions.lock.json disagrees with the repository (issue #1, C9)."""
from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import types
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()


@pytest.fixture()
def repo(tmp_path):
    """A copy of the repository files the lock names."""
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES):
        src = REPO / rel
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
    return tmp_path


def problems(lock=None, repo_dir=REPO, **kwargs):
    return oso_bundle.check_lock(lock or LOCK, repo_dir, **kwargs)


def test_the_committed_lock_agrees_with_the_repository():
    assert problems(strict=False) == []
    for target in oso_bundle.TARGETS:
        assert problems(strict=False, target=target) == []


def test_a_release_build_refuses_every_null_pin():
    found = problems(released(LOCK), strict=True)
    nulls = sorted(p.split(" is not pinned")[0] for p in found if "is not pinned" in p)
    assert len(nulls) == len(found), found
    expected = sorted(name for name, value in (
        *((f"builds.{name}.sha256", entry["sha256"]) for name, entry in oso_bundle.git_builds(LOCK).items()),
        ("catalog.sha256", LOCK["catalog"]["sha256"]),
        ("harness.plugin_sha256", LOCK["harness"]["plugin_sha256"]),
        ("harness.templates_sha256", LOCK["harness"]["templates_sha256"]),
        ("skill.history_sha256", LOCK["skill"]["history_sha256"]),
    ) if value is None)
    assert nulls == expected


def test_the_release_selects_buildable_platforms_and_a_platform_that_is_not_buildable_is_refused():
    """The selection is a choice among the platforms the lock can build (os-optics-agent, 2026-12-15): no fixed list."""
    available = {name for name, spec in LOCK["platforms"].items() if spec["status"] == "available"}
    assert set(oso_bundle.TARGETS) == available
    assert set(LOCK["release"]["portable"]) <= available
    assert set(LOCK["release"]["desktop"]) <= set(LOCK["release"]["portable"])
    for name, spec in LOCK["platforms"].items():
        if spec["status"] != "available":
            assert spec["reason"] and name in oso_bundle.DEFERRED_TARGETS
            assert any(f"{name} cannot be built: {spec['status']}" in p for p in problems(strict=False, target=name))


def test_engine_pins():
    low_major, low_minor, high_major, high_minor = (int(x) for x in re.fullmatch(
        r"os-optics>=(\d+)\.(\d+),<(\d+)\.(\d+)", LOCK["engine_range"]).groups())
    installed = oso_bundle.tool_versions(LOCK)["os-optics"]
    for version in (LOCK["wheels"]["os-optics"], installed):
        pinned = tuple(int(x) for x in re.match(r"(\d+)\.(\d+)", version).groups())
        assert (low_major, low_minor) <= pinned < (high_major, high_minor)
    for name, entry in oso_bundle.git_builds(LOCK).items():  # a git build: the published version + the commit
        assert entry["version"] == f"{LOCK['wheels'][name]}+git.{entry['commit'][:7]}"
        assert entry["wheel"] == f"{name.replace('-', '_')}-{entry['version']}-py3-none-any.whl"
        assert oso_bundle.tool_versions(LOCK)[name] == entry["version"]


def published_file(lock: dict, change) -> None:
    """Change the file name of the first published artifact: change(file, published version)."""
    item = lock["product"]["published"]["artifacts"][0]
    item["file"] = change(item["file"], lock["product"]["published"]["version"])


@pytest.mark.parametrize("mutate, message", [
    (lambda lock: lock["wheels"].__setitem__("os-optics", "0.0.1"), f"pins os-optics=={LOCK['wheels']['os-optics']}"),
    (lambda lock: lock["dsh"].__setitem__("version", "0.2.3"), "resolves @deepseek-ai/dsh"),
    (lambda lock: lock["node"]["sha256"].__setitem__("win-x64", "abc"), "not a valid digest"),
    (lambda lock: lock["python"]["sha256"].__setitem__("linux-x64", None), "python.sha256.linux-x64 is not pinned"),
    (lambda lock: lock["builds"]["os-optics-kit"].__setitem__("commit", "main"), "40-digit commit"),
    (lambda lock: lock["builds"]["os-optics-kit"].__setitem__("version", "0.0.1+git.0000000"), "local build"),
    (lambda lock: lock["builds"]["os-optics"].__setitem__("commit", "f" * 40), "is not the local build of os-optics"),
    (lambda lock: lock["builds"]["os-optics"].__setitem__("wheel", "os_optics-0.17.0-py3-none-any.whl"),
     "is not a wheel of os-optics"),
    (lambda lock: lock["builds"]["os-optics"].__setitem__("version_file", ""), "builds.os-optics.version_file"),
    (lambda lock: lock["builds"]["os-optics"].__setitem__("build_constraints", "packaging/constraints.txt"),
     "one build environment"),
    (lambda lock: lock["builds"].__setitem__("numpy", {"source": "git"}), "builds.numpy: only"),
    (lambda lock: lock["catalog"].__setitem__("release", "latest"), "catalog release label"),
    (lambda lock: lock.__setitem__("engine_range", "os-optics>=0.15,<0.16"), "outside engine_range"),
    (lambda lock: lock["dsh"].__setitem__("lockfile_sha256", "0" * 64), "packaging/app/package-lock.json has"),
    (lambda lock: lock["release"]["portable"].append(next(iter(oso_bundle.DEFERRED_TARGETS))), "portable build is"),
    (lambda lock: lock["release"]["portable"].append("plan9-x64"), "which platforms does not list"),
    (lambda lock: lock["release"].__setitem__("portable", []), "selects no platform"),
    (lambda lock: lock["release"].__setitem__("installer", []), "release.installer is not an artifact kind"),
    # a platform whose desktop app is not available (win-x64 ships one since 1.1.0)
    (lambda lock: lock["release"]["desktop"].append(next(t for t in LOCK["release"]["portable"]
                                                         if LOCK["platforms"][t]["desktop"]["status"] != "available")),
     "desktop build is"),
    (lambda lock: lock["node"]["sha256"].pop(LOCK["release"]["portable"][0]), "is not pinned"),
    (lambda lock: lock["python"]["triples"].__setitem__("plan9-x64", "x"), "pins a platform that platforms does not"),
    (lambda lock: lock["platforms"][LOCK["release"]["portable"][0]].__setitem__("floor", {}), ".floor must be"),
    (lambda lock: lock["platforms"][LOCK["release"]["portable"][0]].__setitem__("archive", "rar"), "is not one of"),
    (lambda lock: lock["product"].__setitem__("archive_name", "OSO-{version}"), "archive_name must be"),
    (lambda lock: lock["skill"].pop("released_history_sha256"), "released_history_sha256 must be a list"),
    (lambda lock: lock["skill"].__setitem__("released_history_sha256", ["abc"]), "must be a list of SHA-256"),
    (lambda lock: lock["skill"].__setitem__("unreleased_history_sha256", "abc"), "unreleased_history_sha256 must be"),
    (lambda lock: lock["skill"]["unreleased_history_sha256"].append(lock["skill"]["released_history_sha256"][0]),
     "cannot be both released and unreleased"),
    (lambda lock: lock["skill"]["released_history_sha256"].append(lock["skill"]["released_history_sha256"][0]),
     "names a digest twice"),
    (lambda lock: lock["product"].pop("published"), "product.published (the last published release"),
    (lambda lock: lock["product"]["published"].__setitem__("tag", "1.0.0"), "product.published.tag"),
    (lambda lock: lock["product"].__setitem__("version", lock["product"]["published"]["version"]),
     "is the published release"),
    (lambda lock: lock["product"]["published"].__setitem__("version", "99.0.0"), "is older than the published"),
    (lambda lock: lock["product"]["published"]["artifacts"][0].__setitem__("file", "OSO-x.zip"), "file name of"),
    # a name that merely contains the version and the target is not that release's file
    (lambda lock: published_file(lock, lambda f, v: f.replace(v, "1" + v, 1)), "file name of"),
    (lambda lock: published_file(lock, lambda f, v: f + ".old"), "file name of"),
    (lambda lock: published_file(lock, lambda f, v: "copy-" + f), "file name of"),
    (lambda lock: lock["product"]["published"]["artifacts"][0].pop("floor"), ".floor must be"),
    (lambda lock: lock["product"]["published"]["artifacts"][0].__setitem__("sha256", None), ".sha256 (from the release"),
    (lambda lock: lock["product"]["published"]["artifacts"].append(lock["product"]["published"]["artifacts"][0]),
     "is listed twice"),
])
def test_each_mismatch_is_refused(mutate, message):
    lock = copy.deepcopy(LOCK)
    try:
        mutate(lock)
    except KeyError as exc:  # the lock installs that package's published wheel: no builds.<name> to change
        pytest.skip(f"no {exc} in this lock")
    found = problems(lock, strict=True)
    assert any(message in p for p in found), found


def test_edited_repository_files_are_refused(repo):
    assert problems(repo_dir=repo, strict=False) == []
    constraints = repo / "packaging" / "constraints.txt"
    constraints.write_text(constraints.read_text().replace("numpy==", "numpy==9"), encoding="utf-8")
    assert any("constraints_sha256" in p for p in problems(repo_dir=repo, strict=False))


def test_requirements_must_match_the_lock(repo):
    req = repo / "workspace" / "requirements.txt"
    pinned = LOCK["wheels"]["os-optics-kit"]
    req.write_text(req.read_text().replace(f"os-optics-kit=={pinned}", "os-optics-kit==0.0.1"), encoding="utf-8")
    assert any("workspace/requirements.txt pins os-optics-kit==0.0.1" in p for p in problems(repo_dir=repo, strict=False))


def test_the_identity_overlay_targets_the_pinned_runtime(repo):
    overlay = repo / "packaging" / "identity" / "overlay.json"
    doc = json.loads(overlay.read_text(encoding="utf-8"))
    doc["dsh_version"] = LOCK["dsh"]["version"] + ".other"
    overlay.write_text(json.dumps(doc), encoding="utf-8")
    lock = copy.deepcopy(LOCK)
    lock["identity"]["overlay_sha256"] = oso_bundle.sha256_file(overlay)
    assert any(f"is for dsh {doc['dsh_version']}" in p for p in problems(lock, repo, strict=False))


def released(lock: dict) -> dict:
    """The lock of a release commit: its own skill marked released (lock-refresh --mark-released)."""
    lock = copy.deepcopy(lock)
    oso_bundle.add_released_skill(lock, lock["skill"]["history_sha256"])
    return lock


def test_a_tag_must_be_the_product_version():
    lock = released(LOCK)
    assert problems(lock, strict=False, version="v" + LOCK["product"]["version"]) == []
    assert any("differs from product.version" in p for p in problems(lock, strict=False, version="v9.9.9"))


def test_a_tag_ships_a_released_skill_and_a_candidate_lock_does_not_claim_one():
    """skill.released_history_sha256 holds the skills of published releases only (owner, 2026-12-16): the candidate's
    own skill is not in it until its release commit marks it, and a tag check refuses a lock that has not."""
    skill = LOCK["skill"]
    assert not set(skill["released_history_sha256"]) & set(skill.get("unreleased_history_sha256", []))
    tag = "v" + LOCK["product"]["version"]
    if skill["history_sha256"] not in skill["released_history_sha256"]:
        assert problems(strict=False) == []  # a candidate lock is consistent as it is
        assert any("ships the skill" in p for p in problems(strict=False, version=tag))
        # a release-grade check (check-lock --strict, a build without --dev) is a release's too
        assert any("ships the skill" in p for p in problems(strict=True))
    marked = released(LOCK)
    assert marked["skill"]["history_sha256"] in marked["skill"]["released_history_sha256"]
    assert marked["skill"]["history_sha256"] not in marked["skill"].get("unreleased_history_sha256", [])
    assert not any("ships the skill" in p for p in problems(marked, strict=False, version=tag))
    assert not any("ships the skill" in p for p in problems(marked, strict=True))


def test_the_published_release_is_older_than_the_candidate_except_on_its_own_tag():
    published = LOCK["product"]["published"]
    assert oso_bundle._version_key(LOCK["product"]["version"]) > oso_bundle._version_key(published["version"])
    lock = released(LOCK)
    lock["product"]["version"] = published["version"]
    assert any("is the published release" in p for p in problems(lock, strict=False))
    assert not any("is the published release" in p for p in problems(lock, strict=False,
                                                                       version=published["tag"]))


def test_the_build_stops_before_building_on_a_mismatch(monkeypatch, capsys):
    lock = copy.deepcopy(LOCK)
    lock["wheels"]["os-optics-lens"] = "0.1.0"
    monkeypatch.setattr(oso_bundle, "load_lock", lambda path=None: lock)
    called = []
    monkeypatch.setattr(oso_bundle, "BundleBuilder", lambda *a, **k: called.append(a))
    code = oso_bundle.main(["build", "--target", "linux-x64", "--dev", "--no-catalog"])
    assert code == 2 and not called
    assert "nothing was built" in capsys.readouterr().err


def build_info(lock: dict, digest: str = "a") -> dict:
    """The build-info.json of a dev build of ``lock`` whose computed values all differ from the pins."""
    return {"sources": {"schema": oso_bundle.SOURCES_SCHEMA, "schema_version": 2,
                        "builds": {name: {"commit": entry["commit"], "version": entry["version"],
                                          "wheel": entry["wheel"], "sha256": digest * 64}
                                   for name, entry in oso_bundle.git_builds(lock).items()},
                        "harness": {"commit": lock["harness"]["commit"],
                                    "plugin_sha256": lock["harness"]["plugin_sha256"], "templates_sha256": "b" * 64}},
            "computed": {"skill_history_sha256": "c" * 64, "catalog_sha256": None}}


def with_git_builds(lock: dict) -> dict:
    """``lock`` with a git build of every GIT_BUILDABLE package: the lock's own entry, else a sample one at an
    arbitrary commit on the published version (a lock that installs the published wheels has none)."""
    lock = copy.deepcopy(lock)
    builds = lock.setdefault("builds", {})
    for name in oso_bundle.GIT_BUILDABLE:
        if not isinstance(builds.get(name), dict):
            commit = "ab" * 20
            version = oso_bundle.git_local_version(str(lock["wheels"][name]), commit)
            builds[name] = {"source": "git", "commit": commit, "version": version,
                            "wheel": f"{oso_bundle.wheel_file_prefix(name, version)}py3-none-any.whl", "sha256": None}
    return lock


def test_lock_refresh_fills_computed_pins():
    lock = with_git_builds(LOCK)
    changes = oso_bundle.lock_refresh(lock, build_info(lock))
    assert set(oso_bundle.git_builds(lock)) == set(oso_bundle.GIT_BUILDABLE)
    for name in oso_bundle.git_builds(lock):
        assert changes[f"builds.{name}.sha256"][1] == "a" * 64
    assert "catalog.sha256" not in changes  # a dev build without a catalog computes nothing for it
    # a lock that builds nothing from git takes no wheel pin from a build record that has some
    assert not any(key.startswith("builds.") for key in oso_bundle.lock_refresh(
        without_git_builds(lock), build_info(lock)))
    # a wheel built from another commit than the lock names is not a pin of this lock
    info = build_info(lock)
    for record in info["sources"]["builds"].values():
        record["commit"] = "0" * 40
    assert all(oso_bundle.lock_refresh(lock, info).get(f"builds.{n}.sha256", (0, None))[1] is None
               for n in oso_bundle.git_builds(lock))
    # a build record of the earlier sources schema (only the kit) still names its wheel
    old = {"sources": {"kit": {"commit": lock["builds"]["os-optics-kit"]["commit"], "sha256": "d" * 64},
                       "harness": info["sources"]["harness"]}, "computed": info["computed"]}
    assert oso_bundle.lock_refresh(lock, old)["builds.os-optics-kit.sha256"][1] == "d" * 64


def without_git_builds(lock: dict) -> dict:
    """``lock`` with every git build deleted (the published wheels)."""
    lock = copy.deepcopy(lock)
    for name in oso_bundle.GIT_BUILDABLE:
        lock.get("builds", {}).pop(name, None)
    return lock


def lock_refresh_main(tmp_path, monkeypatch, *args, lock: dict | None = None) -> dict:
    """Run `lock-refresh ... --write` on a copy of the lock (or of ``lock``); returns the lock it wrote."""
    lock_file = tmp_path / "versions.lock.json"
    lock_file.write_text(json.dumps(LOCK if lock is None else lock), encoding="utf-8")
    monkeypatch.setattr(oso_bundle, "LOCK_FILE", lock_file)
    monkeypatch.setattr(oso_bundle, "load_lock", lambda path=None: json.loads(lock_file.read_text(encoding="utf-8")))
    assert oso_bundle.main(["lock-refresh", *map(str, args), "--write"]) == 0
    return json.loads(lock_file.read_text(encoding="utf-8"))


@pytest.mark.parametrize("source", ["matching", "stale", "missing"])
def test_lock_refresh_only_uses_harness_pins_from_the_selected_commit(tmp_path, monkeypatch, source):
    info = build_info(LOCK)
    harness = info["sources"]["harness"]
    harness["plugin_sha256"] = "e" * 64
    if source == "stale":
        harness["commit"] = "0" * 40
    elif source == "missing":
        del harness["commit"]
    path = tmp_path / "build-info.json"
    path.write_text(json.dumps(info), encoding="utf-8")
    changes = oso_bundle.lock_refresh(LOCK, info)
    written = lock_refresh_main(tmp_path, monkeypatch, "--build-info", path, "--force")
    for key in ("plugin_sha256", "templates_sha256"):
        assert (f"harness.{key}" in changes) == (source == "matching")
        expected = harness if source == "matching" else LOCK["harness"]
        assert written["harness"][key] == expected[key]
    assert written["skill"]["history_sha256"] == info["computed"]["skill_history_sha256"]


def test_a_repin_never_marks_its_skill_released(tmp_path, monkeypatch):
    """lock-refresh --build-info pins the new skill digest as the candidate; it does not add it to the released list
    (it was: every repin claimed a release; owner, 2026-12-16). The candidate it replaces, shipped in dev bundles but
    never released, moves to the unreleased list so that the launcher still recognises an unchanged copy of it."""
    # the lock as a candidate: on a release commit its skill is already marked released (that case is
    # test_a_repin_of_a_released_skill_keeps_the_lists_as_they_are), so take it back to the state before
    lock = copy.deepcopy(LOCK)
    old = lock["skill"]["history_sha256"]
    lock["skill"]["released_history_sha256"] = [d for d in lock["skill"]["released_history_sha256"] if d != old]
    info = tmp_path / "build-info.json"
    info.write_text(json.dumps(build_info(lock)), encoding="utf-8")
    assert old != "c" * 64 and old not in lock["skill"]["released_history_sha256"]
    written = lock_refresh_main(tmp_path, monkeypatch, "--build-info", info, "--force", lock=lock)
    skill = written["skill"]
    assert skill["history_sha256"] == "c" * 64
    assert skill["released_history_sha256"] == lock["skill"]["released_history_sha256"]
    assert skill["unreleased_history_sha256"] == [*lock["skill"].get("unreleased_history_sha256", []), old]
    recognised_before = {lock["skill"]["history_sha256"], *lock["skill"]["released_history_sha256"],
                         *lock["skill"].get("unreleased_history_sha256", [])}
    recognised_after = {skill["history_sha256"], *skill["released_history_sha256"], *skill["unreleased_history_sha256"]}
    assert recognised_before <= recognised_after  # a repin never drops a digest a bundle shipped
    assert not oso_bundle.skill_problems(written)


def windows_text_mode(monkeypatch) -> None:
    """Path.write_text as on Windows: without ``newline`` a text-mode write turns every "\\n" into "\\r\\n"."""
    original = Path.write_text

    def write_text(self, data, encoding=None, errors=None, newline=None):
        return original(self, data, encoding=encoding, errors=errors, newline="\r\n" if newline is None else newline)
    monkeypatch.setattr(Path, "write_text", write_text)


@pytest.mark.parametrize("args", [("--mark-released",), ("--build-info", "INFO", "--force")],
                         ids=["mark-released", "build-info"])
def test_lock_refresh_writes_the_lock_with_lf_on_every_host(tmp_path, monkeypatch, args):
    info = tmp_path / "build-info.json"
    info.write_text(json.dumps(build_info(LOCK)), encoding="utf-8")
    windows_text_mode(monkeypatch)
    written = lock_refresh_main(tmp_path, monkeypatch, *[info if a == "INFO" else a for a in args])
    raw = (tmp_path / "versions.lock.json").read_bytes()
    assert b"\r" not in raw and raw.endswith(b"}\n")
    assert json.loads(raw) == written


def test_a_repin_of_a_released_skill_keeps_the_lists_as_they_are():
    lock = copy.deepcopy(LOCK)
    released = lock["skill"]["released_history_sha256"][0]
    before = copy.deepcopy(lock["skill"])
    oso_bundle.retire_skill_candidate(lock, released)  # released already: not also unreleased
    assert lock["skill"] == before
    oso_bundle.retire_skill_candidate(lock, "d" * 64)
    oso_bundle.retire_skill_candidate(lock, "d" * 64)  # each digest once
    assert lock["skill"]["unreleased_history_sha256"].count("d" * 64) == 1
    assert not oso_bundle.skill_problems(lock)


def test_the_release_commit_marks_its_skill_released(tmp_path, monkeypatch):
    written = lock_refresh_main(tmp_path, monkeypatch, "--mark-released")
    digest = LOCK["skill"]["history_sha256"]
    assert written["skill"]["released_history_sha256"] == \
        LOCK["skill"]["released_history_sha256"] + ([] if digest in LOCK["skill"]["released_history_sha256"] else [digest])
    again = copy.deepcopy(written)
    oso_bundle.add_released_skill(again, digest)
    assert again == written  # marking twice changes nothing
    lock = copy.deepcopy(LOCK)
    lock["skill"]["unreleased_history_sha256"] = [*lock["skill"].get("unreleased_history_sha256", []), "e" * 64]
    oso_bundle.add_released_skill(lock, "e" * 64)  # a released digest is no longer an unreleased one
    assert "e" * 64 in lock["skill"]["released_history_sha256"]
    assert "e" * 64 not in lock["skill"]["unreleased_history_sha256"]


def test_repository_file_pins_are_current():
    for name, (pinned, actual) in oso_bundle.repo_file_refresh(LOCK).items():
        assert pinned == actual, name


def test_release_notes_name_every_component_and_platform_of_the_lock():
    notes = oso_bundle.release_notes(LOCK, [])
    versions = oso_bundle.tool_versions(LOCK)
    for name, entry in oso_bundle.git_builds(LOCK).items():  # the full local version and where it was built from
        assert f"{entry['version']} (built from {entry['repo'].removesuffix('.git')} @ {entry['commit'][:12]})" in notes
    assert oso_bundle.components(LOCK)["os-optics"] == versions["os-optics"]
    assert oso_bundle.components(LOCK)["os-optics-kit"] == versions["os-optics-kit"]
    for text in (f"os-optics (engine) | {versions['os-optics']}", f"os-optics-lens | {versions['os-optics-lens']}",
                 f"os-optics-kit | {versions['os-optics-kit']}", LOCK["catalog"]["release"],
                 f"{LOCK['dsh']['npm']} {LOCK['dsh']['version']}",
                 f"Node.js | {LOCK['node']['version']}", f"Python | {LOCK['python']['version']}",
                 LOCK["harness"]["commit"][:12]):
        assert text in notes
    for artifact in oso_bundle.release_artifacts(LOCK):
        assert f"`{artifact['file']}`" in notes
    for name in oso_bundle.DEFERRED_TARGETS:
        assert LOCK["platforms"][name]["label"]["en"] in notes.split("Not available yet:")[1]


def test_the_runtime_preview_welcome_is_never_shown():
    """Settings -> Models: the runtime's "DeepSeek Harness 0.2 is still in preview" notice (every locale) is not
    registered in OS Optics; the edit is hash-guarded like every identity edit."""
    overlay = json.loads((REPO / LOCK["identity"]["overlay"]).read_text(encoding="utf-8"))
    edit = next(e for e in overlay["edits"] if e["file"].endswith("dsh-client-ui-settings-models/lib/client.js"))
    assert len(edit["sha256_before"]) == 64
    [(old, new)] = edit["replace"]
    assert "id:`welcome-notice`" in old and "id:`welcome-notice`" in new
    assert new.startswith("if(false)ctx.slots.inject(`settings.onboarding`")


# ------------------------------------------------------------------------------------------------- install scripts

def allowlist(allow, packages):
    lockfile = {"packages": {"": {}, **{f"node_modules/{k}": v for k, v in packages.items()}}}
    return oso_bundle.install_script_allowlist({"allowScripts": allow}, lockfile)


def test_only_allow_listed_install_scripts_run():
    packages = {"koffi": {"version": "3.1.1", "hasInstallScript": True},
                "a/node_modules/protobufjs": {"version": "7.6.6", "hasInstallScript": True},
                "@scope/native": {"version": "1.0.0", "hasInstallScript": True},
                "plain": {"version": "1.0.0"}}
    rebuild, problems = allowlist({"koffi@3.1.1": True, "protobufjs": False, "@scope/native@1.0.0": True}, packages)
    assert rebuild == ["@scope/native@1.0.0", "koffi@3.1.1"] and problems == []


@pytest.mark.parametrize("allow, text", [
    ({"koffi@3.1.1": True}, "protobufjs@7.6.6 has install scripts and no allowScripts entry"),
    ({"koffi@3.1.0": True, "protobufjs": False}, "koffi@3.1.1 has install scripts"),
    ({"koffi": True, "protobufjs": False}, "must name its version"),
    ({"koffi@3.1.1": True, "protobufjs": False, "left-pad@1.0.0": True}, "does not install with install scripts"),
])
def test_the_allow_list_covers_every_scripted_package(allow, text):
    packages = {"koffi": {"version": "3.1.1", "hasInstallScript": True},
                "protobufjs": {"version": "7.6.6", "hasInstallScript": True}}
    assert any(text in p for p in allowlist(allow, packages)[1]), allowlist(allow, packages)


def test_the_repository_allow_list_matches_the_lockfile():
    manifest = json.loads((REPO / LOCK["dsh"]["manifest"]).read_text(encoding="utf-8"))
    lockfile = json.loads((REPO / LOCK["dsh"]["lockfile"]).read_text(encoding="utf-8"))
    rebuild, problems = oso_bundle.install_script_allowlist(manifest, lockfile)
    assert problems == []
    scripted = {f"{key.rsplit('node_modules/', 1)[-1]}@{entry['version']}"
                for key, entry in lockfile["packages"].items() if key and entry.get("hasInstallScript")}
    allowed = {spec for spec, value in manifest["allowScripts"].items() if value}
    assert set(rebuild) == allowed and set(rebuild) <= scripted


def npm_ci_installs(app: Path, lockfile: dict, leave_out: tuple[str, ...] = ()) -> None:
    """What ``npm ci --omit=dev`` leaves in ``app``, as far as the build looks: a package.json for every runtime
    package of the lockfile, at its install path (``leave_out``: names an install lacks)."""
    for key, entry in lockfile.get("packages", {}).items():
        name = key.rsplit("node_modules/", 1)[-1]
        if key.startswith("node_modules/") and not entry.get("dev") and name not in leave_out:
            (app / key).mkdir(parents=True, exist_ok=True)
            (app / key / "package.json").write_text(json.dumps({"name": name}), encoding="utf-8")


@pytest.mark.parametrize("complete", [True, False], ids=["complete", "without-the-launchers-packages"])
def test_the_app_is_installed_without_scripts_then_rebuilt_from_the_allow_list(monkeypatch, tmp_path, complete):
    """npm ci runs without install scripts, then npm rebuild runs the allow-listed ones; an install that lacks a package
    the launcher's import helper loads from app/node_modules (LAUNCHER_NPM_PACKAGES) fails the build."""
    calls = []
    leave_out = () if complete else tuple(oso_bundle.LAUNCHER_NPM_PACKAGES)
    lockfile = json.loads((REPO / LOCK["dsh"]["lockfile"]).read_text(encoding="utf-8"))

    class FakeRuntimes:
        node = Path("node")

        def npm(self, args, cwd, env=None, capture=False):
            calls.append(args)
            if args[0] == "ci":
                npm_ci_installs(Path(cwd), lockfile, leave_out)

        def node_env(self, extra=None):
            return {}

    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.work, builder.lock, builder.computed = tmp_path / "stage", tmp_path, LOCK, {}
    builder.stage.mkdir()
    builder.runtimes = FakeRuntimes()
    monkeypatch.setattr(oso_bundle, "run", lambda *a, **k: types.SimpleNamespace(stdout=LOCK["dsh"]["version"]))
    monkeypatch.setattr(builder, "identity_overlay", lambda app: None, raising=False)
    if leave_out:
        with pytest.raises(oso_bundle.BuildError, match="|".join(f"node_modules/{n}" for n in leave_out)):
            builder.node_app()
        return
    builder.node_app()
    assert calls[0][:4] == ["ci", "--omit=dev", "--ignore-scripts", "--no-audit"]
    assert calls[1][0] == "rebuild" and sorted(calls[1][2:]) == sorted(builder.computed["install_scripts_run"])
    assert all("@" in spec[1:] for spec in calls[1][2:])


def test_build_has_no_unused_version_option():
    with pytest.raises(SystemExit):
        oso_bundle.main(["build", "--version", LOCK["product"]["version"], "--dev"])
