"""The distribution build refuses to run when versions.lock.json disagrees with the repository (issue #1, C9)."""
from __future__ import annotations

import copy
import json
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
    for rel in ("packaging", "workspace/requirements.txt"):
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
    found = problems(strict=True)
    nulls = sorted(p.split(" is not pinned")[0] for p in found if "is not pinned" in p)
    assert len(nulls) == len(found), found
    expected = sorted(name for name, value in (
        *((("builds.os-optics-kit.sha256", LOCK["builds"]["os-optics-kit"]["sha256"]),) if "builds" in LOCK else ()),
        ("catalog.sha256", LOCK["catalog"]["sha256"]),
        ("harness.plugin_sha256", LOCK["harness"]["plugin_sha256"]),
        ("harness.templates_sha256", LOCK["harness"]["templates_sha256"]),
        ("skill.history_sha256", LOCK["skill"]["history_sha256"]),
    ) if value is None)
    assert nulls == expected


def test_the_four_targets_and_the_deferred_one():
    assert LOCK["product"]["targets"] == ["win-x64", "linux-x64", "darwin-arm64", "darwin-x64"]
    assert "linux-arm64" in LOCK["product"]["deferred_targets"]
    assert any("deferred" in p for p in problems(strict=False, target="linux-arm64"))


def test_engine_pins():
    assert LOCK["wheels"]["os-optics"] == "0.17.0"
    assert LOCK["engine_range"] == "os-optics>=0.17,<0.18"
    kit = LOCK.get("builds", {}).get("os-optics-kit")
    if kit is None:  # the published os-optics-kit wheel from PyPI (wheels.os-optics-kit)
        return
    assert kit["version"].startswith(LOCK["wheels"]["os-optics-kit"] + "+git.")
    assert kit["version"].endswith(kit["commit"][:7])
    assert kit["wheel"] == f"os_optics_kit-{kit['version']}-py3-none-any.whl"


@pytest.mark.parametrize("mutate, message", [
    (lambda lock: lock["wheels"].__setitem__("os-optics", "0.15.0"), "pins os-optics==0.17.0"),
    (lambda lock: lock["dsh"].__setitem__("version", "0.2.3"), "resolves @deepseek-ai/dsh"),
    (lambda lock: lock["node"]["sha256"].__setitem__("win-x64", "abc"), "not a valid digest"),
    (lambda lock: lock["python"]["sha256"].__setitem__("linux-x64", None), "python.sha256.linux-x64 is not pinned"),
    (lambda lock: lock["builds"]["os-optics-kit"].__setitem__("commit", "main"), "40-digit commit"),
    (lambda lock: lock["builds"]["os-optics-kit"].__setitem__("version", "0.8.0+git.6a36a05"), "local build"),
    (lambda lock: lock["catalog"].__setitem__("release", "latest"), "catalog release label"),
    (lambda lock: lock.__setitem__("engine_range", "os-optics>=0.15,<0.16"), "outside engine_range"),
    (lambda lock: lock["dsh"].__setitem__("lockfile_sha256", "0" * 64), "packaging/app/package-lock.json has"),
    (lambda lock: lock["product"].__setitem__("targets", ["linux-x64"]), "product.targets"),
    (lambda lock: lock["skill"].pop("released_history_sha256"), "released_history_sha256 must be a list"),
    (lambda lock: lock["skill"].__setitem__("released_history_sha256", ["abc"]), "must be a list of SHA-256"),
    (lambda lock: lock["skill"].__setitem__("released_history_sha256", ["d" * 64]), "must list skill.history_sha256"),
])
def test_each_mismatch_is_refused(mutate, message):
    lock = copy.deepcopy(LOCK)
    if "builds" not in lock and ("40-digit commit" in message or "local build" in message):
        pytest.skip("os-optics-kit is the published wheel: no builds.os-optics-kit to mutate")
    mutate(lock)
    found = problems(lock, strict=True)
    assert any(message in p for p in found), found


def test_edited_repository_files_are_refused(repo):
    assert problems(repo_dir=repo, strict=False) == []
    constraints = repo / "packaging" / "constraints.txt"
    constraints.write_text(constraints.read_text().replace("numpy==", "numpy==9"), encoding="utf-8")
    assert any("constraints_sha256" in p for p in problems(repo_dir=repo, strict=False))


def test_requirements_must_match_the_lock(repo):
    req = repo / "workspace" / "requirements.txt"
    req.write_text(req.read_text().replace("os-optics-kit==0.8.0", "os-optics-kit==0.6.0"), encoding="utf-8")
    assert any("workspace/requirements.txt pins os-optics-kit==0.6.0" in p for p in problems(repo_dir=repo, strict=False))


