"""Hash-pinned inputs of the distribution build: per-target PyPI wheel hashes, the build environment, downloads,
Mach-O detection before signing and the link-free tree of zip bundles (os-optics-agent#1)."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()
HASHES = json.loads((REPO / LOCK["wheels"]["hashes"]).read_text(encoding="utf-8"))
#: os-optics-kit built from git (builds.os-optics-kit): the lock's own entry, else a sample one for the tests below that
#: exercise that path. A release pins the published wheel instead (wheels.os-optics-kit, hashed like any other wheel).
KIT_BUILT = "os-optics-kit" in LOCK.get("builds", {})
GIT_KIT = LOCK["builds"]["os-optics-kit"] if KIT_BUILT else {
    "source": "git", "repo": "https://github.com/JunLin615/os-optics-kit.git",
    "commit": "abde5139a825e4592c7c542b3bab4639c34843d8", "version": "0.7.0+git.abde513",
    "version_file": "tools/os_optics_kit/_version.py", "wheel": "os_optics_kit-0.7.0+git.abde513-py3-none-any.whl",
    "sha256": "9f95d7a616bcddbf3b8da1de4aa0017072a5a1c097859772ed05e18eebfd27c7",
    "build_constraints": "packaging/build-constraints.txt", "build_constraints_sha256": None}
RUNTIME_PINS = oso_bundle.read_pins(REPO / LOCK["wheels"]["constraints"]) | \
    ({} if KIT_BUILT else {"os-optics-kit": LOCK["wheels"]["os-optics-kit"]})
BUILD_PINS = oso_bundle.read_pins(REPO / GIT_KIT["build_constraints"]) if KIT_BUILT else {}


def git_kit_lock():
    lock = copy.deepcopy(LOCK)
    lock.setdefault("builds", {})["os-optics-kit"] = copy.deepcopy(GIT_KIT)
    return lock


def hash_problems(doc, **kwargs):
    options = {"kit_built": KIT_BUILT, "targets": list(oso_bundle.TARGETS), "all_targets": True} | kwargs
    return oso_bundle.wheel_hash_problems(doc, RUNTIME_PINS, BUILD_PINS, **options)


# ------------------------------------------------------------------------------------------------- the hash file

def test_every_target_pins_every_wheel_by_sha256():
    assert hash_problems(HASHES) == []
    for target in oso_bundle.TARGETS:
        runtime = HASHES["runtime"][target]
        assert {"os-optics", "os-optics-lens", "numpy", "scipy", "cadquery-ocp-novtk"} <= set(runtime)
        # built from git: pinned by builds.os-optics-kit.sha256; published: hashed here like every wheel
        assert ("os-optics-kit" in runtime) is not KIT_BUILT
        assert set(HASHES["build"].get(target) or {}) == set(BUILD_PINS)
    assert LOCK["wheels"]["hashes_sha256"] == oso_bundle.sha256_file(REPO / LOCK["wheels"]["hashes"])


def test_the_pinned_wheels_fit_each_targets_oldest_supported_os():
    """A newer build runner would prefer newer wheels (macosx_15_0 on macos-15); the pins keep every platform's floor
    of versions.lock.json (platforms.<target>.floor) working."""
    for target, table in HASHES["runtime"].items():
        spec = oso_bundle.WHEEL_TARGETS[target]
        for entry in table.values():
            name = entry["file"]
            if "platforms" in spec:
                assert name.endswith(tuple(f"{tag}.whl" for tag in spec["platforms"]) + ("none-any.whl",)), name
            elif "glibc" in spec:
                assert "macosx" not in name and "win" not in name and "musllinux" not in name, name
                assert all((2, int(minor)) <= spec["glibc"] for minor in re.findall(r"manylinux_2_(\d+)", name)), name
            else:
                assert all((int(major), int(minor)) <= spec["macos"]
                           for major, minor in re.findall(r"macosx_(\d+)_(\d+)", name)), name


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["runtime"]["win-x64"]["numpy"].__setitem__("version", "0.0.1"),
     f"the constraints pin {RUNTIME_PINS['numpy']}"),
    (lambda d: d["runtime"]["win-x64"]["numpy"].__setitem__("sha256", None), "no valid SHA-256"),
    (lambda d: d["runtime"]["darwin-x64"]["numpy"].__setitem__("file", "scipy-1.18.1-py3-none-any.whl"), "names the file"),
    (lambda d: d["runtime"]["linux-x64"].pop("os-optics"), "os-optics is missing"),
    (lambda d: d["runtime"].pop("darwin-arm64"), "runtime.darwin-arm64: no wheel hashes"),
    (lambda d: d["runtime"]["linux-x64"].__setitem__("requests", {"version": "2", "file": "x.whl", "sha256": "0" * 64}),
     "requests is not pinned"),
    (lambda d: d.__setitem__("index", "https://mirror.example/simple"), "index must be"),
])
def test_hash_file_mismatches_are_refused(mutate, message):
    doc = copy.deepcopy(HASHES)
    mutate(doc)
    found = hash_problems(doc)
    assert any(message in p for p in found), found


def test_the_wheels_are_chosen_for_the_bundled_python():
    assert HASHES["python"] == LOCK["python"]["version"]
    doc = copy.deepcopy(HASHES)
    doc["python"] = "3.0.0"
    assert any("chosen for Python 3.0.0" in p for p in hash_problems(doc, python_version=LOCK["python"]["version"]))


def test_check_lock_refuses_an_edited_hash_file(tmp_path):
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if (REPO / rel).is_dir() else shutil.copy2)(REPO / rel, dest)
    path = tmp_path / LOCK["wheels"]["hashes"]
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["runtime"]["win-x64"]["scipy"]["sha256"] = "f" * 64
    path.write_text(json.dumps(doc), encoding="utf-8")
    found = oso_bundle.check_lock(LOCK, tmp_path, strict=False)
    assert any("wheels.hashes_sha256" in p for p in found), found


def test_hashed_requirements_are_in_require_hashes_form():
    text = oso_bundle.hashed_requirements(HASHES["runtime"]["linux-x64"], ["os-optics-kit[plot]==1+g --hash=sha256:ab"])
    lines = text.splitlines()
    assert lines[-1] == "os-optics-kit[plot]==1+g --hash=sha256:ab"
    numpy = HASHES["runtime"]["linux-x64"]["numpy"]
    assert numpy["version"] == RUNTIME_PINS["numpy"]
    assert f"numpy=={numpy['version']} --hash=sha256:{numpy['sha256']}" in lines
    assert all(" --hash=sha256:" in line for line in lines)


# ------------------------------------------------------------------------------------------------- lock-refresh --wheels

def tags_module():
    return oso_bundle._packaging_modules()


def test_wheel_selection_follows_the_target_tags():
    _, _, tags, utils = tags_module()
    names = ["numpy-2.5.5-cp312-cp312-macosx_14_0_arm64.whl", "numpy-2.5.5-cp312-cp312-macosx_11_0_arm64.whl",
             "numpy-2.5.5-cp312-cp312-macosx_14_0_x86_64.whl", "numpy-2.5.5-cp312-cp312-macosx_10_13_x86_64.whl",
             "numpy-2.5.5-cp312-cp312-manylinux_2_34_x86_64.whl",
             "numpy-2.5.5-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
             "numpy-2.5.5-cp312-cp312-win_amd64.whl", "numpy-2.5.5-cp313-cp313-win_amd64.whl"]
    files = [{"filename": f, "packagetype": "bdist_wheel", "digests": {"sha256": f"{i:064x}"}} for i, f in enumerate(names)]
    files.append({"filename": "numpy-2.5.5.tar.gz", "packagetype": "sdist", "digests": {"sha256": "0" * 64}})
    pick = {t: oso_bundle.select_wheel(files, oso_bundle.target_wheel_tags(t, "3.12.16", tags), utils)["file"]
            for t in oso_bundle.TARGETS}
    assert pick == {"darwin-arm64": names[1], "darwin-x64": names[3], "linux-x64": names[5], "win-x64": names[6]}


def test_no_fitting_wheel_is_none():
    _, _, tags, utils = tags_module()
    files = [{"filename": "x-1-cp312-cp312-macosx_14_0_arm64.whl", "packagetype": "bdist_wheel",
              "digests": {"sha256": "0" * 64}}]
    assert oso_bundle.select_wheel(files, oso_bundle.target_wheel_tags("darwin-arm64", "3.12.16", tags), utils) is None


def fake_pypi(requires: dict[str, list[str]], pins: dict[str, str]):
    def release(name, version):
        assert pins[name] == version
        stem = name.replace("-", "_")
        return {"info": {"name": name, "version": version, "requires_dist": requires.get(name)},
                "urls": [{"filename": f"{stem}-{version}-py3-none-any.whl", "packagetype": "bdist_wheel",
                          "digests": {"sha256": oso_bundle.hashlib.sha256(f"{name}{version}".encode()).hexdigest()}}]}
    return release


def mini_repo(tmp_path, constraints: str, build: str = "hatchling==1.0\n") -> tuple[dict, Path]:
    (tmp_path / "packaging").mkdir()
    (tmp_path / "packaging" / "constraints.txt").write_text(constraints, encoding="utf-8")
    (tmp_path / "packaging" / "build-constraints.txt").write_text(build, encoding="utf-8")
    lock = git_kit_lock()
    lock["builds"]["os-optics-kit"]["sha256"] = None
    return lock, tmp_path


def kit_wheel(tmp_path, requires: list[str]) -> Path:
    path = tmp_path / "os_optics_kit-0.7.0+git.x-py3-none-any.whl"
    meta = "Metadata-Version: 2.1\nName: os-optics-kit\nVersion: 0.7.0+git.x\n" + \
        "".join(f"Requires-Dist: {r}\n" for r in requires)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("os_optics_kit-0.7.0+git.x.dist-info/METADATA", meta)
    return path


def test_wheel_hashes_follow_each_targets_markers(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "numpy": "2.5.5", "colorama": "0.4.6",
            "matplotlib": "3.11.2", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "".join(f"{n}=={v}\n" for n, v in pins.items() if n != "hatchling"))
    requires = {"os-optics": ["numpy>=2", "colorama; sys_platform == 'win32'"], "os-optics-lens": ["os-optics>=0.16"]}
    wheel = kit_wheel(tmp_path, ["os-optics>=0.16", "matplotlib>=3.8; extra == 'plot'", "pandas; extra == 'excel'"])
    doc = oso_bundle.compute_wheel_hashes(lock, repo, kit_wheel=wheel, release=fake_pypi(requires, pins))
    assert set(doc["runtime"]["win-x64"]) == {"os-optics", "os-optics-lens", "numpy", "colorama", "matplotlib"}
    assert set(doc["runtime"]["linux-x64"]) == {"os-optics", "os-optics-lens", "numpy", "matplotlib"}
    assert set(doc["build"]["darwin-arm64"]) == {"hatchling"}
    assert doc["index"] == oso_bundle.PYPI_INDEX


def test_an_unpinned_dependency_stops_lock_refresh(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "os-optics==0.16.0\nos-optics-lens==0.2.0\n")
    requires = {"os-optics": ["requests>=2"]}
    with pytest.raises(oso_bundle.BuildError, match="requests .* is not pinned"):
        oso_bundle.compute_wheel_hashes(lock, repo, kit_wheel=kit_wheel(tmp_path, []),
                                        release=fake_pypi(requires, pins))


def test_a_constraint_outside_a_requirement_stops_lock_refresh(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "numpy": "1.26.0", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "os-optics==0.16.0\nos-optics-lens==0.2.0\nnumpy==1.26.0\n")
    with pytest.raises(oso_bundle.BuildError, match="needs numpy>=2"):
        oso_bundle.compute_wheel_hashes(lock, repo, kit_wheel=kit_wheel(tmp_path, []),
                                        release=fake_pypi({"os-optics": ["numpy>=2"]}, pins))


def test_lock_refresh_needs_the_kit_wheel_it_pins(tmp_path):
    with pytest.raises(oso_bundle.BuildError, match="--kit-wheel"):
        oso_bundle.compute_wheel_hashes(git_kit_lock(), REPO, kit_wheel=None, release=lambda *a: pytest.fail("no PyPI"))
    with pytest.raises(oso_bundle.BuildError, match="not the pinned os-optics-kit wheel"):
        oso_bundle.compute_wheel_hashes(git_kit_lock(), REPO, kit_wheel=kit_wheel(tmp_path, []),
                                        release=lambda *a: pytest.fail("no PyPI"))


# ------------------------------------------------------------------------------------------------- build inputs

def test_the_build_environment_drops_pip_index_settings(monkeypatch):
    for name, value in (("PIP_INDEX_URL", "https://mirror.example/simple"), ("PIP_EXTRA_INDEX_URL", "https://x"),
                        ("PIP_FIND_LINKS", "/tmp/w"), ("PIP_TRUSTED_HOST", "x"), ("pip_no_binary", ":all:"),
                        ("PIP_CERT", "/etc/ca.pem"), ("PYTHONPATH", "/x")):
        monkeypatch.setenv(name, value)
    env = oso_bundle.clean_env()
    assert not {"PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_FIND_LINKS", "PIP_TRUSTED_HOST", "pip_no_binary",
                "PYTHONPATH"} & set(env)
    assert env["PIP_CERT"] == "/etc/ca.pem" and env["PIP_CONFIG_FILE"] == os.devnull


@pytest.mark.parametrize("pin", [None, "abc", ""])
def test_a_download_without_a_pinned_hash_is_never_started(tmp_path, monkeypatch, pin):
    monkeypatch.setattr(oso_bundle.urllib.request, "urlopen", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(oso_bundle.BuildError, match="no pinned SHA-256"):
        oso_bundle.fetch("https://nodejs.org/dist/x.tar.gz", pin, tmp_path, "x.tar.gz")
    assert not (tmp_path / "x.tar.gz").exists()


def test_downloaded_wheels_are_checked_against_the_pins(tmp_path):
    (tmp_path / "a-1-py3-none-any.whl").write_bytes(b"a")
    good = {"a-1-py3-none-any.whl": oso_bundle.hashlib.sha256(b"a").hexdigest()}
    oso_bundle.verify_wheel_files(tmp_path, good)
    with pytest.raises(oso_bundle.BuildError, match="SHA-256 mismatch"):
        oso_bundle.verify_wheel_files(tmp_path, {"a-1-py3-none-any.whl": "0" * 64})
    (tmp_path / "b-1-py3-none-any.whl").write_bytes(b"b")
    with pytest.raises(oso_bundle.BuildError, match="unexpected"):
        oso_bundle.verify_wheel_files(tmp_path, good)


def test_the_build_refuses_a_hash_file_the_lock_does_not_pin(tmp_path):
    lock = copy.deepcopy(LOCK)
    lock["wheels"]["hashes_sha256"] = "0" * 64
    with pytest.raises(oso_bundle.BuildError, match="wheels.hashes_sha256"):
        oso_bundle.wheel_hash_table(lock, "runtime", "linux-x64")
    assert oso_bundle.wheel_hash_table(LOCK, "runtime", "linux-x64") == HASHES["runtime"]["linux-x64"]


# ------------------------------------------------------------------------------------------------- Mach-O, links

@pytest.mark.parametrize("head, macho", [
    (b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01\x00\x00\x00\x00", True),           # 64-bit Mach-O (arm64)
    (b"\xce\xfa\xed\xfe\x07\x00\x00\x00\x03\x00\x00\x00", True),           # 32-bit Mach-O
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x02\x01\x00\x00\x07", True),           # fat: 2 slices, first x86_64
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x02\x01\x00\x00\x0c", True),           # fat: first arm64
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x41\x00\x0a\x07\x00", False),          # Java class file, version 65.0
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x34\x00\x1f\x0a\x00", False),          # Java class file, version 52.0
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x02\x00\x00\x00\x99", False),          # unknown CPU
    (b"\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00", False),
    (b"\xca\xfe", False),
])
def test_only_mach_o_files_are_signed(head, macho):
    assert oso_bundle.is_macho(head) is macho


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links stand in for junctions")
def test_links_become_real_folders_in_zip_bundles(tmp_path):
    root = tmp_path / "OSO-0.1.0-win-x64"
    store = root / "data" / "dsh" / "profiles" / "web" / "node_modules" / ".pnpm" / "p@1" / "node_modules" / "p"
    store.mkdir(parents=True)
    (store / "index.js").write_text("plugin", encoding="utf-8")
    (store / "lib").mkdir()
    (store / "lib" / "a.js").write_text("a", encoding="utf-8")
    link = root / "data" / "dsh" / "profiles" / "web" / "node_modules" / "p"
    link.symlink_to(Path(".pnpm") / "p@1" / "node_modules" / "p", target_is_directory=True)
    (root / "alias.txt").symlink_to("data/dsh/profiles/web/node_modules/.pnpm/p@1/node_modules/p/index.js")
    with pytest.raises(oso_bundle.BuildError, match="link"):
        oso_bundle.write_zip(root, tmp_path / "before.zip", 1_700_000_000)
    replaced = oso_bundle.materialize_links(root)
    assert replaced == ["alias.txt", "data/dsh/profiles/web/node_modules/p"]
    assert not link.is_symlink() and (link / "lib" / "a.js").read_text() == "a"
    assert oso_bundle.find_links(root) == []
    oso_bundle.write_zip(root, tmp_path / "bundle.zip", 1_700_000_000)
    with zipfile.ZipFile(tmp_path / "bundle.zip") as zf:
        assert zf.read("OSO-0.1.0-win-x64/data/dsh/profiles/web/node_modules/p/index.js") == b"plugin"
        assert zf.read("OSO-0.1.0-win-x64/alias.txt") == b"plugin"


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links stand in for junctions")
def test_a_link_out_of_the_bundle_is_refused(tmp_path):
    outside = tmp_path / "build-machine-store"
    outside.mkdir()
    root = tmp_path / "OSO"
    root.mkdir()
    (root / "p").symlink_to(outside, target_is_directory=True)
    with pytest.raises(oso_bundle.BuildError, match="outside the bundle"):
        oso_bundle.materialize_links(root)
    inner = root / "q"
    inner.mkdir()
    (root / "p").unlink()
    (inner / "up").symlink_to(outside, target_is_directory=True)
    (root / "p").symlink_to(inner, target_is_directory=True)
    with pytest.raises(oso_bundle.BuildError, match="outside the bundle"):
        oso_bundle.materialize_links(root)


def test_junctions_are_detected_by_their_reparse_attribute(monkeypatch, tmp_path):
    folder = tmp_path / "junction"
    folder.mkdir()
    real_lstat = os.lstat

    class Stat:
        def __init__(self, st):
            self.st_mode = st.st_mode
            self.st_file_attributes = 0x400 | 0x10

    monkeypatch.setattr(oso_bundle.os.path, "isjunction", lambda p: False, raising=False)
    monkeypatch.setattr(oso_bundle.os, "lstat", lambda p: Stat(real_lstat(p)) if Path(p) == folder else real_lstat(p))
    assert oso_bundle.is_link(folder)
    assert not oso_bundle.is_link(tmp_path)


@pytest.mark.skipif(not KIT_BUILT, reason="the lock pins the published os-optics-kit wheel: no build constraints")
def test_build_hashes_cover_exactly_the_build_constraints():
    doc = copy.deepcopy(HASHES)
    doc["build"]["win-x64"].pop("hatchling")
    assert any("exactly the build constraints" in p for p in hash_problems(doc))
