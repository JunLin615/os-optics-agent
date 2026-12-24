"""Select sibling sources once and hand the same commits to a build, a check, a manifest preview or an inspection note.

    python tools/oso_sources.py select --out FILE [NAME=main|SHA|CHECKOUT]...
    python tools/oso_sources.py export --sources FILE --dest DIR [NAME]...
    python tools/oso_sources.py build --sources FILE --out DIR [--python PYTHON] [--version NAME=VERSION]... [NAME]...
    python tools/oso_sources.py env --sources DIR/build.json --venv DIR [--python PYTHON] [--unconstrained]
    python tools/oso_sources.py preview --sources FILE --out FILE [--version V] [--target T]... [--build-info FILE]...
                                        [--artifact FILE]... [--host-inputs FILE] [--limitation TEXT]...
    python tools/oso_sources.py note --sources FILE --out FILE --basis ran|reported --scenario TEXT [--conditions TEXT]
                                     [--outcome TEXT] [--evidence PATH|URL]... [--limitation TEXT]... [--prior NOTE]...

For ordinary development: nothing here reads or needs a release pin of this family, and nothing is written into this
repository. NAME is engine, kit, lens, lc, harness, agent, arena or gym (or the repository's name).

  select   resolves each source once: ``main`` (as its repository has it now), a commit, or a local checkout with its
           local edits. Without arguments: the live main of the engine, Kit, Lens and Harness. The file holds
           ``commits`` and ``agent`` (this repository as it is) in the form of mains-report.json; every later step,
           and ``oso_mains.py --sources``, reads the commits from it, so ``main`` is never resolved twice in one run
  export   the files of the selected sources in new folders, to read or probe without touching a checkout
  build    a wheel of each selected Python package, on any host and without release pins. The version is the
           source's with ``+git.<commit>`` (``.d<tree>`` added for local edits), or the one ``--version`` names. A range
           in a package (Kit, LC) that leaves the selected engine out follows that engine in the wheel; the record
           says so. ``DIR/build.json`` is the selection with ``builds`` added: file, version, SHA-256
  env      a new virtual environment with exactly those wheels; pip resolves their dependencies normally, and the
           constraints of this repository choose the third-party versions unless ``--unconstrained``
  preview  what a release manifest would say of these inputs. Its schema is not the release manifest's and it names no
           URL, tag or version that nobody chose; ``release`` in tools/oso_bundle.py writes the real one
  note     a small record of one inspection: the revisions, what was done and seen, where the evidence is. With a
           mains-report.json as FILE its steps and result are taken over. ``--prior`` cites an earlier note with the
           revisions that moved since, apart from what this one ran

Needs git and a Python with venv and pip (``--python``, default: this one); ``build`` and ``env`` need PyPI for the build
backend and the dependencies. Exit status: 0 done, 2 refused or failed (the message names the component).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oso_bundle  # noqa: E402
import oso_mains  # noqa: E402
from oso_mains import CheckError, git  # noqa: E402

SCHEMA = "os-optics-agent.source-set"
PREVIEW_SCHEMA = "os-optics.release-manifest-preview"
NOTE_SCHEMA = "os-optics-agent.inspection-note"
ENGINE, HARNESS, AGENT = "os-optics", "os-optics-harness", "os-optics-agent"
#: Where each Python package states its version, and what it is imported as.
VERSION_FILES = oso_mains.VERSION_FILES | {"os-optics-lc": "src/os_optics_lc/_version.py"}
MODULES = oso_bundle.TOOLS | {"os-optics-lc": "os_optics_lc"}
SHORT = {short: name for name, short in oso_mains.OPTION.items()} | {
    short: f"os-optics-{short}" for short in ("lc", "agent", "arena", "gym")}
#: Fields of a release manifest that only a publication can fill.
UNPUBLISHED = ("release_name", "tag", "release_url", "artifacts[].url", "checksums")


def component(name: str) -> str:
    if name in SHORT or name in SHORT.values():
        return SHORT.get(name, name)
    raise CheckError(f"unknown component {name!r}; one of {', '.join(SHORT)}")


def repository(name: str) -> str:
    urls = oso_mains.repositories(oso_bundle.load_lock())
    return urls.get(name) or f"https://github.com/JunLin615/{name}.git"


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_json(path: Path, document: dict) -> None:
    path = path.resolve()
    if path.is_relative_to(oso_bundle.REPO):
        raise CheckError(f"{path} lies in this repository; these files are private to a run")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(path)


def new_folder(path: Path) -> Path:
    path = path.resolve()
    if path.is_relative_to(oso_bundle.REPO) or (path.exists() and (not path.is_dir() or any(path.iterdir()))):
        raise CheckError(f"needs a new or empty folder outside this repository: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


# ------------------------------------------------------------------------------------------------- the selection

def staged_checkout(checkout: Path, dest: Path) -> dict:
    """What git gives for ``checkout`` as it is now: ``commit`` (HEAD), ``tree`` (staged, changed and new files; ignored
    ones only when staged), ``local_edits`` (the files in which the two differ) and ``staged``, a commit of exactly that
    tree in the new repository ``dest`` (HEAD when nothing differs).

    git runs in the checkout, with a copy of its index and an object folder of its own: the checkout's settings and
    attributes decide about line endings, file modes and links, as in a commit made there, and it is only read."""
    commit = git("rev-parse", "HEAD", cwd=checkout).strip()
    index, objects = (git("rev-parse", "--path-format=absolute", "--git-path", name, cwd=checkout).rstrip("\r\n")
                      for name in ("index", "objects"))
    git("init", "-q", "--bare", dest)
    (dest / "objects" / "info" / "alternates").write_text(objects + "\n", encoding="utf-8", newline="\n")
    if Path(index).is_file():
        shutil.copy2(index, dest / "index")  # with its time: git compares it to find an edit made right after a commit
    env = {"GIT_INDEX_FILE": str(dest / "index"), "GIT_OBJECT_DIRECTORY": str(dest / "objects")}
    git("-c", "core.safecrlf=false", "add", "--all", cwd=checkout, env=env)  # safecrlf only warns or fails
    tree = git("write-tree", cwd=checkout, env=env).strip()
    changed = git("diff-tree", "-r", "-z", "--no-renames", "--name-only", "HEAD", tree, cwd=checkout, env=env)
    edits = sorted(name for name in changed.split("\0") if name)
    staged = git("-c", "user.name=staged", "-c", "user.email=staged@example.invalid", "-c", "commit.gpgsign=false",
                 "commit-tree", tree, "-m", "local edits", cwd=checkout, env=env).strip() if edits else commit
    return {"commit": commit, "local_edits": edits, "staged": staged, "tree": tree}


def select_one(name: str, where: str) -> dict:
    repo = repository(name)
    if where == "main":
        return {"repo": repo, "commit": oso_mains.live_main(repo), "from": "main"}
    if oso_bundle.HEX40.fullmatch(where):
        return {"repo": repo, "commit": where, "from": "commit"}
    checkout = Path(where).expanduser().resolve()
    if not (checkout / ".git").exists():
        raise CheckError(f"{name}: {where!r} is neither main, a full 40-digit commit nor a git checkout")
    with tempfile.TemporaryDirectory(prefix="oso-select-") as tmp:
        record = staged_checkout(checkout, Path(tmp) / "clone")
    edits = {"local_edits": record["local_edits"]} if record["local_edits"] else {}
    return {"repo": repo, "commit": record["commit"], "from": "checkout", "path": str(checkout),
            "tree": record["tree"], **edits}


def select(choices: list[str]) -> dict:
    wanted = {name: "main" for name in oso_mains.COMPONENTS} if not choices else {}
    for choice in choices:
        name, separator, where = choice.partition("=")
        if component(name) in wanted:
            raise CheckError(f"{name} is selected twice")
        wanted[component(name)] = where if separator else "main"
    return {"schema": SCHEMA, "schema_version": 1, "created_at": now(),
            "agent": select_one(AGENT, str(oso_bundle.REPO)),
            "commits": {name: select_one(name, where) for name, where in wanted.items()}}


def read_selection(path: Path) -> dict:
    """``commits`` of a selection or a mains-report.json, checked; ``builds``, every wheel holding the recorded file;
    ``agent``, this repository when the file was written; ``report``, the result of a mains-report.json."""
    document = {"commits": {name: {"repo": repository(name), **entry}
                            for name, entry in oso_mains.read_commits(path).items()}}
    text = json.loads(path.read_text(encoding="utf-8"))
    document["agent"] = {"repo": repository(AGENT), **text["agent"]} if (text.get("agent") or {}).get("commit") else None
    document["builds"] = text.get("builds") or {}
    for name, entry in document["builds"].items():
        wheel = Path(entry.get("path") or path.parent / entry["wheel"])
        if not wheel.is_file() or oso_bundle.sha256_file(wheel) != entry["sha256"]:
            raise CheckError(f"{name}: {wheel} is missing or not the wheel {path.name} records")
        document["builds"][name] = entry | {"path": str(wheel.resolve())}
        if document["commits"].get(name, {}).get("commit") != entry["commit"]:
            raise CheckError(f"{path}: the wheel of {name} is of another commit than the selection names")
    document["report"] = {key: text[key] for key in ("schema", "result", "steps") if key in text}
    return document


def revisions(document: dict) -> dict[str, dict]:
    """The selected sources and this repository."""
    return ({AGENT: document["agent"]} if document["agent"] else {}) | document["commits"]


def entry_of(document: dict, name: str) -> dict:
    if name not in document["commits"]:
        raise CheckError(f"the selection names no commit of {name}")
    return document["commits"][name]


def source_of(name: str, entry: dict, work: Path) -> tuple[str, str]:
    """(repository to fetch from, commit) with exactly the selected contents; a checkout with local edits must still
    hold what was selected."""
    if not entry.get("local_edits"):
        return entry.get("path") or entry["repo"], entry["commit"]
    if not Path(entry.get("path") or "").is_dir():
        raise CheckError(f"{name} was selected with local edits, and its checkout is not here")
    clone = work / f"staged-{name}"
    record = staged_checkout(Path(entry["path"]), clone)
    if (record["commit"], record["tree"]) != (entry["commit"], entry.get("tree")):
        raise CheckError(f"{name}: {entry['path']} changed since it was selected; select again")
    return str(clone), record["staged"]


# ------------------------------------------------------------------------------------------------- wheels

def development_version(stated: str, entry: dict) -> str:
    local = oso_bundle.git_local_version(stated, entry["commit"])
    return f"{local}.d{entry['tree'][:7]}" if entry.get("local_edits") else local


def named_versions(pairs: list[str]) -> dict[str, str]:
    """--version NAME=VERSION, each in its normal form (the wheel's file name carries that form)."""
    version = oso_bundle._packaging_modules()[3]
    named = {}
    for pair in pairs:
        name, _, text = pair.partition("=")
        try:
            normal = str(version.Version(text))
        except version.InvalidVersion:
            normal = None
        if normal != text:
            raise CheckError(f"--version {pair}: {text!r} is no version in normal form"
                             f"{f' (that is {normal})' if normal else ''}")
        named[component(name)] = text
    return named


def build_environment(python: str, folder: Path) -> Path:
    """The pinned build backend in a virtual environment. An engine or Kit wheel has the bytes `oso_bundle.py sources`
    gives the same commit; the Lens index is an SQLite file, whose bytes also depend on the SQLite of ``python``."""
    run([python, "-I", "-m", "venv", folder])
    vpy = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    run([vpy, "-m", "pip", "install", "-q", "--only-binary=:all:", "-r",
         oso_bundle.PACKAGING / "build-constraints.txt"])
    return vpy


def run(argv: list, capture: bool = False) -> str:
    done = subprocess.run([str(a) for a in argv], env=oso_bundle.clean_env(), stdin=subprocess.DEVNULL, text=True,
                          capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise CheckError(f"{' '.join(map(str, argv[:6]))} ... failed:\n{(done.stdout + done.stderr)[-2500:].strip()}")
    return done.stdout


def build(document: dict, out: Path, names: list[str], versions: dict[str, str], python: str,
          cache: Path | None = None) -> dict:
    """Wheels of ``names`` (default: every selected Python package) in ``out``; the selection with ``builds``."""
    names = names or [name for name in VERSION_FILES if name in document["commits"]]
    unknown = [name for name in [*names, *versions] if name not in VERSION_FILES]
    if unknown or not names:
        raise CheckError(f"no Python package to build: {', '.join(unknown) or 'the selection names none'}")
    with tempfile.TemporaryDirectory(prefix="oso-build-", dir=out) as tmp:
        work = Path(tmp)
        cache = cache or work / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        sources, stated, chosen = {}, {}, {}
        for name in dict.fromkeys([*names, *([ENGINE] if ENGINE in document["commits"] else [])]):
            entry = entry_of(document, name)
            repo, commit = source_of(name, entry, work)
            mirror = oso_bundle.git_fetch(repo, commit, cache)
            file = VERSION_FILES[name]
            stated[name] = oso_mains.stated_version(git("-C", mirror, "show", f"{commit}:{file}"), f"{name} {file}")
            sources[name] = repo, commit
            chosen[name] = versions.get(name) or development_version(stated[name], entry)
        vpy = build_environment(python, work / "backend")
        builds = {}
        for name in names:
            repo, commit = sources[name]
            wheel = f"{oso_bundle.wheel_file_prefix(name, chosen[name])}py3-none-any.whl"
            lock_entry = {"commit": commit, "version": chosen[name], "version_file": VERSION_FILES[name],
                          "wheel": wheel,
                          "first_party": {ENGINE: chosen[ENGINE]} if ENGINE in chosen and name != ENGINE else None}
            record = oso_bundle.build_git_wheel({"wheels": {name: stated[name]}}, name, lock_entry, vpy, work, out,
                                                cache, repo, dev=True)
            entry = document["commits"][name]
            builds[name] = record | {"commit": entry["commit"], "stated_version": stated[name],
                                     "path": str(out / wheel)}
            if entry.get("local_edits"):
                builds[name] |= {"tree": entry["tree"], "local_edits": entry["local_edits"]}
    return {"schema": SCHEMA, "schema_version": 1, "created_at": now(), "agent": document["agent"],
            "commits": document["commits"], "builds": document["builds"] | builds}


PROBE = """import importlib, importlib.metadata as m, json, sys
rows = {"other": {d.name: d.version for d in m.distributions() if d.name in sys.argv[2:]}}
for name, module in json.loads(sys.argv[1]).items():
    d = m.distribution(name)
    archive = json.loads(d.read_text("direct_url.json") or "{}").get("archive_info", {})
    rows[name] = {"version": d.version, "file": importlib.import_module(module).__file__,
                  "sha256": archive.get("hashes", {}).get("sha256") or archive.get("hash", "").removeprefix("sha256=")}
print(json.dumps(rows))"""


def environment(document: dict, venv: Path, python: str, constrained: bool) -> dict:
    """Install the built wheels into ``venv`` and check that it imports exactly them."""
    builds = document["builds"]
    if not builds:
        raise CheckError("the selection holds no built wheel; run build first and pass its build.json")
    venv = new_folder(venv)
    run([python, "-I", "-m", "venv", venv])
    vpy = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    limits = []
    if constrained:
        text = (oso_bundle.REPO / oso_bundle.load_lock()["wheels"]["constraints"]).read_text(encoding="utf-8")
        (venv / "constraints.txt").write_text(oso_mains.without_pins(text, set(VERSION_FILES)), encoding="utf-8")
        limits = ["-c", venv / "constraints.txt"]
    run([vpy, "-m", "pip", "install", "-q", *limits, *(entry["path"] for entry in builds.values())])
    run([vpy, "-m", "pip", "check"])
    modules = json.dumps({name: MODULES[name] for name in builds})
    others = [name for name in VERSION_FILES if name not in builds]
    rows = json.loads(run([vpy, "-P", "-c", PROBE, modules, *others]).splitlines()[-1])
    if other := rows.pop("other"):
        raise CheckError(f"{', '.join(f'{name} {version}' for name, version in other.items())} came from the package "
                         f"index, because the selection holds no wheel of it: select and build it too ({venv} is no "
                         "environment of this selection)")
    for name, entry in builds.items():
        if (rows[name]["version"], rows[name]["sha256"]) != (entry["version"], entry["sha256"]) \
                or not Path(rows[name]["file"]).resolve().is_relative_to(venv):
            raise CheckError(f"{name}: the environment holds {rows[name]}, not {entry['wheel']}")
    return {"python": str(vpy), "packages": rows}


# ------------------------------------------------------------------------------------------------- preview and note

def revision(entry: dict) -> dict:
    """The public part of a selected source: no local path, but that it came from one."""
    local = {"from": "checkout"} if entry.get("path") else {}
    if entry.get("local_edits"):
        local |= {"local_edits": len(entry["local_edits"]), **({"tree": entry["tree"]} if entry.get("tree") else {})}
    return {key: entry[key] for key in ("repo", "commit") if key in entry} | local


def file_row(path: Path) -> dict:
    if not path.is_file():
        raise CheckError(f"{path} is no file")
    return {"filename": path.name, "size_bytes": path.stat().st_size, "sha256": oso_bundle.sha256_file(path)}


def preview(document: dict, *, version: str | None, targets: list[str], build_infos: list[Path],
            artifacts: list[Path], host_inputs: Path | None, limitations: list[str]) -> dict:
    lock = oso_bundle.load_lock()
    unknown = [target for target in targets if target not in oso_bundle.platform_table(lock)]
    if unknown:
        raise CheckError(f"unknown platform {', '.join(unknown)}")
    pinned, builds = oso_bundle.components(lock), document["builds"]
    limits = ["private preview: nothing it names was published or qualified for a release", *limitations]
    bundles = []
    for path in build_infos:
        info = json.loads(path.read_text(encoding="utf-8"))
        used = {name: row["commit"] for name, row in oso_bundle.sources_builds(info["sources"]).items()}
        used |= {HARNESS: info["sources"]["harness"]["commit"], AGENT: info["agent_commit"]}
        other = [name for name, commit in used.items() if revisions(document).get(name, {}).get("commit") != commit]
        if other:
            raise CheckError(f"{path.name} was built from other commits of {', '.join(other)} than the selection names")
        edited = [name for name in used if name != AGENT and document["commits"][name].get("local_edits")]
        if edited:
            raise CheckError(f"{path.name} was built from commits, the selection holds local edits of {', '.join(edited)}")
        bundles.append({key: info[key] for key in ("name", "version", "target", "release_grade")})
        targets = list(dict.fromkeys([*targets, info["target"]]))
        if not info["computed"].get("catalog_sha256"):
            limits.append(f"{info['name']} was built without the catalog")
        for name, row in oso_bundle.sources_builds(info["sources"]).items():
            if builds.setdefault(name, row)["sha256"] != row["sha256"]:
                raise CheckError(f"{path.name} ships another {name} wheel than the selection holds")
    sources = {}
    for name, entry in revisions(document).items():
        sources[name] = revision(entry)
        if entry.get("local_edits"):
            limits.append(f"{name} holds local edits: its commit alone does not reproduce it")
        elif entry.get("path"):
            limits.append(f"{name} came from a local checkout: its repository may not have the commit")
        if name in VERSION_FILES and name not in builds:
            limits.append(f"{name}: selected, no wheel built")
    versions = {name: row["version"] for name, row in builds.items()}
    if HARNESS in sources:
        versions[HARNESS] = sources[HARNESS]["commit"]
    host = None
    if host_inputs:
        host = json.loads(host_inputs.read_text(encoding="utf-8"))
        described = (host.pop("commits", None) or {}).get(HARNESS) or {}
        selected = document["commits"].get(HARNESS) or {}
        trees = {entry["tree"] for entry in (described, selected) if entry.get("tree")}
        if any(described.get(key) != selected.get(key) for key in ("commit", "local_edits") if described.get(key)
               or selected.get(key)) or len(trees) > 1 or not described:
            raise CheckError(f"{host_inputs.name} describes another state of {HARNESS} than the selection names")
    return {
        "schema": PREVIEW_SCHEMA, "schema_version": 1, "preview": True, "created_at": now(),
        "product": lock["product"]["name"], **({"version": version} if version else {}), "platforms": targets,
        "artifacts": [file_row(path) for path in artifacts],
        **({"bundles": bundles} if bundles else {}),
        "components": versions | {key: pinned[key] for key in ("catalog", "dsh", "python", "node")},
        "sources": sources,
        "wheels": {name: {key: row[key] for key in ("version", "wheel", "sha256", "requirements") if key in row}
                   for name, row in builds.items()},
        "data": {"catalog": {key: lock["catalog"][key] for key in ("release", "sha256")}},
        **({"host": public(host)} if host else {}),
        "omitted": [*([] if version else ["version"]), *UNPUBLISHED], "limitations": limits}


def public(value):
    """``value`` without absolute local paths."""
    if isinstance(value, dict):
        return {key: public(item) for key, item in value.items()
                if not (isinstance(item, str) and Path(item).is_absolute())}
    return [public(item) for item in value] if isinstance(value, list) else value


def state(entry: dict) -> str:
    """What an entry of ``revisions`` names: the commit, and the local edits on it."""
    edits = f" with local edits (tree {entry.get('tree') or 'not recorded'})" if entry.get("local_edits") else ""
    return entry["commit"] + edits


def note(document: dict, *, basis: str, scenario: str, conditions: str | None, outcome: str | None, evidence: list[str],
         limitations: list[str], prior: list[Path]) -> dict:
    report = document["report"] if "result" in document["report"] else None
    outcome = outcome or (report and report["result"])
    if not outcome:
        raise CheckError("--outcome is needed: say what was observed")
    states = {name: state(entry) for name, entry in revisions(document).items()}
    cited = []
    for path in prior:
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("schema") != NOTE_SCHEMA:
            raise CheckError(f"{path} is no inspection note")
        was = {name: state(entry) for name, entry in old["revisions"].items()}
        cited.append({"note": path.name, "sha256": oso_bundle.sha256_file(path)}
                     | {key: old[key] for key in ("recorded_at", "basis", "scenario", "outcome")}
                     | {"moved_since": {name: {"then": was[name], "now": states.get(name)}
                                        for name in was if states.get(name) != was[name]}})
    return {"schema": NOTE_SCHEMA, "schema_version": 1, "recorded_at": now(), "basis": basis,
            "revisions": {name: revision(entry) for name, entry in revisions(document).items()},
            "scenario": scenario, "conditions": conditions, "outcome": outcome,
            **({"report": {"result": report["result"],
                           "steps": {step["step"]: step["ok"] for step in report.get("steps", [])}}} if report else {}),
            "evidence": [{"location": item, **({"sha256": oso_bundle.sha256_file(Path(item))} if Path(item).is_file()
                                               else {})} for item in evidence],
            "limitations": limitations, "prior": cited}


# ------------------------------------------------------------------------------------------------- command line

def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="oso_sources", description=__doc__.split("\n")[0])
    sub = top.add_subparsers(dest="command", required=True)

    def command(name: str, text: str, sources: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text)
        if sources:
            p.add_argument("--sources", type=Path, required=True, help="a selection, build.json or mains-report.json")
        return p

    p = command("select", "resolve the sources of a run once", sources=False)
    p.add_argument("choices", nargs="*", metavar="NAME=main|SHA|CHECKOUT")
    p.add_argument("--out", type=Path, required=True)
    p = command("export", "the selected files in new folders")
    p.add_argument("--dest", type=Path, required=True)
    p.add_argument("names", nargs="*", type=component, metavar="NAME")
    p = command("build", "wheels of the selected Python packages")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--python", default=sys.executable)
    p.add_argument("--version", action="append", default=[], metavar="NAME=VERSION", help="the exact version to stage")
    p.add_argument("--cache", type=Path, help="keep the fetched commits here for the next run")
    p.add_argument("names", nargs="*", type=component, metavar="NAME")
    p = command("env", "a virtual environment with the built wheels")
    p.add_argument("--venv", type=Path, required=True)
    p.add_argument("--python", default=sys.executable)
    p.add_argument("--unconstrained", action="store_true", help="let pip choose the third-party versions")
    p = command("preview", "what a release manifest would say")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--version", help="the product version, when one was chosen")
    p.add_argument("--target", action="append", default=[], help="a platform the artifacts are for")
    p.add_argument("--build-info", type=Path, action="append", default=[], help="build-info.json of a bundle")
    p.add_argument("--artifact", type=Path, action="append", default=[])
    p.add_argument("--host-inputs", type=Path, help="the output of os-optics-harness scripts/host-inputs.mjs")
    p.add_argument("--limitation", action="append", default=[])
    p = command("note", "a record of one inspection")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--basis", choices=("ran", "reported"), required=True,
                   help="ran: executed for this note; reported: taken from someone else's record")
    p.add_argument("--scenario", required=True)
    p.add_argument("--conditions")
    p.add_argument("--outcome", help="what was observed (default: the result of the report)")
    p.add_argument("--evidence", action="append", default=[])
    p.add_argument("--limitation", action="append", default=[])
    p.add_argument("--prior", type=Path, action="append", default=[])
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "select":
            document = select(args.choices)
            write_json(args.out, document)
            for name, entry in document["commits"].items():
                edits = f", {len(entry['local_edits'])} local edits" if entry.get("local_edits") else ""
                print(f"  {name} {entry['commit']} ({entry['from']}{edits})")
            return 0
        document = read_selection(args.sources)
        if args.command == "export":
            dest = new_folder(args.dest)
            with tempfile.TemporaryDirectory(prefix="oso-export-", dir=dest) as tmp:
                for name in args.names or document["commits"]:
                    oso_bundle.git_export(*source_of(name, entry_of(document, name), Path(tmp)), dest / name, Path(tmp))
                    print(dest / name)
        elif args.command == "build":
            out = new_folder(args.out)
            result = build(document, out, args.names, named_versions(args.version), args.python,
                           args.cache and args.cache.resolve())
            for row in result["builds"].values():
                print(f"  {row['wheel']} {row['sha256']}")
                for need in (row.get("requirements") or {}).values():
                    print(f"    requires {need['built']} (the source states {need['declared']})")
            write_json(out / "build.json", result)
        elif args.command == "env":
            result = environment(document, args.venv, args.python, not args.unconstrained)
            print(json.dumps(result, indent=1))
        elif args.command == "preview":
            write_json(args.out, preview(document, version=args.version, targets=args.target,
                                         build_infos=args.build_info, artifacts=args.artifact,
                                         host_inputs=args.host_inputs, limitations=args.limitation))
        else:
            write_json(args.out, note(document, basis=args.basis, scenario=args.scenario, conditions=args.conditions,
                                      outcome=args.outcome, evidence=args.evidence, limitations=args.limitation,
                                      prior=args.prior))
        return 0
    except (CheckError, oso_bundle.BuildError) as exc:
        print(f"oso_sources: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
