"""From finished runs to analysis: hand over anonymous designs, have them measured apart, join the cuts afterwards.

Three roles that share no folder. The custodian copies cleared designs into a folder the evaluator owns (``hand_over``).
The evaluator sees that folder and the software (``evaluate``), and measures with ``os_optics_kit.independent_evaluation``.
Only the analyst holds ledger and membership and joins them with the results (``analyse``). Nothing goes back to a team,
and nothing here ranks designs or computes a statistic of a study.

Every measurement decision is the Kit's. A reading that is missing or cannot be verified is unknown here, never a failure.
An empty portfolio is a known delivery of nothing. A lost or damaged ledger is an unknown one.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .design_work import CUTS, DATA, Refused, Tools, sha256
from .records import TrialError, read_json, write_json

#: The evaluator's own conditions. This file is a reduced rehearsal and says so in its profile.
PLAN = DATA / "reduced-evaluation.json"
MEASURE = "os_optics_kit.study.imaging.acquire:measure"
ANALYSIS_SCHEMA = "os-optics.trial-analysis.v1"
NOTICE = re.compile(r"notice-([0-9a-f]{64})")
#: The time stamp of every copied file (1 January 1980).
STAMP = 315_532_800
#: Files that only a team, a host or an analyst has. The probe looks for them wherever the evaluator can read.
PRIVATE_NAMES = (".os-optics", "ledger.json", "membership.json", "delivery.json", "receipts.json")
CONTROL = "isolation-control"
#: Fields that would join a design to its search, at any depth of any file the evaluator has or makes.
PRIVATE_FIELDS = {"arm", "run_id", "team", "membership", "snapshots", "rank", "is_seed", "seed_key", "capacity", "budget_us",
                  "spent_us", "cut_percent", "post", "instance", "node_id"}
NAMESPACES = ("mnt", "net", "pid", "ipc", "user")
#: Runs inside the evaluator's confinement and reports what is there. It is told no name of a team and no path.
PROBE = """
import json, os, socket, sys
names, shared, found, count = set(json.loads(sys.argv[1])), sys.argv[2], [], 0
for top, folders, files in os.walk("/"):
    if top == "/":
        folders[:] = [f for f in folders if f not in ("proc", "sys", "dev")]
    count += len(files)
    found += [os.path.join(top, n) for n in folders + files if n in names]
def writable():
    path = os.path.join(shared, "probe-" + str(os.getpid()))
    try:
        open(path, "x").close()
    except OSError:
        return False
    os.unlink(path)
    return True
print(json.dumps({"files_seen": count, "found": sorted(found), "software_writable": writable(), "root": sorted(os.listdir("/")),
                  "interfaces": sorted(n for _, n in socket.if_nameindex()), "environment": dict(os.environ),
                  "cwd": os.getcwd(), "processes": sum(n.isdigit() for n in os.listdir("/proc")),
                  "mounts": [line.split()[3:5] for line in open("/proc/self/mountinfo")],
                  "namespaces": {n: os.readlink("/proc/self/ns/" + n) for n in json.loads(sys.argv[3])}}))
