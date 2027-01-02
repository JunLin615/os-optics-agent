"""Hash-pinned inputs of the distribution build: per-target PyPI wheel hashes, the build environment, downloads,
Mach-O detection before signing and the link-free tree of zip bundles (os-optics-agent#1)."""
from __future__ import annotations

import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import REPO

sys.path.insert(0, str(REPO / "tools"))
import oso_bundle  # noqa: E402

LOCK = oso_bundle.load_lock()
HASHES = json.loads((REPO / LOCK["wheels"]["hashes"]).read_text(encoding="utf-8"))
#: The packages the lock builds from git (builds.<name>): pinned by their own wheel SHA-256, never in the hash file. A
#: package the lock does not build uses its published wheel (wheels.<name>), hashed per target like any PyPI wheel.
BUILT = set(oso_bundle.git_builds(LOCK))
#: A git build of each GIT_BUILDABLE package for the tests below that exercise that path: the lock's own entry, else a
#: sample one.
SAMPLE_BUILDS = {
    "os-optics": {"source": "git", "repo": "https://github.com/JunLin615/os-optics.git",
                  "commit": "950925673433e228acf230bbe9ad228b9c0576e0", "version": "0.17.0+git.9509256",
                  "version_file": "src/os_optics/_version.py", "wheel": "os_optics-0.17.0+git.9509256-py3-none-any.whl",
                  "sha256": None, "build_constraints": "packaging/build-constraints.txt", "build_constraints_sha256": None},
    "os-optics-kit": {"source": "git", "repo": "https://github.com/JunLin615/os-optics-kit.git",
                      "commit": "abde5139a825e4592c7c542b3bab4639c34843d8", "version": "0.7.0+git.abde513",
                      "version_file": "tools/os_optics_kit/_version.py",
                      "wheel": "os_optics_kit-0.7.0+git.abde513-py3-none-any.whl", "sha256": None,
                      "build_constraints": "packaging/build-constraints.txt", "build_constraints_sha256": None},
    "os-optics-lens": {"source": "git", "repo": "https://github.com/JunLin615/os-optics-lens.git",
                       "commit": "ad02fc88355209fef046b68b158322a6851bb5a5", "version": "0.3.0+git.ad02fc8",
                       "version_file": "src/os_optics_lens/__init__.py",
                       "wheel": "os_optics_lens-0.3.0+git.ad02fc8-py3-none-any.whl", "sha256": None,
                       "build_constraints": "packaging/build-constraints.txt", "build_constraints_sha256": None},
}
GIT_BUILDS = {name: {key: value for key, value in oso_bundle.git_builds(LOCK).get(name, sample).items()
                     if key != "first_party"}  # the copy's lock of oso_mains, which runs these tests too, has it
              for name, sample in SAMPLE_BUILDS.items()}
GIT_KIT = GIT_BUILDS["os-optics-kit"]
RUNTIME_PINS = oso_bundle.runtime_pin_table(LOCK)
BUILD_PINS = oso_bundle.build_pin_table(LOCK)


def git_kit_lock():
    lock = copy.deepcopy(LOCK)
    lock.setdefault("builds", {})["os-optics-kit"] = copy.deepcopy(GIT_KIT)
    return lock


def hash_problems(doc, **kwargs):
    options = {"built": BUILT, "targets": list(oso_bundle.TARGETS), "all_targets": True} | kwargs
    return oso_bundle.wheel_hash_problems(doc, RUNTIME_PINS, BUILD_PINS, **options)


# ------------------------------------------------------------------------------------------------- the hash file

def test_every_target_pins_every_wheel_by_sha256():
    assert hash_problems(HASHES) == []
    for target in oso_bundle.TARGETS:
        runtime = HASHES["runtime"][target]
        assert {"numpy", "scipy", "cadquery-ocp-novtk"} <= set(runtime)
        # built from git: pinned by builds.<name>.sha256; published: hashed here like every wheel
        for name in oso_bundle.TOOLS:
            assert (name in runtime) is (name not in BUILT), name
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


