"""The numerical side of a trial without its agents: a lens to edit, metered optical work, and what the ledger must show.

Optics, budget and ledger are the Kit's and the Engine's. This module calls their commands from a portable folder (or from
the running Python's own installation) and adds what a host has to supply: the clean workspace, the run's identity and clock,
the sessions, and one writer that takes receipts from the meter to the ledger. ``rehearse`` plays that host and a designer
with a fixed plan, so the whole path runs without a model. In a managed run the host takes the place of both.

From tools/: python -B -m runtime_trials.design_work --bundle FOLDER --out NEW_FOLDER
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .launcher import ASSIGNMENT, environment
from .records import TrialError, clean_folder, make_manifest, parse, read_json, write_json

DATA = Path(__file__).with_name("data")
#: An original example lens of the Kit with its source and licence. Every design made from it carries the notice.
LENS, NOTICE = DATA / "editable-lens.json", DATA / "editable-lens.NOTICE.txt"
#: What the team measures: three directions at one sensor position. A search may sample as it likes.
MEASUREMENT = DATA / "team-measurement.json"
CUTS = (0, 50, 100)
EDITS = ("init", "add", "replace", "restore", "remove")
#: The host's word that the scheduler is idle and nothing else ended the run.
IDLE = dict.fromkeys(("fatal", "hard", "pending", "authority_ended", "waiting", "returned"), False)
#: Exit codes of ``numerical_jobs run`` that end with a receipt.
JOB_EXITS = (0, 1, 2, 3)


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------- commands

class Refused(TrialError):
    """A command of the Kit or the Engine that did not do what was asked."""

    def __init__(self, what: str, code: int, document):
        error = document.get("error") if isinstance(document, dict) else None
        self.exit, self.code = code, error.get("code") if isinstance(error, dict) else None
        super().__init__(f"{what}: exit {code}, {json.dumps(error or document)[:2000]}")


class Tools:
    """The commands of one portable folder, or without ``root`` those installed for this Python."""

    def __init__(self, root=None):
        self.root = Path(root).resolve() if root is not None else None
        self.calls: list[dict] = []
        if self.root is not None and not self.python(self.root).is_file():
            raise TrialError("not a portable folder: it has no Python of its own")

    @staticmethod
    def python(root: Path) -> Path:
        return root / ("runtime/python/python.exe" if sys.platform == "win32" else "runtime/python/bin/python3")

    def argv(self, module: str, *args, root=None) -> list[str]:
        """``root``: where the portable folder is for the process, when that is another place than here."""
        at = root or self.root
        return [str(self.python(Path(at)) if at else sys.executable), "-s", "-P", "-m", module, *map(str, args)]

    def variables(self, root=None) -> dict:
        """What the folder's own wrappers set: its catalog, never looked up online, and no file written into it."""
        env = {"OPENSCI_CATALOG_CHECK_INTERVAL": "0", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
        if at := root or self.root:
            env["OPENSCI_CATALOG_DIR"] = f"{Path(at).as_posix()}/data/opensci/catalog"
        else:  # stated, because the evaluator has a home of its own and must use the same release
            env["OPENSCI_CATALOG_DIR"] = os.environ.get("OPENSCI_CATALOG_DIR") or str(Path.home() / ".opensci" / "catalog")
        return env

    def execute(self, label: str, argv, *, env: dict, cwd, exits=(0,)) -> tuple[int, dict]:
        """Run one command that prints a JSON document. Any other exit than ``exits`` is refused."""
        began = time.monotonic()
        done = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True)
        self.calls.append({"command": label, "exit": done.returncode, "wall_s": round(time.monotonic() - began, 3)})
        text = done.stdout.decode("utf-8", "replace").strip() or done.stderr.decode("utf-8", "replace").strip()
        try:
            document = parse(text, label)
        except TrialError:
            document = {"error": {"code": None, "output": text[-2000:]}}
        if done.returncode not in exits or not isinstance(document, dict):
            raise Refused(label, done.returncode, document)
        return done.returncode, document

    def engine(self, revision: str | None = None, wheel=None) -> dict:
        """Commit and wheel of the Engine. A portable folder has its wheel, and its build record names the commit of an
        Engine built from git. A published wheel names no commit: ``revision`` states the one of its release tag."""
        if self.root is None:
            if revision is None:
                raise TrialError("an installation does not record its source commit: state it")
            return {"revision": revision, "wheel": wheel}
        info = read_json(self.root / "build-info.json")
        commit = (((info.get("sources") or {}).get("builds") or {}).get("os-optics") or {}).get("commit")
        if commit is not None and revision not in (None, commit):
            raise TrialError(f"the portable folder's Engine was built from {commit}, not from {revision}")
        wheels = sorted((self.root / "wheels").glob("os_optics-*.whl"))
        if len(wheels) != 1:
            raise TrialError("the portable folder does not have the one wheel of its Engine")
        if commit is None and revision is None:
            raise TrialError(f"the portable folder has a published Engine, {wheels[0].name}, which does not name its commit: "
                             "state the commit of that release")
        return {"revision": commit or revision, "wheel": wheels[0]}


