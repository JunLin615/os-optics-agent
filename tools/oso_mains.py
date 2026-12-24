"""Development check: build this repository's distribution from the current ``main`` of the engine, Kit, Lens and Harness.

    python tools/oso_mains.py --work DIR [--engine-repo URL|PATH] [--kit-repo URL|PATH] [--lens-repo URL|PATH]
                              [--harness-repo URL|PATH] [--engine-commit SHA] [--kit-commit SHA] [--lens-commit SHA]
                              [--harness-commit SHA] [--sources FILE] [--all-platforms] [--cache DIR]
                              [--catalog-file FILE | --no-catalog] [--skip smoke|tests]... [--test-workers N]

versions.lock.json pins what a release ships. This check asks another question: do the four source repositories, as they
are on ``main`` now, still build, install and run together with this repository? It never writes to this repository.
It copies the tracked files (local edits included) into ``DIR/agent``, points the copy's lock at the commits under test
and runs the copy's own tools:

  resolve   ``main`` of each repository the lock names, read from there (git ls-remote); ``--*-commit`` names another
            commit. ``--*-repo`` only names a clone to take the commit from, so a stale local ``main`` is never used.
            ``--sources`` takes the four commits of a selection made earlier (tools/oso_sources.py, or another
            mains-report.json) instead of resolving anything
  lock      builds.<name> of the engine, Kit and Lens and harness.commit; the pins that follow from them are cleared,
            built with ``sources --dev`` and pinned again, this host's wheel table included (lock-refresh --wheels:
            a third-party requirement that the pinned constraints no longer meet fails here; ``--all-platforms``
            resolves every target). The versions the four state are release metadata: a range that leaves the engine
            under test out (the lock's engine_range, the Kit's own requirement) is moved in the copy and reported
            under ``release_ranges``, not a failure
  build     ``build --dev`` for this host: every wheel, the plugin and the composition are checked against the copy's lock
  origins   the packages the bundle's Python imports lie inside the bundle, hold exactly the files of the wheels
            built from the commits, and their source files are the commits' own (only the version line may differ)
  smoke     tools/oso_smoke.py on a copy of the bundle folder (no archive is packed: that takes minutes and depends on
            nothing under test here; the distribution workflow packs and smoke-tests the archives)
  tests     this repository's tests on the bundle's wheels and Python version (a fresh copy, as in CI: the bundle's own
            sets defaults that the tests compare with). On Linux and macOS the tests that need a real Kit, Harness
            plugin or bundle (OSO_TEST_*) get those under test; they do not run on Windows yet

The smoke test and the tests run at the same time. ``DIR/mains-report.json`` records the commits, this repository's
commit and local edits, every step with its time, and the result; ``DIR/logs`` holds the output. A version string never
decides anything: the mains usually still carry the version of the last release, so every wheel gets the local version
``+git.<commit>``. The copy's lock, its bundle (named ``-dev-``) and its pins are evidence of a development check and
no input of a release. Runtime, Node.js or third-party pins the mains no longer accept are reported, not changed: move
those in this repository.

Needs git, network access (PyPI, npm, the Node.js and Python archives, the catalog) and a host the lock can build on.
Standard library only. Exit status 0 when every step passed.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_bundle  # noqa: E402

REPO = oso_bundle.REPO
LENS_REPO = "https://github.com/JunLin615/os-optics-lens.git"
#: Where each package states its version, and its import package inside its repository.
VERSION_FILES = {"os-optics": "src/os_optics/_version.py", "os-optics-kit": "tools/os_optics_kit/_version.py",
                 "os-optics-lens": "src/os_optics_lens/__init__.py"}
COMPONENTS = ("os-optics", "os-optics-kit", "os-optics-lens", "os-optics-harness")
OPTION = {"os-optics": "engine", "os-optics-kit": "kit", "os-optics-lens": "lens", "os-optics-harness": "harness"}
REPORT_SCHEMA = "os-optics-agent.mains-check"
STEPS = ("smoke", "tests")


class CheckError(Exception):
    """The check cannot go on; the message says which step stopped it."""


# ------------------------------------------------------------------------------------------------- the copy's lock

def repositories(lock: dict) -> dict[str, str]:
    """The repository of each component: the lock's, and the Lens repository when the lock ships its published wheel."""
    built = oso_bundle.git_builds(lock)
    urls = {name: f"https://github.com/JunLin615/{name}.git" for name in ("os-optics", "os-optics-kit")}
    urls["os-optics-lens"] = LENS_REPO
    urls |= {name: entry["repo"] for name, entry in built.items() if entry.get("repo")}
    return urls | {"os-optics-harness": lock["harness"]["repo"]}