@pytest.mark.parametrize("name", sorted(oso_bundle.TOOLS))
def test_a_published_tool_without_a_hash_is_refused(name):
    doc = copy.deepcopy(HASHES)
    doc["runtime"]["linux-x64"].pop(name, None)
    assert any(f"runtime.linux-x64: {name} is missing" in p for p in hash_problems(doc, built=BUILT - {name}))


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
    files.insert(0, {**files[6], "yanked": True, "filename": "numpy-2.5.5-1-cp312-cp312-win_amd64.whl"})
    pick = {t: oso_bundle.select_wheel(files, oso_bundle.target_wheel_tags(t, "3.12.16", tags), utils)["file"]
            for t in oso_bundle.TARGETS}
    assert pick == {"darwin-arm64": names[1], "darwin-x64": names[3], "linux-x64": names[5], "win-x64": names[6]}


def test_no_fitting_wheel_is_none():
    _, _, tags, utils = tags_module()
    files = [{"filename": "x-1-cp312-cp312-macosx_14_0_arm64.whl", "packagetype": "bdist_wheel",
              "digests": {"sha256": "0" * 64}}]
    assert oso_bundle.select_wheel(files, oso_bundle.target_wheel_tags("darwin-arm64", "3.12.16", tags), utils) is None


@pytest.mark.parametrize("tag, reason, expected", [
    ("py3-none-any", "licence correction", "yanked: licence correction"),
    ("py3-none-any", None, "yanked: no reason given"),
    ("py3-none-win32", "unrelated", "PyPI has no wheel"),
])
def test_lock_refresh_reports_only_compatible_yanks(monkeypatch, capsys, tag, reason, expected):
    def response(url, timeout):
        name, version = url.split("/")[-3:-1]
        item = {"packagetype": "bdist_wheel", "filename": f"{name.replace('-', '_')}-{version}-{tag}.whl",
                "yanked": True, "yanked_reason": reason}
        return io.BytesIO(json.dumps({"info": {"name": name, "version": version}, "urls": [item]}).encode())

    # A published-only lock has no build backend to resolve. Exercise a git build on either kind of lock.
    monkeypatch.setattr(oso_bundle, "load_lock", git_kit_lock)
    monkeypatch.setattr(oso_bundle.urllib.request, "urlopen", response)
    assert oso_bundle.main(["lock-refresh", "--wheels", "--only-backend"]) == 2
    assert expected in capsys.readouterr().err


def fake_pypi(requires: dict[str, list[str]], pins: dict[str, str]):
    def release(name, version):
        assert pins[name] == version
        stem = name.replace("-", "_")
        return {"info": {"name": name, "version": version, "requires_dist": requires.get(name)},
                "urls": [{"filename": f"{stem}-{version}-py3-none-any.whl", "packagetype": "bdist_wheel",
                          "digests": {"sha256": oso_bundle.hashlib.sha256(f"{name}{version}".encode()).hexdigest()}}]}
    return release


def mini_repo(tmp_path, constraints: str, build: str = "hatchling==1.0\n", built=("os-optics-kit",)) -> tuple[dict, Path]:
    """A repository with these constraints and a lock that builds ``built`` from git (null wheel pins). A
    GIT_BUILDABLE package written as a constraint is the lock's published wheel (wheels.<name>); as in the repository,
    constraints.txt itself keeps only the CONSTRAINED ones."""
    lock = copy.deepcopy(LOCK)
    lines = []
    for line in constraints.splitlines():
        name, _, version = line.partition("==")
        if name in oso_bundle.GIT_BUILDABLE:
            lock["wheels"][name] = version
        if name not in oso_bundle.GIT_BUILDABLE or name in oso_bundle.CONSTRAINED:
            lines.append(line + "\n")
    (tmp_path / "packaging").mkdir()
    (tmp_path / "packaging" / "constraints.txt").write_text("".join(lines), encoding="utf-8")
    (tmp_path / "packaging" / "build-constraints.txt").write_text(build, encoding="utf-8")
    lock["builds"] = {name: dict(GIT_BUILDS[name], sha256=None) for name in built}
    for name, entry in lock["builds"].items():
        lock["wheels"][name] = entry["version"].split("+")[0]
    return lock, tmp_path