# ------------------------------------------------------------------------------------------------- one team

class Session:
    """One actor on a team's portfolio. With the ``host`` meter the actor is a bound session, as the ledger requires."""

    def __init__(self, tools: Tools, workspace: Path, env: dict, name: str, meter: str):
        self.tools, self.workspace, self.name = tools, workspace, name
        self.env = {**env, "DSH_SESSION_ID": name} if meter == "host" else env
        self.named = () if meter == "host" else ("--instance", name)

    def portfolio(self, action: str, *args, causes=()) -> dict:
        cited = [word for cause in causes for word in ("--cause", cause)]
        argv = self.tools.argv("os_optics_kit", "node", "portfolio", action, *args, *cited, *self.named,
                               "--workspace", self.workspace)
        return self.tools.execute(f"node portfolio {action}", argv, env=self.env, cwd=self.workspace)[1]

    def event(self, operation: str, data: dict, *, causes=(), ref=None) -> str:
        """Record one event and return its ID."""
        extra = ("--ref", ref) if ref else ()
        return self.portfolio("event", operation, "--data", json.dumps(data), *extra, causes=causes)["event_id"]

    def commit(self, project: Path, solution: str, *, parent=None, notice=None) -> str:
        extra = [*(("--parent", parent) if parent else ()), *(("--artifact", f"license={notice}") if notice else ())]
        argv = self.tools.argv("os_optics_kit", "node", "commit", project, "--branch", solution, *extra,
                               "--workspace", self.workspace)
        return self.tools.execute("node commit", argv, env=self.env, cwd=self.workspace)[1]["node_id"]


def team_environment(tools: Tools, folder: Path, arm: str) -> dict:
    """Of the caller, only what a launch passes on. The assignment is part of the issue: the Kit refuses the ledger to a
    process with another one, so whoever runs the team later has to set the same."""
    return environment(folder, extra={**tools.variables(), "OS_OPTICS_FAREMA": json.dumps(ASSIGNMENT[arm], sort_keys=True)})


def issue(tools: Tools, workspace, env: dict, *, arm="B0", task="neutral", capacity=10, budget_us: int, host="host-1",
          owner="issuer", meter="synthetic", lens=LENS, notice=NOTICE) -> dict:
    """A clean workspace with the lens as its one removable member. The ledger makes the run ID, and takes receipts of no
    other, so the host's manifest is written after this. ``owner`` holds the deciding post until the host assigns the
    session that really runs it (``succeed``)."""
    workspace = clean_folder(workspace)
    start = workspace / "start.json"
    start.write_bytes(Path(lens).read_bytes())
    session = Session(tools, workspace, env, owner, meter)
    node = session.commit(start, "start", notice=notice)
    made = session.portfolio("init", node, "--task", task, "--capacity", capacity, "--budget-us", budget_us, "--arm", arm,
                             "--host", host, "--meter", meter)
    return {"workspace": workspace, "owner": session, "host": Session(tools, workspace, env, host, meter),
            "run_id": made["args"]["config"]["run_id"], "post": made["role"], "seed_key": made["after"][0],
            "node_id": node, "event_id": made["event_id"], "lens_sha256": sha256(start)}


def succeed(team: dict, session: str) -> str:
    """The host hands the deciding post to a session that exists only since the launch."""
    return team["host"].event("assign", {"post": team["post"], "previous": team["owner"].name, "instance": session})


