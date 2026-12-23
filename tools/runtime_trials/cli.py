"""``python tools/runtime_trials``: rehearse offline, launch a prepared deployment, import records, calibrate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import deployment, launcher, records, rehearsal, report, resources, schedule
from .records import TrialError

#: Exit codes. A refused input is not a failed trial.
OK, NOT_MET, REFUSED = 0, 1, 2


PLUGINS_HELP = ("a JSON list of profile rows {id, name, config} for plugins of the host. {run_id}, {manifest}, {host}, "
                "{events}, {observation}, {workspace}, {bundle} and {bundle_uri} stand for the values of each run")


def _print(document) -> None:
    print(json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False))


def _brief(document: dict) -> dict:
    """The few lines a person reads first. The whole report is in the folder."""
    return {"trial_id": document["trial_id"], "synthetic": document["synthetic"], "host": document["host"]["kind"],
            "launcher_ran": document["host"].get("launcher_ran", False), "behaviour": document["behaviour"],
            "open_at_once": document["overall"]["calls"]["overlap"]["peak_open"],
            "requested": document["overall"]["requested_overlap"], "concurrency": document["overall"]["concurrency"], "slowest_team": document["overall"]["slowest_team"],
            "not_passed": {c["name"]: f"{c['result']}: {c['detail']}" for c in document["checks"] if c["result"] != "pass"},
            "errors": document["host"].get("errors", []), "deployment": "not judged: see calibrate"}


def _manifest(args) -> int:
    document = records.make_manifest(args.run_id, arm=args.arm, task=args.task, capacity=args.capacity,
                                     budget_us=args.budget_us, wall_limit_us=args.wall_limit_us,
                                     physical_cores=args.physical_cores, max_calls=args.max_calls,
                                     model_ref=args.model_ref, meter=args.meter)
    if args.out:
        records.write_json(args.out, document)
    else:
        _print(document)
    return OK


def _command(text: str | None) -> list[str] | None:
    command = None if text is None else records.parse(text, "--numerical-job")
    if command is not None and not (isinstance(command, list) and command and all(records.is_name(w) for w in command)):
        raise TrialError("--numerical-job is a JSON list: the program and its arguments")
    return command


def _rehearse(args) -> int:
    if args.bundle:
        if args.defect:
            raise TrialError("--defect belongs to the synthetic host")
        document = launcher.rehearse(args.bundle, args.out, teams=args.teams, arm=args.arm, rounds=args.rounds or 1,
                                     max_calls=args.max_calls, history_bytes=args.history_bytes,
                                     manifest_env=args.manifest_env, trial_id=args.trial_id,
                                     wall_limit_s=args.wall_limit_s, meter=args.meter,
                                     host_plugins=launcher.read_host_plugins(args.host_plugins) if args.host_plugins else (),
                                     numerical_job=_command(args.numerical_job))
    else:
        if args.manifest_env or args.host_plugins or args.numerical_job or args.meter != "manual":
            raise TrialError("--manifest-env, --host-plugins, --meter and --numerical-job need --bundle")
        document = rehearsal.rehearse(args.out, teams=args.teams, arm=args.arm, rounds=args.rounds or schedule.MIN_ROUNDS,
                                      max_calls=args.max_calls, history_bytes=args.history_bytes, defect=args.defect,
                                      trial_id=args.trial_id)
    _print(_brief(document))
    # the launcher has no question tool today, so its best result is incomplete: only a failure is an error
    if document["host"].get("errors") or document["behaviour"] == "failed":
        return NOT_MET
    return OK if args.bundle or document["behaviour"] == "passed" else NOT_MET


def _launch(args) -> int:
    manifests = [records.check_manifest(records.read_json(p)) for p in args.manifest]
    assignment = None if args.assignment is None else records.parse(args.assignment, "--assignment")
    if not records.is_token(args.deployment):
        raise TrialError("name the deployment")
    done = launcher.launch(args.bundle, args.out, manifests, deployment=args.deployment,
                           provider_patch=args.provider_patch, task=Path(args.task).read_text(encoding="utf-8-sig"),
                           pass_env=args.pass_env, manifest_env=args.manifest_env, assignment=assignment,
                           lan_only=not args.allow_web,
                           host_plugins=launcher.read_host_plugins(args.host_plugins) if args.host_plugins else ())
    _print({"deployment": args.deployment, "launcher_ran": done["host"]["launcher_ran"],
            "teams": [{"team": t["team"], "processes": t["processes"]} for t in done["teams"]],
            "errors": done["host"]["errors"],
            "status": "unknown: import the run observation and the model calls with the report command"})
    good = not done["host"]["errors"] and all(
        t["processes"] and all(p["ended"] == "exited" and p["exit_code"] == 0 for p in t["processes"]) for t in done["teams"])
    return OK if good else NOT_MET


def _run_id(row) -> str | None:
    key = row.get("run_id") if isinstance(row, dict) else None
    return key if isinstance(key, str) else None


def _observations(paths, events, evidence) -> None:
    streams: dict = {}
    for path in events:
        for row in records.read_ndjson(path):
            if isinstance(row, dict) and row.get("type") == "end":
                continue  # the observer's last line, a count without a run
            streams.setdefault(_run_id(row), []).append(row)
    documents: dict = {}
    for path in paths:
        document = records.read_json(path)
        key = _run_id(document)
        if key in documents:
            raise TrialError(f"two observations of run {key}")
        documents[key] = document
    known = {t["manifest"]["run_id"] for t in evidence}
    if unknown := sorted(str(k) for k in (set(documents) | set(streams)) - known):
        raise TrialError(f"observations of runs that are not in this trial: {unknown}")
    for team in evidence:
        run_id = team["manifest"]["run_id"]
        if run_id in documents or run_id in streams:
            team["observation"] = report.read_observation(documents.get(run_id), team["manifest"], streams.get(run_id))


def _report(args) -> int:
    folder = Path(args.trial)
    evidence = records.read_json(folder / "evidence.json")
    before = records.read_json(folder / "report.json") if (folder / "report.json").is_file() else None
    host = before["host"] if before else records.read_json(folder / "host.json")
    source = args.calls or (folder / "calls.ndjson" if (folder / "calls.ndjson").is_file() else None)
    calls = records.check_calls(records.read_ndjson(source)) if source else []
    if args.extra_evidence:
        additions = records.read_json(args.extra_evidence)
        if not isinstance(additions, dict):
            raise TrialError("extra evidence is a JSON object with one entry per team")
        teams = {t["team"]: t for t in evidence}
        for name, fields in additions.items():
            if name not in teams or not isinstance(fields, dict) or \
                    set(fields) - {"rounds", "expect", "handoffs", "withheld", "questions", "controls", "run_start_us", "actors"}:
                raise TrialError(f"extra evidence for {name!r} cannot be used")
            if not isinstance(fields.get("controls"), (dict, type(None))):
                raise TrialError(f"extra evidence for {name!r}: controls is an object from control to state")
            # null adds nothing. What somebody wrote down is marked: a control is a claim beside what the driver found and never
            # replaces it, and a session, a seal or a question needs the host's own record
            for k in ("handoffs", "withheld", "questions"):
                if isinstance(fields.get(k), list) and all(isinstance(r, dict) for r in fields[k]):
                    fields[k] = [{**r, "by_hand": True} for r in fields[k]]
            teams[name].update({"claimed_controls" if k == "controls" else k: v for k, v in fields.items() if v is not None})
    _observations(args.observation, args.events, evidence)
    tables = [path for path in args.resources if resources.is_csv(path)]
    if len(tables) != len(args.csv_start_us):
        raise TrialError("give --csv-start-us once for each CSV, in the same order")
    starts = dict(zip(tables, args.csv_start_us))
    samples = [s for p in args.resources for s in resources.read_samples(p, starts.get(p))] if args.resources else None
    try:
        document = report.build(args.trial_id or (before["trial_id"] if before else folder.name),
                                synthetic=before["synthetic"] if before else host["synthetic"],
                                deployment=before["deployment"] if before else host["deployment"], host=host,
                                teams=evidence, calls=calls, samples=samples, devices=args.device,
                                limit_us=None if args.run_limit_h is None else args.run_limit_h * deployment.HOUR_US,
                                baseline_cycle_us=args.baseline_round_us)
    except (AttributeError, KeyError, TypeError) as error:  # evidence that an operator wrote by hand
        raise TrialError(f"the evidence cannot be used: {type(error).__name__}: {error}") from error
    records.write_json(args.out, document)
    _print(_brief(document))
    return OK if document["behaviour"] == "passed" else NOT_MET


def _observe(args) -> int:
    manifest = records.check_manifest(records.read_json(args.manifest))
    events = [r for r in records.read_ndjson(args.events)] if args.events else None
    seen = report.read_observation(records.read_json(args.observation) if args.observation else None, manifest, events)
    _print(seen)
    return NOT_MET if seen["problems"] else OK


def _schedule(args) -> int:
    _print(schedule.schedule(deployments=args.deployment or schedule.DEPLOYMENTS,
                             environments=args.environment or schedule.ENVIRONMENTS, max_teams=args.max_teams,
                             per_environment=args.cycles, rehearsal=args.rehearsal))
    return OK


def _configuration(text: str) -> dict:
    """``ENVIRONMENT[/DEPLOYMENT][=TEAMS]``"""
    place, equals, teams = text.partition("=")
    environment, slash, deployed = place.partition("/")
    if equals and not (teams.isascii() and teams.isdigit()):
        raise TrialError(f"--environment {text}: the number of teams follows the equals sign")
    return deployment.configuration(environment, int(teams) if equals else schedule.ADOPTED_TEAMS, deployed if slash else None)


def _calibrate(args) -> int:
    planned = [_configuration(text) for text in args.environment or schedule.ENVIRONMENTS]
    rows = records.read_ndjson(args.cycles) if args.cycles else []
    trials = [records.read_json(p) for p in args.trial]
    try:
        tiers = deployment.calibrate(args.deployment, trials, environment=args.runs_in, run_limit_h=args.run_limit_h,
                                     budget_core_h=args.budget_core_h, cycles=rows, repeats=args.repeats)
    except (AttributeError, IndexError, KeyError, TypeError) as error:  # a report that was cut or edited
        raise TrialError(f"a trial report cannot be used: {type(error).__name__}: {error}") from error
    result = {"tiers": tiers, "note": "no recorded cycles: no uniform budget"}
    if rows:
        # an environment without any cycle must be missed, so the planned ones are not read off the rows alone
        if not args.environment:
            found = {r["environment"] for r in deployment.check_cycles(rows)}
            planned += [deployment.configuration(e) for e in sorted(found - set(schedule.ENVIRONMENTS))]
        result = deployment.reconcile(tiers, deployment.select_budget(rows, planned, per_environment=args.cycles_per_environment))
    if args.out:
        records.write_json(args.out, result)
    _print(result)
    return OK if result["tiers"]["stable_teams"] else NOT_MET


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python tools/runtime_trials", description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)

    def command(name, run, text):
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(run=run)
        return sub

    p = command("manifest", _manifest, "write one os-optics.run.v1 manifest")
    p.add_argument("run_id")
    p.add_argument("--arm", choices=records.ARMS, default="B1")
    p.add_argument("--task", default="neutral")
    for name, value in (("capacity", 10), ("budget-us", 1_000_000), ("wall-limit-us", 300_000_000),
                        ("physical-cores", 1), ("max-calls", 4)):
        p.add_argument(f"--{name}", type=int, default=value)
    p.add_argument("--model-ref", default="local-fixture")
    p.add_argument("--meter", choices=records.METERS, default="manual")
    p.add_argument("--out", help="a new file (default: print)")

    p = command("rehearse", _rehearse, "rehearse offline against the fixture model, with --bundle through the launcher")
    p.add_argument("--out", required=True, help="a new folder for the evidence")
    p.add_argument("--bundle", help="an extracted portable folder: run its launcher instead of the synthetic host")
    p.add_argument("--teams", type=int, default=1)
    p.add_argument("--arm", choices=records.ARMS, default="B1")
    p.add_argument("--rounds", type=int, help="rounds per team (default 3, with --bundle 1)")
    p.add_argument("--max-calls", type=int, default=4)
    p.add_argument("--history-bytes", type=int, default=65_536)
    p.add_argument("--defect", choices=rehearsal.DEFECTS, help="plant one defect, to see it reported")
    p.add_argument("--manifest-env", help="the variable through which the host takes a manifest path")
    p.add_argument("--host-plugins", metavar="FILE", help=PLUGINS_HELP)
    p.add_argument("--meter", choices=records.METERS, default="manual", help="with a host that reads the manifest: who "
                   "measures the optical CPU. Anything but manual needs a plugin that does, and --numerical-job")
    p.add_argument("--numerical-job", metavar="JSON", help="the command that a team runs as a metered job, as a JSON list")
    p.add_argument("--wall-limit-s", type=int, default=300, help="with --bundle: the limit of each team")
    p.add_argument("--trial-id", default="rehearsal")

    p = command("launch", _launch, "start the launcher on an operator's own deployment (see the guide first)")
    for name in ("bundle", "out", "deployment", "provider-patch", "task"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--manifest", action="append", required=True, help="one per team")
    p.add_argument("--pass-env", action="append", default=[], metavar="NAME", help="a variable the provider needs")
    p.add_argument("--manifest-env")
    p.add_argument("--host-plugins", metavar="FILE", help=PLUGINS_HELP)
    p.add_argument("--assignment", help="JSON for OS_OPTICS_FAREMA (docs/en/farema.md) for all teams, instead of "
                   "the one nearest to each arm")
    p.add_argument("--allow-web", action="store_true", help="keep the web tools, which a trial leaves out")

    p = command("report", _report, "rebuild a trial's report with imported records")
    p.add_argument("trial", help="the trial's folder")
    p.add_argument("--out", required=True, help="a new file")
    p.add_argument("--calls", help="os-optics.model-calls.v1 NDJSON of the service")
    p.add_argument("--resources", action="append", default=[], help="os-optics.resource-samples.v1 NDJSON or nvidia-smi CSV")
    p.add_argument("--csv-start-us", type=int, action="append", default=[], help="for each CSV: the time of its first "
                   "sample on the clock of the model calls (negative if the monitor started first)")
    p.add_argument("--device", action="append", default=[], help="every device the deployment has, for example gpu-0. "
                   "Without the full list the resource check stays unknown")
    p.add_argument("--observation", action="append", default=[], help="the observer's report of one run")
    p.add_argument("--events", action="append", default=[], help="the observer's event stream (NDJSON)")
    p.add_argument("--extra-evidence", help="JSON: team -> rounds, expect, handoffs, withheld, questions, controls, "
                   "run_start_us, actors. Controls are claims: they establish nothing that the host's own records do not show")
    p.add_argument("--run-limit-h", type=int)
    p.add_argument("--baseline-round-us", type=int, help="the slowest round of the one-team trial")
    p.add_argument("--trial-id")

    p = command("observe", _observe, "check one run observation against its manifest and receipts")
    p.add_argument("--manifest", required=True)
    p.add_argument("--observation")
    p.add_argument("--events")

    p = command("schedule", _schedule, "print the tiers, the neutral workload and the cycles to record")
    p.add_argument("--deployment", action="append")
    p.add_argument("--environment", action="append")
    p.add_argument("--max-teams", type=int, default=2)
    p.add_argument("--cycles", type=int, default=schedule.CYCLES_PER_ENVIRONMENT, metavar="N",
                   help=f"recorded cycles per environment (default {schedule.CYCLES_PER_ENVIRONMENT}: W, C and T once each)")
    p.add_argument("--rehearsal", action="store_true", help="allow a shorter schedule, such as --cycles 2 for the preliminary "
                   "screening. It selects no budget")

    p = command("calibrate", _calibrate, "judge one deployment from its trial reports and recorded cycles")
    p.add_argument("--deployment", required=True)
    p.add_argument("--trial", action="append", default=[], help="a report.json")
    p.add_argument("--cycles", help="NDJSON of recorded cycles")
    p.add_argument("--runs-in", metavar="ENVIRONMENT", help="where this deployment runs. Only its cycles from there count "
                   "for a tier")
    p.add_argument("--environment", action="append", metavar="ENVIRONMENT[/DEPLOYMENT][=TEAMS]", help="every planned "
                   "configuration, by default those of schedule with 2 teams each. Other cycles do not shape the budget")
    p.add_argument("--cycles-per-environment", type=int, default=schedule.CYCLES_PER_ENVIRONMENT, metavar="N",
                   help="how many recorded cycles each planned configuration needs, if more were planned than "
                   f"{schedule.CYCLES_PER_ENVIRONMENT}")
    p.add_argument("--run-limit-h", type=int)
    p.add_argument("--budget-core-h", type=int)
    p.add_argument("--repeats", type=int, help="planned repeats per cell, for the net days")
    p.add_argument("--out", help="a new file")
    return top


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        return args.run(args)
    except TrialError as error:
        print(f"refused: {error}", file=sys.stderr)
        return REFUSED
    except UnicodeDecodeError:
        print("refused: a text file is not UTF-8", file=sys.stderr)
        return REFUSED
    except OSError as error:
        print(f"refused: {type(error).__name__}: {error}", file=sys.stderr)
        return REFUSED