"""


# ------------------------------------------------------------------------------------------------- custodian

def hand_over(deliveries, evaluator) -> dict:
    """Copy ``prescriptions/<key>/project.json`` and the notices of one or more deliveries, and nothing else. Files appear in
    the order of the keys with one time stamp, so neither tells which design came first or from where."""
    files: dict[str, bytes] = {}
    for delivery in [deliveries] if isinstance(deliveries, (str, Path)) else deliveries:
        source = Path(delivery) / "prescriptions"
        if not source.is_dir():
            raise TrialError("the delivery holds no cleared designs: export it with its projects")
        for folder in source.iterdir():
            if folder.is_symlink() or not (folder / "project.json").is_file():
                raise TrialError("a folder of cleared designs holds something else")
            for path in folder.iterdir():
                notice = NOTICE.fullmatch(path.name)
                if path.is_symlink() or not path.is_file() or not (path.name == "project.json" or notice and notice[1] == sha256(path)):
                    raise TrialError(f"only a design and its notices are handed over, not {path.name}")
                data = path.read_bytes()
                if files.setdefault(f"{folder.name}/{path.name}", data) != data:
                    raise TrialError(f"two deliveries write design {folder.name} differently: evaluate them in separate folders")
    target, handed = Path(evaluator) / "prescriptions", {}
    target.mkdir()
    for name, data in sorted(files.items()):
        copied = target / name
        copied.parent.mkdir(exist_ok=True)
        copied.write_bytes(data)
        handed[name] = hashlib.sha256(data).hexdigest()
    for path in (*target.rglob("*"), target):
        os.utime(path, (STAMP, STAMP))
    return handed


def identities(ledger: dict, *, paths=()) -> list[str]:
    """Every value of a ledger that would tell the evaluator whose design it has, and the private folders. The keys are
    left out: they name the designs on both sides, and are the digests of their physical data."""
    found = {str(Path(p)) for p in paths}
    for event in ledger["events"]:
        args = event["args"]
        found |= {event["id"], event["instance"]}
        found |= {str(args[k]) for k in ("job", "execution", "decision", "result_sha256") if k in args}
        candidate = args.get("candidate") or {}
        found |= {str(candidate[k]) for k in ("node_id", "project_hash", "branch") if candidate.get(k)}
        # Small and round numbers occur everywhere. A measured spend to the microsecond does not.
        found |= {str(n) for n in (event["spent_us"], args.get("user_us"), args.get("wall_us")) if n and n >= 1000 and n % 1000}
        if event["action"] == "init":
            config = args["config"]
            found |= {config["run_id"], str(config["budget_us"]), f'"{config["arm"]}"', config["host"] or ""}
    return sorted(found - {""})


def visible_identities(ledger: dict, run_folder) -> list[str]:
    """What would tell the evaluator the arm or the run when it stands in a path or a variable. In a file such a short word
    may mean something else. A mount can be named from the root of its own file system, so the end of the path counts."""
    parts = Path(run_folder).resolve().parts
    return sorted({e["args"]["config"]["arm"] for e in ledger["events"] if e["action"] == "init"} | {"/".join(parts[-2:])})


def scan(folder, values, seen=None, visible=()) -> dict:
    """Look for the values, as whole words, and for the private fields in every file the evaluator had or made. In ``seen``,
    its variables and what the probe saw with the names of its mounts, look for the values and for ``visible``. A Windows path
    is the same path with one backslash, with the two of a JSON text or with slashes."""
    def slashes(content):
        return re.sub(r"\\+", "/", content)

    def words(wanted):
        return re.compile("|".join(rf"(?<![A-Za-z0-9]){re.escape(slashes(v))}(?![A-Za-z0-9])"
                                   for v in sorted(wanted, key=len, reverse=True)))
    pattern, everywhere, found, files = words(values), words({*values, *visible}), [], 0

    def fields(value, where):
        if isinstance(value, dict):
            found.extend(f"{where}: field {key}" for key in value if key.lower() in PRIVATE_FIELDS)
            for item in value.values():
                fields(item, where)
        elif isinstance(value, list):
            for item in value:
                fields(item, where)

    def text(content, where, wanted=pattern):
        if wanted.pattern:
            found.extend(f"{where}: {hit}" for hit in sorted(set(wanted.findall(slashes(content)))))

    for path in sorted(p for p in Path(folder).rglob("*") if p.is_file()):
        name, content = path.relative_to(folder).as_posix(), path.read_bytes().decode("utf-8", "replace")
        files += 1
        text(name, "a file name")
        text(content, name)
        if path.suffix == ".json":
            fields(json.loads(content), name)
    text(json.dumps(seen or {}, ensure_ascii=False), "what the evaluator could see", everywhere)
    digest = hashlib.sha256("\n".join(values).encode()).hexdigest()
    return {"files": files, "values_searched": len({*values, *visible}), "values_sha256": digest, "found": found}


# ------------------------------------------------------------------------------------------------- evaluator

def engine_producer(tools: Tools, folder: Path, env: dict, *, revision: str, wheel) -> Path:
    """The Kit compares every installed file of the Engine with its wheel and names the producer of the readings."""
    out = Path(folder) / "producer.json"
    named = ("--wheel", wheel) if wheel else ()
    tools.execute("study imaging producer", tools.argv("os_optics_kit", "study", "imaging", "producer", "--revision", revision,
                                                       *named, "--out", out), env=env, cwd=folder)
    return out


class Confined:
    """The evaluator's processes: their own home, variables and working folder, and with bubblewrap only two folders to see."""

    def __init__(self, tools: Tools, folder: Path, isolate: bool):
        self.tools, self.folder = tools, Path(folder).resolve()
        for name in ("home", "tmp"):
            (self.folder / name).mkdir()
        self.reason = None if isolate else "not asked for"
        if isolate and tools.root is None:
            self.reason = "an installation is spread over folders that cannot be shown alone: use a portable folder"
        elif isolate and not (sys.platform.startswith("linux") and shutil.which("bwrap")):
            self.reason = "no bubblewrap here"
        self.boxed = self.reason is None
        if self.boxed and subprocess.run(self._wrap([str(tools.python(Path("/software"))), "-c", ""]), env={},
                                         capture_output=True).returncode:
            self.boxed, self.reason = False, "bubblewrap cannot start here"

    @property
    def root(self):
        return "/software" if self.boxed else None

    def environment(self) -> dict:
        at = "/evaluator" if self.boxed else str(self.folder)
        kept = {} if self.boxed else {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR")}
        return kept | {**self.tools.variables(self.root), "PATH": os.defpath, "HOME": f"{at}/home", "USERPROFILE": f"{at}/home",
                       "TMPDIR": f"{at}/tmp", "TEMP": f"{at}/tmp", "TMP": f"{at}/tmp"}

    def _wrap(self, argv) -> list[str]:
        system = ["--ro-bind", "/usr", "/usr"]
        for name in ("/bin", "/sbin", "/lib", "/lib32", "/lib64"):
            if os.path.islink(name):
                system += ["--symlink", os.readlink(name), name]
            elif os.path.isdir(name):
                system += ["--ro-bind", name, name]
        return [shutil.which("bwrap"), "--unshare-all", "--die-with-parent", "--new-session", *system, "--proc", "/proc",
                "--dev", "/dev", "--ro-bind", str(self.tools.root), "/software", "--bind", str(self.folder), "/evaluator",
                "--chdir", "/evaluator", *argv]

    def run(self, label: str, module: str, *args, exits=(0,)) -> dict:
        argv = self.tools.argv(module, *args, root=self.root)
        return self._execute(label, argv, exits)

    def _execute(self, label, argv, exits=(0,)) -> dict:
        if self.boxed:
            argv = self._wrap(argv)
        return self.tools.execute(label, argv, env=self.environment(), cwd=self.folder, exits=exits)[1]

    def observe(self) -> dict:
        """What the confinement really is. Without one, a process of the same user could read a team's files."""
        if not self.boxed:
            return {"kind": "process", "separated": False, "reason": self.reason, "environment": self.environment(),
                    "observed": None}
        control = self.folder / CONTROL
        control.touch()
        try:
            python = str(self.tools.python(Path("/software")))
            seen = self._execute("isolation probe", [python, "-I", "-c", PROBE, json.dumps([*PRIVATE_NAMES, CONTROL]),
                                                     "/software", json.dumps(NAMESPACES)])
        finally:
            control.unlink()
        own = {n: os.readlink(f"/proc/self/ns/{n}") for n in NAMESPACES}
        return {"kind": "bubblewrap", **judge(seen, own), "reason": None, "environment": seen["environment"], "observed": seen}


def judge(seen: dict, outside: dict) -> dict:
    """Whether the probe shows a separation. The control file proves that it would have seen a private one."""
    private = [p for p in seen["found"] if Path(p).name != CONTROL]
    shared = sorted(n for n, name in outside.items() if seen["namespaces"].get(n) == name)
    looked = f"/evaluator/{CONTROL}" in seen["found"]
    return {"separated": None if not looked else not private and not shared and not seen["software_writable"],
            "private_files_visible": private, "namespaces_shared": shared}


def make_manifest(plan: dict, software: dict, producer: dict, materials: dict, table: dict, keys) -> dict:
    """The manifest of ``independent_evaluation`` from the evaluator's plan. The queue follows the keys and says nothing else."""
    batch = plan["batch"]
    condition = {"task": plan["task"], "profile": plan["profile"], "materials": materials,
                 "batch": {"namespace": batch["namespace"], "count": batch["count"], "table": table},
                 "compensation": {"half_stroke_um": plan["profile"]["half_stroke_um"], "steps_per_side": plan["steps_per_side"]},
                 "min_passes": plan["min_passes"]}
    return {"schema": "os-optics-kit.independent-evaluation.v1", "software": software, "producer": producer, "keys": "PHYSICAL",
            "conditions": {plan["condition"]: condition},
            "queue": [{"key": key, "condition": plan["condition"]} for key in sorted(keys)]}


def evaluate(tools: Tools, evaluator, producer, *, plan=PLAN, isolate=True) -> dict:
    """Measure what lies in the evaluator's folder. This function gets no other folder, and no name from a search."""
    folder = Path(evaluator).resolve()
    keys = sorted(p.name for p in (folder / "prescriptions").iterdir())
    if not keys:
        raise TrialError("no design was handed over")
    box, plan = Confined(tools, folder, isolate), read_json(plan)
    isolation = box.observe()
    write_json(folder / "producer.json", read_json(producer))
    write_json(folder / "profile.json", plan["profile"])
    software = box.run("evaluator: software", "os_optics_kit.independent_evaluation", "software")["software"]
    release = box.run("evaluator: catalog", "os_optics", "catalog", "status")["active"]
    if release is None:
        raise TrialError("no material release is installed: the Kit measures no diffraction without one")
    materials = {"version": release["catalog_version"], "sha256": release["sha256"]}
    # The error table depends on the profile and the seed only, so any design serves to have the Kit write it.
    box.run("evaluator: import", "os_optics_kit", "study", "imaging", "import", f"prescriptions/{keys[0]}/project.json",
            "--profiles", "profile.json", "--catalog-version", materials["version"], "--out", "conditions.json")
    batch = plan["batch"]
    box.run("evaluator: batch", "os_optics_kit", "study", "imaging", "batch", "conditions.json", "--namespace", batch["namespace"],
            "--name", batch["name"], "--seed", batch["seed"], "--count", batch["count"], "--out", "table.json")
    manifest = make_manifest(plan, software, read_json(producer), materials, read_json(folder / "table.json"), keys)
    write_json(folder / "manifest.json", manifest)
    module = "os_optics_kit.independent_evaluation"
    box.run("evaluator: create", module, "create", "manifest.json", "--inputs", "prescriptions", "--out", "evaluation",
            "--measure", MEASURE)
    box.run("evaluator: run", module, "run", "evaluation", "--measure", MEASURE, exits=(0, 2))
    exported = box.run("evaluator: export", module, "export", "evaluation", "--out", "results", exits=(0, 2))
    summary = read_json(folder / "results" / "summary.json")
    return {"isolation": isolation, "condition": plan["condition"], "scope": plan["note"], "software": software,
            "producer": manifest["producer"], "materials": materials, "manifest_sha256": sha256(folder / "manifest.json"),
            "states": exported["states"], "synthetic": exported["synthetic"], "cost": summary["cost"]}


# ------------------------------------------------------------------------------------------------- analyst

def read_cuts(tools: Tools, delivery, *, env: dict, head=None, cuts=CUTS) -> dict:
    """The Kit's replay of the raw ledger at each cut. The exported membership is not taken in its place: without the
    ledger nothing shows that it is right, so the cuts are unknown."""
    ledger = Path(delivery) / "ledger.json"
    unknown = {"reason": "LEDGER_MISSING", "view": None}
    if not ledger.is_file():
        return unknown
    argv = tools.argv("os_optics_kit", "node", "portfolio", "replay", ledger, *(("--head", head) if head else ()),
                      "--cuts", *(c for c in cuts if c))
    try:
        return {"reason": None, "view": tools.execute("node portfolio replay", argv, env=env, cwd=delivery)[1]}
    except Refused as error:
        return {**unknown, "reason": error.code or "LEDGER_UNREADABLE"}


def cut_records(view: dict | None, reason: str | None, cuts=CUTS) -> list[dict]:
    """One record per cut. ``members`` is null when nobody knows them, and zero when the portfolio is known to be empty.

    ``spent_us``: what the run had spent at the cut. A run that ended before it keeps the spend of its first stop."""
    out = []
    for cut in cuts:
        seen = (view or {}).get("snapshots", {}).get(str(cut)) or {"state": "unknown", "keys": None}
        keys, spent = seen["keys"], None
        if keys is not None:
            stop, at = view["stop_spent"], view["budget_us"] * cut // 100
            spent = at if stop is None else min(stop, at)
        out.append({"cut_percent": cut, "state": seen["state"], "members": None if keys is None else len(keys), "keys": keys,
                    "spent_us": spent, "membership_since_us": seen.get("spent"), "membership_seq": seen.get("seq"),
                    "reason": (reason or "CUT_NOT_PASSED") if keys is None else None})
    return out


def read_results(results) -> dict:
    """The evaluator's documents by key. One that is not the file its summary names is refused, not read."""
    results, out = Path(results), {}
    if not (results / "summary.json").is_file():
        return out
    for name, digest in read_json(results / "summary.json")["files"].items():
        path = results / name
        good = path.is_file() and sha256(path) == digest
        out.setdefault(Path(name).stem, []).append(
            {"sha256": digest, "document": read_json(path) if good else None, "reason": None if good else "RESULT_CHANGED"})
    return out


def _unit(unit: dict) -> dict:
    moved = unit["compensated"]
    return {"unit": unit["unit"], "status": unit["status"], "outcome": unit["outcome"], "reasons": unit["reasons"],
            "uncompensated": {"outcome": unit["original"]["outcome"], "min_mtf": unit["original"]["values"]["min_mtf"],
                              "reasons": unit["original"]["reasons"]},
            "compensated": moved and {"outcome": moved["outcome"], "min_mtf": moved["values"]["min_mtf"], "shift_mm": moved["shift_mm"],
                                      "at_limit": moved["at_limit"], "certainty": moved["certainty"], "reasons": moved["reasons"]},
            "sample": unit["sample"], "assembly": unit["assembly"], "evidence_sha256": unit["evidence_sha256"]}


def design_row(cut: dict, key: str, reading: dict | None, project_sha256: str | None) -> dict:
    """One design at one cut. Without a verified reading of this very Project every outcome is unknown and no count is given."""
    document, reason = (reading or {}).get("document"), (reading or {}).get("reason") or "READING_MISSING"
    if document and (document["key"] != key or document["identity"]["project_sha256"] != project_sha256):
        document, reason = None, "READING_OF_ANOTHER_PROJECT"
    row = {"cut_percent": cut["cut_percent"], "key": key, "spent_us": cut["spent_us"], "project_sha256": project_sha256,
           "result_sha256": (reading or {}).get("sha256")}
    if document is None:
        return {**row, "state": "UNKNOWN", "reason": reason, "evaluation": None, "condition": None, "namespace": None,
                "synthetic": None, "nominal": None, "uncompensated": None, "compensated": None, "nominal_outcome": "UNKNOWN",
                "target": "UNKNOWN", "robust": "UNKNOWN", "delivery": "UNKNOWN", "min_passes": None, "units": []}
    nominal, robust, joint = document["nominal"], document["robust"], document["joint"]
    return {**row, "state": document["state"], "reason": None, "evaluation": document["evaluation"],
            "condition": document["condition"], "namespace": (document["batch"] or {}).get("namespace"),
            "synthetic": document["synthetic"],
            "nominal": nominal and {"status": nominal["status"], "reasons": nominal["reasons"], "values": nominal["original"]["values"],
                                    "worst": nominal["original"]["worst"], "evidence_sha256": nominal["evidence_sha256"]},
            "uncompensated": robust and robust.get("original_counts"), "compensated": robust and robust["counts"],
            "nominal_outcome": joint["nominal"], "target": joint["nominal_target"], "robust": joint["robust"],
            "delivery": joint["delivery"], "min_passes": robust and robust["min_passes"],
            "units": [_unit(unit) for unit in document["units"]]}


def analyse(tools: Tools, delivery, results, out, *, env: dict, head=None, condition=None, cuts=CUTS) -> dict:
    """Join the results to the members of each cut and write one document. The only step that reads both sides."""
    delivery, readings = Path(delivery), read_results(results)
    seen = read_cuts(tools, delivery, env=env, head=head, cuts=cuts)
    records, rows = cut_records(seen["view"], seen["reason"], cuts), []
    for cut in records:
        for key in cut["keys"] or ():
            project = delivery / "prescriptions" / key / "project.json"
            found = [r for r in readings.get(key, ()) if condition is None or (r["document"] or {}).get("condition") == condition]
            if len(found) > 1:
                raise TrialError("a design was measured under several conditions: name the one to join")
            rows.append(design_row(cut, key, found[0] if found else None, sha256(project) if project.is_file() else None))
    view, summary = seen["view"] or {}, Path(results) / "summary.json"
    document = {"schema": ANALYSIS_SCHEMA, "run_id": view.get("run_id"), "task": view.get("task"), "budget_us": view.get("budget_us"),
                "first_stop": view.get("stop"), "stop_spent_us": view.get("stop_spent"), "spent_us": view.get("spent_us"),
                "meter": view.get("meter"), "cuts": records, "rows": rows,
                "inputs": {"ledger_sha256": sha256(delivery / "ledger.json") if (delivery / "ledger.json").is_file() else None,
                           "ledger_head": head, "summary_sha256": sha256(summary) if summary.is_file() else None,
                           "evaluation_manifest_sha256": read_json(summary)["manifest_sha256"] if summary.is_file() else None}}
    write_json(out, document)
    return document


def follow(tools: Tools, out: Path, delivery, *, env: dict, engine: dict, private, head=None, isolate=True) -> dict:
    """What happens to a finished delivery: hand over, evaluate apart, look for traces of the search, and join. ``private``
    names the folders that the evaluator must not learn of. The evaluator works in a folder with a neutral name and place,
    because a process can read where its mounts come from. Afterwards the folder joins the other evidence."""
    evaluator, analyst = out / "evaluator", out / "analyst"
    analyst.mkdir(exist_ok=True)
    if evaluator.exists():
        raise TrialError(f"{evaluator} exists. Every run starts in a new folder")
    ledger = read_json(Path(delivery) / "ledger.json")
    apart = Path(tempfile.mkdtemp(prefix="evaluation-"))
    try:
        handed = hand_over(delivery, apart)
        evaluation = evaluate(tools, apart, engine_producer(tools, analyst, env, **engine), isolate=isolate)
    finally:
        shutil.move(apart, evaluator)
    leaks = scan(evaluator, identities(ledger, paths=private), evaluation["isolation"], visible_identities(ledger, out))
    return {"handed_over": handed, "evaluation": evaluation, "leaks": leaks,
            "analysis": analyse(tools, delivery, evaluator / "results", analyst / "analysis.json", env=env, head=head)}