def stated_version(text: str, where: str) -> str:
    found = re.findall(r'(?m)^__version__ = "([^"]+)"', text)
    if len(found) != 1:
        raise CheckError(f"{where} does not state one __version__")
    return found[0]


def mains_lock(lock: dict, commits: dict[str, str], versions: dict[str, str], plugin: dict[str, str]) -> dict:
    """``lock`` with the engine, Kit and Lens built from ``commits`` (versions: {package: its version there}) and the
    Harness at its commit (plugin: name and version of its workbench plugin). Every pin the change invalidates is null.
    engine_range moves only when it leaves the engine under test out; everything else, the runtime and the constraints
    included, stays the lock's."""
    lock = json.loads(json.dumps(lock))
    builds = lock.setdefault("builds", {})
    urls = repositories(lock)
    for name, version in versions.items():
        commit = commits[name]
        local = oso_bundle.git_local_version(version, commit)
        lock["wheels"][name] = version
        builds[name] = (builds.get(name) or {}) | {
            "source": "git", "repo": urls[name], "commit": commit, "note": "development check (tools/oso_mains.py)",
            "version": local, "version_file": VERSION_FILES[name],
            "wheel": f"{oso_bundle.wheel_file_prefix(name, local)}py3-none-any.whl", "sha256": None,
            "build_constraints": "packaging/build-constraints.txt", "build_constraints_sha256": None}
    engine = builds["os-optics"]["version"]
    for name in set(versions) - {"os-optics"}:
        builds[name]["first_party"] = {"os-optics": engine}  # a range that leaves this engine out follows it
    major, minor = map(int, re.match(r"(\d+)\.(\d+)", engine).groups())
    low, high = [tuple(map(int, pair)) for pair in re.findall(r"(\d+)\.(\d+)", lock["engine_range"])]
    if not low <= (major, minor) < high:
        lock["engine_range"] = f"os-optics>={major}.{minor},<{major}.{minor + 1}"
    harness = lock["harness"]
    stem = plugin["name"].lstrip("@").replace("/", "-")
    harness |= {"commit": commits["os-optics-harness"], "plugin_sha256": None, "templates_sha256": None}
    harness["plugin"] |= {"npm": plugin["name"], "version": plugin["version"],
                          "tarball": f"{stem}-{plugin['version']}.tgz"}
    oso_bundle.retire_skill_candidate(lock, lock["skill"].get("history_sha256"))
    lock["skill"]["history_sha256"] = None
    return lock


def without_pins(text: str, names) -> str:
    """A constraints file without the pins of ``names``."""
    return "".join(line for line in text.splitlines(keepends=True)
                   if oso_bundle.canonical_name(line.split("==")[0].strip()) not in names or "==" not in line)


def with_versions(text: str, versions: dict[str, str]) -> str:
    """A requirements file whose ``name==version`` lines carry ``versions``."""
    for name, version in versions.items():
        text = re.sub(rf"(?m)^({re.escape(name)}\s*==\s*)[^\s;#]+", rf"\g<1>{version}", text)
    return text


# ------------------------------------------------------------------------------------------------- steps

def git(*args, cwd: Path | None = None, text: bool = True, env: dict | None = None):
    proc = subprocess.run(["git", *map(str, args)], cwd=cwd, capture_output=True, text=text,
                          encoding="utf-8" if text else None, env=env and {**os.environ, **env})
    if proc.returncode:
        raise CheckError(f"git {' '.join(map(str, args[:4]))} failed: {str(proc.stderr)[-500:].strip()}")
    return proc.stdout