# ------------------------------------------------------------------------------------------------- metered work

class Meter:
    """One numerical_jobs run: the host's manifest, its clock, and the only reader of its receipts."""

    def __init__(self, tools: Tools, state, env: dict, manifest_path, *, origin_ns: int, accept="local"):
        self.tools, self.state, self.env, self.accept = tools, Path(state).absolute(), env, accept
        self.manifest = read_json(manifest_path)
        self._call("init", "--manifest", manifest_path, "--accept", accept, "--origin-ns", origin_ns)

    def _call(self, command: str, *args, exits=(0,)) -> tuple[int, dict]:
        argv = self.tools.argv("os_optics_kit.numerical_jobs", command, self.state, *args)
        return self.tools.execute(f"numerical_jobs {command}", argv, env=self.env, cwd=self.state.parent, exits=exits)

    def run(self, request: dict, request_path, inputs, argv, *, cores=1) -> dict:
        """One execution. The command stays on this side: the request names only the job, its input and its limits."""
        write_json(request_path, request)
        named = [word for path in inputs for word in ("--input", path)]
        return self._call("run", "--request", request_path, *named, "--cores", cores, "--boundary", self.accept, "--",
                          *argv, exits=JOB_EXITS)[1]

    def receipts(self, after: int = 0) -> list[dict]:
        return self._call("receipts", "--after", after)[1]["receipts"]

    def status(self) -> dict:
        return self._call("status")[1]


def inputs_sha256(paths) -> str:
    """How the meter names several input files: the digest of the JSON list of their digests. It refuses any other value."""
    digests = [sha256(path) for path in paths]
    if len(digests) == 1:
        return digests[0]
    return hashlib.sha256(json.dumps(digests, separators=(",", ":")).encode()).hexdigest()


def sensor_command(tools: Tools, project, request=MEASUREMENT) -> list[str]:
    """The bounded optical command: the Engine's sensor imaging of one design. It prints its report, the job's result."""
    args = ("project", "sensor-imaging", str(project), "--request", str(request))
    if tools.root is not None and sys.platform != "win32":
        return [str(tools.root / "bin" / "os-optics"), *args]  # as a designer would call it
    return tools.argv("os_optics", *args)


def lowest_mtf(report: dict) -> float | None:
    """The lowest MTF over directions and axes of the report's first sensor position. Null when one of them is missing."""
    values = []
    for field in report["positions"][0]["fields"]:
        for axis in ("meridional", "sagittal"):
            numerical = field["mtf"][0][axis].get("numerical") or {}
            values.append((numerical.get("values") or [None])[0])
    return None if None in values or not values else min(values)


class LedgerWriter:
    """The one adapter that takes receipts to the ledger, each once and in order. A managed host brings its own.

    Nothing is written while a finished execution has no verified receipt: its result is not final yet, and what follows
    it could still change. The cursor then stays, and the next call reads the same receipts again."""

    def __init__(self, meter: Meter, host: Session):
        self.meter, self.host, self.after = meter, host, 0

    def __call__(self) -> dict[str, str]:
        """The last ledger event of each execution written now."""
        rows, written = self.meter.receipts(self.after), {}
        done = {row["args"]["execution"] for row in rows if row["args"]["status"] != "running"}
        settled = {row["args"]["execution"] for row in rows if row["args"]["status"] != "running" and row["args"]["verified"]}
        if done - settled:
            raise TrialError(f"receipts wait for the host to settle {sorted(done - settled)}")
        for row in rows:
            if row["args"]["verified"]:
                written[row["args"]["execution"]] = self.host.event("receipt", row["args"])
            self.after = row["seq"]
        return written


# ------------------------------------------------------------------------------------------------- expectation

