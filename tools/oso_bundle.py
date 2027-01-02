"""Build the standalone OS Optics distribution OSO-<version>-<target> (os-optics-agent#1, B2).

    python tools/oso_bundle.py check-lock [--target T] [--strict] [--version V]
    python tools/oso_bundle.py sources --out DIR [--engine-repo URL|PATH] [--kit-repo URL|PATH]
                                       [--lens-repo URL|PATH] [--harness-repo URL|PATH] [--dev]
    python tools/oso_bundle.py build --target T [--sources DIR] [--out DIR] [--dev]
                                     [--engine-repo URL|PATH] [--kit-repo URL|PATH] [--lens-repo URL|PATH]
                                     [--harness-repo URL|PATH]
                                     [--catalog-file FILE | --no-catalog] [--no-archive]
    python tools/oso_bundle.py lock-refresh --build-info FILE [--write]
    python tools/oso_bundle.py lock-refresh --wheels [--engine-wheel WHEEL] [--kit-wheel WHEEL]
                                               [--lens-wheel WHEEL] [--write]
    python tools/oso_bundle.py lock-refresh --mark-released --write
    python tools/oso_bundle.py notes [--build-info FILE]...
    python tools/oso_bundle.py plan [--hosts FILE] [--lock FILE] [--desktop-candidates T,T] [--targets T,T]
                                    [--github-output FILE]
    python tools/oso_bundle.py release --dist DIR --tag vX.Y.Z [--notes FILE] [--assets-list FILE] [--lock FILE]
    python tools/oso_bundle.py desktop-record --target T --build-out DIR --dest DIR [--candidate] [--summary FILE]
                                              [--lock FILE]
    python tools/oso_bundle.py unpack --archive FILE --dest DIR
    python tools/oso_bundle.py docs (--check | --write)

Every input is pinned in versions.lock.json (contract C9). The build stops before it writes anything when the lock
disagrees with the repository (the app lockfile, the Python constraints, the requirements, the identity overlay, a
--version) and aborts, without producing an archive, when a fetched or built input differs from its pinned SHA-256:
the Node and Python archives, every PyPI wheel (per-target SHA-256 in the file wheels.hashes names, installed with
pip --require-hashes from PyPI only), the git-built wheels (``builds.os-optics``, ``builds.os-optics-kit``: a pinned
commit, its local version and the wheel's SHA-256), the workbench plugin, the harness composition, the installed skill
and the catalog release. ``--dev`` allows pins that are still null (their computed values are
recorded in build-info.json for ``lock-refresh``) and names the result OSO-<version>-dev-<target>; a release build
(the default, used on tags) refuses any null pin and a skill that skill.released_history_sha256 does not list (the
release commit marks it: ``lock-refresh --mark-released``).

A package of GIT_BUILDABLE is either the published wheel (``wheels.<name>``, hashed per target in wheels.hashes like
every PyPI wheel) or, when ``builds.<name>`` exists, built from that commit with the local version
``<wheels.<name>>+git.<commit>``. Switching back to the published wheel is: delete ``builds.<name>``, then
``lock-refresh --wheels --write`` (its PyPI row returns to wheels.hashes) and ``notices --write``.

What a release ships is one decision in the lock: ``platforms`` (what this code can build: status, machine-readable
minimum system, archive kind, launchers, wheel tags), ``release`` (the platforms each artifact kind ships: portable
archives, desktop apps). ``plan`` joins the selection with the CI hosts (.github/distribution-hosts.json) into the
distribution workflow's matrices; ``release`` refuses a draft whose artifacts are not exactly the selection, and writes
SHA256SUMS, the release manifest and the notes; ``docs`` writes the download table of the README from the last
published release (``product.published``; never from the candidate ``product.version``) and the platform tables of the
guides from the lock; ``notices`` writes the versions and package lists of THIRD_PARTY_NOTICES.md from the lock, the
constraints and the app lockfile. ``plan --desktop-candidates`` adds unsigned desktop candidate builds of platforms
outside release.desktop to a dev run, named like a dev build and never part of a release. ``plan --targets`` keeps
only some platforms of the selection in a dev run's matrices (a check of one platform, never a release).

Build each target on its own platform (natively): node_modules and site-packages hold per-platform binaries and are
never copied between platforms. Only the platform-independent sources (the git-built wheels, the plugin tarball and the
harness composition) may be prepared once with ``sources`` and shared: that is also the supported way to get the
pinned wheel bytes (CI's Linux ``sources`` job, or ``sources``/``build`` with ``--engine-repo``/``--kit-repo`` on any
host: a git archive with fixed line-ending settings, version files rewritten with LF, the pinned build backend
and a consistent ZIP host marker for the git-built wheels).
The ci workflow's test job runs the repository's tests on those same wheels when the lock has a git build: its own
``sources`` job builds them, the test job installs them with the bundle's runtime constraints, and
``check_tested_packages`` fails the job unless the engine and kit under test (and the lens, when installed) are the
bundle's (with no git build, the published wheels by version). Every build fetches a pinned commit from the
repository the lock names, so a commit that is not pushed there blocks CI (and every host without a clone that has it)
until it is pushed.

Standard library only; runs on Python 3.11+.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from email.parser import BytesParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK_FILE = REPO / "versions.lock.json"
PACKAGING = REPO / "packaging"
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
VERSION_RE = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?")
HOSTS_FILE = REPO / ".github" / "distribution-hosts.json"
NOTICES = "THIRD_PARTY_NOTICES.md"
#: The operating systems a platform may name (as sys.platform does), the environment markers its wheels are chosen
#: for, and the one kind of minimum-system floor each has (Windows version, glibc version, macOS version).
OS_MARKERS = {
    "win32": {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt"},
    "linux": {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix"},
    "darwin": {"sys_platform": "darwin", "platform_system": "Darwin", "os_name": "posix"},
}
FLOOR_KEYS = {"win32": "windows", "linux": "glibc", "darwin": "macos"}
ARCHIVE_KINDS = ("zip", "tar.gz")
#: The artifact kinds a release selects platforms for (versions.lock.json "release").
RELEASE_KINDS = ("portable", "desktop")
PLATFORM_STATUSES = ("available", "deferred", "unavailable")
#: A launcher a bundle ships and the file of packaging/launcher it is made from.
LAUNCHER_SOURCES = {"launch.cmd": "launch.cmd", "launch.sh": "launch.sh", "launch.command": "launch.sh"}
#: The files of packaging/launcher that ship, unchanged, in app/launcher/: the launcher itself and the import helper it
#: runs with the bundled Node.js for --import-data and the in-app import (oso_launcher.py IMPORT_HELPER, resolved
#: beside the launcher). Without the helper every import falls back to entry-level settings ("helper-missing").
LAUNCHER_FILES = ("oso_launcher.py", "oso_import_helper.cjs")
#: The launcher helper and one-shot driver import these from app/node_modules.
#: Verify the exact resolution location even for transitive DSH dependencies.
LAUNCHER_NPM_PACKAGES = ("yaml", "@deepseek-ai/dsh-agent", "@deepseek-ai/dsh-llm",
                         "@deepseek-ai/dsh-session-store", "@deepseek-ai/dsh-user-approval")
HEADLESS_FILES = ("os-optics-headless.patch.yml", "os-optics-headless.mjs")
#: Host plugins for a one-shot run, copied beside the driver when the pinned harness ships them. No overlay of the
#: bundle loads one: an operator names it in a patch of their own (docs/en/runtime-trials.md).
OPTIONAL_HEADLESS_FILES = ("os-optics-run-host.mjs",)
#: The languages of the user documents (README, docs/en, docs/zh-CN) that show platform names.
DOC_LANGUAGES = ("en", "zh-CN")
#: Windows MAX_PATH is 260; with a bundle root of at most 60 characters a relative path may use the rest.
WINDOWS_MAX_RELATIVE = 260 - 60 - 2
#: Distributions whose data paths are too deep for that budget under site-packages (os-optics-lens's corpus records
#: are named after full lens names). They move, with their .dist-info, to runtime/pylib, which a .pth file in
#: site-packages puts on sys.path; on every target, so the POSIX builds exercise the same layout as Windows.
SHORT_LIB_DISTRIBUTIONS = {"os-optics-lens": ("os_optics_lens",)}
SHORT_LIB = "runtime/pylib"
SHORT_LIB_PTH = "oso-pylib.pth"
#: The bundled Python's start-up customization (packaging/python/sitecustomize.py): on Windows, temporary folders that
#: inherit their parent's access, so a script run in the app's sandbox can write into the folders of tempfile.mkdtemp
#: and TemporaryDirectory (Python 3.12.4+ gives them an access list of their own). It goes into the standard library
#: folder, not site-packages, so -s, -P and -I launches and the venvs made from this Python load it too; it ships on
#: every target (it does nothing outside Windows), so the POSIX builds exercise the same layout.
SITECUSTOMIZE = "sitecustomize.py"
#: Folders whose Python files are not compiled (BundleBuilder.python_bytecode, a regular expression on paths): test suites
#: and tools that nothing in OS Optics imports, and package data (the Kit's cases hold scripts that a user copies).
BYTECODE_SKIPPED = r"[\\/](tests?|idlelib|turtledemo|lib2to3|ensurepip|pip|_data)[\\/]"
#: Folders of the installed app (relative to app/) that the bundle does not ship, because their paths alone exceed the
#: Windows path budget of the desktop app's payload (os-optics-harness desktop: 258 - 60 - 36 = 162 characters below
#: the bundle root). Measured limit, observed on @deepseek-ai/dsh 0.3.0-rc.2 and 0.2.2-rc.5: the Chrome DevTools issue
#: descriptions (Markdown, shown only in the DevTools Issues panel) of the experimental inspector, an optional bundle
#: that no OS Optics profile enables and the plugin manager offers switched off; its package stays (the optional
#: bundle and the slot inspector depend on it). Deepest path with them 178 characters; without them 149 on linux-x64
#: and an estimated 143 on win-x64 (observed on 0.3.0-rc.2).
#: Revisit at every runtime bump: check_paths records the deepest remaining path as max_relative_path.
PRUNED_APP_PATHS = (
    "node_modules/@deepseek-ai/dsh-experimental-inspector/lib/devtools/models/issues_manager/descriptions",
)
TOOLS = {"os-optics": "os_optics", "os-optics-kit": "os_optics_kit", "os-optics-lens": "os_optics_lens"}
#: The packages a lock may build from a pinned git commit (versions.lock.json "builds.<name>") instead of installing the
#: published wheel (wheels.<name>), each with the option of sources/build that names another clone of its repository.
#: The constraints file never pins a git build, nor the published engine and kit: wheels.<name> (published) or
#: builds.<name> (git) does. It pins the published lens (CONSTRAINED).
GIT_BUILDABLE = {"os-optics": "--engine-repo", "os-optics-kit": "--kit-repo", "os-optics-lens": "--lens-repo"}
#: The lock-refresh --wheels option that names the built wheel of each (its Requires-Dist joins the closure).
GIT_WHEEL_OPTIONS = {"os-optics": "--engine-wheel", "os-optics-kit": "--kit-wheel", "os-optics-lens": "--lens-wheel"}
#: The packages of TOOLS whose published version the constraints file pins, like any other dependency.
CONSTRAINED = ("os-optics-lens",)
#: File names a packager drops whatever its filter says. Measured limit, observed on builder-util 26.16.0 (the
#: electron-builder copy the os-optics-harness desktop build uses for the payload; out/fs.js walk): a bundle file of
#: one of these names is missing from the installed desktop app, which then fails its own SHA256SUMS check
#: (`launch --check`: DAMAGED). The starter workspace ships without them (its empty folders are created by the
#: launcher) and check_paths refuses any that remain. Revisit when the desktop packager changes.
PACKAGER_DROPPED_NAMES = (".gitkeep", ".DS_Store")
PBS_TRAMPOLINE = "#!/bin/sh\n'''exec' \"$(dirname -- \"$(realpath -- \"$0\")\")/{python}\" \"$0\" \"$@\"\n' '''\n"


#: The distribution layout (issue #1): paths every bundle holds, relative to OSO-<version>-<target>/.
LAYOUT_COMMON = (
    "runtime/node", "runtime/python", SHORT_LIB, "app/package.json", "app/package-lock.json", "app/node_modules",
    "app/composition/launcher-environment.json", "app/composition/os-optics-identity.patch.yml",
    *(f"app/composition/{name}" for name in HEADLESS_FILES),
    *(f"app/launcher/{name}" for name in LAUNCHER_FILES),
    *(f"app/node_modules/{name}/package.json" for name in LAUNCHER_NPM_PACKAGES),
    "data/dsh/.env", "data/dsh/profiles/web/cordis.patch.yml",
    "data/dsh/profiles/web/package.json", "app/skills/optical-design/SKILL.md", "data/agents/skills",
    "data/opensci/catalog", "data/mpl", "data/oso/lan-model-hosts.txt", "wheels", "workspace", "SHA256SUMS",
    "versions.lock.json", "build-info.json", "LICENSE", "THIRD_PARTY_NOTICES.md",
)
#: The official skills ship in app/skills (DSH_BUNDLED_SKILL_DIR); data/agents/skills is the user's and ships empty
#: (os-optics-agent#15).
OFFICIAL_SKILLS = "app/skills"
USER_SKILLS = "data/agents/skills"


def layout_problems(stage: Path, target: str, plugin_version: str, lock: dict | None = None) -> list[str]:
    """Paths of the issue's layout that a bundle lacks (an empty list for a complete bundle)."""
    specs = target_specs(lock) if lock is not None else TARGETS
    windows = specs[target]["os"] == "win32"
    wanted = list(LAYOUT_COMMON) + list(specs[target]["launchers"])
    wanted += [f"bin/{name}{suffix}" for name in TOOLS for suffix in ((".exe", ".cmd") if windows else ("",))]
    wanted += [f"plugins/dsh-plugin-os-optics-{plugin_version}.tgz"]
    wanted += ["runtime/node/node.exe", "runtime/python/python.exe"] if windows else \
        ["runtime/node/bin/node", "runtime/python/bin/python3"]
    wanted += [f"{stdlib_rel(windows, (lock or {}).get('python', {}).get('version'))}/{SITECUSTOMIZE}"]
    problems = [f"missing {rel}" for rel in wanted
                if not (any(stage.glob(rel)) if "*" in rel else (stage / rel).exists())]
    user_skills = stage / USER_SKILLS
    if user_skills.is_dir() and any(user_skills.iterdir()):
        problems.append(f"{USER_SKILLS} must ship empty: it holds the user's skills (official skills go in "
                        f"{OFFICIAL_SKILLS})")
    others = sorted(set(specs) - {target})
    for name in LAUNCHER_SOURCES:
        if name not in specs[target]["launchers"] and (stage / name).exists():
            problems.append(f"{name} does not belong in a {target} bundle (other targets: {', '.join(others)})")
    return problems


class BuildError(Exception):
    pass


def stdlib_rel(windows: bool, python_version: str | None) -> str:
    """The bundled Python's standard library folder, relative to the bundle root (``python_version`` as the lock has
    it, e.g. 3.12.16; on POSIX the folder carries the minor version: without one, any lib/python3.*)."""
    if windows:
        return "runtime/python/Lib"
    minor = ".".join(python_version.split(".")[:2]) if python_version else "3.*"
    return f"runtime/python/lib/python{minor}"


def log(message: str) -> None:
    print(f"[oso-bundle] {message}", flush=True)


# ------------------------------------------------------------------------------------------------- hashing

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_listing(root: Path) -> list[tuple[str, str]]:
    """(relative POSIX path, sha256 or 'link:<target>') of every file and symbolic link under ``root``, sorted."""
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            entries.append((rel, f"link:{os.readlink(path)}" if path.is_symlink() else sha256_file(path)))
    return sorted(entries)


def tree_digest(root: Path) -> str:
    """SHA-256 of a directory: of the lines '<sha256>  <relative path>' of its files, sorted by path."""
    text = "".join(f"{digest}  {rel}\n" for rel, digest in tree_listing(root))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------- the lock

def load_lock(path: Path = LOCK_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_pins(path: Path) -> dict[str, str]:
    """name==version lines of a requirements or constraints file (names normalised to lower case with dashes)."""
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)", line)
        if match:
            pins[canonical_name(match.group(1))] = match.group(2)
    return pins


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def git_builds(lock: dict) -> dict[str, dict]:
    """{name: builds.<name>} of the packages the lock builds from git (GIT_BUILDABLE order)."""
    builds = lock.get("builds") or {}
    return {name: builds[name] for name in GIT_BUILDABLE if isinstance(builds.get(name), dict)}


def tool_versions(lock: dict) -> dict[str, str]:
    """The exact version of os-optics, os-optics-kit and os-optics-lens a bundle of the lock installs: a git build's
    local version (builds.<name>.version), else the published wheel's (wheels.<name>)."""
    built = git_builds(lock)
    return {name: str(built[name]["version"] if name in built else lock["wheels"][name]) for name in TOOLS}


def tested_package_problems(lock: dict, installed: dict[str, str | None], wheels: Path | None = None) -> list[str]:
    """Why a Python environment does not test what a bundle of the lock ships (CI's test job, .github/workflows/
    ci.yml): ``installed`` ({name: installed version or None}) must hold the engine and the kit (what
    workspace/requirements.txt installs) and every git build at the bundle's exact version (tool_versions: a git build's local version,
    else the published wheel's), and the published lens, when it is installed, at its version. For a git build
    (builds.<name>) the wheel must also be the one the sources job built from the pinned commit: ``wheels`` holds it
    under the lock's file name, with the lock's SHA-256 when that is pinned. With no git build this is the
    published-wheel path (nothing to build; PyPI's wheels by version)."""
    problems = []
    built = git_builds(lock)
    for name, version in tool_versions(lock).items():
        have = installed.get(name)
        if have != version and (have is not None or name in built or name not in CONSTRAINED):
            source = (f"the git build of {name} at {str(built[name]['commit'])[:12]} (builds.{name})" if name in built
                      else f"the published {name} (wheels.{name})")
            problems.append(f"{name} {have or 'is not installed'}"
                            f"{' is installed' if have else ''}; the bundle ships {version}: {source}")
    for name, entry in built.items():
        wheel = (wheels / entry["wheel"]) if wheels is not None else None
        if wheel is None or not wheel.is_file():
            problems.append(f"the wheel {entry['wheel']} of builds.{name} is missing"
                            f"{f' from {wheels}' if wheels is not None else ''} (the sources job builds it)")
        elif entry.get("sha256") and sha256_file(wheel) != entry["sha256"]:
            problems.append(f"{wheel.name} is not the wheel the lock pins (builds.{name}.sha256)")
    return problems


def installed_versions(names) -> dict[str, str | None]:
    """{name: version of the distribution installed in this Python, or None}."""
    import importlib.metadata  # noqa: PLC0415
    found = {}
    for name in names:
        try:
            found[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            found[name] = None
    return found


def check_tested_packages(wheels: str | Path | None = None, lock: dict | None = None) -> int:
    """CI's test job (.github/workflows/ci.yml): exit status 1, with the reasons, unless this Python holds the engine
    and kit a bundle of the lock ships, and os-optics-lens, when installed, at the bundle's version
    (tested_package_problems)."""
    lock = lock or load_lock()
    folder = Path(wheels) if wheels is not None and Path(wheels).is_dir() else None
    installed = installed_versions(TOOLS)
    problems = tested_package_problems(lock, installed, folder)
    for problem in problems:
        print(f"tested packages: {problem}")
    if not problems:
        built = git_builds(lock)
        for name, version in tool_versions(lock).items():
            print(f"tested packages: {name} {version} "
                  f"({'git build ' + str(built[name]['commit'])[:12] if name in built else 'published'})"
                  if installed[name] else f"tested packages: {name} not installed (the bundle ships {version})")
    return 1 if problems else 0


#: The first published os-optics whose viewer themes its own 3D scene: os-optics 0.18.0 ("Light and dark viewer page"
#: in its CHANGELOG: window.__opensciViewer.themeSupport 1, <html data-os-optics-theme-applied>); 0.17.0 and earlier
#: keep the scene's own backdrop.
ENGINE_VIEWER_THEME_SINCE = (0, 18, 0)


def release_tuple(version: str) -> tuple[int, ...]:
    """The release segment of a version (0.18.0, 0.18.0+git.abc1234, 1.0 -> (1, 0, 0)), padded to three numbers;
    (-1,) when it has none."""
    parts = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(version or ""))
    return tuple(int(x or 0) for x in parts.groups()) if parts else (-1,)


def engine_viewer_theme(lock: dict) -> bool:
    """Whether the engine a bundle of the lock installs themes its own 3D scene (Light/Dark on the classic page). A git
    build that declares builds.os-optics.viewer_theme says so itself; otherwise the published version the bundle
    installs (or a git build is based on), wheels.os-optics, decides: at or above ENGINE_VIEWER_THEME_SINCE it themes.
    The generated limitations say what the classic page's scene does from this; the packaged-GUI check's engine-classic
    step proves it on a bundle."""
    built = git_builds(lock).get("os-optics") or {}
    if "viewer_theme" in built:
        return built["viewer_theme"] is True
    return release_tuple(lock.get("wheels", {}).get("os-optics")) >= ENGINE_VIEWER_THEME_SINCE


def git_local_version(base: str, commit: str) -> str:
    """The local version of a git build: <published version>+git.<7-digit commit>, in the normal form a wheel carries
    (a part of digits alone loses its leading zeros)."""
    short = commit[:7]
    return f"{base}+git.{int(short) if short.isdigit() else short}"


# ------------------------------------------------------------------------------------------------- platforms, release

def platform_table(lock: dict) -> dict[str, dict]:
    table = lock.get("platforms")
    return table if isinstance(table, dict) else {}


def kind_status(spec: dict | None, kind: str) -> tuple[str, str]:
    """(status, reason) of one artifact kind of a platform: the platform's own for portable archives, its
    ``desktop`` entry's for the desktop app (unavailable when it has none)."""
    if not isinstance(spec, dict):
        return "unavailable", "not in platforms"
    entry = spec if kind == "portable" else spec.get(kind)
    if not isinstance(entry, dict):
        return "unavailable", f"no {kind} entry"
    status = entry.get("status")
    if kind != "portable" and spec.get("status") != "available":
        return str(spec.get("status")), str(spec.get("reason", ""))
    return str(status), str(entry.get("reason", ""))


def selection(lock: dict, kind: str) -> list[str]:
    """The platforms the release ships ``kind`` for (versions.lock.json release.<kind>)."""
    chosen = (lock.get("release") or {}).get(kind)
    return [t for t in chosen if isinstance(t, str)] if isinstance(chosen, list) else []


def target_specs(lock: dict) -> dict[str, dict]:
    """The platforms this code can build (status available): os, machines, archive kind and launchers."""
    out = {}
    for name, spec in platform_table(lock).items():
        if isinstance(spec, dict) and spec.get("status") == "available":
            out[name] = {"os": spec.get("os"), "machines": tuple(spec.get("machines") or ()),
                         "archive": spec.get("archive"), "launchers": tuple(spec.get("launchers") or ())}
    return out


def deferred_targets(lock: dict) -> dict[str, str]:
    """The platforms the lock knows but cannot build yet, with the reason."""
    return {name: f"{spec.get('status')}: {spec.get('reason', '')}" for name, spec in platform_table(lock).items()
            if isinstance(spec, dict) and spec.get("status") != "available"}


def wheel_targets(lock: dict) -> dict[str, dict]:
    """The wheel platform tags each buildable platform accepts (from its minimum system: manylinux_2_<glibc>,
    macOS <floor>, or the named Windows tags) and the environment its dependency markers are evaluated in."""
    out = {}
    for name, spec in platform_table(lock).items():
        if not isinstance(spec, dict) or spec.get("status") != "available" or spec.get("os") not in OS_MARKERS:
            continue
        wheel, floor = spec.get("wheel") or {}, spec.get("floor") or {}
        entry: dict = {"markers": {**OS_MARKERS[spec["os"]], "platform_machine": wheel.get("platform_machine")}}
        if spec["os"] == "win32":
            entry["platforms"] = tuple(wheel.get("platforms") or ())
        else:
            key = FLOOR_KEYS[spec["os"]]
            entry[key] = tuple(int(x) for x in (list(floor.get(key) or []) + [0, 0])[:2])
            entry["arch"] = wheel.get("arch")
        out[name] = entry
    return out


def archive_base(lock: dict, version: str, target: str, dev: bool = False) -> str:
    """OSO-<version>[-dev]-<target>: the bundle folder and the archive's name without its extension."""
    return lock["product"]["archive_name"].format(version=f"{version}-dev" if dev else version, target=target)


def release_artifacts(lock: dict, version: str | None = None) -> list[dict]:
    """Every artifact a release of the lock's selection consists of: kind, target and file name (in selection
    order, portable archives first)."""
    version = version or lock["product"]["version"]
    out = []
    for target in selection(lock, "portable"):
        spec = platform_table(lock).get(target) or {}
        out.append({"kind": "portable", "target": target,
                    "file": f"{archive_base(lock, version, target)}.{spec.get('archive')}"})
    for target in selection(lock, "desktop"):
        spec = platform_table(lock).get(target) or {}
        out.append({"kind": "desktop", "target": target,
                    "file": str((spec.get("desktop") or {}).get("artifact", "")).format(version=version, target=target)})
    return out