def fake_wheel(tmp_path, name: str, version: str, requires: list[str]) -> Path:
    stem = name.replace("-", "_")
    path = tmp_path / f"{stem}-{version}-py3-none-any.whl"
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + \
        "".join(f"Requires-Dist: {r}\n" for r in requires)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{stem}-{version}.dist-info/METADATA", meta)
    return path


def kit_wheel(tmp_path, requires: list[str]) -> Path:
    return fake_wheel(tmp_path, "os-optics-kit", GIT_KIT["version"], requires)


def test_wheel_hashes_follow_each_targets_markers(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "numpy": "2.5.5", "colorama": "0.4.6",
            "matplotlib": "3.11.2", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "".join(f"{n}=={v}\n" for n, v in pins.items() if n != "hatchling"))
    requires = {"os-optics": ["numpy>=2", "colorama; sys_platform == 'win32'"], "os-optics-lens": ["os-optics>=0.16"]}
    wheel = kit_wheel(tmp_path, ["os-optics>=0.16", "matplotlib>=3.8; extra == 'plot'", "pandas; extra == 'excel'"])
    doc = oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics-kit": wheel},
                                          release=fake_pypi(requires, pins))
    assert set(doc["runtime"]["win-x64"]) == {"os-optics", "os-optics-lens", "numpy", "colorama", "matplotlib"}
    assert set(doc["runtime"]["linux-x64"]) == {"os-optics", "os-optics-lens", "numpy", "matplotlib"}
    assert set(doc["build"]["darwin-arm64"]) == {"hatchling"}
    assert doc["index"] == oso_bundle.PYPI_INDEX


def test_an_unpinned_dependency_stops_lock_refresh(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "os-optics==0.16.0\nos-optics-lens==0.2.0\n")
    requires = {"os-optics": ["requests>=2"]}
    with pytest.raises(oso_bundle.BuildError, match="requests .* is not pinned"):
        oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics-kit": kit_wheel(tmp_path, [])},
                                        release=fake_pypi(requires, pins))


def test_a_constraint_outside_a_requirement_stops_lock_refresh(tmp_path):
    pins = {"os-optics": "0.16.0", "os-optics-lens": "0.2.0", "numpy": "1.26.0", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "os-optics==0.16.0\nos-optics-lens==0.2.0\nnumpy==1.26.0\n")
    with pytest.raises(oso_bundle.BuildError, match="needs numpy>=2"):
        oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics-kit": kit_wheel(tmp_path, [])},
                                        release=fake_pypi({"os-optics": ["numpy>=2"]}, pins))


@pytest.mark.parametrize("name", sorted(oso_bundle.GIT_BUILDABLE))
def test_lock_refresh_needs_the_wheel_of_each_git_build_it_pins(tmp_path, name):
    lock = copy.deepcopy(LOCK)
    lock["builds"] = {name: dict(GIT_BUILDS[name], sha256="0" * 64)}
    with pytest.raises(oso_bundle.BuildError, match=oso_bundle.GIT_WHEEL_OPTIONS[name]):
        oso_bundle.compute_wheel_hashes(lock, REPO, built_wheels={}, release=lambda *a: pytest.fail("no PyPI"))
    wheel = fake_wheel(tmp_path, name, GIT_BUILDS[name]["version"], [])
    with pytest.raises(oso_bundle.BuildError, match=f"not the pinned {name} wheel"):
        oso_bundle.compute_wheel_hashes(lock, REPO, built_wheels={name: wheel}, release=lambda *a: pytest.fail("no"))
    lock["builds"][name]["sha256"] = None  # any wheel, but it must be the version the lock names
    other = fake_wheel(tmp_path / "other", name, "0.0.1", []) if (tmp_path / "other").mkdir() is None else None
    with pytest.raises(oso_bundle.BuildError, match=f"builds.{name}.version"):
        oso_bundle.compute_wheel_hashes(lock, REPO, built_wheels={name: other}, release=lambda *a: pytest.fail("no"))