def expected_snapshots(ledger: dict | None, budget_us: int, cuts=CUTS) -> dict:
    """Which designs each cut holds, worked out from receipts and accepted edits alone. The Kit's answer is compared to it.

    An execution counts with its last cumulative reading. A cut takes the last accepted membership whose spend does not
    pass it, and zero always the issue. A run that ended keeps its last membership for the cuts it never reached. While
    it is open, a cut it has not passed is unknown (null), and so is every cut of a lost ledger. Null is not empty."""
    if ledger is None:
        return {str(cut): None for cut in cuts}
    spent, members, versions, ended = {}, [], [], False
    for event in ledger["events"]:
        if event["accepted"] is not True:
            continue
        action, args = event["action"], event["args"]
        if action == "receipt":
            spent[args["execution"]] = args["user_us"] + args["system_us"]
            ended = ended or sum(spent.values()) >= budget_us
        elif action in EDITS:
            if ended:
                raise TrialError("the ledger accepted an edit after the run had ended")
            old, new = args.get("key"), (args.get("candidate") or {}).get("key")
            if action == "replace":
                members = [new if key == old else key for key in members]
            elif action == "remove":
                members = [key for key in members if key != old]
            else:
                members = [*members, old if action == "restore" else new]
            versions.append((sum(spent.values()), members))
        elif action in ("close", "boundary"):
            ended = ended or event["stop"] is not None
    out = {}
    for cut in cuts:
        passed = [keys for at, keys in versions if at * 100 <= budget_us * cut]
        known = cut == 0 or ended or sum(spent.values()) * 100 > budget_us * cut
        out[str(cut)] = (versions[0][1] if cut == 0 else passed[-1]) if known else None
    return out


def compare_spend(ledger: dict, receipts: list[dict]) -> dict:
    """The ledger's charges against the meter's own receipts, execution by execution."""
    def totals(rows):
        return {a["execution"]: a["user_us"] + a["system_us"] for a in rows}

    charged = totals(e["args"] for e in ledger["events"] if e["accepted"] is True and e["action"] == "receipt")
    metered = totals(r["args"] for r in receipts)
    return {"ledger_us": sum(charged.values()), "meter_us": sum(metered.values()), "agree": charged == metered,
            "executions": len(metered)}


def check_delivery(delivery, budget_us: int, receipts: list[dict], reported: dict) -> dict:
    """The exported ledger against the expectation. ``reported``: the Kit's snapshots. A disagreement is an error."""
    ledger = read_json(Path(delivery) / "ledger.json")
    expected, spend = expected_snapshots(ledger, budget_us), compare_spend(ledger, receipts)
    actual = {cut: view["keys"] for cut, view in reported.items()}
    if expected != actual or not spend["agree"]:
        raise TrialError(f"the ledger disagrees with its receipts: expected {expected}, found {actual}, spend {spend}")
    return {"expected": expected, "agrees": True, "spend": spend}


# ------------------------------------------------------------------------------------------------- a run without agents

def edited(change: str) -> dict:
    """Two real edits of the lens. ``refocused`` moves the sensor to balance axis and edge. ``rebent`` weakens the first
    face, which lengthens the focal length, and puts the sensor at the new focus. Each gives a prescription of its own."""
    project = copy.deepcopy(read_json(LENS))
    sensor = project["observations"][0]["pose"]["position_mm"]
    if change == "refocused":
        sensor[2] = 26.55
    elif change == "rebent":
        sensor[2] = 26.87
        front = next(m for m in project["optical_models"] if m["model_id"] == "prescription-L1")["model"]["surfaces"][0]
        front["radius_mm"] = "20.5"
    else:
        raise TrialError(f"unknown edit {change!r}")
    return project