def platform_problems(lock: dict, repo: Path = REPO) -> list[str]:
    """Disagreements inside versions.lock.json "platforms": every buildable platform says what a build needs."""
    table = lock.get("platforms")
    if not isinstance(table, dict) or not table:
        return ["platforms: the table of the platforms this code knows is required"]
    problems = []
    for name, spec in table.items():
        where = f"platforms.{name}"
        if not isinstance(spec, dict):
            problems.append(f"{where} must be an object")
            continue
        status = spec.get("status")
        if status not in PLATFORM_STATUSES:
            problems.append(f"{where}.status {status!r} is not one of {', '.join(PLATFORM_STATUSES)}")
        label = spec.get("label") or {}
        if not all(isinstance(label.get(lang), str) and label.get(lang) for lang in DOC_LANGUAGES):
            problems.append(f"{where}.label needs a text for each of {', '.join(DOC_LANGUAGES)}")
        if status != "available":
            if not spec.get("reason"):
                problems.append(f"{where}: a {status} platform needs a reason")
            continue
        os_name = spec.get("os")
        if os_name not in OS_MARKERS:
            problems.append(f"{where}.os {os_name!r} is not one of {', '.join(OS_MARKERS)}")
            continue
        if not spec.get("machines"):
            problems.append(f"{where}.machines (the platform.machine() names of its hosts) is required")
        key, floor = FLOOR_KEYS[os_name], spec.get("floor")
        if not (isinstance(floor, dict) and set(floor) == {key} and isinstance(floor[key], list) and floor[key]
                and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in floor[key])):
            problems.append(f"{where}.floor must be {{\"{key}\": [major, minor]}} (the oldest supported system)")
        if spec.get("archive") not in ARCHIVE_KINDS:
            problems.append(f"{where}.archive {spec.get('archive')!r} is not one of {', '.join(ARCHIVE_KINDS)}")
        launchers = spec.get("launchers")
        if not isinstance(launchers, list) or not launchers:
            problems.append(f"{where}.launchers names no launcher")
        else:
            for launcher in launchers:
                source = LAUNCHER_SOURCES.get(launcher)
                if source is None:
                    problems.append(f"{where}.launchers: {launcher} is not one of {', '.join(LAUNCHER_SOURCES)}")
                elif not (repo / "packaging" / "launcher" / source).is_file():
                    problems.append(f"{where}.launchers: packaging/launcher/{source} is missing")
        wheel = spec.get("wheel") or {}
        if not wheel.get("platform_machine"):
            problems.append(f"{where}.wheel.platform_machine (its environment marker) is required")
        if os_name == "win32" and not wheel.get("platforms"):
            problems.append(f"{where}.wheel.platforms (the wheel platform tags) is required")
        if os_name != "win32" and not wheel.get("arch"):
            problems.append(f"{where}.wheel.arch (the wheel tags' architecture) is required")
        desktop = spec.get("desktop")
        if desktop is not None:
            if not isinstance(desktop, dict) or desktop.get("status") not in PLATFORM_STATUSES:
                problems.append(f"{where}.desktop.status is not one of {', '.join(PLATFORM_STATUSES)}")
            else:
                if desktop["status"] != "available" and not desktop.get("reason"):
                    problems.append(f"{where}.desktop: a {desktop['status']} desktop app needs a reason")
                artifact = str(desktop.get("artifact", ""))
                if "{version}" not in artifact or "{target}" not in artifact or "/" in artifact:
                    problems.append(f"{where}.desktop.artifact must be a file name with {{version}} and {{target}}")
    name = str((lock.get("product") or {}).get("archive_name", ""))
    if "{version}" not in name or "{target}" not in name or "/" in name or "\\" in name:
        problems.append("product.archive_name must be a folder name with {version} and {target}")
    return problems


def release_problems(lock: dict) -> list[str]:
    """The release selection is a choice among the platforms that can be built, with a payload for every app."""
    release = lock.get("release")
    if not isinstance(release, dict):
        return ["release: the release selection (release.portable, release.desktop) is required"]
    problems = [f"release.{key} is not an artifact kind ({', '.join(RELEASE_KINDS)})"
                for key in sorted(set(release) - set(RELEASE_KINDS) - {"note"})]
    table = platform_table(lock)
    for kind in RELEASE_KINDS:
        chosen = release.get(kind)
        if not isinstance(chosen, list) or not all(isinstance(t, str) for t in chosen):
            problems.append(f"release.{kind} must be a list of platform names")
            continue
        if len(set(chosen)) != len(chosen):
            problems.append(f"release.{kind} names a platform twice")
        for target in chosen:
            if target not in table:
                problems.append(f"release.{kind} selects {target}, which platforms does not list")
                continue
            status, reason = kind_status(table[target], kind)
            if status != "available":
                problems.append(f"release.{kind} selects {target}, whose {kind} build is {status}: {reason}")
    if not selection(lock, "portable"):
        problems.append("release.portable selects no platform: a release ships at least one portable archive")
    for target in selection(lock, "desktop"):
        if target not in selection(lock, "portable"):
            problems.append(f"release.desktop selects {target} without its portable archive (release.portable): the "
                            "desktop app carries that archive's bundle, which only the portable smoke test checks")
    return problems


#: The committed lock and what it derives, for callers that have no lock of their own (the layout check, tests).
LOCK = load_lock() if LOCK_FILE.is_file() else {}
TARGETS = target_specs(LOCK)
DEFERRED_TARGETS = deferred_targets(LOCK)
WHEEL_TARGETS = wheel_targets(LOCK)


# ------------------------------------------------------------------------------------------------- wheel hashes

#: Where every Python wheel of the distribution comes from; the build names it explicitly (never PIP_INDEX_URL).
PYPI_INDEX = "https://pypi.org/simple"
PYPI_JSON = "https://pypi.org/pypi/{name}/{version}/json"
WHEEL_HASHES_SCHEMA = "os-optics-agent.wheel-hashes"
#: The wheel platform tags of each buildable platform (wheel_targets): derived from its minimum system in the lock. A
#: build host may accept newer wheels (a macos-15 runner accepts macosx_15_0, for example); the pinned hashes make pip
#: take the file pinned here.
_LEGACY_MANYLINUX = {17: "manylinux2014", 12: "manylinux2010", 5: "manylinux1"}


def wheel_file_prefix(name: str, version: str) -> str:
    return f"{re.sub(r'[-_.]+', '_', name).lower()}-{version}-"


def wheel_hash_problems(doc: dict, runtime_pins: dict[str, str], build_pins: dict[str, str], *, built=(),
                        targets: list[str], all_targets: bool, python_version: str | None = None,
                        sections: tuple[str, ...] = ("runtime", "build")) -> list[str]:
    """Disagreements between the wheel hash file and the Python pins (constraints and build constraints), and, with
    ``python_version``, the bundled Python the wheels were chosen for. ``built``: the packages the lock builds from git
    (builds.<name>), which no runtime table may hash; every other package of TOOLS must be hashed on every target."""
    built = set(built)
    problems: list[str] = []
    if doc.get("schema") != WHEEL_HASHES_SCHEMA or doc.get("schema_version") != 1:
        return [f"wheels.hashes: schema {WHEEL_HASHES_SCHEMA} version 1 expected"]
    if doc.get("index") != PYPI_INDEX:
        problems.append(f"wheels.hashes: index must be {PYPI_INDEX}")
    if python_version is not None and doc.get("python") != python_version:
        problems.append(f"wheels.hashes: the wheels were chosen for Python {doc.get('python')}, the lock pins "
                        f"python.version {python_version} (run lock-refresh --wheels)")
    used: set[str] = set()
    for section, pins in (("runtime", runtime_pins), ("build", build_pins)):
        if section not in sections:
            continue
        for target in targets:
            table = (doc.get(section) or {}).get(target) or {}
            where = f"wheels.hashes {section}.{target}"
            if not table:
                if pins:
                    problems.append(f"{where}: no wheel hashes (run lock-refresh --wheels)")
                continue
            for name, entry in table.items():
                if section == "runtime" and name in built:
                    continue  # reported below: a git build is pinned by builds.<name>, never here
                if name != canonical_name(name):
                    problems.append(f"{where}: {name} is not a normalised name")
                if name not in pins:
                    problems.append(f"{where}: {name} is not pinned in the {section} constraints")
                elif entry.get("version") != pins[name]:
                    problems.append(f"{where}: {name} {entry.get('version')}, the constraints pin {pins[name]}")
                if not HEX64.fullmatch(str(entry.get("sha256"))):
                    problems.append(f"{where}: {name} has no valid SHA-256 ({entry.get('sha256')!r})")
                file = str(entry.get("file", ""))
                if not (file.endswith(".whl") and file.lower().startswith(wheel_file_prefix(name, pins.get(name, "")))):
                    problems.append(f"{where}: {name} names the file {file!r}, not a wheel of {name} {pins.get(name)}")
            if section == "build" and set(table) != set(pins):
                problems.append(f"{where}: must hash exactly the build constraints {sorted(pins)}")
            if section == "runtime":
                used |= set(table) - built
                for name in sorted(set(TOOLS) - built - set(table)):
                    problems.append(f"{where}: {name} is missing")
                for name in sorted(built & set(table)):
                    problems.append(f"{where}: {name} is built from git (builds.{name}), not hashed here")
    if all_targets and used and set(runtime_pins) - used:
        problems.append(f"wheels.hashes: constraints pin packages no target installs: {sorted(set(runtime_pins) - used)}")
    return problems


def _packaging_modules():
    """packaging (markers, requirements, tags, utils), or pip's vendored copy: only lock-refresh --wheels and builds of selected
    sources need it."""
    try:
        from packaging import markers, requirements, tags, utils  # noqa: PLC0415
    except ImportError:
        try:
            from pip._vendor.packaging import markers, requirements, tags, utils  # noqa: PLC0415
        except ImportError:
            raise BuildError(f"{sys.executable} has no pip: run this with a Python that has it") from None
    return markers, requirements, tags, utils


def target_wheel_tags(target: str, python_version: str, tags_mod, lock: dict | None = None) -> list:
    """The wheel tags ``target`` accepts, most preferred first (pip's order for that interpreter and platforms)."""
    spec = (wheel_targets(lock) if lock is not None else WHEEL_TARGETS)[target]
    if "glibc" in spec:
        platforms = []
        for minor in range(spec["glibc"][1], 4, -1):
            platforms.append(f"manylinux_2_{minor}_{spec['arch']}")
            if minor in _LEGACY_MANYLINUX:
                platforms.append(f"{_LEGACY_MANYLINUX[minor]}_{spec['arch']}")
        platforms.append(f"linux_{spec['arch']}")
    elif "macos" in spec:
        platforms = list(tags_mod.mac_platforms(spec["macos"], spec["arch"]))
    else:
        platforms = list(spec["platforms"])
    major, minor = (int(x) for x in python_version.split(".")[:2])
    interpreter = f"cp{major}{minor}"
    return list(tags_mod.cpython_tags((major, minor), abis=[interpreter], platforms=platforms)) + \
        list(tags_mod.compatible_tags((major, minor), interpreter, platforms))


def marker_environment(target: str, python_version: str, lock: dict | None = None) -> dict:
    short = ".".join(python_version.split(".")[:2])
    return {"implementation_name": "cpython", "implementation_version": python_version,
            "platform_python_implementation": "CPython", "python_version": short,
            "python_full_version": python_version, "platform_release": "", "platform_version": "",
            **(wheel_targets(lock) if lock is not None else WHEEL_TARGETS)[target]["markers"]}


def select_wheel(files: list[dict], priority: list, utils_mod) -> dict | None:
    """The wheel of a release that pip prefers for the tags ``priority`` (None when none fits)."""
    rank = {tag: index for index, tag in enumerate(priority)}
    best = None
    for item in files:
        if item.get("packagetype") != "bdist_wheel" or item.get("yanked"):
            continue
        tags = utils_mod.parse_wheel_filename(item["filename"])[3]
        score = min((rank[tag] for tag in tags if tag in rank), default=None)
        if score is not None and (best is None or score < best[0]):
            best = (score, item)
    return None if best is None else {"file": best[1]["filename"], "sha256": best[1]["digests"]["sha256"]}


def missing_wheel_error(name: str, version: str, target: str, files: list[dict], priority: list, utils_mod) -> BuildError:
    """Explain a failed selection without admitting withdrawn files to the hash table."""
    for item in files:
        if item.get("packagetype") != "bdist_wheel" or not item.get("yanked"):
            continue
        try:
            tags = utils_mod.parse_wheel_filename(item["filename"])[3]
        except utils_mod.InvalidWheelFilename:
            continue
        if not tags.isdisjoint(priority):
            reason = " ".join((item.get("yanked_reason") or "").split()) or "no reason given"
            return BuildError(f"PyPI wheel {item['filename']} for {target} was yanked: {reason}")
    return BuildError(f"PyPI has no wheel of {name} {version} for {target}")


def pypi_release(name: str, version: str) -> dict:
    """PyPI's JSON description of one release: its files (with SHA-256) and its requirements."""
    with urllib.request.urlopen(PYPI_JSON.format(name=name, version=version), timeout=120) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def wheel_metadata(path: Path):
    """The METADATA of a local wheel (an email.message.Message: Name, Version, Requires-Dist)."""
    from email.parser import Parser  # noqa: PLC0415
    with zipfile.ZipFile(path) as zf:
        meta = next(n for n in zf.namelist() if n.endswith(".dist-info/METADATA") and n.count("/") == 1)
        return Parser().parsestr(zf.read(meta).decode("utf-8"))


def wheel_requires(path: Path) -> list[str]:
    """Requires-Dist of a local wheel."""
    return wheel_metadata(path).get_all("Requires-Dist") or []


def runtime_pin_table(lock: dict, repo: Path = REPO) -> dict[str, str]:
    """The packages the wheel hash file pins per target: the constraints, and the published wheel (wheels.<name>) of
    every GIT_BUILDABLE package the lock does not build from git."""
    wheels, built = lock["wheels"], git_builds(lock)
    return read_pins(repo / wheels["constraints"]) | {name: wheels[name] for name in GIT_BUILDABLE if name not in built}


def build_pin_table(lock: dict, repo: Path = REPO) -> dict[str, str]:
    """The build backend of the git builds (their build_constraints file; check_lock requires one for all)."""
    pins: dict[str, str] = {}
    for entry in git_builds(lock).values():
        pins |= read_pins(repo / entry["build_constraints"])
    return pins


def compute_wheel_hashes(lock: dict, repo: Path = REPO, *, built_wheels: dict[str, Path] | None = None,
                         release=pypi_release, only_target: str | None = None, only_backend: bool = False) -> dict:
    """The wheel hash file: for every target, the exact PyPI wheel (file and SHA-256) of every package the target
    installs, from the dependency closure of os-optics, os-optics-lens and os-optics-kit[extras] at the pinned
    versions (markers evaluated for the target), and of the build backend. A package built from git (builds.<name>) is
    not hashed here; its requirements come from its built wheel (``built_wheels``, which must be the pinned one).
    ``only_target`` resolves one target (a development check on one host): the other tables stay those of the file, less
    the packages built from git, and the document's ``resolved`` says so, which a release build refuses.
    ``only_backend`` resolves the build backend alone and keeps the rest of the file: a lock without git builds hashes
    none, and ``sources`` needs it to build the first wheel."""
    _markers, requirements_mod, tags_mod, utils_mod = _packaging_modules()
    wheels, python_version = lock["wheels"], lock["python"]["version"]
    built = git_builds(lock)
    runtime_pins = runtime_pin_table(lock, repo)
    build_pins = build_pin_table(lock, repo)
    closure_pins = runtime_pins | {name: str(entry["version"]) for name, entry in built.items()}
    releases: dict[tuple, dict] = {}

    def described(name: str, version: str) -> dict:
        if (name, version) not in releases:
            log(f"PyPI {name} {version}")
            doc = release(name, version)
            if canonical_name(doc["info"]["name"]) != name or doc["info"]["version"] != version:
                raise BuildError(f"PyPI answered {doc['info']['name']} {doc['info']['version']} for {name} {version}")
            releases[(name, version)] = doc
        return releases[(name, version)]

    built_requires: dict[str, list[str]] = {}
    for name, entry in {} if only_backend else built.items():
        path = (built_wheels or {}).get(name)
        if path is None:
            raise BuildError(f"{name} is built from git: pass {GIT_WHEEL_OPTIONS[name]} (the wheel of builds.{name}, "
                             "from `sources`)")
        if entry.get("sha256") and sha256_file(path) != entry["sha256"]:
            raise BuildError(f"{path} is not the pinned {name} wheel (builds.{name}.sha256)")
        meta = wheel_metadata(path)
        if canonical_name(str(meta.get("Name"))) != name or meta.get("Version") != entry.get("version"):
            raise BuildError(f"{path} is {meta.get('Name')} {meta.get('Version')}, not {name} {entry.get('version')} "
                             f"(builds.{name}.version)")
        built_requires[name] = meta.get_all("Requires-Dist") or []

    def requires(name: str) -> list[str]:
        if name in built_requires:
            return built_requires[name]
        return described(name, runtime_pins[name])["info"].get("requires_dist") or []

    doc = {"schema": WHEEL_HASHES_SCHEMA, "schema_version": 1,
           "note": "SHA-256 of every PyPI wheel of the distribution, per target. Generated by `python "
                   "tools/oso_bundle.py lock-refresh --wheels [--engine-wheel <wheel>] [--kit-wheel <wheel>] --write` "
                   "(the wheel of each git build of versions.lock.json builds) from PyPI's JSON API and pinned by "
                   "versions.lock.json wheels.hashes_sha256; the build downloads and installs with pip "
                   "--require-hashes from these entries only. A package built from git is pinned by its "
                   "builds.<name>.sha256 instead and is not listed here.",
           "index": PYPI_INDEX, "python": python_version, "runtime": {}, "build": {}}
    kept: dict = {}
    if only_target is not None:
        if only_target not in target_specs(lock):
            raise BuildError(f"unknown target {only_target}")
        kept = json.loads((repo / wheels["hashes"]).read_text(encoding="utf-8"))
        doc["resolved"] = [only_target]
    for target in target_specs(lock):
        if only_target not in (None, target):
            rows = kept["runtime"].get(target, {})
            doc["runtime"][target] = {name: row for name, row in rows.items() if name not in built}
            doc["build"][target] = kept["build"].get(target, {})
            continue
        env = marker_environment(target, python_version, lock)
        priority = target_wheel_tags(target, python_version, tags_mod, lock)
        wanted: dict[str, set] = {}
        queue = [] if only_backend else [("os-optics", frozenset()), ("os-optics-lens", frozenset()),
                                         ("os-optics-kit", frozenset(wheels.get("kit_extras", [])))]
        while queue:
            name, extras = queue.pop(0)
            if name in wanted and extras <= wanted[name]:
                continue
            wanted[name] = wanted.get(name, set()) | set(extras)
            for text in requires(name):
                req = requirements_mod.Requirement(text)
                if req.marker is not None and not any(req.marker.evaluate(env | {"extra": extra})
                                                      for extra in sorted(wanted[name]) or [""]):
                    continue
                dep = canonical_name(req.name)
                if dep not in closure_pins:
                    raise BuildError(f"{dep} (needed by {name} on {target}) is not pinned in {wheels['constraints']}")
                if not req.specifier.contains(closure_pins[dep], prereleases=True):
                    raise BuildError(f"{name} needs {text}; the lock installs {dep} {closure_pins[dep]}")
                queue.append((dep, frozenset(req.extras)))
        for section, names, pins in (("runtime", sorted(wanted), runtime_pins), ("build", sorted(build_pins), build_pins)):
            table = {}
            for name in names:
                if section == "runtime" and name in built:
                    continue
                files = described(name, pins[name])["urls"]
                choice = select_wheel(files, priority, utils_mod)
                if choice is None:
                    raise missing_wheel_error(name, pins[name], target, files, priority, utils_mod)
                table[name] = {"version": pins[name], **choice}
            doc[section][target] = table
    if only_backend:
        return json.loads((repo / wheels["hashes"]).read_text(encoding="utf-8")) | {"build": doc["build"]}
    return doc


def hashed_requirements(entries: dict[str, dict], extra: list[str] = ()) -> str:
    """A pip requirements file in --require-hashes form: name==version --hash=sha256:<digest>, one per entry."""
    lines = [f"{name}=={entry['version']} --hash=sha256:{entry['sha256']}" for name, entry in sorted(entries.items())]
    return "".join(f"{line}\n" for line in [*lines, *extra])


def launcher_npm_problems(lockfile: dict, where: str) -> list[str]:
    """The LAUNCHER_NPM_PACKAGES the app lockfile does not install at node_modules/<name> as a runtime package
    (``npm ci --omit=dev`` would leave it out, or a nested copy would not be where the launcher looks)."""
    problems = []
    for name in LAUNCHER_NPM_PACKAGES:
        entry = lockfile.get("packages", {}).get(f"node_modules/{name}")
        if not isinstance(entry, dict) or not entry.get("version"):
            problems.append(f"{where} does not install {name} at node_modules/{name}, required by the launcher")
        elif entry.get("dev") or entry.get("devOptional") or entry.get("optional"):
            problems.append(f"{where} installs {name} only for development or as optional, but the launcher requires it")
    return problems


def install_script_allowlist(manifest: dict, lockfile: dict) -> tuple[list[str], list[str]]:
    """The packages whose install scripts the build runs, and the problems of the allow-list.

    ``npm ci --ignore-scripts`` installs the app, then ``npm rebuild`` runs the scripts of exactly the packages that
    the app manifest's ``allowScripts`` names with ``true`` (as ``name@version``). Every package of the lockfile with
    install scripts (``hasInstallScript``) must have an entry, true or false, so that a new one cannot slip in
    unreviewed, and an allowed entry must name the version the lockfile resolves."""
    allow = manifest.get("allowScripts")
    if not isinstance(allow, dict):
        return [], ["the app manifest has no allowScripts object (the install-script allow-list)"]
    scripted: dict[str, set[str]] = {}
    for key, entry in lockfile.get("packages", {}).items():
        if key and entry.get("hasInstallScript"):
            name = key.rsplit("node_modules/", 1)[-1]
            scripted.setdefault(name, set()).add(str(entry.get("version")))

    def split(spec: str) -> tuple[str, str | None]:
        at = spec.rfind("@")
        return (spec[:at], spec[at + 1:]) if at > 0 else (spec, None)

    problems, rebuild = [], []
    entries = {split(spec): bool(value) for spec, value in allow.items()}
    for name, versions in sorted(scripted.items()):
        for version in sorted(versions):
            decision = entries.get((name, version), entries.get((name, None)))
            if decision is None:
                problems.append(f"{name}@{version} has install scripts and no allowScripts entry (true or false)")
            elif decision:
                rebuild.append(f"{name}@{version}")
    for (name, version), allowed in entries.items():
        if allowed and version is None:
            problems.append(f"allowScripts entry {name} must name its version ({name}@<version>) to be allowed")
        elif allowed and version not in scripted.get(name, set()):
            problems.append(f"allowScripts allows {name}@{version}, which the lockfile does not install with "
                            "install scripts")
    return rebuild, problems


def skill_problems(lock: dict, *, tag: str | None = None, release: bool = False) -> list[str]:
    """The official skill digests: ``history_sha256`` is the skill this lock builds (a candidate until it is released);
    ``released_history_sha256`` lists the skills of published releases only; ``unreleased_history_sha256`` lists
    digests of pre-release and dev builds kept only so that the launcher recognises an unchanged legacy copy. A tag
    (``tag``: check-lock --version, the draft release) or a release-grade check (``release``: check-lock --strict, a
    build without --dev) ships its own skill as a release's, so it must be a released one."""
    skill = lock.get("skill", {})
    problems = []
    if skill.get("name") != "optical-design":
        problems.append("skill.name must be optical-design")
    lists = {}
    for key, required in (("released_history_sha256", True), ("unreleased_history_sha256", False)):
        value = skill.get(key, None if required else [])
        if not isinstance(value, list) or not all(isinstance(d, str) and HEX64.fullmatch(d) for d in value):
            problems.append(f"skill.{key} must be a list of SHA-256 digests")
            continue
        if len(set(value)) != len(value):
            problems.append(f"skill.{key} names a digest twice")
        lists[key] = set(value)
    both = lists.get("released_history_sha256", set()) & lists.get("unreleased_history_sha256", set())
    if both:
        problems.append(f"skill: {sorted(both)} cannot be both released and unreleased")
    history = skill.get("history_sha256")
    if (tag is not None or release) and "released_history_sha256" in lists \
            and history not in lists["released_history_sha256"]:
        problems.append(f"the release {tag or '(release-grade)'} ships the skill {history}, which "
                        "skill.released_history_sha256 does not "
                        "list: mark it released in the release commit (python tools/oso_bundle.py lock-refresh "
                        "--mark-released --write)")
    return problems


def published_problems(lock: dict, tag: str | None = None) -> list[str]:
    """``product.published``: the last published release (its version, tag and files), which the README links. The
    candidate ``product.version`` is newer; equal only when checking that release's own tag (``tag``)."""
    product = lock.get("product") or {}
    published = product.get("published")
    if not isinstance(published, dict):
        return ["product.published (the last published release: version, tag, artifacts) is required: the README's "
                "downloads link its files, never the candidate's"]
    problems = []
    version, candidate = str(published.get("version", "")), str(product.get("version", ""))
    if not VERSION_RE.fullmatch(version):
        return [f"product.published.version {published.get('version')!r} is not a version"]
    if published.get("tag") != f"v{version}":
        problems.append(f"product.published.tag {published.get('tag')!r} is not v{version}")
    with contextlib.suppress(ValueError):
        if candidate == version:
            if tag is None or tag.lstrip("v") != version:
                problems.append(f"product.version {candidate} is the published release (product.published): a candidate "
                                "is newer than the last published release (equal only when checking its own tag)")
        elif _version_key(candidate) < _version_key(version):
            problems.append(f"product.version {candidate} is older than the published release {version}")
    artifacts = published.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return problems + ["product.published.artifacts must list the files of that release"]
    table, seen = platform_table(lock), set()
    for index, item in enumerate(artifacts):
        where = f"product.published.artifacts[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where} must be an object")
            continue
        kind, target, file = item.get("kind"), item.get("target"), str(item.get("file", ""))
        if kind not in RELEASE_KINDS:
            problems.append(f"{where}.kind {kind!r} is not one of {', '.join(RELEASE_KINDS)}")
        if target not in table:
            problems.append(f"{where}.target {target!r} is not a platform of the lock")
            continue
        if (kind, target) in seen:
            problems.append(f"{where}: {kind} {target} is listed twice")
        seen.add((kind, target))
        spec = table[target]
        expected = f"{archive_base(lock, version, target)}.{spec.get('archive')}" if kind == "portable" else \
            str((spec.get("desktop") or {}).get("artifact", "")).format(version=version, target=target)
        if file != expected:
            problems.append(f"{where}.file {file!r} is not the {kind} file name of {target} {version} ({expected})")
        if not HEX64.fullmatch(str(item.get("sha256", ""))):
            problems.append(f"{where}.sha256 (from the release's SHA256SUMS) is required")
        key, floor = FLOOR_KEYS.get(str(table[target].get("os")), ""), item.get("floor")
        if not (isinstance(floor, dict) and set(floor) == {key} and isinstance(floor[key], list) and floor[key]
                and all(isinstance(x, int) and not isinstance(x, bool) for x in floor[key])):
            problems.append(f"{where}.floor must be {{\"{key}\": [major, minor]}} (the minimum system of that release)")
    return problems


def development_problems(lock: dict, repo: Path = REPO) -> list[str]:
    """What only a development check may leave in a lock and its files; a release build refuses each."""
    problems = [f"builds.{name}.first_party changes the requirements of a development wheel; a release ships the "
                "requirements its commit states" for name, entry in git_builds(lock).items() if "first_party" in entry]
    with contextlib.suppress(OSError, KeyError, ValueError, TypeError):
        resolved = json.loads((repo / lock["wheels"]["hashes"]).read_text(encoding="utf-8")).get("resolved")
        if resolved is not None:
            problems.append(f"wheels.hashes was resolved for {', '.join(resolved)} only (lock-refresh --only-target, a "
                            "development check); run lock-refresh --wheels --write")
    return problems