def live_main(url: str) -> str:
    line = git("ls-remote", url, "refs/heads/main").split()
    if not line or not oso_bundle.HEX40.fullmatch(line[0]):
        raise CheckError(f"{url} has no branch main")
    return line[0]


def read_commits(path: Path) -> dict[str, dict]:
    """``commits`` of a selection (tools/oso_sources.py) or a report of this check: {component: {"commit", ...}}. A bare
    commit is accepted as an entry."""
    try:
        commits = json.loads(path.read_text(encoding="utf-8"))["commits"]
        entries = {name: {"commit": entry} if isinstance(entry, str) else dict(entry) for name, entry in commits.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CheckError(f"{path} holds no selection of commits ({type(exc).__name__}: {exc})") from None
    for name, entry in entries.items():
        if not oso_bundle.HEX40.fullmatch(str(entry.get("commit"))):
            raise CheckError(f"{path}: {name} names no full 40-digit commit")
    return entries


def copy_repository(dest: Path) -> dict:
    """This repository at HEAD with its local edits, as a clone of its own (a build reads its commit and date)."""
    head = git("rev-parse", "HEAD", cwd=REPO).strip()
    git("clone", "-q", "--no-checkout", REPO, dest)
    git("-c", "advice.detachedHead=false", "checkout", "-q", head, cwd=dest)
    status = git("status", "--porcelain", "-z", "--untracked-files=all", "--no-renames", cwd=REPO)
    edited = sorted(entry[3:] for entry in status.split("\0") if entry)
    for rel in edited:
        source, target = REPO / rel, dest / rel
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        else:
            target.unlink(missing_ok=True)
    return {"commit": head, "local_edits": edited}


def installed_files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def without_version(data: bytes) -> bytes:
    return re.sub(rb'(?m)^__version__ = "[^"\r\n]*"', b'__version__ = ""', data, count=1)


def package_problems(name: str, installed: dict[str, bytes], wheel: dict[str, bytes], blobs: dict[str, str],
                     stated: bytes) -> list[str]:
    """How ``installed`` ({file: bytes}) differs from the ``wheel`` built from the commit (every file: a package also
    holds files generated or mapped by its build, such as the Lens index) and from the commit's own files in the
    package folder (``blobs``: {file: git blob id}). Only the version line of the version file, which the commit
    holds as ``stated``, may differ from the commit."""
    version_file = VERSION_FILES[name].rsplit("/", 1)[1]

    def differs(rel: str) -> bool:
        data = installed[rel]
        if rel == version_file:
            return without_version(data) != without_version(stated)
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != blobs[rel]  # git's object id

    both, sourced = set(installed) & set(wheel), set(installed) & set(blobs)
    found = {
        "are not in the wheel built from the commit": set(installed) - set(wheel),
        "of the wheel built from the commit are missing": set(wheel) - set(installed),
        "differ from the wheel built from the commit": {rel for rel in both if installed[rel] != wheel[rel]},
        "of the commit are missing": set(blobs) - set(installed),
        "differ from the commit": {rel for rel in sourced if differs(rel)},
    }
    problems = [f"{name}: {len(rels)} files {what}: {', '.join(sorted(rels)[:5])}" for what, rels in found.items() if rels]
    return problems + ([] if sourced else [f"{name}: no installed file could be compared with the commit"])


def package_origins(python: Path, built: dict[str, dict], stage: Path, mirrors: dict[str, Path],
                    wheels: Path) -> tuple[dict, list[str]]:
    """Where the bundle's Python imports each built package from, every file of it compared with the wheel that
    ``sources`` built (``wheels``) and with the commit under test (package_problems)."""
    code = ("import importlib,json,sys\n"
            "print(json.dumps({n: importlib.import_module(n).__file__ for n in sys.argv[1:]}))")
    modules = {name: oso_bundle.TOOLS[name] for name in built}
    out = subprocess.run([str(python), "-s", "-P", "-B", "-c", code, *modules.values()], capture_output=True, text=True,
                         env=oso_bundle.clean_env())
    if out.returncode:
        return {}, [f"the bundle cannot import its packages: {out.stderr[-500:].strip()}"]
    files, record, problems = json.loads(out.stdout.strip().splitlines()[-1]), {}, []
    for name, module in modules.items():
        entry, folder = built[name], Path(files[module]).resolve().parent
        if not folder.is_relative_to(stage.resolve()):
            problems.append(f"{name} is imported from {folder}, not from the bundle")
            continue
        top = VERSION_FILES[name].rsplit("/", 1)[0] + "/"
        blobs = {}
        for line in filter(None, git("-C", mirrors[name], "ls-tree", "-r", "-z", entry["commit"], top).split("\0")):
            meta, path = line.split("\t", 1)
            blobs[path[len(top):]] = meta.split()[2]
        stated = git("-C", mirrors[name], "show", f"{entry['commit']}:{VERSION_FILES[name]}", text=False)
        with zipfile.ZipFile(wheels / entry["wheel"]) as archive:
            wheel = {info.filename[len(module) + 1:]: archive.read(info) for info in archive.infolist()
                     if info.filename.startswith(f"{module}/") and not info.is_dir()}
        installed = installed_files(folder)
        problems += package_problems(name, installed, wheel, blobs, stated)
        record[name] = {"commit": entry["commit"], "version": entry["version"],
                        "imported_from": folder.relative_to(stage.resolve()).as_posix(), "files": len(installed),
                        "files_of_the_commit": len(set(blobs) & set(installed))}
    return record, problems


class Check:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.work = args.work.resolve()
        self.agent, self.logs = self.work / "agent", self.work / "logs"
        self.cache = (args.cache or self.work / "cache").resolve()
        self.lock_file = self.agent / "versions.lock.json"
        named = {name: getattr(args, f"{OPTION[name]}_repo") for name in COMPONENTS}
        self.repos = {name: str(Path(repo).resolve()) if repo and Path(repo).is_dir() else repo
                      for name, repo in named.items()}
        self.lock = threading.RLock()  # the smoke test and the tests report from two threads
        self.report: dict = {"schema": REPORT_SCHEMA, "schema_version": 1, "result": "INCOMPLETE", "steps": []}
        self.mirrors: dict[str, Path] = {}

    # -- plumbing

    def write_report(self) -> None:
        with self.lock:
            text = json.dumps(self.report, indent=1, ensure_ascii=False) + "\n"
            (self.work / "mains-report.json").write_text(text, encoding="utf-8", newline="\n")

    def note(self, name: str, ok: bool, started: float, **extra) -> None:
        with self.lock:
            self.report["steps"].append({"step": name, "ok": ok, "seconds": round(time.monotonic() - started, 1),
                                         **extra})
        print(f"{'ok  ' if ok else 'FAIL'} {name} ({time.monotonic() - started:.0f} s)"
              f"{': ' + str(extra['detail'])[:1500] if extra.get('detail') and not ok else ''}", flush=True)
        self.write_report()

    def run(self, name: str, argv: list, *, env: dict | None = None, required: bool = True) -> bool:
        """One command of the check; its output goes to logs/<name>.log. A failed ``required`` one ends the check."""
        started, log = time.monotonic(), self.logs / f"{name}.log"
        with open(log, "w", encoding="utf-8") as handle:
            code = subprocess.run([str(a) for a in argv], cwd=self.agent, env=env, stdin=subprocess.DEVNULL,
                                  stdout=handle, stderr=subprocess.STDOUT).returncode
        tail = log.read_text(encoding="utf-8", errors="replace")[-1200:].strip()
        self.note(name, code == 0, started, exit=code, log=f"logs/{log.name}", **({"detail": tail} if code else {}))
        if code and required:
            raise CheckError(f"{name} failed (exit {code}); see {log}")
        return code == 0

    def tool(self, name: str, *args) -> bool:
        return self.run(name, [sys.executable, "-B", self.agent / "tools" / "oso_bundle.py", *args])

    def edit_lock(self, change) -> dict:
        lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
        lock = change(lock) or lock
        self.lock_file.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return lock

    # -- steps

    def resolve(self, lock: dict) -> dict[str, str]:
        started, urls, commits = time.monotonic(), repositories(lock), {}
        selected = read_commits(self.args.sources) if self.args.sources else {}
        for name in COMPONENTS if self.args.sources else ():
            entry = selected.get(name)
            if entry is None:
                raise CheckError(f"{self.args.sources} selects no commit of {name}")
            if entry.get("local_edits"):
                raise CheckError(f"{name} was selected with local edits; this check compares a bundle with commits: "
                                 "commit them, or use tools/oso_sources.py build")
            self.repos[name] = self.repos[name] or entry.get("path")
        for name in COMPONENTS:
            named = selected[name]["commit"] if self.args.sources else getattr(self.args, f"{OPTION[name]}_commit")
            if named and not oso_bundle.HEX40.fullmatch(named):
                raise CheckError(f"--{OPTION[name]}-commit needs the full 40-digit commit, not {named!r}")
            commits[name] = named or live_main(urls[name])
            self.mirrors[name] = oso_bundle.git_fetch(self.repos[name] or urls[name], commits[name], self.cache)
        self.report["commits"] = {name: {"repo": urls[name], "commit": commit,
                                         "from": "--sources" if self.args.sources else
                                         "--commit" if getattr(self.args, f"{OPTION[name]}_commit") else "main",
                                         **{k: v for k, v in selected.get(name, {}).items() if k == "path" and v}}
                                  for name, commit in commits.items()}
        self.note("resolve", True, started)
        for name, commit in commits.items():
            print(f"     {name} {commit}")
        return commits

    def show(self, name: str, commit: str, path: str) -> str:
        return git("-C", self.mirrors[name], "show", f"{commit}:{path}")

    def prepare(self) -> None:
        started = time.monotonic()
        self.report["agent"] = copy_repository(self.agent)
        lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
        self.note("copy", True, started)
        commits = self.resolve(lock)
        versions = {name: stated_version(self.show(name, commits[name], path), f"{name} {path}")
                    for name, path in VERSION_FILES.items()}
        package = f"{lock['harness']['plugin']['package_dir']}/package.json"
        plugin = json.loads(self.show("os-optics-harness", commits["os-optics-harness"], package))
        stated = lock["engine_range"]
        lock = self.edit_lock(lambda doc: mains_lock(doc, commits, versions, plugin))
        if lock["engine_range"] != stated:
            self.report["release_ranges"] = {"engine_range": {"declared": stated, "built": lock["engine_range"]}}
        constraints = self.agent / lock["wheels"]["constraints"]
        constraints.write_text(without_pins(constraints.read_text(encoding="utf-8"), set(versions)), encoding="utf-8",
                               newline="\n")
        requirements = self.agent / "workspace" / "requirements.txt"
        requirements.write_text(with_versions(requirements.read_text(encoding="utf-8"), versions), encoding="utf-8",
                                newline="\n")
        self.tool("repin-files", "lock-refresh", "--repo-files", "--write")
        self.tool("notices", "notices", "--write")

    def build(self) -> Path:
        sources, dist = self.work / "sources", self.work / "dist"
        repos = [arg for name in COMPONENTS if self.repos[name]
                 for arg in (f"--{OPTION[name]}-repo", str(self.repos[name]))]
        # a lock whose packages are all published hashes no build backend
        self.tool("repin-backend", "lock-refresh", "--wheels", "--only-backend", "--write")
        self.tool("sources", "sources", "--dev", "--out", sources, "--cache", self.cache, *repos)
        record = json.loads((sources / "sources.json").read_text(encoding="utf-8"))

        def pin(lock: dict) -> None:
            for name, entry in record["builds"].items():
                lock["builds"][name]["sha256"] = entry["sha256"]
                if entry.get("requirements"):
                    self.report.setdefault("release_ranges", {})[name] = entry["requirements"]
            lock["harness"] |= {key: record["harness"][key] for key in ("plugin_sha256", "templates_sha256")}

        lock = self.edit_lock(pin)
        wheels = [arg for name, entry in oso_bundle.git_builds(lock).items()
                  for arg in (oso_bundle.GIT_WHEEL_OPTIONS[name], sources / "wheels" / entry["wheel"])]
        host = oso_bundle.host_target(lock)
        only = [] if self.args.all_platforms else ["--only-target", host]
        self.report["wheel_table"] = "every platform" if self.args.all_platforms else host
        self.tool("repin-wheels", "lock-refresh", "--wheels", *wheels, *only, "--write")
        catalog = ["--no-catalog"] if self.args.no_catalog else \
            ["--catalog-file", self.args.catalog_file.resolve()] if self.args.catalog_file else []
        self.tool("build", "build", "--dev", "--no-archive", "--sources", sources, "--out", dist, "--cache", self.cache,
                  *catalog)
        self.tool("repin-build", "lock-refresh", "--build-info", next(dist.glob("*.build-info.json")), "--write")
        self.tool("check-lock", "check-lock", *([] if self.args.all_platforms else ["--target", host]))
        info = json.loads(next(dist.glob("*.build-info.json")).read_text(encoding="utf-8"))
        stage = dist / info["name"]
        self.report["bundle"] = {"name": info["name"], "sha256sums": oso_bundle.sha256_file(stage / "SHA256SUMS"),
                                 "target": info["target"], "sources": info["sources"],
                                 "max_relative_path": info["computed"]["max_relative_path"]}
        return stage

    def origins(self, stage: Path) -> None:
        started = time.monotonic()
        lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
        python = oso_bundle.Runtimes(lock, oso_bundle.host_target(lock), stage / "runtime", self.cache).python
        self.report["origins"], problems = package_origins(python, oso_bundle.git_builds(lock), stage, self.mirrors,
                                                          self.work / "sources" / "wheels")
        self.note("origins", not problems, started, **({"detail": problems} if problems else {}))

    def smoke(self, stage: Path) -> None:
        folder = self.work / "smoke"
        folder.mkdir()
        env = dict(os.environ, TMPDIR=str(folder), TEMP=str(folder), TMP=str(folder))
        skip = ["--skip", "catalog"] if self.args.no_catalog else []
        self.run("smoke", [sys.executable, "-B", self.agent / "tools" / "oso_smoke.py", "--bundle", stage, "--work",
                           folder, "--report", self.work / "smoke.json", *skip], env=env, required=False)
        if (self.work / "smoke.json").is_file():
            results = json.loads((self.work / "smoke.json").read_text(encoding="utf-8"))["results"]
            with self.lock:
                self.report["smoke"] = {r["check"]: r["status"] for r in results}

    def component(self, name: str) -> Path:
        """The files of a component's commit under test."""
        dest = self.work / "components" / name
        oso_bundle.git_export(str(self.repos[name] or self.report["commits"][name]["repo"]),
                              self.report["commits"][name]["commit"], dest, self.cache)
        return dest

    def real_components(self, lock: dict, stage: Path, venv: Path, env: dict) -> dict:
        """The environment of the tests that need a real Kit, Harness plugin or bundle. The bundle is a copy of its own
        (hard links): what a test starts there may write bytecode, and the smoke test copies ``stage`` meanwhile."""
        payload = self.work / "test-payload"
        shutil.copytree(stage, payload, symlinks=True, copy_function=os.link)
        node = oso_bundle.Runtimes(lock, oso_bundle.host_target(lock), payload / "runtime", self.cache).node
        plugin = self.component("os-optics-harness") / lock["harness"]["plugin"]["package_dir"]
        return {"OSO_TEST_HARNESS_PLUGIN": str(plugin), "OSO_TEST_KIT_VENV": str(venv), "OSO_TEST_PAYLOAD": str(payload),
                "OSO_TEST_KIT_SRC": str(self.component("os-optics-kit") / "tools"),
                "PATH": os.pathsep.join(filter(None, (str(node.parent), env.get("PATH"))))}

    def tests(self, stage: Path) -> None:
        venv, wheels = self.work / "venv", self.work / "sources" / "wheels"
        env = oso_bundle.clean_env() | {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        lock = json.loads(self.lock_file.read_text(encoding="utf-8"))
        runtimes = oso_bundle.Runtimes(lock, oso_bundle.host_target(lock), self.work / "test-runtime", self.cache)
        runtimes.install()
        if sys.platform != "win32":  # these tests use POSIX paths and symbolic links
            env |= self.real_components(lock, stage, venv, env)
        python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        workers = ["-n", str(self.args.test_workers), "--dist", "loadfile"] if self.args.test_workers > 1 else []
        steps = (
            ("tests-venv", [runtimes.python, "-I", "-m", "venv", venv]),
            ("tests-install", [python, "-m", "pip", "install", "-q", "-c", "packaging/constraints.txt", "-r",
                               "workspace/requirements.txt", *sorted(wheels.glob("*.whl")), "pytest", "jsonschema",
                               *(["pytest-xdist"] if workers else [])]),
            ("tests-packages", [python, "-c", "import sys; sys.path.insert(0, 'tools'); import oso_bundle; "
                                              f"sys.exit(oso_bundle.check_tested_packages({str(wheels)!r}))"]),
            ("tests", [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", *workers]))
        if all(self.run(name, argv, env=env, required=False) for name, argv in steps):
            lines = (self.logs / "tests.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
            with self.lock:
                self.report["tests"] = lines[-1] if lines else ""

    def __call__(self) -> bool:
        try:
            self.prepare()
            stage = self.build()
            self.origins(stage)
            jobs = [job for job in STEPS if job not in self.args.skip]
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                running = [pool.submit(self.smoke, stage) if job == "smoke" else pool.submit(self.tests, stage)
                           for job in jobs]
                for job in running:
                    job.result()
        except (CheckError, oso_bundle.BuildError) as exc:
            self.report["error"] = str(exc)
            print(f"oso_mains: {exc}", file=sys.stderr)
        except Exception as exc:  # the report says FAIL whatever went wrong
            self.report["error"] = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        ok = "error" not in self.report and all(step["ok"] for step in self.report["steps"])
        self.report["skipped"] = sorted(set(self.args.skip))
        self.report["result"] = "PASS" if ok else "FAIL"
        self.write_report()
        return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oso_mains", description=__doc__.split("\n")[0])
    parser.add_argument("--work", type=Path, required=True, help="a new or empty folder outside this repository")
    parser.add_argument("--cache", type=Path, help="downloads, npm cache and git mirrors (default: DIR/cache)")
    for name in COMPONENTS:
        parser.add_argument(f"--{OPTION[name]}-repo", help=f"a clone of {name} to take the commit from")
        parser.add_argument(f"--{OPTION[name]}-commit", help="test this commit instead of main")
    parser.add_argument("--sources", type=Path, metavar="FILE",
                        help="the commits of a selection (tools/oso_sources.py select) or of an earlier mains-report.json")
    parser.add_argument("--all-platforms", action="store_true",
                        help="resolve the Python wheels of every platform, not only of this host")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--catalog-file", type=Path, help="import the pinned catalog release from this file")
    group.add_argument("--no-catalog", action="store_true", help="build without the pre-synced catalog")
    parser.add_argument("--skip", action="append", default=[], choices=STEPS)
    parser.add_argument("--test-workers", type=int, default=4, help="parallel test processes (default 4; 1: none)")
    args = parser.parse_args(argv)
    if args.sources and any(getattr(args, f"{OPTION[name]}_commit") for name in COMPONENTS):
        parser.error("--sources already names every commit")
    work = args.work.resolve()
    if work.is_relative_to(REPO) or (work.exists() and (not work.is_dir() or any(work.iterdir()))):
        parser.error(f"--work needs a new or empty folder outside {REPO}: {work}")
    check = Check(args)
    for folder in (check.logs, check.cache):
        folder.mkdir(parents=True, exist_ok=True)
    ok = check()
    skipped = f" (skipped: {', '.join(check.report['skipped'])})" if check.report["skipped"] else ""
    print(f"{check.report['result']}{skipped}: {check.work / 'mains-report.json'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