class Designer:
    """A fixed plan in the place of a team's decisions. Every step is recorded as a real one would be, with its causes."""

    def __init__(self, team: dict, meter: Meter, folder: Path, writer):
        self.team, self.meter, self.folder, self.writer = team, meter, folder, writer
        self.seen, self.revision, self.jobs = team["event_id"], 0, []

    def measure(self, name: str, project: Path, *, remaining_us=None) -> dict:
        owner, inputs = self.team["owner"], (project, MEASUREMENT)
        digest = inputs_sha256(inputs)
        decision = owner.event("decision", {"decision": f"measure-{name}"}, causes=(self.seen,))
        owner.event("job", {"job": name, "kind": "optics", "input_sha256": digest}, causes=(decision,))
        request = {"schema": "os-optics.numerical-job.v1", "run_id": self.team["run_id"], "job": name, "attempt": 1,
                   "kind": "optics", "input_sha256": digest, **({"remaining_us": remaining_us} if remaining_us else {})}
        row = self.meter.run(request, self.folder / f"request-{name}.json", inputs, sensor_command(self.meter.tools, project))
        charged = self.writer()[row["execution"]]
        mtf = None
        if row["status"] == "succeeded":
            self.seen = owner.event("observe", {}, causes=(charged,))
            mtf = lowest_mtf(read_json(row["result"]))
        self.jobs.append({"job": name, "status": row["status"], "reason": row["reason"], "min_mtf": mtf,
                          "cpu_us": row["user_us"] + row["system_us"], "wall_us": row["wall_us"],
                          "result_sha256": row["result_sha256"]})
        return row

    def edit(self, action: str, *args, causes=()) -> dict:
        spent = self.meter.status()["spent_us"]
        reply = self.team["owner"].portfolio(action, *args, "--expect", self.revision, "--spent-us", spent, causes=causes)
        self.revision = reply["revision"]
        return reply

    def deliver(self, change: str) -> dict:
        """Edit the lens, measure it and add it. Its measurement is the cause of the selection."""
        owner = self.team["owner"]
        path = write_json(self.team["workspace"] / f"{change}.json", edited(change))
        node = owner.commit(path, change, parent="start")
        if self.measure(change, path)["status"] != "succeeded":
            raise TrialError(f"the measurement of {change} gave no result")
        candidate = owner.event("candidate", {}, causes=(self.seen,), ref=node)
        return self.edit("add", node, causes=(candidate,))


def cost_probe(tools: Tools, folder: Path, env: dict) -> int:
    """CPU of one measurement on this machine, from a run of its own. The team is never charged for it."""
    manifest = make_manifest("cost-probe", budget_us=600_000_000, wall_limit_us=1_200_000_000)
    meter = Meter(tools, folder / "probe", env, write_json(folder / "probe-manifest.json", manifest), origin_ns=time.monotonic_ns())
    request = {"schema": "os-optics.numerical-job.v1", "run_id": "cost-probe", "job": "probe", "attempt": 1, "kind": "optics",
               "input_sha256": inputs_sha256((LENS, MEASUREMENT))}
    row = meter.run(request, folder / "probe-request.json", (LENS, MEASUREMENT), sensor_command(tools, LENS))
    if row["status"] != "succeeded":
        raise TrialError(f"the measurement does not run here: {row['status']}, {row['reason']}")
    return row["user_us"] + row["system_us"]