def test_a_git_built_engine_is_not_hashed_and_its_wheel_gives_its_requirements(tmp_path):
    """builds.os-optics (owner, 2026-12-16: the theme-capable engine ships without a release): the runtime tables carry
    no os-optics row; the engine's requirements come from the built wheel and the Kit's os-optics requirement is
    checked against the engine's local version."""
    pins = {"os-optics-lens": "0.2.0", "numpy": "2.5.5", "scipy": "1.18.1", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "".join(f"{n}=={v}\n" for n, v in pins.items() if n != "hatchling"),
                           built=("os-optics", "os-optics-kit"))
    engine = lock["builds"]["os-optics"]
    engine_wheel = fake_wheel(tmp_path, "os-optics", engine["version"], ["numpy>=2", "scipy>=1.16"])
    major, minor = (int(x) for x in engine["version"].split(".")[:2])
    kit = kit_wheel(tmp_path, [f"os-optics>={major}.{minor},<{major}.{minor + 1}"])
    doc = oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics": engine_wheel, "os-optics-kit": kit},
                                          release=fake_pypi({}, pins))
    for target in oso_bundle.TARGETS:
        assert set(doc["runtime"][target]) == {"os-optics-lens", "numpy", "scipy"}
    runtime = oso_bundle.read_pins(repo / "packaging" / "constraints.txt")
    assert oso_bundle.wheel_hash_problems(doc, runtime, {"hatchling": "1.0"}, built={"os-optics", "os-optics-kit"},
                                          targets=list(oso_bundle.TARGETS), all_targets=True) == []
    # a Kit that needs another engine minor than the built one stops the refresh
    kit = kit_wheel(tmp_path, [f"os-optics>={major}.{minor + 1}"])
    with pytest.raises(oso_bundle.BuildError, match="the lock installs os-optics"):
        oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics": engine_wheel, "os-optics-kit": kit},
                                        release=fake_pypi({}, pins))


def test_a_development_check_resolves_one_target_and_a_release_refuses_its_file(tmp_path):
    """One host's table is resolved; the others stay the file's, without the packages now built from git."""
    pins = {"os-optics-lens": "0.2.0", "numpy": "2.5.5", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "".join(f"{n}=={v}\n" for n, v in pins.items() if n != "hatchling"),
                           built=("os-optics", "os-optics-kit"))
    row = {"version": "1", "file": "x", "sha256": "0" * 64}
    before = {"runtime": {t: {"os-optics": row, "scipy": row} for t in oso_bundle.TARGETS},
              "build": {t: {"hatchling": row} for t in oso_bundle.TARGETS}}
    (repo / lock["wheels"]["hashes"]).write_text(json.dumps(before), encoding="utf-8")
    wheels = {"os-optics": fake_wheel(tmp_path, "os-optics", lock["builds"]["os-optics"]["version"], ["numpy>=2"]),
              "os-optics-kit": kit_wheel(tmp_path, [])}
    oso_bundle.refresh_wheel_hashes(lock, wheels, write=True, repo=repo, release=fake_pypi({}, pins),
                                    only_target="linux-x64")
    doc = json.loads((repo / lock["wheels"]["hashes"]).read_text(encoding="utf-8"))
    assert set(doc["runtime"]["linux-x64"]) == {"numpy", "os-optics-lens"}
    assert doc["runtime"]["win-x64"] == {"scipy": row} and doc["build"]["win-x64"] == {"hatchling": row}
    assert any("linux-x64 only" in p for p in oso_bundle.development_problems(lock, repo))
    oso_bundle.refresh_wheel_hashes(lock, wheels, write=True, repo=repo, release=fake_pypi({}, pins))
    assert oso_bundle.development_problems(lock, repo) == []


def test_the_build_backend_is_hashed_before_the_first_git_build(tmp_path):
    """A lock whose packages were all published hashes no build backend, and `sources` needs it before a wheel exists."""
    pins = {"os-optics-lens": "0.2.0", "numpy": "2.5.5", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "os-optics-lens==0.2.0\nnumpy==2.5.5\n", built=("os-optics", "os-optics-kit"))
    row = {"version": "1", "file": "x", "sha256": "0" * 64}
    before = {"schema": oso_bundle.WHEEL_HASHES_SCHEMA, "schema_version": 1, "index": oso_bundle.PYPI_INDEX,
              "runtime": {t: {"numpy": row} for t in oso_bundle.TARGETS}, "build": {t: {} for t in oso_bundle.TARGETS}}
    path = repo / lock["wheels"]["hashes"]
    path.write_text(json.dumps(before), encoding="utf-8")
    oso_bundle.refresh_wheel_hashes(lock, {}, write=True, repo=repo, release=fake_pypi({}, pins), only_backend=True)
    after = json.loads(path.read_text(encoding="utf-8"))
    assert {key: after[key] for key in before if key != "build"} == {k: v for k, v in before.items() if k != "build"}
    assert oso_bundle.wheel_hash_problems(after, {}, {"hatchling": "1.0"}, targets=list(oso_bundle.TARGETS),
                                          all_targets=True, sections=("build",)) == []