def check_lock(lock: dict, repo: Path = REPO, *, target: str | None = None, strict: bool = True,
               version: str | None = None, runtime_wheels: bool = True) -> list[str]:
    """Every disagreement between versions.lock.json and the repository (and, when ``strict``, every null pin).
    ``runtime_wheels=False`` (the ``sources`` command, which installs no runtime wheel) leaves out the per-target
    runtime wheel table: a new git build's wheel is built by ``sources`` before lock-refresh --wheels can use it."""
    problems: list[str] = []

    def need(value, where: str, pattern: re.Pattern | None = HEX64) -> None:
        if value is None:
            if strict:
                problems.append(f"{where} is not pinned (null); a release build needs it")
        elif pattern is not None and not (isinstance(value, str) and pattern.fullmatch(value)):
            problems.append(f"{where} is not a valid digest: {value!r}")

    def same_file(rel: str | None, digest, where: str) -> None:
        if not rel:
            problems.append(f"{where}: no file named")
            return
        path = repo / rel
        if not path.is_file():
            problems.append(f"{where}: {rel} does not exist")
        elif digest != sha256_file(path):
            problems.append(f"{where}: {rel} has SHA-256 {sha256_file(path)}, the lock pins {digest}")

    if lock.get("schema") != "os-optics-agent.versions-lock" or lock.get("schema_version") != 3:
        problems.append("versions.lock.json: schema os-optics-agent.versions-lock version 3 expected")
    product = lock.get("product", {})
    if not VERSION_RE.fullmatch(str(product.get("version", ""))):
        problems.append(f"product.version {product.get('version')!r} is not a version")
    if version is not None and version.lstrip("v") != product.get("version"):
        problems.append(f"the requested version {version} differs from product.version {product.get('version')}")
    # what the code can build, and what the release ships of it
    problems += platform_problems(lock, repo)
    problems += published_problems(lock, version)
    problems += release_problems(lock)
    buildable = target_specs(lock)
    if target is not None and target not in buildable:
        known = platform_table(lock).get(target)
        problems.append(f"unknown target {target}" if known is None else
                        f"target {target} cannot be built: {known.get('status')} ({known.get('reason', '')})")
    targets = ([target] if target in buildable else []) if target is not None else \
        [t for t in selection(lock, "portable") if t in buildable]

    # DSH: the app manifest and lockfile are the ones pinned, and both name the pinned runtime
    dsh = lock.get("dsh", {})
    same_file(dsh.get("manifest"), dsh.get("manifest_sha256"), "dsh.manifest_sha256")
    same_file(dsh.get("lockfile"), dsh.get("lockfile_sha256"), "dsh.lockfile_sha256")
    with contextlib.suppress(OSError, ValueError, TypeError):
        manifest = json.loads((repo / dsh["manifest"]).read_text(encoding="utf-8"))
        if manifest.get("dependencies", {}).get(dsh.get("npm")) != dsh.get("version"):
            problems.append(f"{dsh['manifest']} does not depend on {dsh.get('npm')}@{dsh.get('version')} exactly")
        lockfile = json.loads((repo / dsh["lockfile"]).read_text(encoding="utf-8"))
        locked = lockfile.get("packages", {}).get(f"node_modules/{dsh.get('npm')}", {}).get("version")
        if locked != dsh.get("version"):
            problems.append(f"{dsh['lockfile']} resolves {dsh.get('npm')} to {locked}, the lock pins {dsh.get('version')}")
        if lockfile.get("packages", {}).get("", {}).get("dependencies") != manifest.get("dependencies"):
            problems.append(f"{dsh['lockfile']} was not generated from {dsh['manifest']} (dependencies differ)")
        problems += [f"{dsh['manifest']}: {p}" for p in install_script_allowlist(manifest, lockfile)[1]]
        problems += launcher_npm_problems(lockfile, dsh["lockfile"])

    # the private runtimes: any version, as long as every selected platform has its archive pinned by SHA-256
    node, python = lock.get("node", {}), lock.get("python", {})
    if not VERSION_RE.fullmatch(str(node.get("version", ""))):
        problems.append(f"node.version {node.get('version')!r} is not a version")
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(python.get("version", ""))) or not python.get("pbs_release"):
        problems.append("python.version (a CPython release) and python.pbs_release are required")
    for where, table in (("node.archives", node.get("archives")), ("node.sha256", node.get("sha256")),
                         ("python.triples", python.get("triples")), ("python.sha256", python.get("sha256"))):
        for name in sorted(set(table or {}) - set(platform_table(lock))):
            problems.append(f"{where}.{name} pins a platform that platforms does not list")
    for name in targets:
        need(node.get("sha256", {}).get(name), f"node.sha256.{name}")
        need(python.get("sha256", {}).get(name), f"python.sha256.{name}")
        if not node.get("archives", {}).get(name, "").startswith(f"node-v{node.get('version')}-"):
            problems.append(f"node.archives.{name} does not name a node-v{node.get('version')} archive")
        if not python.get("triples", {}).get(name):
            problems.append(f"python.triples.{name} is missing")

    # Python packages: the lock, the constraints file and the starter's requirements agree
    wheels = lock.get("wheels", {})
    built = git_builds(lock)
    same_file(wheels.get("constraints"), wheels.get("constraints_sha256"), "wheels.constraints_sha256")
    with contextlib.suppress(OSError, KeyError):
        constraints = read_pins(repo / wheels["constraints"])
        for name in TOOLS:
            if name in CONSTRAINED and name not in built:
                if constraints.get(name) != wheels.get(name):
                    problems.append(f"{wheels['constraints']} pins {name}=={constraints.get(name)}, the lock "
                                    f"{wheels.get(name)}")
            elif name in constraints:
                problems.append(f"{wheels['constraints']} must not pin {name} (wheels.{name}, or builds.{name} when it "
                                "is built from git, does)")
    requirements = repo / "workspace" / "requirements.txt"
    if requirements.is_file():
        for name, pinned in read_pins(requirements).items():
            if wheels.get(name) != pinned:
                problems.append(f"workspace/requirements.txt pins {name}=={pinned}, the lock {wheels.get(name)}")
    engine = re.fullmatch(r"os-optics>=(\d+)\.(\d+),<(\d+)\.(\d+)", str(lock.get("engine_range", "")))
    for where, value in (("wheels.os-optics", wheels.get("os-optics")),
                         *((("builds.os-optics.version", built["os-optics"].get("version")),) if "os-optics" in built
                           else ())):
        parts = re.match(r"(\d+)\.(\d+)", str(value or ""))
        pinned_engine = tuple(int(x) for x in parts.groups()) if parts else (-1, -1)
        if not engine or not (tuple(map(int, engine.group(1, 2))) <= pinned_engine < tuple(map(int, engine.group(3, 4)))):
            problems.append(f"os-optics {value} ({where}) is outside engine_range {lock.get('engine_range')!r}")
    for name in sorted(set(lock.get("builds") or {}) - set(GIT_BUILDABLE) - {"note"}):
        problems.append(f"builds.{name}: only {', '.join(GIT_BUILDABLE)} can be built from git")
    build_files = set()
    for name, entry in built.items():
        commit = str(entry.get("commit", ""))
        if entry.get("source") != "git" or not HEX40.fullmatch(commit):
            problems.append(f"builds.{name} needs source git and a 40-digit commit")
        local = git_local_version(str(wheels.get(name)), commit)
        if entry.get("version") != local:
            problems.append(f"builds.{name}.version {entry.get('version')!r} is not the local build of {name} "
                            f"{wheels.get(name)} at that commit ({local})")
        wheel = str(entry.get("wheel", ""))
        if not (wheel.endswith(".whl") and wheel.startswith(wheel_file_prefix(name, str(entry.get("version"))))):
            problems.append(f"builds.{name}.wheel {wheel!r} is not a wheel of {name} {entry.get('version')}")
        if not entry.get("version_file") or Path(str(entry["version_file"])).is_absolute():
            problems.append(f"builds.{name}.version_file (the file of the commit whose __version__ the build sets) is "
                            "required")
        need(entry.get("sha256"), f"builds.{name}.sha256")
        if "viewer_theme" in entry and (name != "os-optics" or not isinstance(entry["viewer_theme"], bool)):
            problems.append(f"builds.{name}.viewer_theme: only builds.os-optics declares it, true or false")
        same_file(entry.get("build_constraints"), entry.get("build_constraints_sha256"),
                  f"builds.{name}.build_constraints")
        build_files.add(entry.get("build_constraints"))
    if len(build_files) > 1:
        problems.append(f"builds: every git build uses one build environment; they name {sorted(map(str, build_files))}")

    # Python wheels: every file is pinned by SHA-256 per target (installed with pip --require-hashes)
    same_file(wheels.get("hashes"), wheels.get("hashes_sha256"), "wheels.hashes_sha256")
    with contextlib.suppress(OSError, KeyError, ValueError, TypeError):
        runtime_pins = runtime_pin_table(lock, repo)
        build_pins = build_pin_table(lock, repo)
        hashes_doc = json.loads((repo / wheels["hashes"]).read_text(encoding="utf-8"))
        problems += wheel_hash_problems(hashes_doc, runtime_pins, build_pins, built=set(built),
                                        targets=targets, all_targets=target is None,
                                        python_version=python.get("version"),
                                        sections=("runtime", "build") if runtime_wheels else ("build",))

    catalog = lock.get("catalog", {})
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.[1-9]\d*", str(catalog.get("release", ""))):
        problems.append(f"catalog.release {catalog.get('release')!r} is not a catalog release label")
    need(catalog.get("sha256"), "catalog.sha256")
    if lock.get("tree_schema_version") != 1:
        problems.append("tree_schema_version must be 1")

    harness = lock.get("harness", {})
    if harness.get("source") == "git" and not HEX40.fullmatch(str(harness.get("commit", ""))):
        problems.append("harness.commit must be a 40-digit commit")
    need(harness.get("plugin_sha256"), "harness.plugin_sha256")
    need(harness.get("templates_sha256"), "harness.templates_sha256")
    for name in targets:
        if name.startswith("linux") and name != "linux-x64":
            need(harness.get("runtime_overlay", {}).get(name), f"harness.runtime_overlay.{name}")

    problems += skill_problems(lock, tag=version, release=strict)
    skill = lock.get("skill", {})
    need(skill.get("history_sha256"), "skill.history_sha256")

    identity = lock.get("identity", {})
    same_file(identity.get("overlay"), identity.get("overlay_sha256"), "identity.overlay_sha256")
    same_file(identity.get("patch"), identity.get("patch_sha256"), "identity.patch_sha256")
    with contextlib.suppress(OSError, KeyError, ValueError):
        overlay = json.loads((repo / identity["overlay"]).read_text(encoding="utf-8"))
        if overlay.get("dsh_version") != dsh.get("version"):
            problems.append(f"{identity['overlay']} is for dsh {overlay.get('dsh_version')}, the lock pins {dsh.get('version')}")
        try:
            identity_raster(lock, repo)
        except BuildError as e:
            problems.append(f"{identity['overlay']}: {e}")
    problems += [f"packaging/launcher/{name} is missing" for name in LAUNCHER_FILES
                 if not (repo / "packaging" / "launcher" / name).is_file()]
    problems += notices_problems(lock, repo)
    return problems


#: Blocks of THIRD_PARTY_NOTICES.md written from the lock and the lockfiles (``notices --write``; check-lock and every
#: build compare them): the component and runtime versions, the Python packages of the constraints and the npm
#: packages (name@version, grouped by the licence each declares) of the app lockfile. The licences of the Python
#: packages are hand data (as declared on PyPI) kept only for the exact version that was reviewed.
NOTICES_BLOCKS = ("components", "runtimes", "python-packages", "npm-runtime", "npm-packages")
NOTICES_BEGIN = "<!-- oso-notices:{name} begin: generated by `python tools/oso_bundle.py notices --write` -->"
NOTICES_END = "<!-- oso-notices:{name} end -->"
#: The licence of a new or changed Python pin must be filled in before check-lock passes.
LICENCE_TODO = "(fill in: the licence declared on PyPI)"


def _notices_python_licences(text: str) -> dict[tuple[str, str], str]:
    """Keep a human-reviewed licence only for the same release. A patch can change the declaration."""
    begin, end = NOTICES_BEGIN.format(name="python-packages"), NOTICES_END.format(name="python-packages")
    table = text.split(begin, 1)[1].split(end, 1)[0] if begin in text else text
    rows = re.findall(r"(?m)^\| ([A-Za-z0-9][A-Za-z0-9._-]*) \| ([^ |]+) \| (.+?) \|$", table)
    return {(canonical_name(name), version): licence for name, version, licence in rows if name != "Package"}


def npm_shipped(lock: dict, repo: Path = REPO) -> dict[tuple[str, str], str]:
    """{(name, version): licence} of every npm package the app lockfile installs (not its dev packages)."""
    lockfile = json.loads((repo / lock["dsh"]["lockfile"]).read_text(encoding="utf-8"))
    shipped = {}
    for key, entry in lockfile.get("packages", {}).items():
        if key and not entry.get("dev"):
            licence = entry.get("license")
            shipped[(key.rsplit("node_modules/", 1)[-1], str(entry.get("version")))] = \
                licence if isinstance(licence, str) and licence else None
    return shipped


def notices_block(lock: dict, name: str, text: str, repo: Path = REPO) -> tuple[str, list[str]]:
    """The generated text of one block of THIRD_PARTY_NOTICES.md (``text``: the current file, for the hand-kept
    Python licences) and the problems that need a person (a licence nobody filled in)."""
    wheels, python, node, dsh = (lock[k] for k in ("wheels", "python", "node", "dsh"))
    if name == "components":
        versions = tool_versions(lock)
        return (f"- os-optics {versions['os-optics']}, os-optics-kit {versions['os-optics-kit']}, os-optics-lens "
                f"{versions['os-optics-lens']}: <https://github.com/JunLin615/os-optics>, "
                "<https://github.com/JunLin615/os-optics-kit>, <https://github.com/JunLin615/os-optics-lens>. "
                "os-optics-lens carries the attributions of its optical prescription sources in its `licenses/` "
                "files."), []
    if name == "runtimes":
        return (f"- CPython {python['version']} (Python Software Foundation License 2.0), from python-build-standalone "
                f"{python['pbs_release']} (<https://github.com/astral-sh/python-build-standalone>, which also ships "
                "OpenSSL, SQLite, libffi, zlib, bzip2, xz and Tcl/Tk under their own licenses).\n"
                f"- Node.js {node['version']} (MIT, with the bundled libraries listed in its `LICENSE`): "
                "<https://nodejs.org/>."), []
    if name == "python-packages":
        pins = {n: v for n, v in read_pins(repo / wheels["constraints"]).items() if n not in TOOLS}
        licences = _notices_python_licences(text)
        lines = ["| Package | Version | License (as declared on PyPI) |", "| --- | --- | --- |"]
        problems = []
        for package in sorted(pins):
            licence = licences.get((package, pins[package]), LICENCE_TODO)
            if licence == LICENCE_TODO:
                problems.append(f"{NOTICES}: fill in the PyPI licence of {package} {pins[package]}")
            lines.append(f"| {package} | {pins[package]} | {licence} |")
        return "\n".join(lines), problems
    shipped = npm_shipped(lock, repo)
    if name == "npm-runtime":
        licence = shipped.get((dsh["npm"], dsh["version"])) or "licence not declared"
        return (f"## npm packages ({len(shipped)})\n\n"
                f"The workbench runtime is the DeepSeek Harness (`{dsh['npm']}` {dsh['version']}, {licence}, "
                "<https://github.com/deepseek-ai/deepseek-harness>) with its dependencies, installed from "
                f"`{dsh['lockfile']}`."), []
    if name == "npm-packages":
        groups: dict[str, list[tuple[str, str]]] = {}
        problems = []
        for package, licence in shipped.items():
            if licence is None:
                problems.append(f"{NOTICES}: {dsh['lockfile']} declares no licence for {'@'.join(package)}")
            groups.setdefault(licence or "Not declared", []).append(package)
        sections = [f"### {licence} ({len(entries)})\n\n" + ", ".join("@".join(p) for p in sorted(entries))
                    for licence, entries in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))]
        return "\n\n".join(sections), problems
    raise KeyError(name)


def render_notices(lock: dict, repo: Path = REPO) -> tuple[str | None, list[str]]:
    """THIRD_PARTY_NOTICES.md with its generated blocks rewritten from the lock and the lockfiles, and the problems
    (a missing file or marker, a licence to fill in)."""
    path = repo / NOTICES
    if not path.is_file():
        return None, [f"{NOTICES} is missing (it ships in every archive)"]
    text = path.read_text(encoding="utf-8")
    problems = []
    for name in NOTICES_BLOCKS:
        begin, end = NOTICES_BEGIN.format(name=name), NOTICES_END.format(name=name)
        if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) > text.index(end):
            problems.append(f"{NOTICES}: needs one block '{begin}' ... '{end}'")
            continue
        try:
            block, needs = notices_block(lock, name, text, repo)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            problems.append(f"{NOTICES}: cannot generate the {name} block ({type(exc).__name__}: {exc})")
            continue
        problems += needs
        head, rest = text.split(begin, 1)
        text = f"{head}{begin}\n{block}\n{end}{rest.split(end, 1)[1]}"
    return text, problems


def notices_problems(lock: dict, repo: Path = REPO) -> list[str]:
    """THIRD_PARTY_NOTICES.md ships in every archive: its generated blocks must be what the lock, the constraints and
    the app lockfile give (each differing block is named, with its first differing line)."""
    rendered, problems = render_notices(lock, repo)
    if rendered is None:
        return problems
    current = (repo / NOTICES).read_text(encoding="utf-8")
    for name in NOTICES_BLOCKS:
        begin, end = NOTICES_BEGIN.format(name=name), NOTICES_END.format(name=name)
        if begin not in current or end not in current:
            continue
        have = current.split(begin, 1)[1].split(end, 1)[0].strip("\n").splitlines()
        want = rendered.split(begin, 1)[1].split(end, 1)[0].strip("\n").splitlines()
        if have != want:
            first = next((i for i, (a, b) in enumerate(zip(have, want)) if a != b), min(len(have), len(want)))
            problems.append(f"{NOTICES}: the {name} block differs from the lock (run python tools/oso_bundle.py "
                            f"notices --write); line {first + 1} should be "
                            f"{(want[first] if first < len(want) else '<nothing>')[:300]!r}, "
                            f"is {(have[first] if first < len(have) else '<nothing>')[:300]!r}")
    return problems


def unpinned(lock: dict, target: str) -> list[str]:
    """The pins a --dev build may leave null."""
    return [p.split(" is not pinned")[0] for p in check_lock(lock, target=target, strict=True)
            if "is not pinned" in p]


# ------------------------------------------------------------------------------------------------- host and fetch

def host_target(lock: dict | None = None) -> str | None:
    """The platform of this machine (by sys.platform and platform.machine(), from the lock's platforms, including
    the ones that cannot be built yet, so that a build there names the reason)."""
    machine = platform.machine().lower()
    os_name = "linux" if sys.platform.startswith("linux") else sys.platform
    for name, spec in platform_table(lock if lock is not None else LOCK).items():
        if isinstance(spec, dict) and spec.get("os") == os_name and \
                machine in [str(m).lower() for m in spec.get("machines") or ()]:
            return name
    return None


def glibc_version() -> tuple[int, int] | None:
    libc, ver = platform.libc_ver()
    if libc != "glibc" or not ver:
        return None
    major, minor = (ver.split(".") + ["0"])[:2]
    return int(major), int(minor)


def run(argv: list, *, env: dict | None = None, cwd: Path | None = None, capture: bool = False,
        timeout: float = 3600) -> subprocess.CompletedProcess:
    shown = " ".join(str(a) for a in argv)
    log(f"$ {shown[:400]}")
    proc = subprocess.run([str(a) for a in argv], env=env, cwd=str(cwd) if cwd else None, timeout=timeout,
                          capture_output=capture, text=capture, encoding="utf-8" if capture else None,
                          errors="replace" if capture else None)
    if proc.returncode != 0:
        detail = (proc.stdout or "")[-3000:] + (proc.stderr or "")[-3000:] if capture else ""
        raise BuildError(f"command failed ({proc.returncode}): {shown[:400]}\n{detail}")
    return proc