def test_the_identity_overlay_targets_the_pinned_runtime(repo):
    overlay = repo / "packaging" / "identity" / "overlay.json"
    doc = json.loads(overlay.read_text(encoding="utf-8"))
    doc["dsh_version"] = "0.2.2"
    overlay.write_text(json.dumps(doc), encoding="utf-8")
    lock = copy.deepcopy(LOCK)
    lock["identity"]["overlay_sha256"] = oso_bundle.sha256_file(overlay)
    assert any("is for dsh 0.2.2" in p for p in problems(lock, repo, strict=False))


def test_a_tag_must_be_the_product_version():
    assert problems(strict=False, version="v" + LOCK["product"]["version"]) == []
    assert any("differs from product.version" in p for p in problems(strict=False, version="v9.9.9"))


def test_the_build_stops_before_building_on_a_mismatch(monkeypatch, capsys):
    lock = copy.deepcopy(LOCK)
    lock["wheels"]["os-optics-lens"] = "0.1.0"
    monkeypatch.setattr(oso_bundle, "load_lock", lambda path=None: lock)
    called = []
    monkeypatch.setattr(oso_bundle, "BundleBuilder", lambda *a, **k: called.append(a))
    code = oso_bundle.main(["build", "--target", "linux-x64", "--dev", "--no-catalog"])
    assert code == 2 and not called
    assert "nothing was built" in capsys.readouterr().err


def test_lock_refresh_fills_computed_pins():
    info = {"sources": {"kit": {"sha256": "a" * 64}, "harness": {"plugin_sha256": LOCK["harness"]["plugin_sha256"],
                                                                 "templates_sha256": "b" * 64}},
            "computed": {"skill_history_sha256": "c" * 64, "catalog_sha256": None}}
    changes = oso_bundle.lock_refresh(LOCK, info)
    assert changes["builds.os-optics-kit.sha256"][1] == "a" * 64
    assert "catalog.sha256" not in changes  # a dev build without a catalog computes nothing for it
    lock = copy.deepcopy(LOCK)
    oso_bundle.set_dotted(lock, "skill.history_sha256", "c" * 64)
    assert lock["skill"]["history_sha256"] == "c" * 64
    oso_bundle.add_released_skill(lock, "c" * 64)
    oso_bundle.add_released_skill(lock, "c" * 64)
    assert lock["skill"]["released_history_sha256"] == LOCK["skill"]["released_history_sha256"] + ["c" * 64]


def test_the_released_skill_digests_keep_the_current_one():
    released = LOCK["skill"]["released_history_sha256"]
    assert LOCK["skill"]["history_sha256"] in released and len(set(released)) == len(released)


def test_repository_file_pins_are_current():
    for name, (pinned, actual) in oso_bundle.repo_file_refresh(LOCK).items():
        assert pinned == actual, name


def test_release_notes_name_every_component():
    notes = oso_bundle.release_notes(LOCK, [])
    for text in ("os-optics (engine) | 0.17.0", "os-optics-lens | 0.3.0", "os-optics-kit | 0.8.0", "2026-10-28.1",
                 "@deepseek-ai/dsh 0.2.2-rc.5", "24.24.0", "3.12.16", LOCK["harness"]["commit"][:12]):
        assert text in notes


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
    assert {spec.rsplit("@", 1)[0] for spec in rebuild} == {"@deepseek-ai/dsh-subprocess-local", "koffi", "node-pty"}


def test_the_app_is_installed_without_scripts_then_rebuilt_from_the_allow_list(monkeypatch, tmp_path):
    calls = []

    class FakeRuntimes:
        node = Path("node")

        def npm(self, args, cwd, env=None, capture=False):
            calls.append(args)

        def node_env(self, extra=None):
            return {}

    builder = object.__new__(oso_bundle.BundleBuilder)
    builder.stage, builder.work, builder.lock, builder.computed = tmp_path / "stage", tmp_path, LOCK, {}
    builder.stage.mkdir()
    builder.runtimes = FakeRuntimes()
    monkeypatch.setattr(oso_bundle, "run", lambda *a, **k: types.SimpleNamespace(stdout=LOCK["dsh"]["version"]))
    monkeypatch.setattr(builder, "identity_overlay", lambda app: None, raising=False)
    builder.node_app()
    assert calls[0][:4] == ["ci", "--omit=dev", "--ignore-scripts", "--no-audit"]
    assert calls[1][0] == "rebuild" and sorted(calls[1][2:]) == sorted(builder.computed["install_scripts_run"])
    assert all("@" in spec[1:] for spec in calls[1][2:])


def test_build_has_no_unused_version_option():
    with pytest.raises(SystemExit):
        oso_bundle.main(["build", "--version", "1.0.0", "--dev"])