@pytest.mark.parametrize("version, wanted", [("0.18.2+git.abc1234", None), ("0.19.0+git.abc1234", "0.19.0+git.abc1234")])
def test_only_a_range_that_leaves_the_engine_out_follows_it(tmp_path, version, wanted):
    path = tmp_path / "pyproject.toml"
    text = ('[project]\nname = "x"\ndependencies = ["os-optics>=0.18,<0.19", "ezdxf>=1.4,<2; python_version < \'4\'"]\n'
            '[project.optional-dependencies]\nengine = [\'os-optics[protected]>=0.15,<0.19\']\n')
    path.write_bytes(text.encode())
    replaced = oso_bundle.pin_first_party(path, {"os-optics": version})
    if wanted is None:
        assert replaced == {} and path.read_bytes() == text.encode()
        return
    project = oso_bundle.tomllib.loads(path.read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == [f"os-optics=={wanted}", "ezdxf>=1.4,<2; python_version < '4'"]
    assert project["optional-dependencies"] == {"engine": [f"os-optics[protected]=={wanted}"]}
    assert "os-optics" in replaced


def test_the_hash_file_refuses_a_row_for_a_git_built_package():
    doc = copy.deepcopy(HASHES)
    extra = {"version": "0.0.1", "file": "os_optics-0.0.1-py3-none-any.whl", "sha256": "0" * 64}
    for name in oso_bundle.GIT_BUILDABLE:
        found = oso_bundle.wheel_hash_problems(doc | {"runtime": {t: {**doc["runtime"][t], name: extra}
                                                                   for t in doc["runtime"]}},
                                               RUNTIME_PINS, BUILD_PINS, built={name}, targets=list(oso_bundle.TARGETS),
                                               all_targets=False)
        assert any(f"{name} is built from git (builds.{name}), not hashed here" in p for p in found), found


def test_deleting_a_git_build_returns_to_the_published_wheel(tmp_path):
    """The published-wheel option stays (owner, 2026-12-16; builds.note): without builds.os-optics, lock-refresh
    --wheels hashes the published engine wheel (wheels.os-optics) for every target again, and the hash file then passes
    with the Kit alone built from git."""
    pins = {"os-optics-lens": "0.2.0", "numpy": "2.5.5", "hatchling": "1.0"}
    lock, repo = mini_repo(tmp_path, "".join(f"{n}=={v}\n" for n, v in pins.items() if n != "hatchling"),
                           built=("os-optics", "os-optics-kit"))
    published = lock["wheels"]["os-optics"]
    assert lock["builds"]["os-optics"]["version"].startswith(published + "+git.")
    del lock["builds"]["os-optics"]
    kit = kit_wheel(tmp_path, [f"os-optics=={published}"])
    doc = oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={"os-optics-kit": kit},
                                          release=fake_pypi({"os-optics": ["numpy>=2"]},
                                                            pins | {"os-optics": published}))
    for target in oso_bundle.TARGETS:
        row = doc["runtime"][target]["os-optics"]
        assert row["version"] == published and row["file"].startswith(f"os_optics-{published}-")
    assert oso_bundle.wheel_hash_problems(doc, oso_bundle.runtime_pin_table(lock, repo), {"hatchling": "1.0"},
                                          built=set(oso_bundle.git_builds(lock)), targets=list(oso_bundle.TARGETS),
                                          all_targets=True) == []
    # the engine wheel is no longer asked for: a stray one is not needed (and the Kit's is still)
    with pytest.raises(oso_bundle.BuildError, match=oso_bundle.GIT_WHEEL_OPTIONS["os-optics-kit"]):
        oso_bundle.compute_wheel_hashes(lock, repo, built_wheels={}, release=fake_pypi({}, pins))


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_the_local_version_is_written_byte_for_byte(tmp_path, newline):
    """Only the version string changes: the commit's line endings stay (a text-mode rewrite on Windows turns LF into
    CRLF and so gives another wheel SHA-256 than the Linux sources job)."""
    lines = ["# version", '__version__ = "0.17.0"', 'x = "0.17.0"', ""]
    path = tmp_path / "_version.py"
    path.write_bytes(newline.join(lines).encode())
    oso_bundle.set_local_version(path, "0.17.0", "0.17.0+git.abc1234", "v")
    assert path.read_bytes() == newline.join(lines).replace('__version__ = "0.17.0"',
                                                            '__version__ = "0.17.0+git.abc1234"').encode()
    for text in ('x = "1"\n', '__version__ = "0.17.0"\n__version__ = "0.17.0"\n'):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(oso_bundle.BuildError, match="exactly one line"):
            oso_bundle.set_local_version(path, "0.17.0", "0.17.0+git.abc1234", "v")