def fetch(url: str, sha256: str | None, dest_dir: Path, name: str) -> Path:
    """Download ``url`` into the cache (once) and verify its pinned SHA-256."""
    if sha256 is None or not HEX64.fullmatch(str(sha256)):
        raise BuildError(f"{name} has no pinned SHA-256 in versions.lock.json; nothing was downloaded")
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / name
    if not path.is_file():
        log(f"download {url}")
        tmp = path.with_name(path.name + ".part")
        with urllib.request.urlopen(url, timeout=600) as response, open(tmp, "wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out)
        os.replace(tmp, path)
    actual = sha256_file(path)
    if actual != sha256:
        path.unlink()
        raise BuildError(f"{name}: SHA-256 {actual} differs from the pinned {sha256}; download removed")
    return path


def extract_single_root(archive: Path, dest: Path) -> None:
    """Extract an archive with one top folder so that the folder's contents become ``dest``."""
    tmp = Path(tempfile.mkdtemp(dir=dest.parent, prefix=".extract-"))
    try:
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    target = (tmp / info.filename).resolve()
                    if not str(target).startswith(str(tmp.resolve())):
                        raise BuildError(f"{archive.name}: unsafe member {info.filename}")
                zf.extractall(tmp)
        else:
            with tarfile.open(archive) as tf:
                tf.extractall(tmp, filter="data")
        tops = list(tmp.iterdir())
        if len(tops) != 1 or not tops[0].is_dir():
            raise BuildError(f"{archive.name}: expected one top folder, found {[t.name for t in tops]}")
        if dest.exists():
            shutil.rmtree(dest)
        tops[0].rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


#: git settings of every export: no line-ending conversion and no user or system attributes file, so that the files of
#: a commit are the same bytes on every host (a Windows checkout with core.autocrlf=true, or a global gitattributes,
#: would otherwise change the wheel's bytes and so its pinned SHA-256). The repositories' own .gitattributes still
#: apply (os-optics, os-optics-kit: eol=lf). Pin the archive modes too: tar.umask=user would
#: otherwise let a private umask change the permissions npm packs for tracked plugin files.
GIT_EXPORT_CONFIG = ("-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "core.attributesFile=",
                     "-c", "tar.umask=0022")


# what git says when the repository answers but does not have the commit (a pin that was never pushed there)
MISSING_COMMIT_MARKERS = ("not our ref", "couldn't find remote ref", "unadvertised object", "no such remote ref")


def unfetchable_commit(repo_url: str, commit: str, git_stderr: str = "") -> str:
    """Why a pinned commit could not be fetched, and what to do. Only when git reports that the repository does not
    have the commit (MISSING_COMMIT_MARKERS) is it an unpushed pin: a commit that exists only in a local clone blocks
    every build that fetches it from the lock's repository, CI's included. Any other failure (network, DNS, proxy,
    access, rate limit, a wrong URL) is reported with git's own words and is no reason to re-pin."""
    lines = dict.fromkeys(line.strip() for line in git_stderr.splitlines() if line.strip())  # both attempts, once
    said = " ".join(list(lines)[-3:])
    if any(marker in git_stderr.lower() for marker in MISSING_COMMIT_MARKERS):
        return (f"commit {commit} is not in {repo_url} (git: {said}): a pinned commit (builds.<name>.commit, "
                "harness.commit) must be pushed to the repository the lock names before CI, or any host without a "
                "clone that has it, can build it. Push the commit (or re-pin the lock to a pushed one); on a host "
                "with such a clone, --engine-repo/--kit-repo/--lens-repo/--harness-repo may name it.")
    return (f"commit {commit} could not be fetched from {repo_url}: git failed for another reason than a missing "
            f"commit (git: {said or 'no message'}). Check the network, proxy, access and the repository URL, then "
            "retry; this alone does not mean the pin is wrong.")


def git_mirror(repo_url: str, cache: Path) -> Path:
    """The cache folder of a repository's mirror, named by the last part of its URL or path; a backslash ends a part
    too (a Windows path), so the folder does not repeat the whole local path (Windows MAX_PATH)."""
    name = re.split(r"[\\/]", repo_url.rstrip("/\\"))[-1]
    return cache / "git" / re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")


def git_fetch(repo_url: str, commit: str, cache: Path) -> Path:
    """The cache's mirror of a git repository (a URL or a local path, only read), holding ``commit``."""
    mirror = git_mirror(repo_url, cache)
    if not (mirror / "HEAD").is_file():
        mirror.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "-q", "--bare", mirror])
    have = subprocess.run(["git", "-C", str(mirror), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True)
    if have.returncode != 0:
        said = ""
        for depth in (["--depth", "1"], []):  # a shallow fetch first; some servers only serve the full history
            fetched = subprocess.run(["git", "-C", str(mirror), "fetch", "-q", *depth, repo_url, commit],
                                     capture_output=True, text=True, encoding="utf-8", errors="replace")
            if fetched.stderr:
                sys.stderr.write(fetched.stderr)  # git's own words stay in the log
            said += fetched.stderr or ""
            if fetched.returncode == 0:
                break
        else:
            raise BuildError(unfetchable_commit(repo_url, commit, said))
    return mirror


def git_export(repo_url: str, commit: str, dest: Path, cache: Path) -> None:
    """Export ``commit`` of a git repository (a URL or a local path, only read) into ``dest``: a git archive (no
    checkout) with GIT_EXPORT_CONFIG, so the bytes do not depend on the host's git settings."""
    mirror = git_fetch(repo_url, commit, cache)
    dest.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(["git", *GIT_EXPORT_CONFIG, "-C", str(mirror), "archive", "--format=tar", commit],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(dest, filter="data")


# ------------------------------------------------------------------------------------------------- runtimes

class Runtimes:
    """The pinned Node and Python of one target, extracted into ``base`` (runtime/node, runtime/python)."""

    def __init__(self, lock: dict, target: str, base: Path, cache: Path) -> None:
        self.lock, self.target, self.base, self.cache = lock, target, base, cache
        self.windows = target_specs(lock)[target]["os"] == "win32"

    def install(self) -> None:
        node = self.lock["node"]
        archive = node["archives"][self.target]
        path = fetch(node["url"].format(version=node["version"], archive=archive), node["sha256"][self.target],
                     self.cache / "downloads", archive)
        (self.base).mkdir(parents=True, exist_ok=True)
        extract_single_root(path, self.base / "node")
        py = self.lock["python"]
        name = f"cpython-{py['version']}+{py['pbs_release']}-{py['triples'][self.target]}-install_only.tar.gz"
        url = py["url"].format(release=py["pbs_release"], version=py["version"], triple=py["triples"][self.target])
        path = fetch(url, py["sha256"][self.target], self.cache / "downloads", name)
        extract_single_root(path, self.base / "python")

    @property
    def node(self) -> Path:
        return self.base / "node" / ("node.exe" if self.windows else "bin/node")

    @property
    def npm_cli(self) -> Path:
        lib = self.base / "node" / ("node_modules" if self.windows else "lib/node_modules")
        return lib / "npm" / "bin" / "npm-cli.js"

    @property
    def python(self) -> Path:
        return self.base / "python" / ("python.exe" if self.windows else "bin/python3")

    def node_env(self, extra: dict | None = None) -> dict:
        env = clean_env()
        env["PATH"] = os.pathsep.join([str(self.node.parent), env.get("PATH", "")])
        env.update({"npm_config_cache": str(self.cache / "npm"), "npm_config_update_notifier": "false",
                    "npm_config_fund": "false", "npm_config_audit": "false"})
        env.update(extra or {})
        return env

    def npm(self, args: list, cwd: Path, env: dict | None = None, capture: bool = False):
        env = env or self.node_env()
        env["npm_execpath"] = str(self.npm_cli)
        return run([self.node, self.npm_cli, *args], cwd=cwd, env=env, capture=capture)


#: pip settings a build keeps from the caller (TLS and proxy plumbing); every other PIP_* is dropped, so that no
#: index, find-links, constraint or install option of the calling shell reaches the build.
PIP_KEPT = ("PIP_CERT", "PIP_CLIENT_CERT", "PIP_PROXY", "PIP_TIMEOUT", "PIP_DEFAULT_TIMEOUT", "PIP_RETRIES",
            "PIP_CACHE_DIR", "PIP_NO_CACHE_DIR")


def clean_env() -> dict:
    """The build's child environment: the caller's, without variables that could redirect the bundled runtimes or
    pip's package sources (PIP_INDEX_URL, PIP_EXTRA_INDEX_URL, PIP_FIND_LINKS, ...)."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in (
        "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONPYCACHEPREFIX",
        "PYTHONOPTIMIZE", "VIRTUAL_ENV", "NODE_OPTIONS", "NODE_PATH", "SOURCE_DATE_EPOCH") and not (k.upper().startswith("PIP_") and k.upper() not in PIP_KEPT)}
    env.update({"PYTHONNOUSERSITE": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_CONFIG_FILE": os.devnull,
                "PYTHONUTF8": "1"})
    return env


# ------------------------------------------------------------------------------------------------- sources

SOURCES_SCHEMA = "os-optics-agent.bundle-sources"

#: The folder of a sources folder that holds the identity overlay's bitmap icons, copied from the pinned harness commit.
IDENTITY_SOURCES = "identity"


def identity_raster(lock: dict, repo: Path = REPO) -> tuple[str, list[str]]:
    """(harness folder, [web-client paths]) of the identity overlay's bitmap icons (``icons.raster``): each web-client
    file is replaced by the harness file of the same name in that folder. ("", []) when the overlay has none."""
    overlay = json.loads((repo / lock["identity"]["overlay"]).read_text(encoding="utf-8"))
    raster = (overlay.get("icons") or {}).get("raster") or {}
    if not raster:
        return "", []
    source = str(raster.get("source", ""))
    targets = [str(rel) for rel in raster.get("replace") or []]
    if not source.startswith("harness:") or not targets:
        raise BuildError("identity overlay: icons.raster needs a harness:<folder> source and the files it replaces")
    names = [Path(rel).name for rel in targets]
    if len(set(names)) != len(names):
        raise BuildError("identity overlay: icons.raster replaces two files of the same name")
    return source.split(":", 1)[1].strip("/"), targets


def normalize_plugin_modes(plugin_dir: Path) -> None:
    """Give the generated plugin files in the private export the same modes as its tracked files.

    npm pack removes group and other write permissions but preserves the difference between
    0600 and 0644. Normalize only the build outputs before packing, leaving the caller's umask
    and npm cache alone.
    """
    if os.name == "nt":
        return  # Node already reports regular files as 0644 on Windows.
    lib = plugin_dir / "lib"
    if lib.is_symlink():
        raise BuildError("expected a directory for the generated plugin lib")
    for path in lib.iterdir():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BuildError(f"expected a regular generated plugin file: {path.name}")
        path.chmod(0o644)


def build_sources(lock: dict, out: Path, cache: Path, *, repos: dict[str, str | None] | None = None,
                  harness_repo: str | None, dev: bool) -> dict:
    """The platform-independent inputs: the git-built wheels (builds.<name>) and the workbench plugin built from their
    pinned commits, and the harness composition. Verified against the lock (null pins only with ``dev``). ``repos``:
    {package: another clone of its repository (a URL or a local path, only read)}."""
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="oso-sources-", dir=cache))
    record: dict = {"schema": SOURCES_SCHEMA, "schema_version": 2}
    try:
        host = host_target(lock)
        if host not in target_specs(lock):
            raise BuildError(f"this host ({sys.platform} {platform.machine()}) cannot build the sources")
        runtimes = Runtimes(lock, host, work / "runtime", cache)
        runtimes.install()

        (out / "wheels").mkdir(exist_ok=True)
        # a published package (no builds.<name>): nothing to build, pip takes it from PyPI by its pinned hash
        record["builds"] = {}
        built = git_builds(lock)
        if built:
            vpy = build_backend(lock, runtimes, work)
            for name, entry in built.items():
                record["builds"][name] = build_git_wheel(lock, name, entry, vpy, work, out / "wheels", cache,
                                                         (repos or {}).get(name), dev)

        harness = lock["harness"]
        hsrc = work / "harness"
        git_export(harness_repo or harness["repo"], harness["commit"], hsrc, cache)
        problems = harness_pin_problems(lock, hsrc)
        if problems:  # before the plugin build: a harness commit written for another runtime never ships
            raise BuildError(f"os-optics-harness @ {harness['commit'][:12]} disagrees with the lock: " + "; ".join(problems))
        plugin_dir = hsrc / harness["plugin"]["package_dir"]
        runtimes.npm(["ci", "--ignore-scripts", "--no-audit", "--no-fund"], plugin_dir)
        runtimes.npm(["run", "build"], plugin_dir)
        normalize_plugin_modes(plugin_dir)
        packed = runtimes.npm(["run", "--silent", "pack:plugin"], plugin_dir, capture=True)
        tarball = Path(packed.stdout.strip().splitlines()[-1])
        if tarball.name != harness["plugin"]["tarball"]:
            raise BuildError(f"the harness plugin packed as {tarball.name}, the lock names {harness['plugin']['tarball']}")
        record["harness"] = {"commit": harness["commit"], "plugin_tarball": tarball.name,
                             "plugin_sha256": sha256_file(tarball),
                             "templates_sha256": tree_digest(hsrc / harness["templates"])}
        verify("harness.plugin_sha256", harness.get("plugin_sha256"), record["harness"]["plugin_sha256"], dev)
        verify("harness.templates_sha256", harness.get("templates_sha256"), record["harness"]["templates_sha256"], dev)
        (out / "plugins").mkdir(exist_ok=True)
        shutil.copy2(tarball, out / "plugins" / tarball.name)
        if (out / "composition").exists():
            shutil.rmtree(out / "composition")
        shutil.copytree(hsrc / harness["templates"], out / "composition")
        folder, targets = identity_raster(lock)
        identity = out / IDENTITY_SOURCES
        if identity.exists():
            shutil.rmtree(identity)
        record["harness"]["identity_files"] = {}
        for rel in targets:
            name = Path(rel).name
            if not (hsrc / folder / name).is_file():
                raise BuildError(f"os-optics-harness @ {harness['commit'][:12]} has no {folder}/{name}, an icon of the "
                                 f"identity overlay")
            identity.mkdir(exist_ok=True)
            shutil.copy2(hsrc / folder / name, identity / name)
            record["harness"]["identity_files"][name] = sha256_file(identity / name)
        (out / "sources.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8", newline="\n")
        return record
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _version_key(text: str) -> tuple:
    """A semantic version for comparison: (major, minor, patch, prerelease); a release sorts after its prereleases."""
    match = re.fullmatch(r"v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+\S*)?", text.strip())
    if not match:
        raise ValueError(f"not a version: {text!r}")
    pre = match.group(4)
    pre_key = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")) if pre else ((2, 0, ""),)
    return tuple(int(match.group(i) or 0) for i in (1, 2, 3)) + (pre_key,)


def satisfies(version: str, spec: str) -> bool:
    """Whether ``version`` satisfies an npm range of the forms the runtime and plugin use: exact versions, ``>=``,
    ``>``, ``<=``, ``<``, ``=``, ``^`` and ``~``, joined by spaces (and) and ``||`` (or); ``*`` and an empty range
    match everything. Prereleases compare by their release (enough for the floors and exact pins checked here)."""
    v = _version_key(version)
    for alternative in spec.split("||"):
        ok = True
        for part in alternative.split():
            op, text = re.match(r"(>=|<=|>|<|=|\^|~)?(.*)", part).groups()
            if text in ("", "*", "x"):
                continue
            ref = _version_key(text)
            if op == "^":
                upper = (ref[0] + 1, 0, 0) if ref[0] else (0, ref[1] + 1, 0) if ref[1] else (0, 0, ref[2] + 1)
                ok &= ref <= v and v[:3] < upper
            elif op == "~":
                ok &= ref <= v and v[:3] < (ref[0], ref[1] + 1, 0)
            else:
                ok &= {">=": v >= ref, ">": v > ref, "<=": v <= ref, "<": v < ref}.get(op, v == ref)
        if ok:
            return True
    return False


def harness_pin_problems(lock: dict, hsrc: Path, repo: Path = REPO) -> list[str]:
    """The harness at the pinned commit was written for the runtime and Node.js the lock ships: its dsh/package.json
    pin, the workbench plugin's engines (dsh, node) and version, launcher-environment.json's runtime, and its
    dsh/package-lock.json installs the runtime tree the app lockfile ships (runtime_tree_problems)."""
    dsh, node = lock["dsh"], lock["node"]["version"]
    plugin_meta = lock["harness"]["plugin"]
    problems = []
    with contextlib.suppress(OSError, ValueError):
        pinned = json.loads((hsrc / "dsh" / "package.json").read_text(encoding="utf-8")).get("dependencies", {})
        if pinned.get(dsh["npm"]) != dsh["version"]:
            problems.append(f"dsh/package.json pins {dsh['npm']} {pinned.get(dsh['npm'])}, the lock {dsh['version']}")
    plugin_path = hsrc / plugin_meta["package_dir"] / "package.json"
    with contextlib.suppress(OSError, ValueError):
        plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
        engines = plugin.get("engines", {})
        if plugin.get("version") != plugin_meta["version"]:
            problems.append(f"the workbench plugin is version {plugin.get('version')}, the lock names "
                            f"{plugin_meta['version']}")
        if engines.get("dsh") and not satisfies(dsh["version"], engines["dsh"]):
            problems.append(f"the workbench plugin needs dsh {engines['dsh']}, the lock pins {dsh['version']}")
        if engines.get("node") and not satisfies(node, engines["node"]):
            problems.append(f"the workbench plugin needs Node.js {engines['node']}, the lock pins {node}")
    contract = hsrc / lock["harness"]["templates"] / "launcher-environment.json"
    with contextlib.suppress(OSError, ValueError):
        runtime = json.loads(contract.read_text(encoding="utf-8")).get("runtime")
        if runtime is not None and runtime != f"{dsh['npm']}@{dsh['version']}":
            problems.append(f"launcher-environment.json was written for {runtime}, the lock ships "
                            f"{dsh['npm']}@{dsh['version']}")
    with contextlib.suppress(OSError, ValueError):
        harness_lock = json.loads((hsrc / "dsh" / "package-lock.json").read_text(encoding="utf-8"))
        app_lock = json.loads((repo / dsh["lockfile"]).read_text(encoding="utf-8"))
        problems += runtime_tree_problems(harness_lock, app_lock, dsh["npm"], dsh["lockfile"])
    return problems


def runtime_tree_problems(harness_lock: dict, app_lock: dict, npm: str, app_name: str) -> list[str]:
    """The shipped app lockfile installs the runtime tree the harness tests: every package of the runtime's scope
    (``@deepseek-ai/...`` for ``@deepseek-ai/dsh``) at the same install path, version and integrity in both lockfiles,
    and every other package both install (outside the harness's dev-only ones) at the same version and integrity.
    Packages only one side installs (the app's pnpm, the harness's test tools) are not compared."""
    scope = npm.split("/", 1)[0] + "/" if npm.startswith("@") else npm

    def packages(doc: dict) -> dict[str, dict]:
        return {k: v for k, v in (doc.get("packages") or {}).items() if k and not v.get("dev")}

    def in_scope(key: str) -> bool:
        return key.rsplit("node_modules/", 1)[-1].startswith(scope)

    harness, app = packages(harness_lock), packages(app_lock)
    problems = []
    for key in sorted(set(harness) | set(app)):
        h, a = harness.get(key), app.get(key)
        if h is None or a is None:
            if in_scope(key) and a is None:
                problems.append(f"{app_name} lacks {key} {h.get('version')}, which the harness's "
                                "dsh/package-lock.json installs")
            elif in_scope(key):
                problems.append(f"{app_name} installs {key} {a.get('version')}, which the harness's "
                                "dsh/package-lock.json does not")
            continue
        if (h.get("version"), h.get("integrity")) != (a.get("version"), a.get("integrity")):
            problems.append(f"{app_name} resolves {key} to {a.get('version')} ({str(a.get('integrity'))[:20]}...), the "
                            f"harness's dsh/package-lock.json to {h.get('version')} ({str(h.get('integrity'))[:20]}...)")
    return problems


def build_backend(lock: dict, runtimes: "Runtimes", work: Path) -> Path:
    """A private venv of the bundled Python with the pinned build backend (wheels.hashes build.<host>, installed
    with --require-hashes from PyPI); returns its Python. Every git build uses it with --no-build-isolation."""
    venv = work / "build-venv"
    run([runtimes.python, "-I", "-m", "venv", venv])
    vpy = venv / ("Scripts/python.exe" if runtimes.windows else "bin/python")
    hashed = work / "build-requirements.txt"
    hashed.write_text(hashed_requirements(wheel_hash_table(lock, "build", runtimes.target)), encoding="utf-8",
                      newline="\n")
    run([vpy, "-m", "pip", "install", "-q", "--only-binary=:all:", "--require-hashes", "--index-url", PYPI_INDEX,
         "-r", hashed], env=clean_env())
    return vpy


def set_local_version(version_file: Path, base: str, local: str, where: str) -> None:
    """Rewrite ``__version__ = "<base>"`` (exactly one such line) to the local version, as bytes: every other byte of
    the file, line endings included, stays what the commit holds (a text-mode write would turn LF into CRLF on Windows
    and so change the wheel's SHA-256)."""
    data = version_file.read_bytes()
    old, new = f'__version__ = "{base}"'.encode(), f'__version__ = "{local}"'.encode()
    if data.count(old) != 1:
        raise BuildError(f"{where} is not version {base} (it must have exactly one line {old.decode()})")
    version_file.write_bytes(data.replace(old, new))


def set_project_version(pyproject: Path, base: str, local: str, where: str) -> None:
    """Give a project whose metadata states its version (``version = "<base>"`` in [project]: os-optics-lens) the
    local version too, as bytes. A project that reads it from its version file (``dynamic``) is left as it is."""
    data = pyproject.read_bytes()
    if "version" not in tomllib.loads(data.decode("utf-8")).get("project", {}):
        return
    old, new = f'\nversion = "{base}"\n'.encode(), f'\nversion = "{local}"\n'.encode()
    if data.count(old) != 1:
        raise BuildError(f"{where} is not version {base} (it must have exactly one line version = \"{base}\")")
    pyproject.write_bytes(data.replace(old, new))


#: The Kit's packaged indexes, which state its version too; its `skills index --check` and `cases index --check` compare
#: it with the installed one.
KIT_INDEXES = ("skills.json", "cases.json")


def set_index_version(index: Path, base: str, local: str, where: str) -> None:
    """Give a Kit index (``  "kit_version": "<base>",``, exactly one such top-level line) the local version, as bytes."""
    data = index.read_bytes() if index.is_file() else b""
    old, new = f'\n  "kit_version": "{base}"'.encode(), f'\n  "kit_version": "{local}"'.encode()
    if data.count(old) != 1:
        raise BuildError(f"{where} is not version {base} (it must have exactly one line {old.decode().strip()})")
    index.write_bytes(data.replace(old, new))


def pin_first_party(pyproject: Path, versions: dict[str, str]) -> dict[str, dict[str, str]]:
    """Development builds: a requirement of ``pyproject`` on a package of ``versions`` ({name: the version built beside
    it}) whose range leaves that version out becomes ``name==version``, as bytes, so the wheel's metadata say what it is
    installed with. A range that admits the version and every other requirement stay as they are. Returns
    {name: {"declared", "built"}} of the requirements it replaced."""
    requirements = _packaging_modules()[1]
    data = pyproject.read_bytes()
    project = tomllib.loads(data.decode("utf-8")).get("project", {})
    replaced: dict[str, dict[str, str]] = {}
    stated = [*project.get("dependencies", []),
              *(text for group in project.get("optional-dependencies", {}).values() for text in group)]
    for text in dict.fromkeys(stated):
        need = requirements.Requirement(text)
        name = canonical_name(need.name)
        if name not in versions or need.url or need.specifier.contains(versions[name], prereleases=True):
            continue
        need.specifier = type(need.specifier)(f"=={versions[name]}")
        quoted = [quote + text.encode() + quote for quote in (b'"', b"'") if quote + text.encode() + quote in data]
        if len(quoted) != 1 or '"' in str(need):
            raise BuildError(f"{pyproject}: cannot replace the requirement {text!r}")
        data = data.replace(quoted[0], f'"{need}"'.encode())
        replaced[name] = {"declared": text, "built": str(need)}
    if replaced:
        pyproject.write_bytes(data)
    return replaced


def normalize_git_wheel_host(path: Path) -> None:
    """Give the git-built pure Python wheels the same ZIP host marker as the Linux sources job.

    Hatchling writes Unix permission bits on both platforms, but zipfile marks Windows builds as DOS.
    Change only the host byte in each central directory entry (ZIP APPNOTE 4.3.12). Recompressing with
    the build driver's zlib could change the pinned bytes even if every installed file stayed identical.
    """
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if all(info.create_system == 3 for info in entries):
            return
        offset = archive.start_dir
    data = bytearray(path.read_bytes())
    for info in entries:
        if (data[offset:offset + 4] != b"PK\x01\x02" or info.create_system not in (0, 3)
                or data[offset + 5] != info.create_system):
            raise BuildError(f"unexpected ZIP central directory in {path.name}")
        data[offset + 5] = 3  # high byte of "version made by": Unix
        # The fixed 46-byte header is followed by the raw file name, extra field and comment.
        offset += 46 + sum(struct.unpack_from("<HHH", data, offset + 28))
    path.write_bytes(data)


def build_git_wheel(lock: dict, name: str, entry: dict, vpy: Path, work: Path, dest: Path, cache: Path,
                    repo: str | None, dev: bool) -> dict:
    """Build the wheel of ``name`` from its pinned commit (builds.<name>), with the local version naming the commit;
    verified against builds.<name>.sha256 (a null pin only with ``dev``). ``first_party`` of the entry ({package:
    version}, development builds only) names the versions built beside it (pin_first_party)."""
    src = work / f"src-{name}"
    git_export(repo or entry["repo"], entry["commit"], src, cache)
    set_local_version(src / entry["version_file"], lock["wheels"][name], entry["version"],
                      f"{entry['version_file']} at {entry['commit'][:12]}")
    set_project_version(src / "pyproject.toml", lock["wheels"][name], entry["version"],
                        f"pyproject.toml of {name} at {entry['commit'][:12]}")
    if name == "os-optics-kit":
        for index in KIT_INDEXES:
            set_index_version(src / index, lock["wheels"][name], entry["version"],
                              f"{index} of {name} at {entry['commit'][:12]}")
    replaced = pin_first_party(src / "pyproject.toml", entry["first_party"]) if entry.get("first_party") else {}
    wheel_dir = work / f"wheel-{name}"
    run([vpy, "-m", "pip", "wheel", "-q", "--no-deps", "--no-build-isolation", "-w", wheel_dir, src], env=clean_env())
    built = sorted(wheel_dir.glob("*.whl"))
    if [w.name for w in built] != [entry["wheel"]]:
        raise BuildError(f"the {name} build produced {[w.name for w in built]}, the lock names {entry['wheel']}")
    wheel = built[0]
    normalize_git_wheel_host(wheel)
    record = {"commit": entry["commit"], "version": entry["version"], "wheel": wheel.name, "sha256": sha256_file(wheel),
              **({"requirements": replaced} if replaced else {})}
    verify(f"builds.{name}.sha256", entry.get("sha256"), record["sha256"], dev)
    shutil.copy2(wheel, dest / wheel.name)
    return record


def wheel_hash_table(lock: dict, section: str, target: str, repo: Path = REPO) -> dict[str, dict]:
    """The pinned wheels (version, file, sha256) of one target, from the file versions.lock.json pins."""
    path = repo / lock["wheels"]["hashes"]
    if sha256_file(path) != lock["wheels"].get("hashes_sha256"):
        raise BuildError(f"{lock['wheels']['hashes']} is not the file versions.lock.json pins (wheels.hashes_sha256)")
    table = json.loads(path.read_text(encoding="utf-8"))[section].get(target)
    if not table:
        raise BuildError(f"{lock['wheels']['hashes']} has no {section} wheels for {target} (lock-refresh --wheels)")
    return table


def verify_wheel_files(folder: Path, expected: dict[str, str]) -> None:
    """``folder`` holds exactly the wheels ``expected`` names ({file: sha256}), each with its pinned SHA-256."""
    found = {p.name: sha256_file(p) for p in folder.iterdir() if p.is_file()}
    extra, missing = sorted(set(found) - set(expected)), sorted(set(expected) - set(found))
    wrong = sorted(n for n in set(found) & set(expected) if found[n] != expected[n])
    if extra or missing or wrong:
        raise BuildError(f"downloaded wheels differ from the pinned hashes: unexpected {extra}, missing {missing}, "
                         f"SHA-256 mismatch {wrong}")


def verify(name: str, pinned: str | None, actual: str, dev: bool) -> None:
    if pinned is None:
        if not dev:
            raise BuildError(f"{name} is not pinned; computed {actual}")
        log(f"UNPINNED {name}: computed {actual} (dev build)")
    elif pinned != actual:
        raise BuildError(f"{name}: computed {actual}, the lock pins {pinned}")


def sources_builds(record: dict) -> dict[str, dict]:
    """{package: {commit, version, wheel, sha256}} of a sources record (schema 2: "builds"; schema 1: "kit")."""
    if isinstance(record.get("builds"), dict):
        return record["builds"]
    return {"os-optics-kit": record["kit"]} if isinstance(record.get("kit"), dict) else {}


def load_sources(path: Path, lock: dict, dev: bool) -> dict:
    record = json.loads((path / "sources.json").read_text(encoding="utf-8"))
    built, harness = git_builds(lock), lock["harness"]
    have = sources_builds(record)
    if record.get("schema") != SOURCES_SCHEMA or record.get("schema_version") != 2:
        raise BuildError(f"{path} is not a sources folder of this tool ({SOURCES_SCHEMA} version 2): run sources again")
    if {n: e["commit"] for n, e in built.items()} != {n: (e or {}).get("commit") for n, e in have.items()} \
            or record["harness"]["commit"] != harness["commit"]:
        raise BuildError(f"{path} was prepared from other commits than the lock names")
    for name, entry in built.items():
        if have[name].get("wheel") != entry["wheel"]:
            raise BuildError(f"{path} holds {have[name].get('wheel')}, the lock names {entry['wheel']}")
        verify(f"builds.{name}.sha256", entry.get("sha256"), sha256_file(path / "wheels" / entry["wheel"]), dev)
    verify("harness.plugin_sha256", harness.get("plugin_sha256"),
           sha256_file(path / "plugins" / record["harness"]["plugin_tarball"]), dev)
    verify("harness.templates_sha256", harness.get("templates_sha256"), tree_digest(path / "composition"), dev)
    icons = record["harness"].get("identity_files") or {}
    for rel in identity_raster(lock)[1]:
        name = Path(rel).name
        icon = path / IDENTITY_SOURCES / name
        if name not in icons or not icon.is_file():
            raise BuildError(f"{path} has no {IDENTITY_SOURCES}/{name}, an icon of the identity overlay: run sources again")
        if sha256_file(icon) != icons[name]:
            raise BuildError(f"{path}: {IDENTITY_SOURCES}/{name} changed after the sources step: run sources again")
    return record


def verify_ocp_notices(wheels: Path, table: dict, site_packages: Path, repo: Path = REPO) -> None:
    """Check the declarations against the actual wheels and keep their native notices intact after installation."""
    licences = _notices_python_licences((repo / NOTICES).read_text(encoding="utf-8"))
    for name in ("cadquery-ocp-novtk", "cadquery-ocp-proxy"):
        if name not in table:
            continue
        entry = table[name]
        with zipfile.ZipFile(wheels / entry["file"]) as archive:
            metadata = [p for p in archive.namelist() if p.endswith(".dist-info/METADATA")]
            if len(metadata) != 1:
                raise BuildError(f"expected one METADATA in {entry['file']}")
            headers = BytesParser().parsebytes(archive.read(metadata[0]), headersonly=True)
            declared = headers.get("License-Expression") or headers.get("License")
            if not declared or declared != licences.get((name, entry["version"])):
                raise BuildError(f"{NOTICES}: licence of {entry['file']} differs from wheel metadata ({declared})")
            if name == "cadquery-ocp-novtk":
                verify_ocp_native_files(archive, site_packages)


def verify_ocp_native_files(archive: zipfile.ZipFile, site_packages: Path) -> None:
    """The OCCT licence and exception, build and source records and all platform-specific native licences."""
    root = "cadquery_ocp_novtk/"
    required = {"LICENSE", "NOTICE", "THIRD-PARTY-NOTICES.txt", "BUILD-MANIFEST.txt", "CORRESPONDING-SOURCE.txt",
                "licenses/OpenCASCADE-OCCT/LICENSE_LGPL_21.txt", "licenses/OpenCASCADE-OCCT/OCCT_LGPL_EXCEPTION.txt"}
    files = {root + path for path in required}
    members = set(archive.namelist())
    files.update(p for p in members if p.startswith(root + "licenses/") and not p.endswith("/"))
    for path in sorted(files):
        installed = site_packages / path
        if path not in members or not installed.is_file() or not archive.getinfo(path).file_size:
            raise BuildError(f"missing or empty OCP notice: {path}")
        if installed.read_bytes() != archive.read(path):
            raise BuildError(f"installed OCP notice differs from wheel: {path}")


#: The engine's Viewer assets inside the os-optics wheel and an installed site-packages (the embedded classic page's
#: engine frame loads them; os-optics-kit serves them from the installed package).
ENGINE_ASSETS = "os_optics/viewer/assets/"


def wheel_asset_listing(wheel: Path, prefix: str = ENGINE_ASSETS) -> dict[str, str]:
    """{path below ``prefix``: sha256} of a wheel's files under ``prefix``."""
    with zipfile.ZipFile(wheel) as zf:
        return {info.filename[len(prefix):]: hashlib.sha256(zf.read(info)).hexdigest() for info in zf.infolist()
                if info.filename.startswith(prefix) and not info.is_dir()}


def engine_asset_problems(wheel: Path, site_packages: Path, prefix: str = ENGINE_ASSETS) -> list[str]:
    """How the installed files under ``prefix`` differ from the wheel's (missing, extra or other bytes); also a
    wheel without any such file."""
    want = wheel_asset_listing(wheel, prefix)
    if not want:
        return [f"{wheel.name} has no {prefix}"]
    folder = site_packages / prefix
    have = {p.relative_to(folder).as_posix(): sha256_file(p) for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts} if folder.is_dir() else {}
    problems = [f"missing {prefix}{r}" for r in sorted(set(want) - set(have))]
    problems += [f"not in {wheel.name}: {prefix}{r}" for r in sorted(set(have) - set(want))]
    problems += [f"{prefix}{r} differs from {wheel.name}" for r in sorted(set(want) & set(have)) if want[r] != have[r]]
    return problems


# ------------------------------------------------------------------------------------------------- the bundle

POSIX_WRAPPER = """#!/bin/sh
# OS Optics: {name} with the bundled Python. pip's own launchers embed absolute paths; this one moves with the
# folder. Outside the launcher it uses the folder's data (catalog, Matplotlib settings, the Kit's user skills and
# settings such as the design mode) unless they are set; inside the installed desktop app, the app's data; with
# OSO_DATA_DIR, the data folder the launcher made there.
unset PYTHONHOME PYTHONPATH
self=$(realpath -- "$0" 2>/dev/null || printf '%s' "$0")
root=$(CDPATH= cd -- "$(dirname -- "$self")/.." && pwd -P)
data=${{OS_OPTICS_DATA:-}}
if [ -z "$data" ]; then
  data=$root/data
  if [ -e "$root/../app.asar" ]; then  # the same folder as oso_launcher.default_desktop_data
    if [ "$(uname -s)" = Darwin ]; then
      data="$HOME/Library/Application Support/OS Optics"
    else
      case "${{XDG_DATA_HOME:-}}" in /*) data=$XDG_DATA_HOME/os-optics ;; *) data=$HOME/.local/share/os-optics ;; esac
    fi
  elif [ -n "${{OSO_DATA_DIR:-}}" ] && {{ [ -d "$OSO_DATA_DIR/opensci/catalog" ] ||
       [ -e "$OSO_DATA_DIR/oso/lan-only" ] || [ -e "$OSO_DATA_DIR/oso/offline" ]; }}; then
    data=$OSO_DATA_DIR
  fi
fi
export OPENSCI_CATALOG_DIR="${{OPENSCI_CATALOG_DIR:-$data/opensci/catalog}}"
OPENSCI_CATALOG_CHECK_INTERVAL="${{OPENSCI_CATALOG_CHECK_INTERVAL:-3600}}"
case "$OPENSCI_CATALOG_CHECK_INTERVAL" in *[!0123456789]*|??????????*) OPENSCI_CATALOG_CHECK_INTERVAL=0 ;; esac
if [ "${{OSO_LAN_ONLY:-}}" = 1 ] || [ -e "$data/oso/lan-only" ] || [ -e "$data/oso/offline" ]; then
  OPENSCI_CATALOG_CHECK_INTERVAL=0
fi
export OPENSCI_CATALOG_CHECK_INTERVAL
export MPLBACKEND="${{MPLBACKEND:-Agg}}" MPLCONFIGDIR="${{MPLCONFIGDIR:-$data/mpl}}" PYTHONNOUSERSITE=1
export OS_OPTICS_USER_SKILLS="${{OS_OPTICS_USER_SKILLS:-$data/dsh/skills}}"
export OS_OPTICS_USER_SETTINGS="${{OS_OPTICS_USER_SETTINGS:-$data/oso/settings.json}}"
exec "$root/runtime/python/bin/python3" -s -P -m {module} "$@"
"""
WINDOWS_WRAPPER = """@echo off
rem OS Optics: {name} with the bundled Python. pip's own launchers embed absolute paths; this one moves with the
rem folder. Outside the launcher it uses the folder's data (catalog, Matplotlib settings, the Kit's user skills and
rem settings such as the design mode) unless they are set; inside the installed desktop app, the app's data; with
rem OSO_DATA_DIR, the data folder the launcher made there.
rem The folder may be named like "OS Optics (1)": every path is quoted, and none is expanded inside a ( ... ) block.
rem Delayed expansion stays off whatever the registry says, so a "!" in a path or an argument is kept.
rem A program that runs this file through cmd with a quoted path and quoted arguments uses cmd /d /s /c and quotes
rem the whole command once more: plain cmd /c strips the first and the last quote of the line.
rem cmd reads the arguments a second time here and changes some of them (line breaks, redirections, percent signs):
rem {name}.exe beside this file passes them on unchanged, and is the one Windows finds by name.
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONHOME="
set "PYTHONPATH="
set "OSO_BIN_ROOT=%~dp0.."
set "OSO_BIN_DATA=%OS_OPTICS_DATA%"
if not defined OSO_BIN_DATA if defined LOCALAPPDATA if exist "%OSO_BIN_ROOT%\\..\\app.asar" set "OSO_BIN_DATA=%LOCALAPPDATA%\\OS Optics"
if not defined OSO_BIN_DATA if defined OSO_DATA_DIR if exist "%OSO_DATA_DIR%\\opensci\\catalog" set "OSO_BIN_DATA=%OSO_DATA_DIR%"
if not defined OSO_BIN_DATA if defined OSO_DATA_DIR if exist "%OSO_DATA_DIR%\\oso\\lan-only" set "OSO_BIN_DATA=%OSO_DATA_DIR%"
if not defined OSO_BIN_DATA if defined OSO_DATA_DIR if exist "%OSO_DATA_DIR%\\oso\\offline" set "OSO_BIN_DATA=%OSO_DATA_DIR%"
if not defined OSO_BIN_DATA set "OSO_BIN_DATA=%OSO_BIN_ROOT%\\data"
if not defined OPENSCI_CATALOG_DIR set "OPENSCI_CATALOG_DIR=%OSO_BIN_DATA%\\opensci\\catalog"
if not defined OPENSCI_CATALOG_CHECK_INTERVAL set "OPENSCI_CATALOG_CHECK_INTERVAL=3600"
if exist "%OSO_BIN_DATA%\\oso\\lan-only" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"
if exist "%OSO_BIN_DATA%\\oso\\offline" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"
rem Validate inherited strings without expanding them into command syntax. No paths or arguments here.
setlocal EnableDelayedExpansion
if "!OSO_LAN_ONLY!"=="1" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"
set "OSO_NON_DIGITS=!OPENSCI_CATALOG_CHECK_INTERVAL!"
for %%d in (0 1 2 3 4 5 6 7 8 9) do if defined OSO_NON_DIGITS set "OSO_NON_DIGITS=!OSO_NON_DIGITS:%%d=!"
if defined OSO_NON_DIGITS set "OPENSCI_CATALOG_CHECK_INTERVAL=0"
set "OSO_NON_DIGITS="
if not "!OPENSCI_CATALOG_CHECK_INTERVAL:~9!"=="" set "OPENSCI_CATALOG_CHECK_INTERVAL=0"
setlocal DisableDelayedExpansion
if not defined MPLBACKEND set "MPLBACKEND=Agg"
if not defined MPLCONFIGDIR set "MPLCONFIGDIR=%OSO_BIN_DATA%\\mpl"
rem One BLAS thread unless the caller chose a count: each OpenBLAS thread reserves its buffer at import, and Windows
rem counts that against the commit limit at once (oso_launcher.child_environment has the figures).
if not defined OPENBLAS_NUM_THREADS set "OPENBLAS_NUM_THREADS=1"
if not defined OS_OPTICS_USER_SKILLS set "OS_OPTICS_USER_SKILLS=%OSO_BIN_DATA%\\dsh\\skills"
if not defined OS_OPTICS_USER_SETTINGS set "OS_OPTICS_USER_SETTINGS=%OSO_BIN_DATA%\\oso\\settings.json"
set "PYTHONNOUSERSITE=1"
rem UTF-8 for output sent to a file or a program, as inside the workbench; the ANSI code page has no sign for many characters.
"%OSO_BIN_ROOT%\\runtime\\python\\python.exe" -X utf8 -s -P -m {module} %*
exit /b %ERRORLEVEL%
"""
#: The Engine's wrapper inside OS Optics: where the launcher's environment asks for it (OS_OPTICS_KIT_LIVE_AUTO) and
#: the bundled Kit has the module, the Kit runs the Engine's command line (os_optics_kit.live.auto), so that an
#: ordinary "os-optics project run P.json --out-dir D" feeds the Live view while it runs. Every other command, and
#: every command outside the launcher, is the Engine's own. The other tools' wrappers stay as their templates.
LIVE_FEED_MODULE = "os_optics_kit.live.auto"
LIVE_FEED_ENV = "OS_OPTICS_KIT_LIVE_AUTO"
POSIX_LIVE_FEED = """module={module}
if [ -n "${{{env}:-}}" ]; then
  for feed in "$root"/runtime/python/lib/python3*/site-packages/os_optics_kit/live/auto.py; do
    if [ -f "$feed" ]; then module={feed}; fi
  done
fi
exec "$root/runtime/python/bin/python3" -s -P -m "$module" "$@"
"""
WINDOWS_LIVE_FEED = """set "OSO_BIN_MODULE={module}"
if defined {env} if exist "%OSO_BIN_ROOT%\\runtime\\python\\Lib\\site-packages\\os_optics_kit\\live\\auto.py" set "OSO_BIN_MODULE={feed}"
"%OSO_BIN_ROOT%\\runtime\\python\\python.exe" -X utf8 -s -P -m %OSO_BIN_MODULE% %*
"""


def wrapper_text(name: str, module: str, *, windows: bool) -> str:
    """The text of ``bin/<name>`` (``bin\\<name>.cmd`` on Windows): the template, and for the Engine its last
    command replaced by the one that may hand the command line to the Kit's live feed (LIVE_FEED_MODULE)."""
    text = (WINDOWS_WRAPPER if windows else POSIX_WRAPPER).format(name=name, module=module)
    if module != "os_optics":
        return text
    if windows:
        plain = f'"%OSO_BIN_ROOT%\\runtime\\python\\python.exe" -X utf8 -s -P -m {module} %*\n'
        feed = WINDOWS_LIVE_FEED
    else:
        plain = f'exec "$root/runtime/python/bin/python3" -s -P -m {module} "$@"\n'
        feed = POSIX_LIVE_FEED
    if text.count(plain) != 1:
        raise ValueError(f"the wrapper template of {name} no longer ends in the command the live feed replaces")
    return text.replace(plain, feed.format(module=module, feed=LIVE_FEED_MODULE, env=LIVE_FEED_ENV))


#: What ``bin\\<name>.exe`` runs (packaging/python/tool_main.py), and the launcher it is appended to: the one pip puts
#: in front of every console script on Windows (x64, console), from the pip of the bundled Python, whose archive the lock
#: pins. A Windows target of another machine needs the launcher of that machine (t64-arm.exe).
TOOL_MAIN = "tool_main.py"
TOOL_EXE_STUB = "pip/_vendor/distlib/t64.exe"
#: The launcher resolves <launcher_dir> to its own folder, so the bundle can move; Python then runs the .exe itself,
#: whose appended zip archive holds __main__.py.
TOOL_EXE_START = b"#!<launcher_dir>\\..\\runtime\\python\\python.exe -X utf8 -s -P\n"


def tool_exe(stub: bytes, module: str) -> bytes:
    """``bin\\<name>.exe``: the launcher ``stub``, the line that names the bundled Python, and a zip archive of the
    program that prepares the environment and runs ``module``. The same bytes on every build host."""
    source = (PACKAGING / "python" / TOOL_MAIN).read_text(encoding="utf-8") + f"\n\nrun({module!r})\n"
    entry = zipfile.ZipInfo("__main__.py", (1980, 1, 1, 0, 0, 0))
    entry.create_system = 0
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr(entry, source.encode("utf-8"))
    return stub + TOOL_EXE_START + packed.getvalue()


DOTENV = """# OS Optics runtime environment file ($DSH_HOME/.env of the private runtime).
# Prefer Settings -> Models in the OS Optics workbench to add a provider, an API key or a LAN endpoint.
# Provider API keys for the headless profile may be set here, one NAME=value per line.
# DSH_* variables are not read from this file; the OS Optics launcher sets them.
"""
LAN_HOSTS = """# LAN model hosts that must bypass an HTTP(S) proxy, one per line (for example 10.0.0.12 or gpu-node-1).
# The launchers add them, with 127.0.0.1 and localhost, to NO_PROXY for OS Optics only. Private addresses and
# non-public names of custom endpoints set in Settings -> Models are added automatically.
"""


def prune_app_paths(app: Path, paths: tuple[str, ...] = PRUNED_APP_PATHS) -> list[str]:
    """Remove PRUNED_APP_PATHS from the installed app; returns the ones that were there (recorded in build-info.json
    as computed.pruned_app_paths). A path the runtime no longer installs is skipped: check_paths still measures what
    remains."""
    pruned = []
    for rel in paths:
        path = app / rel
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
            pruned.append(rel)
    return pruned


def pyc_flags(path: Path) -> int:
    """The flags of a compiled Python file (PEP 552): 0 valid by the source's time, 0b01 unchecked-hash."""
    with open(path, "rb") as handle:
        return int.from_bytes(handle.read(8)[4:], "little")


def crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


#: Keys of pnpm's node_modules/.modules.yaml that describe the build machine: its store (pnpm uses the runtime's own
#: store from now on) and the time of its last prune.
MODULES_YAML_DROPPED = ("storeDir", "prunedAt")


def portable_modules_yaml(text: str) -> str:
    """pnpm's .modules.yaml without MODULES_YAML_DROPPED. pnpm writes it as JSON (a YAML subset); a YAML form is
    edited line by line."""
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if isinstance(doc, dict):
        for key in MODULES_YAML_DROPPED:
            doc.pop(key, None)
        return json.dumps(doc, indent=2) + "\n"
    for key in MODULES_YAML_DROPPED:
        text = re.sub(rf"(?m)^{key}: .*\n", "", text)
    return text


def overlay_edits(app: Path, edits: list[dict]) -> None:
    """The identity overlay's text edits of the installed runtime in ``app``, and the repository files that an edit puts
    beside the file it changes (``beside``)."""
    for edit in edits:
        path = app / edit["file"]
        if sha256_file(path) != edit["sha256_before"]:
            raise BuildError(f"identity overlay: {edit['file']} is not the file the overlay was written for")
        text = path.read_text(encoding="utf-8")
        for old, new in edit["replace"]:
            if text.count(old) != 1:
                raise BuildError(f"identity overlay: {old!r} occurs {text.count(old)} times in {edit['file']}")
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8", newline="")
        for source in edit.get("beside", []):
            shutil.copy2(REPO / source, path.parent / Path(source).name)


def apply_team_defaults(app: Path, composition: Path) -> None:
    """Install Harness defaults below user settings, in the private runtime only.

    Cordis replaces a whole config when a user changes even one field. Match
    the schema defaults to the bundle so a partial override keeps its sibling.
    """
    source = composition / "os-optics-defaults.patch.yml"
    if not source.exists():  # Earlier Harness sources carried only the depth in the CLI overlay.
        return
    patch = source.read_text(encoding="utf-8")
    # This generated file has one fixed form. Refuse new keys or a changed
    # runtime schema until the build can keep both sources of defaults in sync.
    body = "\n".join(line for line in patch.splitlines() if not line.startswith("#"))
    match = re.fullmatch(r"- id: subagent\n  config:\n    maxDepth: ([0-9]+)\n    maxActiveSubagents: ([1-9][0-9]*)", body)
    if not match:
        raise BuildError(f"unexpected subagent defaults in {source.name}")
    runtime = app / "node_modules/@deepseek-ai"
    schema = runtime / "dsh-subagent/lib/index.js"
    text = schema.read_text(encoding="utf-8")
    for field, minimum, previous, value in (("maxDepth", 0, 1, match[1]), ("maxActiveSubagents", 1, 8, match[2])):
        prefix = f"{field}: z.number().step(1).min({minimum}).max(Number.MAX_SAFE_INTEGER).default("
        old = f"{prefix}{previous}).volatile()"
        if text.count(old) != 1:
            raise BuildError(f"review the pinned subagent schema for {field}")
        text = text.replace(old, f"{prefix}{value}).volatile()")
    schema.write_text(text, encoding="utf-8", newline="")
    # The GUI gets the same values through its installed plugin bundle. The
    # headless driver uses --patch, which would outrank user settings.
    with (runtime / "dsh-headless/cordis.patch.yml").open("a", encoding="utf-8", newline="") as layer:
        layer.write("\n" + patch)


class BundleBuilder:
    def __init__(self, lock: dict, target: str, out: Path, cache: Path, *, dev: bool, version: str,
                 archived: bool = True) -> None:
        if not archived and not dev:
            raise BuildError("--no-archive is for dev builds only")
        self.archived = archived
        self.lock, self.target, self.out, self.cache, self.dev = lock, target, out, cache, dev
        self.version = version
        self.spec = target_specs(lock)[target]
        self.windows = self.spec["os"] == "win32"
        self.name = archive_base(lock, version, target, dev)
        self.stage = out / self.name
        self.runtimes = Runtimes(lock, target, self.stage / "runtime", cache)
        self.computed: dict = {}
        self.work = Path(tempfile.mkdtemp(prefix="oso-build-", dir=cache))

    # -- steps

    def build(self, sources: Path | None, *, catalog_file: Path | None, no_catalog: bool,
              repos: dict[str, str | None] | None = None, harness_repo: str | None = None) -> Path:
        try:
            if self.stage.exists():
                shutil.rmtree(self.stage)
            self.stage.mkdir(parents=True)
            if sources is None:
                sources = self.work / "sources"
                build_sources(self.lock, sources, self.cache, repos=repos, harness_repo=harness_repo, dev=self.dev)
            self.sources = load_sources(sources, self.lock, self.dev)
            self.sources_dir = sources
            self.runtimes.install()
            self.python_packages()
            self.wrappers()
            self.catalog(catalog_file, no_catalog)
            self.node_app()
            self.skill()
            self.plugin()
            self.composition_and_launchers()
            self.workspace_and_data()
            self.python_bytecode()
            if self.spec["archive"] == "zip":  # a zip holds no links: Windows junctions become real folders
                self.computed["materialized_links"] = materialize_links(self.stage)
            if self.spec["os"] == "darwin":
                self.macos_signing()
            self.check_paths()
            self.write_records()
            problems = layout_problems(self.stage, self.target, self.lock["harness"]["plugin"]["version"], self.lock)
            if problems:
                raise BuildError("the bundle does not have the distribution layout: " + "; ".join(problems))
            return self.archive()
        finally:
            shutil.rmtree(self.work, ignore_errors=True)

    def py(self, args: list, *, env: dict | None = None, capture: bool = False):
        return run([self.runtimes.python, "-I", *args], env=env or clean_env(), capture=capture)

    def python_packages(self) -> None:
        wheels = self.stage / "wheels"
        wheels.mkdir()
        versions = tool_versions(self.lock)
        extras = ",".join(self.lock["wheels"].get("kit_extras", []))
        reqs = {"os-optics": f"os-optics=={versions['os-optics']}",
                "os-optics-lens": f"os-optics-lens=={versions['os-optics-lens']}",
                "os-optics-kit": f"os-optics-kit[{extras}]=={versions['os-optics-kit']}" if extras
                else f"os-optics-kit=={versions['os-optics-kit']}"}
        constraints = REPO / self.lock["wheels"]["constraints"]
        find = self.sources_dir / "wheels"
        # every wheel is pinned by SHA-256 for this target: pip takes exactly those files (--require-hashes) from
        # PyPI (named explicitly) and the build checks each downloaded file again before installing
        table = wheel_hash_table(self.lock, "runtime", self.target)
        expected = {entry["file"]: entry["sha256"] for entry in table.values()}
        extra_lines = []
        built = git_builds(self.lock)
        for name, entry in built.items():  # built from git: its wheel's SHA-256 was verified against the lock
            wheel = find / entry["wheel"]
            digest = sha256_file(wheel)
            extra_lines.append(f"{reqs[name]} --hash=sha256:{digest}")
            expected[wheel.name] = digest
        hashed = self.work / "requirements-hashed.txt"
        text = hashed_requirements(table, extra_lines)
        if extras and "os-optics-kit" in table:
            text = re.sub(r"(?m)^os-optics-kit==", f"os-optics-kit[{extras}]==", text)
        hashed.write_text(text, encoding="utf-8")
        self.py(["-m", "pip", "download", "-q", "--only-binary=:all:", "--require-hashes", "--index-url", PYPI_INDEX,
                 "--dest", wheels, "--find-links", find, "-r", hashed])
        verify_wheel_files(wheels, expected)
        self.py(["-m", "pip", "install", "-q", "--no-index", "--require-hashes", "--find-links", wheels,
                 "--no-compile", "--no-warn-script-location", "-r", hashed])
        out = self.py(["-c", "import json,importlib.metadata as m;print(json.dumps({d.metadata['Name'].lower()"
                             ".replace('_','-'):d.version for d in m.distributions()}))"], capture=True)
        installed = json.loads(out.stdout.strip().splitlines()[-1])
        wanted = read_pins(constraints) | versions
        wrong = {n: (installed.get(n), v) for n, v in wanted.items() if n in installed and installed[n] != v}
        missing = [n for n in sorted(set(table) | set(versions)) if n not in installed]
        unconstrained = sorted(set(installed) - set(wanted) - {"pip", "setuptools", "wheel"})
        if wrong or missing or unconstrained:
            raise BuildError(f"installed Python packages differ from the pins: {wrong}; missing {missing}; "
                             f"not in {self.lock['wheels']['constraints']}: {unconstrained}")
        verify_ocp_notices(wheels, table, self.site_packages())
        self.computed["python_packages"] = dict(sorted(installed.items()))
        self.computed["wheels"] = {p.name: sha256_file(p) for p in sorted(wheels.iterdir())}
        self.computed["engine_viewer_assets"] = self.engine_viewer_assets(wheels, versions["os-optics"])
        self.relocatable_scripts()
        self.short_lib()
        self.sitecustomize()

    def engine_viewer_assets(self, wheels: Path, version: str) -> dict:
        """The engine's Viewer assets as installed are the ones of the os-optics wheel the bundle ships (whichever
        that is: the published one or a git build): same files, same bytes. Returns their count and tree digest."""
        wheel = next((p for p in wheels.iterdir() if p.name.lower().startswith(wheel_file_prefix("os-optics", version))
                      and p.name.endswith(".whl")), None)
        if wheel is None:
            raise BuildError(f"no os-optics {version} wheel in {wheels}")
        problems = engine_asset_problems(wheel, self.site_packages())
        if problems:
            raise BuildError("the installed os-optics Viewer assets are not the wheel's: " + "; ".join(problems[:5]))
        listing = wheel_asset_listing(wheel)
        return {"wheel": wheel.name, "files": len(listing),
                "sha256": hashlib.sha256("".join(f"{d}  {r}\n" for r, d in sorted(listing.items())).encode()).hexdigest()}

    def site_packages(self) -> Path:
        python_dir = self.stage / "runtime" / "python"
        if self.windows:
            return python_dir / "Lib" / "site-packages"
        version = ".".join(self.lock["python"]["version"].split(".")[:2])
        return python_dir / "lib" / f"python{version}" / "site-packages"

    def short_lib(self) -> None:
        """Move SHORT_LIB_DISTRIBUTIONS out of site-packages into runtime/pylib (a shorter prefix by 19 characters on
        Windows) and add it to sys.path with a relative .pth line, so the bundle stays inside WINDOWS_MAX_RELATIVE.
        The interpreter is never started with -S, so site.py reads the .pth file on every launch."""
        site = self.site_packages()
        short = self.stage / SHORT_LIB
        short.mkdir(parents=True, exist_ok=True)
        moved = []
        for dist, packages in SHORT_LIB_DISTRIBUTIONS.items():
            stem = dist.replace("-", "_")
            infos = [p for p in site.glob(f"{stem}-*.dist-info") if p.is_dir()]
            entries = [site / name for name in packages] + infos
            if len(infos) != 1 or not all(e.is_dir() for e in entries):
                raise BuildError(f"{dist}: expected {', '.join(packages)} and one .dist-info in site-packages")
            for entry in entries:
                shutil.move(str(entry), str(short / entry.name))
                moved.append(entry.name)
        rel = os.path.relpath(short, site).replace(os.sep, "/")
        (site / SHORT_LIB_PTH).write_text(rel + "\n", encoding="utf-8", newline="\n")
        out = self.py(["-c", "import json,importlib.metadata as m,os_optics_lens as l;d=m.distribution('os-optics-lens');"
                             "print(json.dumps([d.version,l.__file__,str(d.locate_file(''))]))"], capture=True)
        version, where, metadata = json.loads(out.stdout.strip().splitlines()[-1])
        if Path(where).resolve().parent.parent != short.resolve() or Path(metadata).resolve() != short.resolve():
            raise BuildError(f"os-optics-lens still loads from {where} (metadata {metadata}), not {SHORT_LIB}")
        self.computed["short_lib"] = {"path": SHORT_LIB, "pth": rel, "moved": sorted(moved), "os-optics-lens": version}

    def stdlib(self) -> Path:
        return self.stage / stdlib_rel(self.windows, self.lock["python"]["version"])

    def sitecustomize(self) -> None:
        """Put SITECUSTOMIZE into the standard library folder (after every package is installed, so pip runs without
        it) and check that a wrapper's ``-s -P`` launch loads it: on Windows ``tempfile.mkdtemp`` is then the
        inheriting one, elsewhere CPython's own."""
        stdlib = self.stdlib()
        if not (stdlib / "tempfile.py").is_file():
            raise BuildError(f"no standard library at {stdlib}")
        target = stdlib / SITECUSTOMIZE
        if target.exists():
            raise BuildError(f"the bundled Python already has a {SITECUSTOMIZE}: {target}")
        shutil.copyfile(PACKAGING / "python" / SITECUSTOMIZE, target)
        out = run([self.runtimes.python, "-s", "-P", "-c",
                   "import json,sitecustomize,tempfile;print(json.dumps([sitecustomize.__file__,"
                   "getattr(tempfile.mkdtemp,'__oso_inherit__',False)]))"],
                  env=self.tool_env(), capture=True)
        where, inherit = json.loads(out.stdout.strip().splitlines()[-1])
        if Path(where).resolve() != target.resolve() or inherit is not self.windows:
            raise BuildError(f"a -s -P launch loads {where} (tempfile patched: {inherit}), not {target} "
                             f"(patched on Windows only)")
        self.computed["sitecustomize"] = {"path": target.relative_to(self.stage).as_posix(),
                                          "sha256": sha256_file(target), "tempfile_inherit": inherit}

    def relocatable_scripts(self) -> None:
        """pip writes absolute interpreter paths into console scripts; make them relative (POSIX) or drop them
        (Windows .exe launchers) - bin/ holds the supported wrappers."""
        python_dir = self.stage / "runtime" / "python"
        if self.windows:
            for exe in (python_dir / "Scripts").glob("*.exe"):
                if not exe.name.lower().startswith("pip"):
                    exe.unlink()
            return
        absolute = str(python_dir)
        version = ".".join(self.lock["python"]["version"].split(".")[:2])
        for script in (python_dir / "bin").iterdir():
            if script.is_symlink() or not script.is_file():
                continue
            head = script.read_bytes()[:512]
            if head.startswith(b"#!") and absolute.encode() in head.split(b"\n", 1)[0]:
                body = script.read_bytes().split(b"\n", 1)[1]
                script.write_bytes(PBS_TRAMPOLINE.format(python=f"python{version}").encode() + body)

    def wrappers(self) -> None:
        bin_dir = self.stage / "bin"
        bin_dir.mkdir()
        if self.windows:
            stub = self.site_packages() / TOOL_EXE_STUB
            if not stub.is_file():
                raise BuildError(f"the bundled Python's pip has no {TOOL_EXE_STUB}: bin/*.exe cannot be made")
            self.computed["tool_exe_stub"] = {"path": stub.relative_to(self.stage).as_posix(),
                                              "sha256": sha256_file(stub)}
        for name, module in TOOLS.items():
            if self.windows:
                (bin_dir / f"{name}.exe").write_bytes(tool_exe(stub.read_bytes(), module))
                (bin_dir / f"{name}.cmd").write_bytes(crlf(wrapper_text(name, module, windows=True)))
            else:
                path = bin_dir / name
                path.write_text(wrapper_text(name, module, windows=False), encoding="utf-8", newline="\n")
                path.chmod(0o755)

    def tool_env(self) -> dict:
        env = clean_env()
        data = self.stage / "data"
        env.update({"OPENSCI_CATALOG_DIR": str(data / "opensci" / "catalog"), "OPENSCI_CATALOG_CHECK_INTERVAL": "0",
                    "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(self.work / "mpl"),
                    "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(self.work / "home")})
        (self.work / "home").mkdir(exist_ok=True)
        return env

    def tool(self, name: str, args: list, capture: bool = False, *, catalog_dir: Path | None = None):
        env = self.tool_env()
        if catalog_dir is not None:
            env["OPENSCI_CATALOG_DIR"] = str(catalog_dir)
        return run([self.runtimes.python, "-s", "-P", "-m", TOOLS[name], *args], env=env, capture=capture)

    def catalog(self, catalog_file: Path | None, no_catalog: bool) -> None:
        store = self.stage / "data" / "opensci" / "catalog"
        store.mkdir(parents=True)
        release = self.lock["catalog"]["release"]
        if no_catalog:
            if not self.dev:
                raise BuildError("--no-catalog is for dev builds only")
            log("catalog SKIPPED (dev build): the bundle has no pre-synced catalog")
            self.computed["catalog_sha256"] = None
            return
        if catalog_file is not None:
            self.tool("os-optics", ["catalog", "import", catalog_file])
        else:
            # Do not ship the builder's last check or ETag. They could suppress the first check on the
            # user's machine, or leave the store on the seed version when the server returns 304.
            with tempfile.TemporaryDirectory(dir=self.work) as scratch:
                self.tool("os-optics", ["catalog", "sync", "--release", release], catalog_dir=Path(scratch))
                self.tool("os-optics", ["catalog", "import", Path(scratch) / "releases" / f"{release}.json"])
        released = store / "releases" / f"{release}.json"
        if not released.is_file():
            raise BuildError(f"the catalog store has no release {release}")
        self.computed["catalog_sha256"] = sha256_file(released)
        verify("catalog.sha256", self.lock["catalog"].get("sha256"), self.computed["catalog_sha256"], self.dev)
        self.tool("os-optics", ["catalog", "use", release])
        self.tool("os-optics", ["catalog", "verify"])

    def skill(self) -> None:
        """The official skill goes to app/skills, the runtime's bundled skill root (the launcher sets
        DSH_BUNDLED_SKILL_DIR), apart from the user's skills; the user's skill folder ships empty."""
        dest = self.stage / OFFICIAL_SKILLS
        self.tool("os-optics-kit", ["skills", "install", "--dest", dest], capture=True)
        (self.stage / USER_SKILLS).mkdir(parents=True, exist_ok=True)
        skill_dir = dest / self.lock["skill"]["name"]
        if not (skill_dir / "SKILL.md").is_file():
            raise BuildError(f"skills install wrote no {self.lock['skill']['name']}/SKILL.md")
        self.computed["skill_history_sha256"] = tree_digest(skill_dir)
        self.computed["official_skills"] = OFFICIAL_SKILLS
        verify("skill.history_sha256", self.lock["skill"].get("history_sha256"),
               self.computed["skill_history_sha256"], self.dev)

    def node_app(self) -> None:
        app = self.stage / "app"
        app.mkdir()
        dsh = self.lock["dsh"]
        shutil.copy2(REPO / dsh["manifest"], app / "package.json")
        shutil.copy2(REPO / dsh["lockfile"], app / "package-lock.json")
        # no install script runs during the install; then only the allow-listed ones (allowScripts), by name@version
        rebuild, problems = install_script_allowlist(json.loads((app / "package.json").read_text("utf-8")),
                                                     json.loads((app / "package-lock.json").read_text("utf-8")))
        if problems:
            raise BuildError("install-script allow-list: " + "; ".join(problems))
        self.runtimes.npm(["ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"], app)
        if rebuild:
            self.runtimes.npm(["rebuild", "--foreground-scripts", *rebuild], app)
        self.computed["install_scripts_run"] = rebuild
        bin_js = app / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        env = self.runtimes.node_env({"DSH_HOME": str(self.work / "probe-dsh-home"), "HOME": str(self.work / "home"),
                                      "DSH_TELEMETRY_DISABLED": "1"})
        out = run([self.runtimes.node, bin_js, "--version"], env=env, capture=True).stdout.strip()
        if out != dsh["version"]:
            raise BuildError(f"dsh --version is {out!r}, the lock pins {dsh['version']}")
        self.computed["node_version"] = run([self.runtimes.node, "-v"], capture=True).stdout.strip()
        runtime_manifest = bin_js.parents[1] / "package.json"
        engines = json.loads(runtime_manifest.read_text(encoding="utf-8")).get("engines", {}) \
            if runtime_manifest.is_file() else {}
        if engines.get("node") and not satisfies(self.lock["node"]["version"], engines["node"]):
            raise BuildError(f"{dsh['npm']} {dsh['version']} needs Node.js {engines['node']}; the lock pins "
                             f"{self.lock['node']['version']}")
        self.computed["pruned_app_paths"] = prune_app_paths(app)
        absent = [name for name in LAUNCHER_NPM_PACKAGES if not (app / "node_modules" / name / "package.json").is_file()]
        if absent:
            raise BuildError(f"the app install has no node_modules/{', node_modules/'.join(absent)} for the launcher")
        self.identity_overlay(app)

    def identity_overlay(self, app: Path) -> None:
        overlay = json.loads((REPO / self.lock["identity"]["overlay"]).read_text(encoding="utf-8"))
        overlay_edits(app, overlay["edits"])
        icon_source = overlay.get("icons", {}).get("source", "")
        if icon_source.startswith("plugin:"):
            tarball = self.sources_dir / "plugins" / self.sources["harness"]["plugin_tarball"]
            with tarfile.open(tarball) as tf:
                icon = tf.extractfile(f"package/{icon_source.split(':', 1)[1]}").read()
            for rel in overlay["icons"]["replace"]:
                (app / rel).write_bytes(icon)
        for rel in identity_raster(self.lock)[1]:
            target = app / rel
            if not target.is_file():
                raise BuildError(f"identity overlay: the runtime's web client has no {rel} (the runtime changed)")
            icon = (self.sources_dir / IDENTITY_SOURCES / Path(rel).name).read_bytes()
            if rel.endswith(".png") and not icon.startswith(b"\x89PNG\r\n\x1a\n"):
                raise BuildError(f"identity overlay: the icon for {rel} is not a PNG")
            target.write_bytes(icon)

    def plugin(self) -> None:
        harness = self.lock["harness"]
        plugins = self.stage / "plugins"
        plugins.mkdir()
        name = f"dsh-plugin-os-optics-{harness['plugin']['version']}.tgz"
        shutil.copy2(self.sources_dir / "plugins" / self.sources["harness"]["plugin_tarball"], plugins / name)
        data = self.stage / "data"
        app_bin = self.stage / "app" / "node_modules" / ".bin"
        tmp = self.work / "plugin-add"
        env = self.runtimes.node_env({
            "DSH_HOME": str(data / "dsh"), "DSH_AGENTS_HOME": str(data / "agents"), "HOME": str(tmp / "home"),
            "TMPDIR": str(tmp / "tmp"), "TEMP": str(tmp / "tmp"), "TMP": str(tmp / "tmp"),
            "DSH_TELEMETRY_DISABLED": "1", "npm_config_store_dir": str(tmp / "pnpm-store"),
            "XDG_DATA_HOME": str(tmp / "xdg/data"), "XDG_CACHE_HOME": str(tmp / "xdg/cache"),
            "XDG_CONFIG_HOME": str(tmp / "xdg/config"), "XDG_STATE_HOME": str(tmp / "xdg/state"),
            "LOCALAPPDATA": str(tmp / "localappdata")})
        env["PATH"] = os.pathsep.join([str(self.runtimes.node.parent), str(app_bin), env["PATH"]])
        for sub in ("home", "tmp", "localappdata"):
            (tmp / sub).mkdir(parents=True, exist_ok=True)
        bin_js = self.stage / "app" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        run([self.runtimes.node, bin_js, "plugin", "--profile", harness["profile"], "add", plugins / name], env=env,
            cwd=tmp)
        profile_dir = data / "dsh" / "profiles" / harness["profile"]
        profile = json.loads((profile_dir / "package.json").read_text("utf-8"))
        if harness["plugin"]["npm"] not in profile.get("dsh", {}).get("profile", {}).get("bundles", []):
            raise BuildError(f"the plugin was not registered in the {harness['profile']} profile")
        self.relocatable_profile(profile_dir, plugins / name)

    def relocatable_profile(self, profile_dir: Path, tarball: Path) -> None:
        """pnpm records the plugin tarball by absolute path: make it relative to the profile (the tarball stays at
        plugins/ of the bundle), and drop the build machine's pnpm state and logs."""
        relative = os.path.relpath(tarball, profile_dir).replace(os.sep, "/")
        absolute = [str(tarball), tarball.as_posix()]
        for rel in ("package.json", "pnpm-lock.yaml", "node_modules/.pnpm/lock.yaml"):
            path = profile_dir / rel
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                for form in absolute:
                    text = text.replace(f"file:{form}", f"file:{relative}")
                path.write_text(text, encoding="utf-8", newline="")
        for rel in ("node_modules/.pnpm-workspace-state-v1.json", ".plugin-manager/logs"):
            path = profile_dir / rel
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        modules = profile_dir / "node_modules" / ".modules.yaml"
        if modules.is_file():
            modules.write_text(portable_modules_yaml(modules.read_text(encoding="utf-8")), encoding="utf-8",
                               newline="")

    def composition_and_launchers(self) -> None:
        composition = self.stage / "app" / "composition"
        shutil.copytree(self.sources_dir / "composition", composition)
        apply_team_defaults(self.stage / "app", composition)
        # Use the same verified plugin artifact as the workbench. The one-shot
        # profile resolves its module beside its patch in the immutable app,
        # independently of the user's web profile and of any system DSH.
        contract = json.loads((composition / "launcher-environment.json").read_text(encoding="utf-8"))
        if contract.get("overlays", {}).get("headless") != [HEADLESS_FILES[0]]:
            raise BuildError("the harness launcher contract is missing the OS Optics headless overlay")
        plugin = self.sources_dir / "plugins" / self.lock["harness"]["plugin"]["tarball"]
        with tarfile.open(plugin, "r:gz") as archive:
            for name in (*HEADLESS_FILES, *OPTIONAL_HEADLESS_FILES):
                members = [m for m in archive if m.name == f"package/lib/{name}"]
                if not members and name in OPTIONAL_HEADLESS_FILES:
                    continue
                if len(members) != 1 or not members[0].isfile() or not members[0].size:
                    raise BuildError(f"the pinned harness plugin must contain one regular, nonempty lib/{name}")
                with archive.extractfile(members[0]) as source:
                    (composition / name).write_bytes(source.read())
        shutil.copy2(REPO / self.lock["identity"]["patch"], composition / "os-optics-identity.patch.yml")
        launcher = self.stage / "app" / "launcher"
        launcher.mkdir(parents=True)
        for name in LAUNCHER_FILES:
            shutil.copy2(PACKAGING / "launcher" / name, launcher / name)
        for name in self.spec["launchers"]:
            if name == "launch.cmd":
                (self.stage / name).write_bytes(crlf((PACKAGING / "launcher" / "launch.cmd").read_text("utf-8")))
            else:
                path = self.stage / name
                shutil.copy2(PACKAGING / "launcher" / "launch.sh", path)
                path.chmod(0o755)

    def workspace_and_data(self) -> None:
        shutil.copytree(REPO / "workspace", self.stage / "workspace",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", "runs", *PACKAGER_DROPPED_NAMES))
        data = self.stage / "data"
        (data / "dsh").mkdir(parents=True, exist_ok=True)
        (data / "dsh" / ".env").write_text(DOTENV, encoding="utf-8")
        (data / "mpl").mkdir(exist_ok=True)
        (data / "oso").mkdir(exist_ok=True)
        (data / "oso" / "lan-model-hosts.txt").write_text(LAN_HOSTS, encoding="utf-8")
        (data / "agents" / "skills").mkdir(parents=True, exist_ok=True)
        shutil.copy2(LOCK_FILE, self.stage / "versions.lock.json")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(REPO / name, self.stage / name)
        self.remove_pycache()

    def remove_pycache(self) -> None:
        for cache_dir in list(self.stage.rglob("__pycache__")):
            if "node_modules" not in cache_dir.parts:
                shutil.rmtree(cache_dir, ignore_errors=True)

    def python_bytecode(self) -> None:
        """Compile the Python packages with the bundled Python, after their last change and unchecked-hash (valid
        whatever times an extraction gives the files): the agent's sandboxed commands cannot write a cache of their
        own. The launcher recognises it (bundled_bytecode) and then lets nothing be written beside the program files.
        Relative folders: the compiled files do not name the build folder. A fixed hash seed: the order of a set in
        them is the same in every build. -B: compileall would keep the files that Python writes for its own imports,
        which are of the other kind. A module that does not compile stops the build."""
        tops = [self.stdlib().relative_to(self.stage), Path(SHORT_LIB)]
        run([self.runtimes.python, "-s", "-P", "-B", "-W", "ignore", "-m", "compileall", "-q", "-f", "-j",
             "0", "--invalidation-mode", "unchecked-hash", "-x", BYTECODE_SKIPPED, *tops],
            env=clean_env() | {"PYTHONHASHSEED": "0"}, cwd=self.stage)
        files = [p for top in tops for p in (self.stage / top).rglob("*.pyc")]
        other = [p.relative_to(self.stage).as_posix() for p in files if pyc_flags(p) != 0b01]
        if other or not files:
            raise BuildError(f"{len(other)} of {len(files)} compiled files are not unchecked-hash: {other[:3]}")
        self.computed["python_bytecode"] = {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}

    def macos_signing(self) -> None:
        """Clear quarantine and ad-hoc sign every Mach-O whose signature does not verify (edited or unsigned)."""
        run(["xattr", "-cr", self.stage])
        signed = []
        for path in self.stage.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            with open(path, "rb") as handle:
                head = handle.read(12)
            if not is_macho(head):
                continue
            if subprocess.run(["codesign", "--verify", str(path)], capture_output=True).returncode != 0:
                run(["codesign", "--force", "--sign", "-", path], capture=True)
                signed.append(path.relative_to(self.stage).as_posix())
        self.computed["adhoc_signed"] = signed

    def check_paths(self) -> None:
        rels = [p.relative_to(self.stage).as_posix() for p in self.stage.rglob("*")]
        deepest = max(rels, key=len, default="")
        self.computed["max_relative_path"] = len(deepest)
        dropped = sorted(r for r in rels if r.rsplit("/", 1)[-1] in PACKAGER_DROPPED_NAMES)
        if dropped:
            raise BuildError(f"{len(dropped)} bundle files have a name the desktop packager drops "
                             f"({', '.join(PACKAGER_DROPPED_NAMES)}), so the desktop app would fail its own "
                             f"SHA256SUMS check: {'; '.join(dropped[:5])}")
        over = sorted((r for r in rels if len(r) > WINDOWS_MAX_RELATIVE), key=len, reverse=True)
        if self.windows and over:
            raise BuildError(f"{len(over)} paths inside the bundle are longer than {WINDOWS_MAX_RELATIVE} characters, "
                             f"the most a 60-character root leaves under Windows MAX_PATH; the deepest "
                             f"({len(deepest)}): {'; '.join(over[:3])}")

    def build_path_leaks(self) -> list[str]:
        """Files of the runtime data and the Python environment that still name the build folder."""
        needles = [str(self.stage).encode(), str(self.cache).encode()]
        leaks = []
        for top in ("data", "bin", "app/composition", "app/launcher", "runtime/python/bin", "runtime/python/Scripts"):
            base = self.stage / top
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if path.is_file() and not path.is_symlink() and path.stat().st_size < 8 << 20:
                    blob = path.read_bytes()
                    if any(n in blob for n in needles):
                        leaks.append(path.relative_to(self.stage).as_posix())
        return sorted(leaks)

    def write_records(self) -> None:
        self.computed["build_path_leaks"] = self.build_path_leaks()
        if self.computed["build_path_leaks"]:
            log(f"WARNING: files still name the build folder: {self.computed['build_path_leaks'][:10]}")
        info = {
            "schema": "os-optics-agent.build-info", "schema_version": 1,
            "product": "OS Optics", "name": self.name, "version": self.version, "target": self.target,
            "release_grade": not self.dev, "unpinned": unpinned(self.lock, self.target) if self.dev else [],
            "lock_sha256": sha256_file(LOCK_FILE), "agent_commit": git_head(),
            # tracked files that differ from that commit: a lock edited locally is not the commit's
            **({"agent_local_edits": edits} if (edits := git_edits()) else {}),
            "host": {"platform": sys.platform, "machine": platform.machine(),
                     "glibc": ".".join(map(str, glibc_version())) if glibc_version() else None},
            "sources": self.sources, "computed": self.computed,
        }
        (self.stage / "build-info.json").write_text(json.dumps(info, indent=1, sort_keys=True) + "\n", "utf-8")
        lines = [f"{digest}  {rel}\n" for rel, digest in tree_listing(self.stage)
                 if not digest.startswith("link:") and rel != "SHA256SUMS"]
        (self.stage / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
        self.info = info

    def archive(self) -> Path:
        """Write the archive, its checksum and the build record; without an archive (dev only), the record alone."""
        (self.out / f"{self.name}.build-info.json").write_text(json.dumps(self.info, indent=1, sort_keys=True) + "\n",
                                                                 encoding="utf-8")
        if not self.archived:
            log(f"built {self.stage} (no archive: dev build)")
            return self.stage
        epoch = source_date_epoch()
        if self.spec["archive"] == "zip":
            path = self.out / f"{self.name}.zip"
            write_zip(self.stage, path, epoch)
        else:
            path = self.out / f"{self.name}.tar.gz"
            write_tar_gz(self.stage, path, epoch)
        digest = sha256_file(path)
        (self.out / f"{path.name}.sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8",
                                                       newline="\n")
        log(f"wrote {path} ({path.stat().st_size / 1e6:.0f} MB, sha256 {digest})")
        return path


MACHO_THIN = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce")
MACHO_FAT = (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
#: CPU types a fat Mach-O slice names (x86, x86_64, arm, arm64, arm64_32, ppc, ppc64).
MACHO_CPU_TYPES = {7, 0x01000007, 12, 0x0100000C, 0x0200000C, 18, 0x01000012}


def is_macho(head: bytes) -> bool:
    """Whether the first 12 bytes of a file are a Mach-O header. 0xCAFEBABE is also the magic of Java class files,
    whose next 4 bytes are the class version (major 45 or more): a fat Mach-O header has a few slices instead, and its
    first slice names a known CPU type."""
    if head[:4] in MACHO_THIN:
        return True
    if head[:4] in MACHO_FAT and len(head) >= 12:
        slices = int.from_bytes(head[4:8], "big")
        return 0 < slices < 20 and int.from_bytes(head[8:12], "big") in MACHO_CPU_TYPES
    return False


#: Windows reparse points that redirect to another path (symbolic links, junctions and mount points); others, such as
#: OneDrive Files-On-Demand placeholders or deduplicated files, are ordinary files and folders.
LINK_REPARSE_TAGS = (getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
                     getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003))


def is_link(path: Path) -> bool:
    """A symbolic link, or a Windows junction or mount point (Path.is_symlink() misses those); not any other reparse
    point (a OneDrive Files-On-Demand or deduplicated folder is a folder). The same test as the launcher's."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        return False
    tag = getattr(st, "st_reparse_tag", None)
    if tag is None:  # a Python that cannot tell the kind: a directory reparse point is not followed
        return stat.S_ISDIR(st.st_mode)
    return tag in LINK_REPARSE_TAGS


def find_links(root: Path) -> list[Path]:
    """Every link under ``root`` (outermost only: nothing below a link is visited)."""
    found, stack = [], [root]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                if is_link(path):
                    found.append(path)
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(path)
    return sorted(found)


def _link_target_inside(link: Path, base: Path, rel: str, depth: int = 0) -> Path:
    """The real path of ``link``; an error when it, or a link reachable through it, leads outside ``base``."""
    target = Path(os.path.realpath(link))
    if not target.exists() or not target.is_relative_to(base):
        raise BuildError(f"{rel} links to {target}, outside the bundle; the archive cannot carry it")
    if depth > 32:
        raise BuildError(f"{rel}: links nest more than 32 levels deep (a cycle?)")
    if target.is_dir():
        for inner in find_links(target):
            _link_target_inside(inner, base, rel, depth + 1)
    return target


def materialize_links(root: Path) -> list[str]:
    """Replace every link under ``root`` (pnpm's junctions on Windows, symbolic links) by a copy of what it points
    to, so that a zip archive, which holds no links, carries the real tree. A link that leads outside ``root`` is an
    error (the archive would depend on the build machine). Returns the replaced paths, relative to ``root``."""
    base = root.resolve()
    replaced = []
    for link in find_links(root):
        rel = link.relative_to(root).as_posix()
        target = _link_target_inside(link, base, rel)
        tmp = link.with_name(f".{link.name}.materialize")
        try:
            if target.is_dir():
                shutil.copytree(target, tmp, symlinks=False)
            else:
                shutil.copy2(target, tmp)
        except (OSError, RecursionError, shutil.Error) as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            raise BuildError(f"{rel}: could not copy its target {target}: {exc}") from exc
        if os.name == "nt" and os.path.isdir(link):
            os.rmdir(link)  # removes a junction or directory link, never its target
        else:
            os.unlink(link)
        os.replace(tmp, link)
        replaced.append(rel)
    left = find_links(root)
    if left:
        raise BuildError(f"links remain after materializing: {[p.relative_to(root).as_posix() for p in left[:5]]}")
    return replaced


def git_head() -> str | None:
    out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True)
    return out.stdout.strip() or None


def git_edits(repo: Path = REPO) -> list[str]:
    """The tracked files of ``repo`` that differ from HEAD, staged or not (none outside a git checkout)."""
    out = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", "--no-renames", "-z", "HEAD"],
                         capture_output=True)
    return sorted(os.fsdecode(name) for name in out.stdout.split(b"\0") if name)


def source_date_epoch() -> int:
    if os.environ.get("SOURCE_DATE_EPOCH"):
        return int(os.environ["SOURCE_DATE_EPOCH"])
    out = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%ct"], capture_output=True, text=True)
    return int(out.stdout.strip() or 315532800)


def _members(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        base = Path(dirpath)
        for name in sorted(dirnames + filenames):
            yield base / name


def relative_link(root: Path, link: Path) -> str:
    """The target of a symbolic link under ``root`` for the archive: only a relative target that stays inside
    ``root`` (resolved lexically from the link's folder) is accepted; an absolute one or one that climbs out would
    make the extracted bundle depend on, or point into, the machine it is extracted on."""
    target = os.readlink(link)
    rel = link.relative_to(root).as_posix()
    if os.path.isabs(target) or target.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", target):
        raise BuildError(f"{rel} is an absolute symbolic link ({target}); the archive carries only relative links")
    parts = [p for p in link.parent.relative_to(root).as_posix().split("/") if p not in ("", ".")]
    for part in target.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise BuildError(f"{rel} links to {target}, outside the bundle; the archive cannot carry it")
            parts.pop()
        else:
            parts.append(part)
    # and physically (a folder on the way may itself be a link, so that "x/.." leaves the folder lexically kept)
    if not Path(os.path.realpath(link)).is_relative_to(root.resolve()):
        raise BuildError(f"{rel} links to {target}, which resolves outside the bundle")
    return target


def write_tar_gz(root: Path, path: Path, epoch: int) -> None:
    """A reproducible archive: sorted members, one mtime, no owners, normalised modes, symbolic links kept (relative
    ones inside the bundle only)."""
    prefix = root.name
    with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for member in [root] + sorted(_members(root), key=lambda p: p.relative_to(root).as_posix()):
            rel = prefix if member == root else f"{prefix}/{member.relative_to(root).as_posix()}"
            info = tarfile.TarInfo(rel)
            info.mtime, info.uid, info.gid, info.uname, info.gname = epoch, 0, 0, "", ""
            st = member.lstat()
            if stat.S_ISLNK(st.st_mode):
                info.type, info.linkname, info.mode = tarfile.SYMTYPE, relative_link(root, member), 0o777
                tar.addfile(info)
            elif stat.S_ISDIR(st.st_mode):
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                info.size = st.st_size
                info.mode = 0o755 if st.st_mode & 0o111 else 0o644
                with open(member, "rb") as handle:
                    tar.addfile(info, handle)


def write_zip(root: Path, path: Path, epoch: int) -> None:
    stamp = time.gmtime(max(epoch, 315532800))[:6]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for member in sorted(_members(root), key=lambda p: p.relative_to(root).as_posix()):
            rel = f"{root.name}/{member.relative_to(root).as_posix()}"
            if is_link(member):
                raise BuildError(f"link (symbolic link or junction) in a Windows bundle: {rel}")
            if member.is_dir():
                info = zipfile.ZipInfo(rel + "/", stamp)
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
            else:
                info = zipfile.ZipInfo(rel, stamp)
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(member, "rb") as src, zf.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)


# ------------------------------------------------------------------------------------------------- lock refresh

def lock_refresh(lock: dict, info: dict) -> dict[str, tuple]:
    """Lock fields a dev build computed: {dotted name: (pinned, computed)}. Only take wheel and Harness digests from
    the commits selected by the lock."""
    computed, sources = info["computed"], info["sources"]
    have = sources_builds(sources)
    harness = sources.get("harness") or {}
    pairs = {
        **{f"builds.{name}.sha256": (entry.get("sha256"), (have.get(name) or {}).get("sha256")
                                     if (have.get(name) or {}).get("commit") == entry.get("commit") else None)
           for name, entry in git_builds(lock).items()},
        "skill.history_sha256": (lock["skill"].get("history_sha256"), computed.get("skill_history_sha256")),
        "catalog.sha256": (lock["catalog"].get("sha256"), computed.get("catalog_sha256")),
    }
    if harness.get("commit") and harness["commit"] == lock["harness"]["commit"]:
        for key in ("plugin_sha256", "templates_sha256"):
            pairs[f"harness.{key}"] = (lock["harness"].get(key), harness.get(key))
    return {k: v for k, v in pairs.items() if v[1] is not None}


REPO_FILE_PINS = (("dsh.manifest", "dsh.manifest_sha256"), ("dsh.lockfile", "dsh.lockfile_sha256"),
                  ("wheels.constraints", "wheels.constraints_sha256"), ("wheels.hashes", "wheels.hashes_sha256"),
                  ("identity.overlay", "identity.overlay_sha256"), ("identity.patch", "identity.patch_sha256"))


def repo_file_pins(lock: dict) -> tuple[tuple[str, str], ...]:
    """REPO_FILE_PINS and the build constraints file of every git build (builds.<name>.build_constraints)."""
    return REPO_FILE_PINS + tuple((f"builds.{name}.build_constraints", f"builds.{name}.build_constraints_sha256")
                                  for name in git_builds(lock))


def get_dotted(doc: dict, dotted: str):
    for key in dotted.split("."):
        if not isinstance(doc, dict) or key not in doc or doc[key] is None:
            return None
        doc = doc[key]
    return doc


def repo_file_refresh(lock: dict, repo: Path = REPO) -> dict[str, tuple]:
    """The SHA-256 pins of files in this repository: {dotted name: (pinned, actual)}."""
    out = {}
    for file_key, sha_key in repo_file_pins(lock):
        rel = get_dotted(lock, file_key)
        if rel and (repo / rel).is_file():
            out[sha_key] = (get_dotted(lock, sha_key), sha256_file(repo / rel))
    return out


def refresh_wheel_hashes(lock: dict, built_wheels: dict[str, Path] | None, *, write: bool, repo: Path = REPO,
                         release=pypi_release, only_target: str | None = None, only_backend: bool = False) -> dict:
    """Regenerate the wheel hash file (and, with ``write``, its pin wheels.hashes_sha256 in the lock)."""
    doc = compute_wheel_hashes(lock, repo, built_wheels=built_wheels, release=release, only_target=only_target,
                               only_backend=only_backend)
    path = repo / lock["wheels"]["hashes"]
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    for section in ("runtime", "build"):
        for target, table in doc[section].items():
            before = (old.get(section) or {}).get(target) or {}
            changed = sorted(n for n in set(table) | set(before) if table.get(n) != before.get(n))
            print(f"wheels.hashes {section}.{target}: {len(table)} wheels, "
                  f"{'unchanged' if not changed else 'changed: ' + ', '.join(changed)}")
    if write:
        path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
        lock["wheels"]["hashes_sha256"] = sha256_file(path)
    return doc


def add_released_skill(lock: dict, digest: str) -> None:
    """Mark an official skill digest as released: add it to skill.released_history_sha256 (kept in release order,
    never shortened) and take it out of skill.unreleased_history_sha256. Only a release commit does this
    (lock-refresh --mark-released); a repin never does."""
    released = lock["skill"].setdefault("released_history_sha256", [])
    if digest not in released:
        released.append(digest)
    unreleased = lock["skill"].get("unreleased_history_sha256")
    if isinstance(unreleased, list) and digest in unreleased:
        unreleased.remove(digest)


def retire_skill_candidate(lock: dict, digest: str | None) -> None:
    """A repin replaces skill.history_sha256: the candidate it built (shipped in dev and candidate bundles, never
    released) stays recognised by the launcher as an unchanged legacy copy, so it joins
    skill.unreleased_history_sha256 unless a release already lists it (each digest once)."""
    skill = lock["skill"]
    if not digest or digest in skill.get("released_history_sha256", []):
        return
    unreleased = skill.setdefault("unreleased_history_sha256", [])
    if digest not in unreleased:
        unreleased.append(digest)


def set_dotted(doc: dict, dotted: str, value) -> None:
    keys = dotted.split(".")
    for key in keys[:-1]:
        doc = doc[key]
    doc[keys[-1]] = value


def components(lock: dict) -> dict[str, str]:
    """The version of every component a release ships (release manifest, notes): a git build's local version."""
    versions = tool_versions(lock)
    return {"os-optics": versions["os-optics"], "os-optics-kit": versions["os-optics-kit"],
            "os-optics-lens": versions["os-optics-lens"], "catalog": lock["catalog"]["release"],
            "os-optics-harness": lock["harness"]["commit"], "dsh": lock["dsh"]["version"],
            "python": lock["python"]["version"], "node": lock["node"]["version"]}


#: How a minimum system reads in each document language ({v}: the version; {examples}: the floor's examples).
FLOOR_TEXT = {
    "en": {"windows": "Windows {v} or newer", "glibc": "glibc {v} or newer", "macos": "macOS {v} or newer",
           "glibc_examples": "glibc {v} ({examples}) or newer", "sep": ", ", "list": "; "},
    "zh-CN": {"windows": "Windows {v} 或更新版本", "glibc": "glibc {v} 或更新版本", "macos": "macOS {v} 或更新版本",
              "glibc_examples": "glibc {v}（{examples}）或更新版本", "sep": "、", "list": "；"},
}


def floor_text(spec: dict, lang: str = "en", examples: bool = True) -> str:
    """The minimum system of a platform in words, from its machine-readable floor."""
    words = FLOOR_TEXT[lang]
    floor = spec.get("floor") or {}
    key = FLOOR_KEYS.get(str(spec.get("os")), next(iter(floor), ""))
    v = ".".join(str(x) for x in floor.get(key, []))
    if key == "glibc" and examples and spec.get("floor_examples"):
        return words["glibc_examples"].format(v=v, examples=words["sep"].join(spec["floor_examples"]))
    return words.get(key, "{v}").format(v=v)


def platform_label(lock: dict, target: str, lang: str = "en", kind: str = "portable") -> str:
    label = ((platform_table(lock).get(target) or {}).get("label") or {}).get(lang, target)
    if kind == "desktop":
        return f"{label}, desktop app" if lang == "en" else f"{label}，桌面应用"
    return label


def not_shipped(lock: dict) -> list[str]:
    """The platforms the lock knows that this release ships no portable archive for."""
    return [t for t in platform_table(lock) if t not in selection(lock, "portable")]


def component_row(lock: dict, name: str) -> str:
    """The version of a Python component for the notes: a git build names its repository and commit."""
    entry = git_builds(lock).get(name)
    if entry is None:
        return lock["wheels"][name]
    return f"{entry['version']} (built from {entry['repo'].removesuffix('.git')} @ {entry['commit'][:12]})"


def release_notes(lock: dict, infos: list[dict], desktop_infos: list[dict] = ()) -> str:
    harness = lock["harness"]
    rows = [
        ("OS Optics", lock["product"]["version"]),
        ("os-optics (engine)", component_row(lock, "os-optics")),
        ("os-optics-kit", component_row(lock, "os-optics-kit")),
        ("os-optics-lens", component_row(lock, "os-optics-lens")),
        ("Catalog release", lock["catalog"]["release"]),
        ("Design tree schema", str(lock["tree_schema_version"])),
        ("Workbench plugin", f"{harness['plugin']['npm']} {harness['plugin']['version']} "
                             f"(os-optics-harness @ {harness['commit'][:12]})"),
        ("Skill", f"{lock['skill']['name']} (from os-optics-kit)"),
        ("Runtime", f"{lock['dsh']['npm']} {lock['dsh']['version']} (private)"),
        ("Node.js", lock["node"]["version"]),
        ("Python", f"{lock['python']['version']} (python-build-standalone {lock['python']['pbs_release']})"),
    ]
    text = "## Components\n\n| Component | Version |\n| --- | --- |\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)
    if infos:
        text += "\n## Archives\n\n| Target | Archive | Python packages |\n| --- | --- | --- |\n"
        for info in infos:
            pkgs = ", ".join(f"{k} {v}" for k, v in info["computed"].get("python_packages", {}).items()
                             if k in ("numpy", "scipy", "matplotlib", "shapely", "cadquery-ocp-novtk", "pydantic"))
            text += f"| {info['target']} | {info['name']} | {pkgs} |\n"
    if desktop_infos:
        text += ("\n## Desktop apps\n\n| Target | App | Signed | Built on | Windows profile folder names |\n"
                 "| --- | --- | --- | --- | --- |\n")
        for info in desktop_infos:
            facts = desktop_evidence(info)
            paths = facts["windows_paths"]
            limit = (f"up to {paths['max_profile_name']} characters ({paths['required_profile_name']} required)"
                     if paths else "")
            text += (f"| {facts['payload']['target']} | {facts['artifact']} | {'no' if facts['unsigned'] else 'yes'} | "
                     f"{(facts['upstream'] or {}).get('tag')}, Electron {facts['electron']} | {limit} |\n")
    table = platform_table(lock)
    text += "\n## Platforms\n\n| Platform | Minimum | Files |\n| --- | --- | --- |\n"
    files: dict[str, list[str]] = {}
    for artifact in release_artifacts(lock):
        files.setdefault(artifact["target"], []).append(f"`{artifact['file']}`")
    for target in selection(lock, "portable"):
        text += f"| {platform_label(lock, target)} | {floor_text(table[target])} | {', '.join(files[target])} |\n"
    text += "\nIPv4 loopback (127.0.0.1) is required on every platform."
    if not selection(lock, "desktop"):
        text += " This release has no desktop app: OS Optics runs as a web workbench in your browser."
    missing = not_shipped(lock)
    if missing:
        text += " Not available yet: " + "; ".join(platform_label(lock, t) for t in missing) + "."
    return text + "\n"


# ------------------------------------------------------------------------------------------------- generated docs

#: Blocks of the user documents written from the lock (``docs --write``; ``docs --check`` in CI): between the lines
#: "<!-- oso-release:<name> begin ... -->" and "<!-- oso-release:<name> end -->".
DOC_FILES = {"README.md": ("en", ("downloads",)),
             "docs/install.md": ("en", ("platforms", "gui-hosts")),
             "docs/zh-CN/install.md": ("zh-CN", ("platforms", "gui-hosts")),
             "docs/en/quick-start.md": ("en", ("platforms",)), "docs/zh-CN/quick-start.md": ("zh-CN", ("platforms",)),
             "docs/en/limitations.md": ("en", ("limitations", "appearance")),
             "docs/zh-CN/limitations.md": ("zh-CN", ("limitations", "appearance"))}
DOC_BEGIN = "<!-- oso-release:{name} begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->"
DOC_END = "<!-- oso-release:{name} end -->"


def gui_targets(lock: dict, hosts: dict) -> list[str]:
    """The selected portable platforms whose CI host runs the packaged-GUI check (plan's ``gui`` matrix)."""
    host_table = hosts.get("platforms") or {}
    return [t for t in selection(lock, "portable") if (host_table.get(t) or {}).get("gui")]


def doc_block(lock: dict, name: str, lang: str, hosts: dict | None = None) -> str:
    table, version = platform_table(lock), lock["product"]["version"]
    words = FLOOR_TEXT[lang]
    if name == "gui-hosts":  # the install guide: where the distribution workflow's gui job runs (the CI hosts)
        if hosts is None:
            raise KeyError("gui-hosts needs .github/distribution-hosts.json")
        labels = [platform_label(lock, t, lang) for t in gui_targets(lock, hosts)]
        if lang == "en":
            return ("The `gui` job runs `tools/oso_gui_check.py` on the bundles for: "
                    + ("; ".join(labels) or "no platform") + " (the selected platforms with a `gui` host in "
                    "`.github/distribution-hosts.json`).")
        return ("`gui` 作业对以下平台的发行包运行 `tools/oso_gui_check.py`：" + ("；".join(labels) or "无")
                + "（即 `.github/distribution-hosts.json` 中有 `gui` 主机的已选平台）。")
    if name == "downloads":  # the README: direct links to every file of the last published release, never the
        # candidate's (product.version): its files exist only once it is published and product.published names it
        published = lock["product"]["published"]
        base = f"{lock['product']['repository']}/releases/download/{published['tag']}"
        lines = [f"{lock['product']['name']} {published['version']}. Click a file name to start the download "
                 f"([`SHA256SUMS`]({base}/SHA256SUMS) covers every file of the release):", "",
                 "| Platform | Minimum | Download | Checksum |", "| --- | --- | --- | --- |"]
        for artifact in published["artifacts"]:
            label = platform_label(lock, artifact["target"], lang, artifact["kind"])
            file = artifact["file"]
            floor = {"os": table[artifact["target"]].get("os"), "floor": artifact["floor"]}
            lines.append(f"| {label} | {floor_text(floor, lang, examples=False)} | "
                         f"[{file}]({base}/{file}) | [.sha256]({base}/{file}.sha256) |")
        return "\n".join(lines)
    if name == "platforms":  # install guide and Quick Start: every archive with its minimum system
        head = ("| Archive | Platform | Minimum |" if lang == "en" else "| 压缩包 | 平台 | 最低要求 |")
        lines = [head, "| --- | --- | --- |"]
        for artifact in release_artifacts(lock, "<version>"):
            lines.append(f"| `{artifact['file']}` | {platform_label(lock, artifact['target'], lang, artifact['kind'])} | "
                         f"{floor_text(table[artifact['target']], lang)} |")
        missing = [platform_label(lock, t, lang) for t in not_shipped(lock)]
        if missing:
            lines += ["", ("Not available yet: " + "; ".join(missing) + ".") if lang == "en"
                      else ("暂不提供：" + "；".join(missing) + "。")]
        return "\n".join(lines)
    if name == "appearance":  # the limitations: whether the classic page's 3D scene follows the theme (engine_viewer_theme)
        if lang == "en":
            return ("- The 3D viewer page inside the workbench follows the workbench's language (English or Simplified "
                    "Chinese) and its Light or Dark appearance, the Live page's 3D stage "
                    + ("and the classic page's 3D scene included." if engine_viewer_theme(lock) else
                       "included; on the classic page, the panels follow but the 3D scene keeps its own backdrop "
                       "(the engine this version installs does not theme it).")
                    + " Saved and exported figures keep their document look whatever the theme.")
        return ("- 工作台内的 3D 查看器页面跟随工作台的语言（英文或简体中文）和浅色/深色外观，"
                + ("Live 页面的 3D 舞台和经典页面的 3D 场景也随之切换。" if engine_viewer_theme(lock) else
                   "Live 页面的 3D 舞台也随之切换；经典页面的面板随之切换，但 3D 场景保持其自身背景（此版本安装的引擎不为其设置主题）。")
                + "保存和导出的图形始终保持其文档外观，不随主题变化。")
    if name == "limitations":
        shipped = words["list"].join(f"{platform_label(lock, t, lang)}"
                                     f"{' (' if lang == 'en' else '（'}{floor_text(table[t], lang, examples=False)}"
                                     f"{')' if lang == 'en' else '）'}" for t in selection(lock, "portable"))
        missing = [platform_label(lock, t, lang) for t in not_shipped(lock)]
        desktop = [platform_label(lock, t, lang) for t in selection(lock, "desktop")]
        if lang == "en":
            lines = [f"- Portable archives for: {shipped}." + (f" Not available yet: {'; '.join(missing)}."
                                                              if missing else "")]
            lines.append("- OS Optics runs as a web workbench in your browser; there is no separate desktop window."
                         if not desktop else
                         f"- The desktop app is available for: {'; '.join(desktop)}. With a portable archive, OS "
                         "Optics runs as a web workbench in your browser.")
        else:
            lines = [f"- 提供便携版压缩包的平台：{shipped}。" + (f"暂不提供：{'；'.join(missing)}。" if missing else "")]
            lines.append("- OS Optics 以网页工作台的形式在浏览器中运行，没有单独的桌面窗口。" if not desktop else
                         f"- 桌面应用适用于：{'；'.join(desktop)}。使用便携版压缩包时，OS Optics 以网页工作台的形式在浏览器中运行。")
        return "\n".join(lines)
    raise KeyError(name)


def render_docs(lock: dict, repo: Path = REPO) -> tuple[dict[str, str], list[str]]:
    """{relative path: new text} of every document with generated blocks, and the problems (a missing marker)."""
    out, problems = {}, []
    hosts_file = repo / HOSTS_FILE.relative_to(REPO)
    hosts = load_hosts(hosts_file) if hosts_file.is_file() else None
    for rel, (lang, names) in DOC_FILES.items():
        path = repo / rel
        if not path.is_file():
            problems.append(f"{rel} is missing")
            continue
        text = path.read_text(encoding="utf-8")
        for name in names:
            begin, end = DOC_BEGIN.format(name=name), DOC_END.format(name=name)
            if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) > text.index(end):
                problems.append(f"{rel}: needs one block '{begin}' ... '{end}'")
                continue
            head, rest = text.split(begin, 1)
            tail = rest.split(end, 1)[1]
            try:
                block = doc_block(lock, name, lang, hosts)
            except (KeyError, TypeError, ValueError) as exc:
                problems.append(f"{rel}: cannot generate the {name} block ({type(exc).__name__}: {exc}; see check-lock)")
                continue
            text = f"{head}{begin}\n{block}\n{end}{tail}"
        out[rel] = text
    return out, problems


def docs_problems(lock: dict, repo: Path = REPO) -> list[str]:
    rendered, problems = render_docs(lock, repo)
    for rel, text in rendered.items():
        if (repo / rel).read_text(encoding="utf-8") != text:
            problems.append(f"{rel}: the generated block differs from versions.lock.json "
                            "(run python tools/oso_bundle.py docs --write)")
    return problems


# ------------------------------------------------------------------------------------------------- plan

HOSTS_SCHEMA = "os-optics-agent.distribution-hosts"


def load_hosts(path: Path = HOSTS_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _host_entry(entry: dict) -> dict:
    """A matrix entry: the host's keys without its notes."""
    return {k: v for k, v in entry.items() if k != "note"}


#: The workflow input value that asks for no desktop candidate.
NO_CANDIDATES = "none"


def desktop_candidate_targets(lock: dict, hosts: dict) -> list[str]:
    """The platforms a dev run may build an unsigned desktop candidate of: the portable archive is selected (it is the
    app's payload and is smoke-tested first), the platform has a desktop entry (its artifact name) and a desktop host
    in .github/distribution-hosts.json, and release.desktop does not select it (that one is built as a release app
    already). Derived from the lock and the hosts; their desktop status is not consulted and never changed."""
    host_table = hosts.get("platforms") or {}
    out = []
    for target in selection(lock, "portable"):
        spec = platform_table(lock).get(target) or {}
        host = (host_table.get(target) or {}).get("desktop")
        if spec.get("status") == "available" and isinstance(spec.get("desktop"), dict) \
                and isinstance(host, dict) and host.get("runner") and target not in selection(lock, "desktop"):
            out.append(target)
    return out


def parse_desktop_candidates(text: str | None, lock: dict, hosts: dict, *, dev: bool) -> list[str]:
    """The desktop candidates a dispatch asks for: ``none`` (or nothing), or platform names joined by commas, each one
    of desktop_candidate_targets, at most once. Candidates are dev builds only (``dev``): their names then say -dev and
    can never be a release's."""
    raw = (text or "").strip()
    if raw in ("", NO_CANDIDATES):
        return []
    allowed = desktop_candidate_targets(lock, hosts)
    names = [n.strip() for n in raw.split(",")]
    problems = []
    if not dev:
        problems.append("desktop candidates are built only in a dev run (not on a tag, not with release_grade): a "
                        "release-grade payload would give the app a release name")
    for name in names:
        if name not in allowed:
            problems.append(f"{name!r} is not a desktop candidate platform (allowed: {', '.join(allowed) or 'none'}; "
                            "comma-separated)")
    if len(set(names)) != len(names):
        problems.append("a desktop candidate platform is named twice")
    if problems:
        raise BuildError("desktop candidates: " + "; ".join(problems))
    return names


def candidate_artifact(lock: dict, target: str, version: str | None = None) -> str:
    """The file name of a desktop app built from a dev payload (an unsigned desktop candidate, or the app of a
    release.desktop platform in a dev run): the platform's desktop artifact name for the dev version (<version>-dev,
    the dev portable archive's), which no release artifact can have. os-optics-harness desktop/scripts/lib/targets.mjs
    names every app whose payload is not release grade so."""
    version = version or lock["product"]["version"]
    spec = (platform_table(lock).get(target) or {}).get("desktop") or {}
    return str(spec.get("artifact", "")).format(version=f"{version}-dev", target=target)


def parse_targets(text: str | None, lock: dict, *, dev: bool) -> list[str] | None:
    """The platforms a dispatch keeps (``--targets``): None for the whole selection (nothing, or ``all``), else
    platforms of release.portable joined by commas, each at most once. Only a dev run checks part of the selection: a
    release-grade run (and a tag) builds all of it."""
    raw = (text or "").strip()
    if raw in ("", "all"):
        return None
    names = [n.strip() for n in raw.split(",")]
    allowed = selection(lock, "portable")
    problems = []
    if not dev:
        problems.append("only a dev run (not a tag, not release_grade) builds part of the release selection")
    problems += [f"{n!r} is not a platform of release.portable ({', '.join(allowed)})" for n in names
                 if n not in allowed]
    if len(set(names)) != len(names):
        problems.append("a target is named twice")
    if problems:
        raise BuildError("targets: " + "; ".join(problems))
    return names


def plan(lock: dict, hosts: dict, repo: Path = REPO, *, candidates: list[str] = (), dev: bool = False,
         targets: list[str] | None = None) -> dict:
    """The distribution workflow's matrices: the release selection joined with the CI hosts, and the desktop
    ``candidates`` (parse_desktop_candidates) as unsigned dev desktop builds marked ``candidate``. In a ``dev`` run
    (dev payloads) every desktop app, a release.desktop one too, has the dev name (candidate_artifact): the desktop
    build names an app from a payload that is not release grade so. ``targets`` (parse_targets; a dev run only) keeps
    the entries of those platforms in every matrix and drops the others. Raises BuildError when the selection is not
    buildable or a selected platform has no host for a check it needs."""
    problems = platform_problems(lock, repo) + release_problems(lock)
    if hosts.get("schema") != HOSTS_SCHEMA or hosts.get("schema_version") != 1:
        problems.append(f"distribution hosts: schema {HOSTS_SCHEMA} version 1 expected")
    tools = hosts.get("tools") or {}
    if not re.fullmatch(r"3\.\d+", str(tools.get("python", ""))):
        problems.append("distribution hosts: tools.python (the Python that runs tools/, e.g. 3.12) is required")
    host_table = hosts.get("platforms") or {}
    for name in sorted(set(host_table) - set(platform_table(lock))):
        problems.append(f"distribution hosts: {name} is not a platform of versions.lock.json")
    py = str(tools.get("python", "")).replace(".", "")
    container_python = f"/opt/python/cp{py}-cp{py}/bin"
    out: dict = {"build": [], "smoke": [], "gui": [], "coexist": [], "desktop": []}

    def entry(target: str, host: dict, **extra) -> dict:
        item = {"target": target, **_host_entry(host), **extra}
        if item.get("container"):
            item["container_python"] = container_python
        return item

    for target in selection(lock, "portable"):
        host = host_table.get(target) or {}
        if not isinstance(host.get("build"), dict) or not host["build"].get("runner"):
            problems.append(f"distribution hosts: {target} is selected (release.portable) and has no build runner")
            continue
        if not host.get("smoke"):
            problems.append(f"distribution hosts: {target} is selected (release.portable) and has no smoke runner")
            continue
        out["build"].append(entry(target, host["build"]))
        for smoke in host["smoke"]:
            out["smoke"].append(entry(target, smoke, name=smoke.get("name") or target))
        if host.get("gui"):
            out["gui"].append(entry(target, host["gui"]))
        # the coexistence check with a separate DSH of the user's own (tools/oso_coexist.py, #1 VM 6, #15)
        if host.get("coexist"):
            out["coexist"].append(entry(target, host["coexist"]))
    for target in selection(lock, "desktop"):
        host = (host_table.get(target) or {}).get("desktop")
        if not isinstance(host, dict) or not host.get("runner"):
            problems.append(f"distribution hosts: {target} is selected (release.desktop) and has no desktop runner")
            continue
        artifact = candidate_artifact(lock, target) if dev else \
            next(a["file"] for a in release_artifacts(lock) if a["kind"] == "desktop" and a["target"] == target)
        out["desktop"].append(entry(target, host, artifact=artifact))
    allowed = desktop_candidate_targets(lock, hosts)
    for target in candidates:
        if target not in allowed:
            problems.append(f"desktop candidate {target} is not one of {', '.join(allowed) or 'none'}")
            continue
        out["desktop"].append(entry(target, host_table[target]["desktop"], artifact=candidate_artifact(lock, target),
                                    candidate=True))
    if targets is not None:
        if not dev:
            problems.append("targets: only a dev run builds part of the release selection")
        for key in ("build", "smoke", "gui", "coexist", "desktop"):
            out[key] = [e for e in out[key] if e["target"] in targets]
    if problems:
        raise BuildError("the release cannot be planned:\n  " + "\n  ".join(problems))
    harness = lock["harness"]["repo"].removesuffix(".git").rstrip("/").split("/")
    out.update({"version": lock["product"]["version"], "tool_python": tools["python"],
                "ci_python": [".".join(lock["python"]["version"].split(".")[:2])],
                "playwright": tools.get("playwright", ""), "pillow": tools.get("pillow", ""),
                # the Node.js of a user's own standalone DSH in the coexistence check: the lock's version
                "node": lock["node"]["version"],
                "harness_repository": "/".join(harness[-2:]), "harness_commit": lock["harness"]["commit"],
                # the packages CI builds from their pinned commits (its sources job) for its test job to install
                "git_builds": list(git_builds(lock)),
                "assets": [a["file"] for a in release_artifacts(lock)]})
    return out


def github_output(values: dict) -> str:
    """``key=value`` lines for $GITHUB_OUTPUT (lists and objects as compact JSON, for fromJSON)."""
    return "".join(f"{k}={json.dumps(v, separators=(',', ':')) if not isinstance(v, str) else v}\n"
                   for k, v in values.items())


# ------------------------------------------------------------------------------------------------- the draft release

def read_sha256_file(path: Path) -> tuple[str, str]:
    """(digest, file name) of a '<sha256>  <name>' file."""
    digest, _, name = path.read_text(encoding="utf-8").strip().partition("  ")
    return digest, name.lstrip("*")


def release_assets(lock: dict, dist: Path, tag: str, lock_file: Path = LOCK_FILE) -> list[Path]:
    """Check that ``dist`` holds exactly the artifacts of the release selection (each with its .sha256 and build
    record, built from ``lock_file``), then write versions.lock.json, release-manifest.json and SHA256SUMS (over
    every other asset) into it. Returns the assets to upload. Raises BuildError on any omission or stray file."""
    version = lock["product"]["version"]
    if tag.lstrip("v") != version:
        raise BuildError(f"tag {tag} is not product.version {version}")
    skill = [p for p in skill_problems(lock, tag=tag) if "ships the skill" in p]
    if skill:
        raise BuildError(skill[0])
    expected = release_artifacts(lock)
    lock_sha = sha256_file(lock_file)
    problems: list[str] = []
    allowed: set[str] = set()
    desktop_infos: dict[str, dict] = {}
    for artifact in expected:
        file = artifact["file"]
        record = (f"{archive_base(lock, version, artifact['target'])}.build-info.json"
                  if artifact["kind"] == "portable" else f"{file}.desktop-build-info.json")
        allowed |= {file, f"{file}.sha256", record}
        path, sha_path, record_path = dist / file, dist / f"{file}.sha256", dist / record
        if not path.is_file():
            problems.append(f"missing {artifact['kind']} {artifact['target']}: {file} (release.{artifact['kind']} "
                            "selects it; a release never omits a selected artifact)")
            continue
        actual = sha256_file(path)
        if not sha_path.is_file() or read_sha256_file(sha_path) != (actual, file):
            problems.append(f"{file}.sha256 is missing or does not match {file} ({actual})")
        if not record_path.is_file():
            problems.append(f"{file}: its build record {record} is missing")
            continue
        info = json.loads(record_path.read_text(encoding="utf-8"))
        if artifact["kind"] == "portable":
            if info.get("lock_sha256") != lock_sha or info.get("target") != artifact["target"] \
                    or not info.get("release_grade"):
                problems.append(f"{file} is not a release build of {artifact['target']} from this versions.lock.json")
        else:
            problems += [f"{file}: {problem}" for problem in
                         desktop_info_problems(lock, artifact["target"], info, lock_sha256=lock_sha, release=True)]
            if info.get("sha256") != actual:
                problems.append(f"{file}: its desktop build record names another SHA-256 ({info.get('sha256')})")
            desktop_infos[file] = info
    stray = sorted(p.name for p in dist.iterdir() if p.name not in allowed and p.name not in RELEASE_WRITTEN)
    if stray:
        problems.append(f"files the release selection does not name: {stray}")
    if problems:
        raise BuildError("the draft release is not the release selection:\n  " + "\n  ".join(problems))
    shutil.copy2(lock_file, dist / "versions.lock.json")
    repository = lock["product"]["repository"]
    base = f"{repository}/releases/download/{tag}"
    manifest = {
        "schema": "os-optics.release-manifest", "schema_version": 1, "product": lock["product"]["name"],
        "release_name": f"{lock['product']['name']} {version}", "version": version, "tag": tag,
        "release_url": f"{repository}/releases/tag/{tag}",
        "platforms": list(dict.fromkeys(a["target"] for a in expected)),
        "selection": {kind: selection(lock, kind) for kind in RELEASE_KINDS},
        "artifacts": [{"kind": a["kind"], "target": a["target"],
                       "platform": f"{platform_label(lock, a['target'])}: {floor_text(platform_table(lock)[a['target']])}",
                       "floor": platform_table(lock)[a["target"]]["floor"],
                       "filename": a["file"], "url": f"{base}/{a['file']}",
                       "size_bytes": (dist / a["file"]).stat().st_size, "sha256": sha256_file(dist / a["file"]),
                       "sha256_url": f"{base}/{a['file']}.sha256",
                       **({"desktop_build": desktop_evidence(desktop_infos[a["file"]])}
                          if a["kind"] == "desktop" else {})}
                      for a in expected],
        "not_available": {t: deferred_targets(lock).get(t, "not selected") for t in not_shipped(lock)},
        "checksums": {"SHA256SUMS": f"{base}/SHA256SUMS", "versions.lock.json": f"{base}/versions.lock.json"},
        "components": components(lock),
    }
    (dist / "release-manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    assets = [dist / a["file"] for a in expected] + [dist / f"{a['file']}.sha256" for a in expected] + \
        [dist / "versions.lock.json", dist / "release-manifest.json"]
    (dist / "SHA256SUMS").write_text("".join(f"{sha256_file(p)}  {p.name}\n" for p in sorted(assets, key=lambda p: p.name)),
                                     encoding="utf-8", newline="\n")
    return assets + [dist / "SHA256SUMS"]


def release_build_infos(lock: dict, dist: Path) -> tuple[list[dict], list[dict]]:
    """The build records of a checked draft folder, in selection order: the portable bundles' build-info.json and the
    desktop apps' desktop-build-info.json."""
    version = lock["product"]["version"]
    portable, desktop = [], []
    for artifact in release_artifacts(lock):
        if artifact["kind"] == "portable":
            path = dist / f"{archive_base(lock, version, artifact['target'])}.build-info.json"
            portable.append(json.loads(path.read_text(encoding="utf-8")))
        else:
            path = dist / f"{artifact['file']}.desktop-build-info.json"
            desktop.append(json.loads(path.read_text(encoding="utf-8")))
    return portable, desktop


#: Files ``release`` writes into the draft folder itself (a rerun finds them there).
RELEASE_WRITTEN = ("versions.lock.json", "release-manifest.json", "SHA256SUMS")
#: The record os-optics-harness desktop/scripts/build.mjs writes beside the desktop app it built.
DESKTOP_INFO_SCHEMA = "os-optics-harness.desktop-build-info"


def desktop_info_problems(lock: dict, target: str, info: dict, *, lock_sha256: str | None = None,
                          release: bool = False, candidate: bool = False) -> list[str]:
    """What a desktop build record (os-optics-harness desktop/scripts/build.mjs, desktop-build-info.json) must say for
    ``target`` of this lock: the expected app, built from a fresh, verified, non-interim portable bundle of the same
    version and target (and, with ``lock_sha256``, of this lock; with ``release``, a release-grade one), and on
    Windows an installed layout that fits the profile-name budget (windows_paths.fits). An app of a release.desktop
    platform has the release name when its payload is release grade and the dev name (candidate_artifact) when it is
    not (a dev run; such an app is never a release artifact: ``release`` requires a release-grade payload). A
    ``candidate`` (plan --desktop-candidates) is a platform outside release.desktop, built from a dev (not
    release-grade) payload and named candidate_artifact: never a release artifact."""
    version = lock["product"]["version"]
    payload = info.get("payload") if isinstance(info.get("payload"), dict) else {}
    if candidate:
        if release:
            return ["a desktop candidate is never a release artifact"]
        if target in selection(lock, "desktop"):
            return [f"{target} is in release.desktop: its app is a release build, not a candidate"]
        if not isinstance((platform_table(lock).get(target) or {}).get("desktop"), dict):
            return [f"{target} has no desktop entry in platforms"]
        expected = candidate_artifact(lock, target)
    else:
        expected = next((a["file"] for a in release_artifacts(lock) if a["kind"] == "desktop" and a["target"] == target),
                        None)
        if expected is not None and not release and payload.get("release_grade") is not True:
            expected = candidate_artifact(lock, target)
    if expected is None:
        return [f"{target} is not in release.desktop"]
    if info.get("schema") != DESKTOP_INFO_SCHEMA or info.get("artifact") != expected:
        return [f"the desktop build made {info.get('artifact')!r} ({info.get('schema')}), the lock expects {expected}"]
    problems = []
    if (info.get("version"), info.get("target")) != (version, target):
        problems.append(f"the record is for {info.get('version')!r} {info.get('target')!r}, not {version} {target}")
    if info.get("interim_payload") is not False or payload.get("interim") is not False:
        problems.append("built from an interim payload (interim_payload is not false): an interim app is never a "
                        "release artifact; build from a fresh extract of the portable archive without "
                        "--interim-payload")
    if (payload.get("version"), payload.get("target")) != (version, target):
        problems.append(f"its payload is {payload.get('version')!r} {payload.get('target')!r}, not the portable "
                        f"bundle of {version} {target}")
    if payload.get("sums_verified") is not True:
        problems.append("its payload was not checked against its SHA256SUMS (payload.sums_verified is not true)")
    if lock_sha256 is not None and payload.get("lock_sha256") != lock_sha256:
        problems.append("its payload was built from another versions.lock.json (payload.lock_sha256)")
    if release and payload.get("release_grade") is not True:
        problems.append("its payload is not a release build (payload.release_grade is not true)")
    if candidate and payload.get("release_grade") is not False:
        problems.append("a desktop candidate is built from a dev payload (payload.release_grade is not false)")
    if (platform_table(lock).get(target) or {}).get("os") == "win32":
        paths = info.get("windows_paths") if isinstance(info.get("windows_paths"), dict) else {}
        limit, required = paths.get("max_profile_name"), paths.get("required_profile_name")
        if paths.get("fits") is not True or not isinstance(limit, int) or not isinstance(required, int) \
                or limit < required:
            problems.append(f"the installed Windows app does not fit its path budget (windows_paths.fits is not true: "
                            f"profile folder names up to {limit!r} characters, {required!r} required)")
    return problems


def desktop_evidence(info: dict) -> dict:
    """The facts of a desktop build the release records (manifest, notes, job summary)."""
    payload = info.get("payload") or {}
    paths = info.get("windows_paths")
    return {"artifact": info.get("artifact"), "sha256": info.get("sha256"), "unsigned": info.get("unsigned"),
            "upstream": info.get("upstream"), "electron": info.get("electron"), "app_id": info.get("app_id"),
            "payload": {k: payload.get(k) for k in ("name", "version", "target", "lock_sha256", "sums_verified",
                                                    "files", "interim")},
            "windows_paths": None if not isinstance(paths, dict) else
            {k: paths.get(k) for k in ("max_profile_name", "required_profile_name", "binding", "fits",
                                       "payload_deepest", "app_deepest")}}


def desktop_summary(info: dict) -> str:
    """Markdown lines of one desktop build for a job summary."""
    facts = desktop_evidence(info)
    paths = facts["windows_paths"]
    upstream = facts["upstream"] or {}
    rows = [("Artifact", f"`{facts['artifact']}`"), ("SHA-256", f"`{facts['sha256']}`"),
            ("Signed", "no (unsigned)" if facts["unsigned"] else "yes"),
            ("Upstream", f"{upstream.get('tag')} @ {str(upstream.get('commit'))[:12]}"),
            ("Payload", f"{facts['payload']['name']} ({facts['payload']['files']} files verified against SHA256SUMS)")]
    if paths:
        rows.append(("Windows profile folder names", f"up to {paths['max_profile_name']} characters "
                     f"({paths['required_profile_name']} required; binding part: {paths['binding']})"))
    return f"### Desktop {facts['payload']['target']}\n\n| | |\n| --- | --- |\n" + \
        "".join(f"| {a} | {b} |\n" for a, b in rows)


def desktop_record(lock: dict, target: str, build_out: Path, dest: Path, lock_file: Path = LOCK_FILE, *,
                   candidate: bool = False) -> Path:
    """Check the desktop build's record (os-optics-harness desktop/scripts/build.mjs --out) against the lock and copy
    the app, its .sha256 and the record (as <artifact>.desktop-build-info.json) into ``dest``. ``candidate``: an
    unsigned desktop candidate of a platform outside release.desktop (desktop_info_problems)."""
    if not candidate and target not in selection(lock, "desktop"):
        raise BuildError(f"{target} is not in release.desktop")
    info_path = build_out / "desktop-build-info.json"
    if not info_path.is_file():
        raise BuildError(f"{info_path} is missing: the desktop build wrote no record")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    problems = desktop_info_problems(lock, target, info, lock_sha256=sha256_file(lock_file), candidate=candidate)
    if problems:
        raise BuildError(f"the desktop {'candidate' if candidate else 'build'} of {target} is not "
                         f"{'a valid candidate' if candidate else 'releasable'}:\n  " + "\n  ".join(problems))
    expected = info["artifact"]
    path = build_out / expected
    if not path.is_file() or sha256_file(path) != info.get("sha256"):
        raise BuildError(f"{expected} is missing or differs from the SHA-256 its record names")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest / expected)
    (dest / f"{expected}.sha256").write_text(f"{info['sha256']}  {expected}\n", encoding="utf-8", newline="\n")
    shutil.copy2(info_path, dest / f"{expected}.desktop-build-info.json")
    return dest / expected


def unpack(archive: Path, dest: Path) -> Path:
    """Extract a distribution archive (zip or tar.gz, one top folder) into ``dest``; returns the bundle folder."""
    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if not (dest / info.filename).resolve().is_relative_to(dest.resolve()):
                    raise BuildError(f"{archive.name}: unsafe member {info.filename}")
            zf.extractall(dest)
    else:
        with tarfile.open(archive) as tf:
            tf.extractall(dest, filter="data")
    tops = [p for p in dest.iterdir() if p.is_dir()]
    if len(tops) != 1:
        raise BuildError(f"{archive.name}: expected one top folder, found {[p.name for p in tops]}")
    return tops[0]


# ------------------------------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_bundle", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-lock", help="check versions.lock.json against the repository")
    p.add_argument("--target")
    p.add_argument("--strict", action="store_true", help="also refuse null pins (release builds)")
    p.add_argument("--version")
    p = sub.add_parser("sources", help="build the platform-independent inputs (git-built wheels, plugin, composition)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cache", type=Path, default=REPO / "build" / "cache")
    p.add_argument("--engine-repo", help="another clone of os-optics (URL or local path) holding builds.os-optics.commit")
    p.add_argument("--kit-repo", help="another clone of os-optics-kit holding builds.os-optics-kit.commit")
    p.add_argument("--lens-repo", help="another clone of os-optics-lens holding builds.os-optics-lens.commit")
    p.add_argument("--harness-repo")
    p.add_argument("--dev", action="store_true")
    p = sub.add_parser("build", help="build the bundle of one target on that target")
    p.add_argument("--target", default=host_target())
    p.add_argument("--out", type=Path, default=REPO / "dist")
    p.add_argument("--cache", type=Path, default=REPO / "build" / "cache")
    p.add_argument("--sources", type=Path)
    p.add_argument("--engine-repo", help="another clone of os-optics (URL or local path) holding builds.os-optics.commit")
    p.add_argument("--kit-repo", help="another clone of os-optics-kit holding builds.os-optics-kit.commit")
    p.add_argument("--lens-repo", help="another clone of os-optics-lens holding builds.os-optics-lens.commit")
    p.add_argument("--harness-repo")
    p.add_argument("--dev", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--catalog-file", type=Path, help="import the pinned catalog release from this file")
    group.add_argument("--no-catalog", action="store_true", help="dev only: ship no pre-synced catalog")
    p.add_argument("--no-archive", action="store_true",
                   help="dev only: leave the bundle folder in --out and write no archive (oso_smoke.py --bundle takes it)")
    p = sub.add_parser("lock-refresh", help="show (or --write) the pins a dev build computed")
    p.add_argument("--build-info", type=Path, help="build-info.json of a dev build")
    p.add_argument("--repo-files", action="store_true",
                   help="re-pin the app manifest and lockfile, the constraints and the identity overlay after editing them")
    p.add_argument("--wheels", action="store_true",
                   help="regenerate the per-target wheel hashes (wheels.hashes) from PyPI's JSON API")
    p.add_argument("--engine-wheel", type=Path, help="with --wheels: the os-optics wheel of builds.os-optics")
    p.add_argument("--kit-wheel", type=Path, help="with --wheels: the os-optics-kit wheel of builds.os-optics-kit")
    p.add_argument("--lens-wheel", type=Path, help="with --wheels: the os-optics-lens wheel of builds.os-optics-lens")
    only = p.add_mutually_exclusive_group()
    only.add_argument("--only-target", metavar="TARGET",
                      help="with --wheels: resolve this platform only (a development check; a release build refuses the file)")
    only.add_argument("--only-backend", action="store_true",
                      help="with --wheels: resolve the build backend of the git builds only, before `sources` built any")
    p.add_argument("--mark-released", action="store_true",
                   help="the release commit only: add skill.history_sha256 to skill.released_history_sha256")
    p.add_argument("--write", action="store_true")
    p.add_argument("--force", action="store_true", help="also replace pins that are set")
    p = sub.add_parser("notes", help="release notes: the version of every component")
    p.add_argument("--build-info", type=Path, action="append", default=[])
    p = sub.add_parser("plan", help="the distribution workflow's matrices: the release selection x the CI hosts")
    p.add_argument("--hosts", type=Path, default=HOSTS_FILE)
    p.add_argument("--lock", type=Path, help="another versions.lock.json (a rehearsal of a selection)")
    p.add_argument("--github-output", type=Path, help="append key=value lines (JSON) to this file ($GITHUB_OUTPUT)")
    p.add_argument("--desktop-candidates", default=NO_CANDIDATES,
                   help="unsigned desktop candidates of platforms outside release.desktop, comma-separated (none)")
    p.add_argument("--targets", default="",
                   help="only these platforms of release.portable, comma-separated (a dev run only; default: all)")
    p.add_argument("--dev", action="store_true", help="the run builds dev bundles (desktop candidates need it)")
    p = sub.add_parser("release", help="check a draft folder against the release selection; write SHA256SUMS, "
                                       "release-manifest.json and the notes")
    p.add_argument("--dist", type=Path, required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--notes", type=Path, help="write the release notes here")
    p.add_argument("--assets-list", type=Path, help="write the assets to upload here, one path per line")
    p.add_argument("--lock", type=Path, help="another versions.lock.json (a rehearsal of a selection)")
    p = sub.add_parser("desktop-record", help="check a desktop build (os-optics-harness) against the lock")
    p.add_argument("--target", required=True)
    p.add_argument("--build-out", type=Path, required=True)
    p.add_argument("--dest", type=Path, required=True)
    p.add_argument("--candidate", action="store_true",
                   help="an unsigned desktop candidate (plan --desktop-candidates), never a release artifact")
    p.add_argument("--summary", type=Path, help="append the build's facts as Markdown ($GITHUB_STEP_SUMMARY)")
    p.add_argument("--lock", type=Path, help="another versions.lock.json (a rehearsal of a selection)")
    p = sub.add_parser("unpack", help="extract a distribution archive; prints the bundle folder")
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--dest", type=Path, required=True)
    p = sub.add_parser("docs", help="the download and platform tables of the README and the guides, from the lock")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    p = sub.add_parser("notices", help="the versions and package lists of THIRD_PARTY_NOTICES.md, from the lock, "
                                       "the constraints and the app lockfile")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    lock = load_lock(args.lock) if getattr(args, "lock", None) else load_lock()
    try:
        if args.command == "plan":
            hosts = load_hosts(args.hosts)
            planned = plan(lock, hosts, candidates=parse_desktop_candidates(args.desktop_candidates, lock, hosts,
                                                                            dev=args.dev), dev=args.dev,
                           targets=parse_targets(args.targets, lock, dev=args.dev))
            if args.github_output:
                with open(args.github_output, "a", encoding="utf-8") as handle:
                    handle.write(github_output(planned))
            print(json.dumps(planned, indent=1))
            return 0
        if args.command == "release":
            assets = release_assets(lock, args.dist, args.tag, args.lock or LOCK_FILE)
            if args.notes:
                args.notes.write_text(release_notes(lock, *release_build_infos(lock, args.dist)), encoding="utf-8")
            if args.assets_list:
                args.assets_list.write_text("".join(f"{p.as_posix()}\n" for p in assets), encoding="utf-8")
            for path in assets:
                print(path.as_posix())
            return 0
        if args.command == "desktop-record":
            app = desktop_record(lock, args.target, args.build_out, args.dest, args.lock or LOCK_FILE,
                                 candidate=args.candidate)
            if args.summary:
                info = json.loads((args.dest / f"{app.name}.desktop-build-info.json").read_text(encoding="utf-8"))
                with open(args.summary, "a", encoding="utf-8") as handle:
                    handle.write(desktop_summary(info))
            print(app.as_posix())
            return 0
        if args.command == "unpack":
            print(unpack(args.archive, args.dest).as_posix())
            return 0
        if args.command == "docs":
            if args.write:
                rendered, problems = render_docs(lock)
                for rel, text in rendered.items():
                    if (REPO / rel).read_text(encoding="utf-8") != text:
                        (REPO / rel).write_text(text, encoding="utf-8", newline="\n")
                        print(f"wrote {rel}")
            else:
                problems = docs_problems(lock)
            for problem in problems:
                print(f"docs: {problem}")
            print("generated documents: OK" if not problems else f"generated documents: {len(problems)} problem(s)")
            return 1 if problems else 0
        if args.command == "notices":
            problems = []
            if args.write:
                rendered, problems = render_notices(lock)
                if rendered is not None and (REPO / NOTICES).read_text(encoding="utf-8") != rendered:
                    (REPO / NOTICES).write_text(rendered, encoding="utf-8", newline="\n")
                    print(f"wrote {NOTICES}")
            else:
                problems = notices_problems(lock)
            for problem in problems:
                print(f"notices: {problem}")
            print(f"{NOTICES}: OK" if not problems else f"{NOTICES}: {len(problems)} problem(s)")
            return 1 if problems else 0
        if args.command == "check-lock":
            problems = check_lock(lock, target=args.target, strict=args.strict, version=args.version)
            problems += development_problems(lock) if args.strict or args.version else []
            for problem in problems:
                print(f"lock: {problem}")
            print("versions.lock.json: OK" if not problems else f"versions.lock.json: {len(problems)} problem(s)")
            return 1 if problems else 0
        if args.command == "notes":
            infos = [json.loads(p.read_text(encoding="utf-8")) for p in args.build_info]
            print(release_notes(lock, infos))
            return 0
        if args.command == "lock-refresh":
            changes = {}
            if args.wheels:
                built_wheels = {name: path for name, path in (("os-optics", args.engine_wheel),
                                                              ("os-optics-kit", args.kit_wheel),
                                                              ("os-optics-lens", args.lens_wheel)) if path is not None}
                refresh_wheel_hashes(lock, built_wheels, write=args.write, only_target=args.only_target,
                                     only_backend=args.only_backend)
            if args.build_info:
                changes.update(lock_refresh(lock, json.loads(args.build_info.read_text(encoding="utf-8"))))
            if args.repo_files:
                changes.update(repo_file_refresh(lock))
                args.force = True
            for name, (pinned, computed) in changes.items():
                state = "same" if pinned == computed else "UNPINNED" if pinned is None else "DIFFERS"
                print(f"{name}: {state} (lock {pinned}, build {computed})")
                if args.write and pinned != computed and (pinned is None or args.force):
                    # a new official skill is a candidate: only the release commit marks it released (--mark-released);
                    # the candidate it replaces stays recognised (unreleased_history_sha256)
                    if name == "skill.history_sha256":
                        retire_skill_candidate(lock, pinned)
                    set_dotted(lock, name, computed)
            if args.mark_released:
                digest = lock["skill"].get("history_sha256")
                if not digest:
                    raise BuildError("skill.history_sha256 is not pinned: nothing to mark released")
                listed = digest in lock["skill"].get("released_history_sha256", [])
                print(f"skill.released_history_sha256: {'already lists' if listed else 'adds'} {digest}")
                if args.write:
                    add_released_skill(lock, digest)
            if args.write:
                # LF on every host (a Windows text-mode write would turn the whole lock into CRLF)
                LOCK_FILE.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                                     newline="\n")
            return 0
        if args.command in ("sources", "build"):
            target = getattr(args, "target", None) or host_target(lock)
            strict = not args.dev
            problems = check_lock(lock, target=target if args.command == "build" else None, strict=strict,
                                  runtime_wheels=args.command == "build")
            problems += development_problems(lock) if strict else []
            if problems:
                for problem in problems:
                    print(f"lock: {problem}", file=sys.stderr)
                raise BuildError("versions.lock.json does not match; nothing was built")
            args.cache.mkdir(parents=True, exist_ok=True)
            repos = {"os-optics": args.engine_repo, "os-optics-kit": args.kit_repo,
                     "os-optics-lens": args.lens_repo}
            if args.command == "sources":
                record = build_sources(lock, args.out, args.cache.resolve(), repos=repos,
                                       harness_repo=args.harness_repo, dev=args.dev)
                print(json.dumps(record, indent=1))
                return 0
            if target != host_target(lock):
                raise BuildError(f"build {target} natively: this host is {host_target(lock)} (node_modules and "
                                 "site-packages are per-platform and are never copied between platforms)")
            if target_specs(lock)[target]["os"] == "linux":
                floor = wheel_targets(lock)[target]["glibc"]
                libc = glibc_version()
                if libc is None or libc < floor:
                    raise BuildError(f"{target} builds need glibc {floor[0]}.{floor[1]} or newer (found {libc})")
                if libc > floor:
                    log(f"note: glibc {libc[0]}.{libc[1]} host; release builds run in manylinux_{floor[0]}_{floor[1]}")
            args.out.mkdir(parents=True, exist_ok=True)
            builder = BundleBuilder(lock, target, args.out.resolve(), args.cache.resolve(), dev=args.dev,
                                    version=lock["product"]["version"], archived=not args.no_archive)
            builder.build(args.sources.resolve() if args.sources else None, catalog_file=args.catalog_file,
                          no_catalog=args.no_catalog, repos=repos, harness_repo=args.harness_repo)
            return 0
    except BuildError as exc:
        print(f"oso_bundle: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