def design(tools: Tools, out: Path, *, arm="B0", meter="synthetic", budget_us=None, writer=LedgerWriter) -> dict:
    """Issue, metered work, two selections, the seed removed and an early close. ``out`` gets team, host and analyst."""
    host_folder = clean_folder(out / "host")
    env = team_environment(tools, clean_folder(out / "process"), arm)
    one = cost_probe(tools, host_folder, env) if budget_us is None else None
    # The first two measurements and the one cut off early stay below half of this, the third passes it.
    budget_us = budget_us or round(one * 5.6)
    team = issue(tools, out / "team", env, arm=arm, budget_us=budget_us, meter=meter)
    manifest = make_manifest(team["run_id"], arm=arm, budget_us=budget_us, wall_limit_us=1_800_000_000, meter=meter)
    path = write_json(host_folder / "manifest.json", manifest)
    metered = Meter(tools, host_folder / "numerical", env, path, origin_ns=time.monotonic_ns())
    designer = Designer(team, metered, host_folder, writer(metered, team["host"]))
    designer.measure("start", team["workspace"] / "start.json")
    cut_off = max(300_000, (one or budget_us // 6) // 4)
    if designer.measure("cut-off", team["workspace"] / "start.json", remaining_us=cut_off)["status"] != "cancelled":
        raise TrialError("a job went on past its own CPU limit")
    designer.deliver("refocused")
    designer.deliver("rebent")
    designer.edit("remove", team["seed_key"])
    team["host"].event("boundary", IDLE)
    designer.edit("close")
    delivery = out / "analyst" / "delivery"
    made = team["owner"].portfolio("export", "--out", delivery, "--projects", "--cuts", *CUTS[1:])
    receipts, status = metered.receipts(), metered.status()
    write_json(host_folder / "receipts.json", receipts)
    checked = check_delivery(delivery, budget_us, receipts, made["snapshots"])
    return {"run_id": team["run_id"], "arm": arm, "meter": meter, "budget_us": budget_us, "seed_key": team["seed_key"],
            "head": made["head"], "delivery": delivery, "workspace": team["workspace"], "manifest": path, "jobs": designer.jobs,
            "cost_probe_us": one, "spent_us": status["spent_us"], "wall_us": status["wall_us"], "stop": "closed",
            "snapshots": made["snapshots"], "check": checked, "accepted_boundary": metered.accept}


def children_cpu_s() -> float:
    spent = os.times()
    return spent.children_user + spent.children_system


def rehearse(out, *, bundle=None, revision=None, wheel=None, isolate=True, **options) -> dict:
    """The joined path without an agent host: work, cuts, hand-over, independent evaluation and analysis.

    ``options`` go to ``design``. ``revision`` and ``wheel`` identify an installed Engine. A portable folder has its own wheel
    and needs ``revision`` only for a published Engine."""
    from . import blind

    tools, out = Tools(bundle), clean_folder(out)
    engine = tools.engine(revision, wheel)
    began, wall = children_cpu_s(), time.monotonic()
    work = design(tools, out, **options)
    searched = children_cpu_s()
    after = blind.follow(tools, out, work["delivery"], env=team_environment(tools, out / "process", work["arm"]), engine=engine,
                         head=work["head"], private=[out / n for n in ("team", "host", "analyst", "process")], isolate=isolate)
    evaluation, leaks = after["evaluation"], after["leaks"]
    report = {
        "schema": "os-optics.trial-joined.v1", "engine_revision": engine["revision"],
        "steps": {"lens, edits and their identity": "real", "optical measurements and their CPU time": "real",
                  "CPU limits": f"measured and applied by the host at the {work['accepted_boundary']} boundary"
                                + ("" if work["accepted_boundary"] == "strict" else ", not strictly enforced"),
                  "ledger, cuts, export": "real",
                  "independent evaluation": "real, reduced: it qualifies nothing" if evaluation["synthetic"] is False and set(
                      evaluation["states"]) == {"COMPLETE"} else "incomplete or synthetic",
                  "evaluator kept apart": {True: "observed", False: "not separated", None: "unknown"}[
                      evaluation["isolation"]["separated"]],
                  "host and designer": "synthetic: a fixed plan in the place of an agent host",
                  "model calls, reviews, questions": "not run"},
        "work": {k: str(v) if isinstance(v, Path) else v for k, v in work.items()},
        **after,
        # The evaluator's own account. A process in another PID namespace does not add to the times of its parent.
        "cpu_s": {"search_side": round(searched - began, 2),
                  "evaluator": round((evaluation["cost"]["cpu_us"] + evaluation["cost"]["import"]["cpu_us"]) / 1e6, 2)},
        "wall_s": round(time.monotonic() - wall, 2), "commands": tools.calls}
    write_json(out / "report.json", report)
    if leaks["found"]:
        raise TrialError(f"the evaluator's folder names the search: {leaks['found'][:3]}")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="runtime_trials.design_work", description=__doc__.split("\n")[0])
    parser.add_argument("--bundle", type=Path, help="a portable folder (default: the packages of this Python)")
    parser.add_argument("--out", type=Path, required=True, help="a new folder for all evidence")
    parser.add_argument("--revision", help="commit of an installed or published Engine")
    parser.add_argument("--wheel", type=Path, help="wheel of an installed Engine")
    parser.add_argument("--arm", choices=tuple(ASSIGNMENT), default="B0")
    parser.add_argument("--meter", choices=("synthetic", "host"), default="synthetic",
                        help="host binds every ledger write to a session, as a managed run does")
    args = parser.parse_args(argv)
    try:
        report = rehearse(args.out, bundle=args.bundle, revision=args.revision, wheel=args.wheel, arm=args.arm, meter=args.meter)
    except (TrialError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"report": str(args.out / "report.json"), "cpu_s": report["cpu_s"], "wall_s": report["wall_s"],
                      "isolation": report["evaluation"]["isolation"]["kind"], "leaks": len(report["leaks"]["found"])}))
    return 0


if __name__ == "__main__":
    from runtime_trials.design_work import main as run  # one copy of this module, the one that ``blind`` imports too

    raise SystemExit(run())