def test_git_wheel_host_matches_linux_without_recompressing(tmp_path):
    """Two builds with different ZIP host markers must give one pin, including for non-ASCII paths."""
    def wheel(system, content):
        path = tmp_path / f"example-{system}.whl"
        with zipfile.ZipFile(path, "w") as archive:
            archive.comment = b"archive comment"
            for name in ("example/光学.py", "example.dist-info/RECORD"):
                entry = zipfile.ZipInfo(name, (2020, 2, 2, 0, 0, 0))
                entry.create_system = system
                entry.external_attr = 0o100644 << 16
                entry.extra = b"\xff\xff\x02\x00ab"
                entry.comment = b"PK\x01\x02"
                archive.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
        return path

    payload = b"test package data\r\n" * 1000
    reference = wheel(3, payload)
    expected = reference.read_bytes()
    windows = wheel(0, payload)
    assert windows.read_bytes() != expected
    for path in (windows, reference, windows):
        oso_bundle.normalize_git_wheel_host(path)
        assert path.read_bytes() == expected
    changed = wheel(0, payload + b"other")
    oso_bundle.normalize_git_wheel_host(changed)
    with pytest.raises(oso_bundle.BuildError, match="sha256"):
        oso_bundle.verify("builds.example.sha256", oso_bundle.sha256_file(reference),
                          oso_bundle.sha256_file(changed), False)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_git_export_does_not_depend_on_the_hosts_git_settings(tmp_path, monkeypatch):
    """A host whose git converts line endings (core.autocrlf, core.eol, a global attributes file: what a Windows Git
    install may set) exports the commit's own bytes all the same; plain git archive there would not."""
    import subprocess
    env_home = tmp_path / "home"
    env_home.mkdir()
    attributes = env_home / "attributes"
    attributes.write_text("* text eol=crlf\n", encoding="utf-8")
    config = env_home / "gitconfig"
    config.write_text(f"[core]\n\tautocrlf = true\n\teol = crlf\n\tattributesFile = {attributes.as_posix()}\n"
                      "[tar]\n\tumask = 0077\n[user]\n\tname = t\n\temail = t@example.invalid\n", encoding="utf-8")
    for key in ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    src = tmp_path / "src"
    src.mkdir()
    content = b'__version__ = "1.0"\nprint("a")\n'
    git = ["git", "-c", "core.autocrlf=false", "-C", str(src)]
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "m.py").write_bytes(content)
    subprocess.run([*git, "add", "m.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "c"], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    plain = subprocess.run(["git", "-C", str(src), "archive", "--format=tar", commit], check=True,
                           capture_output=True).stdout
    assert b"\r\n" in plain  # the host's settings do convert a plain export
    oso_bundle.git_export(str(src), commit, tmp_path / "out", tmp_path / "cache")
    assert (tmp_path / "out" / "m.py").read_bytes() == content
    if os.name != "nt":
        assert (tmp_path / "out" / "m.py").stat().st_mode & 0o777 == 0o644


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_plugin_pack_inputs_are_independent_of_the_build_umask(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    for mode in (0o600, 0o640, 0o644, 0o664):
        output = lib / f"{mode:o}.js"
        output.write_bytes(b"export {}\n")
        output.chmod(mode)
    oso_bundle.normalize_plugin_modes(tmp_path)
    for output in lib.iterdir():
        assert output.stat().st_mode & 0o777 == 0o644
        assert output.read_bytes() == b"export {}\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.parametrize("link", [Path.symlink_to, Path.hardlink_to])
def test_plugin_modes_never_follow_links_out_of_the_build(tmp_path, link):
    private = tmp_path / "private"
    private.touch(mode=0o600)
    lib = tmp_path / "plugin" / "lib"
    lib.mkdir(parents=True)
    link(lib / "index.js", private)
    with pytest.raises(oso_bundle.BuildError, match="regular generated plugin file"):
        oso_bundle.normalize_plugin_modes(lib.parent)
    assert private.stat().st_mode & 0o777 == 0o600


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


@pytest.mark.skipif(not BUILT, reason="the lock builds nothing from git: no build constraints")
def test_build_hashes_cover_exactly_the_build_constraints():
    doc = copy.deepcopy(HASHES)
    doc["build"]["win-x64"].pop("hatchling")
    assert any("exactly the build constraints" in p for p in hash_problems(doc))


def test_a_static_project_version_gets_the_local_version(tmp_path):
    """os-optics-lens states its version in pyproject.toml as well as in the package; os-optics and os-optics-kit read
    it from their version file. Every other byte stays."""
    path = tmp_path / "pyproject.toml"
    static = b'[project]\nname = "x"\nversion = "0.3.0"\n# 0.3.0\n[tool.x]\ntarget-version = "0.3.0"\n'
    path.write_bytes(static)
    oso_bundle.set_project_version(path, "0.3.0", "0.3.0+git.ab", "x")
    assert path.read_bytes() == static.replace(b'\nversion = "0.3.0"', b'\nversion = "0.3.0+git.ab"')
    path.write_bytes(static)
    with pytest.raises(oso_bundle.BuildError, match="is not version 0.4.0"):
        oso_bundle.set_project_version(path, "0.4.0", "0.4.0+git.ab", "x")
    dynamic = b'[project]\nname = "x"\ndynamic = ["version"]\n'
    path.write_bytes(dynamic)
    oso_bundle.set_project_version(path, "0.3.0", "0.3.0+git.ab", "x")
    assert path.read_bytes() == dynamic


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_a_kit_index_gets_the_local_version(tmp_path, newline):
    """Only the index's own kit_version line changes, not one inside an entry; anything but one such line is refused."""
    path = tmp_path / "cases.json"
    index = (b'{\n  "schema": "x",\n  "kit_version": "0.10.0",\n  "cases": [\n    {\n'
             b'      "kit_version": "0.10.0"\n    }\n  ]\n}\n').replace(b"\n", newline)
    path.write_bytes(index)
    oso_bundle.set_index_version(path, "0.10.0", "0.10.0+git.ab", "cases.json")
    assert path.read_bytes() == index.replace(b'"0.10.0"', b'"0.10.0+git.ab"', 1)
    for data in (b"{}", index.replace(b"0.10.0", b"0.9.0"), index + index):
        path.write_bytes(data)
        with pytest.raises(oso_bundle.BuildError, match="cases.json is not version 0.10.0 .*exactly one line"):
            oso_bundle.set_index_version(path, "0.10.0", "0.10.0+git.ab", "cases.json")
        assert path.read_bytes() == data
    path.unlink()
    with pytest.raises(oso_bundle.BuildError, match="cases.json is not version 0.10.0"):
        oso_bundle.set_index_version(path, "0.10.0", "0.10.0+git.ab", "cases.json")


@pytest.mark.parametrize("name, indexes", [("os-optics-kit", "0.10.0+git.ab"), ("os-optics", "0.10.0")])
def test_a_git_build_states_the_local_version_in_the_kits_indexes_only(tmp_path, monkeypatch, name, indexes):
    wheel, seen = "x-0.10.0+git.ab-py3-none-any.whl", {}

    def export(repo, commit, src, cache):
        src.mkdir()
        (src / "_version.py").write_text('__version__ = "0.10.0"\n', encoding="utf-8")
        (src / "pyproject.toml").write_text('[project]\nname = "x"\ndynamic = ["version"]\n', encoding="utf-8")
        for index in ("skills.json", "cases.json"):
            (src / index).write_text('{\n  "kit_version": "0.10.0"\n}\n', encoding="utf-8")

    def pip_wheel(argv, **kw):
        folder, src = argv[-2:]
        seen.update({i: json.loads((src / i).read_text(encoding="utf-8"))["kit_version"]
                     for i in ("skills.json", "cases.json")})
        folder.mkdir()
        zipfile.ZipFile(folder / wheel, "w").close()

    monkeypatch.setattr(oso_bundle, "git_export", export)
    monkeypatch.setattr(oso_bundle, "run", pip_wheel)
    (tmp_path / "out").mkdir()
    entry = {"repo": "r", "commit": "ab" * 20, "version": "0.10.0+git.ab", "version_file": "_version.py", "wheel": wheel}
    oso_bundle.build_git_wheel({"wheels": {name: "0.10.0"}}, name, entry, tmp_path / "python", tmp_path,
                               tmp_path / "out", tmp_path / "cache", None, True)
    assert seen == {"skills.json": indexes, "cases.json": indexes}


def test_the_constraints_pin_only_a_published_lens(tmp_path):
    for rel in ("packaging", "workspace/requirements.txt", oso_bundle.NOTICES):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if (REPO / rel).is_dir() else shutil.copy2)(REPO / rel, dest)
    path = tmp_path / LOCK["wheels"]["constraints"]
    others = "".join(f"{n}=={v}\n" for n, v in oso_bundle.read_pins(path).items() if n != "os-optics-lens")

    def found(lock, constraints):
        path.write_text(constraints, encoding="utf-8")
        return [p for p in oso_bundle.check_lock(lock, tmp_path, strict=False) if LOCK["wheels"]["constraints"] in p
                and "os-optics-lens" in p]

    published, built = copy.deepcopy(LOCK), copy.deepcopy(LOCK)
    (published.get("builds") or {}).pop("os-optics-lens", None)
    built.setdefault("builds", {})["os-optics-lens"] = SAMPLE_BUILDS["os-optics-lens"]
    pinned = others + f"os-optics-lens=={LOCK['wheels']['os-optics-lens']}\n"
    assert found(published, pinned) == [] and found(built, others) == []
    assert "the lock" in found(published, others)[0] and "must not pin" in found(built, pinned)[0]


def test_a_release_build_always_packs_its_archive(tmp_path):
    with pytest.raises(oso_bundle.BuildError, match="dev builds only"):
        oso_bundle.BundleBuilder(LOCK, "linux-x64", tmp_path, tmp_path, dev=False, version="1.0.0", archived=False)


@pytest.mark.parametrize("target", ["win-x64", "linux-x64"])
def test_a_checksum_file_ends_its_line_with_lf_on_every_host(tmp_path, target):
    """coreutils 8 reads the CR of a CRLF line as part of the file name (#22)."""
    (tmp_path / "work").mkdir()
    builder = oso_bundle.BundleBuilder(LOCK, target, tmp_path, tmp_path / "work", dev=True, version="1.0.0")
    builder.stage.mkdir(parents=True, exist_ok=True)
    (builder.stage / "LICENSE").write_text("MIT\n", encoding="utf-8")
    builder.info = {}
    packed = builder.archive()
    assert (tmp_path / f"{packed.name}.sha256").read_bytes() == \
        f"{oso_bundle.sha256_file(packed)}  {packed.name}\n".encode()


def test_a_build_names_the_tracked_files_edited_after_its_commit(tmp_path):
    """build-info.json: ``agent_commit`` alone does not describe a build of a locally edited lock (#25)."""
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True)
    git("init", "-q")
    for name in ("versions.lock.json", "staged.txt", "kept.txt"):
        (tmp_path / name).write_text("1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "first")
    assert oso_bundle.git_edits(tmp_path) == []
    for name in ("versions.lock.json", "staged.txt", "untracked.txt"):
        (tmp_path / name).write_text("2\n", encoding="utf-8")
    git("add", "staged.txt")
    assert oso_bundle.git_edits(tmp_path) == ["staged.txt", "versions.lock.json"]
