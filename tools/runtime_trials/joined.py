"""The whole path in one portable folder: a managed team works on a real lens, and its designs are evaluated apart.

``design_work`` plays host and designer itself. Here the folder's own runtime runs the team, enforces its arm, meters its
jobs and keeps the ledger. Only the model is a script on loopback. Its text decides nothing about optics: every number
comes from the Engine through a metered job or through the evaluator.

From tools/: python -B -m runtime_trials.joined --bundle FOLDER --arm Full --out NEW_FOLDER
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import blind, design_work, launcher, managed
from .design_work import DATA, LENS, MEASUREMENT, Tools
from .mock_model import Step
from .records import TrialError, clean_folder, read_json, read_ndjson, write_json

MANIFEST_ENV = "OS_OPTICS_RUN_MANIFEST"
HOST_FILE = "app/composition/os-optics-run-host.mjs"
KIT = "os-optics-kit node"
CHANGES = ("refocused", "rebent")
#: A budget of this many measurements. The team makes three. A measurement costs a team about 1.8 times the probe, because
#: Python compiles its modules anew in the sandbox, and up to 3 times on a loaded machine. So what the cut at 50% holds is
#: read from the ledger and not expected.
MEASUREMENTS = 10


def host_rows(seed: Path) -> list[dict]:
    """The profile row of the runtime's own host plugin. ``local`` is measured by the host and not strictly contained."""
    python = "{bundle}/" + Tools.python(Path(".")).as_posix()
    return [{"id": "os-optics-run-host", "name": "{bundle_uri}/" + HOST_FILE, "config": {
        "observation": {"stream": "{events}", "local": "{host}/local.ndjson", "report": "{observation}"},
        "numerical": {"python": python, "state": "{host}/meter", "boundary": "local", "accept": ["local"]},
        "delivery": {"python": python, "seed": str(seed), "export": "{host}/delivery"}}}]


class DesignWork:
    """The part of a script that designs: two real edits of the start lens, each measured, committed and selected, then the
    start lens removed and the delivery closed. In a team other posts measure, and the lead alone selects."""

    job = ("python3", "measure.py", "project.json", "request.json")

    @staticmethod
    def _write(name: str, text: str) -> tuple:
        return (("write",), {"file_path": name, "content": text})

    def files(self) -> tuple:
        return (self._write("measure.py", (DATA / "measure.py").read_text(encoding="utf-8")),
                self._write("request.json", MEASUREMENT.read_text(encoding="utf-8")))

    def _measure(self, change: str) -> tuple:
        return (("numerical_job",), {"kind": "optics", "command": ["python3", "measure.py", f"{change}.json", "request.json"]})

    @staticmethod
    def _shell(*commands: str) -> tuple:
        return (("bash", "pwsh"), {"command": " && ".join(commands), "description": "Keep the record of the designs"})

    def _design(self, change: str) -> tuple:
        return self._write(f"{change}.json", json.dumps(design_work.edited(change), indent=1))

    def _select(self, number: int, change: str) -> Step:
        return Step((self._shell(f"{KIT} commit {change}.json --branch {change}", f"{KIT} portfolio add {change} --expect {number}"),))

    def _end(self) -> list[Step]:
        def seed(texts):
            """The member that no edit made, from the list. Earlier answers name keys too, those of the edits."""
            keys = [m["key"] for t in texts if '"members"' in t for m in json.loads(t)["members"] if m["branch"] not in CHANGES]
            return {"command": f"{KIT} portfolio remove {keys[-1] if keys else 'missing'} --expect 2",
                    "description": "Drop the start lens"}
        return [Step((self._shell(f"{KIT} portfolio list"),)), Step(((("bash", "pwsh"), seed),)),
                Step((self._shell(f"{KIT} portfolio close --expect 3"),))]

    def alone(self) -> list[Step]:
        out = []
        for number, change in enumerate(CHANGES):
            out += [Step((self._design(change),)), Step((self._measure(change),)), self._select(number, change)]
        return out + self._end()

    def shared(self, number: int, give, brief_of, finish) -> list[Step]:
        out, waits = [], ()
        for n, change in enumerate(CHANGES):
            actor, task = f"{change}-{number}", f"measure-{change}"
            brief = brief_of(actor, Step((*self.files(), self._design(change))), Step((self._measure(change),)),
                             Step((finish(task),)), material=False)
            out += [Step((give(managed.SPECIALISTS[n], task, brief), self._design(change)), until=waits)]
            waits = (actor,)
            select = self._select(n, change)
            out.append(Step(select.calls, until=waits))
        return out + self._end()


def unplanned(first_stop, cuts: dict) -> str | None:
    """Why a delivery is not the scripted one. Without this a run whose edits were all refused would still pass: it
    delivers the start lens, settled and evaluated."""
    if first_stop != "closed":
        return f"the first stop is {first_stop}, not closed"
    first, last = cuts.get("0") or [], cuts.get("100") or []
    if len(first) == 1 and len(last) == 2 and first[0] not in last:
        return None
    return f"the cuts hold {cuts}, not the start lens at first and both designs without it in the end"


def rehearse(out, *, bundle, arm="Full", isolate=True, wall_limit_s=600, revision=None) -> dict:
    """One managed run, then the blind evaluation of what it delivered."""
    tools, out, began = Tools(bundle), clean_folder(out), time.monotonic()
    if not (tools.root / HOST_FILE).is_file():
        raise TrialError(f"this folder has no {HOST_FILE}: its runtime cannot meter a run")
    engine = tools.engine(revision)
    probe = clean_folder(out / "probe")
    one = design_work.cost_probe(tools, probe, design_work.team_environment(tools, clean_folder(probe / "process"), arm))
    budget_us = round(one * MEASUREMENTS)
    trial = managed.rehearse(tools.root, out / "trial", identity=launcher.inspect_bundle(tools.root), stop=threading.Event(), teams=1,
                             arm=arm, rounds=1, max_calls=4, history_bytes=16_384, manifest_env=MANIFEST_ENV, trial_id="joined",
                             wall_limit_s=wall_limit_s, host_plugins=host_rows(LENS), meter="host", numerical_job=DesignWork.job,
                             work=DesignWork(), budget_us=budget_us)
    host = out / "trial/t1/round-1/host"
    observed = read_json(host / "observation.json") if (host / "observation.json").is_file() else {}
    delivered = observed.get("delivery") or {}
    errors = trial["host"]["errors"]
    if errors or delivered.get("state") != "settled" or not (host / "delivery/ledger.json").is_file():
        raise TrialError(f"the managed run left no settled delivery: {errors or json.dumps(delivered)[:600]}")
    env = design_work.team_environment(tools, clean_folder(out / "process"), arm)
    env["OS_OPTICS_FAREMA"] = json.dumps(launcher.MANAGED_ASSIGNMENT[arm], sort_keys=True)
    # the receipts of the meter itself, not those that the host wrote into the ledger
    receipts = tools.execute("numerical_jobs receipts", tools.argv("os_optics_kit.numerical_jobs", "receipts", host / "meter/meter"),
                             env=env, cwd=host)[1]["receipts"]
    delivery = host / "delivery"
    head = read_json(delivery / "ledger.json")["events"][-1]["id"]
    view = blind.read_cuts(tools, delivery, env=env, head=head)
    if view["view"] is None:
        raise TrialError(f"the exported ledger cannot be replayed: {view['reason']}")
    check = design_work.check_delivery(delivery, budget_us, receipts, view["view"]["snapshots"])
    if why := unplanned(observed.get("first_stop"), check["expected"]):
        raise TrialError(f"the team's edits did not all arrive: {why}")
    after = blind.follow(tools, out, delivery, env=env, engine=engine, head=head, isolate=isolate,
                         private=[out / name for name in ("trial", "analyst", "process", "probe")])
    run, evaluation = trial["host"]["runs"]["t1"][0], after["evaluation"]
    document = {
        "schema": "os-optics.trial-joined.v1", "arm": arm, "bundle": trial["host"]["bundle"], "engine_revision": engine["revision"],
        "steps": {"agent host, its policy, meter, ledger and observer": "real", "model": "synthetic: a script on loopback",
                  "optical measurements and their CPU time": "real",
                  "CPU limits": "measured and applied by the host at the local boundary, not strictly enforced",
                  "independent evaluation": "real, reduced: it qualifies nothing" if evaluation["synthetic"] is False and set(
                      evaluation["states"]) == {"COMPLETE"} else "incomplete or synthetic",
                  "evaluator kept apart": {True: "observed", False: "not separated", None: "unknown"}[evaluation["isolation"]["separated"]]},
        "budget_us": budget_us, "cost_probe_us": one, "controls": run["controls"], "concurrency": run["concurrency"],
        "behaviour": trial["behaviour"], "checks": trial["checks"],
        "observation": {k: v for k, v in observed.items() if k != "artifact_refs"}, "check": check,
        "jobs": [{k: e["args"].get(k) for k in ("job", "status", "verified", "user_us", "system_us", "wall_us")}
                 for e in read_ndjson(host / "events.ndjson")
                 if e.get("action") == "receipt" and e["args"].get("status") != "running"],
        **after, "commands": tools.calls, "wall_s": round(time.monotonic() - began, 2)}
    write_json(out / "report.json", document)
    if after["leaks"]["found"]:
        raise TrialError(f"the evaluator's folder names the search: {after['leaks']['found'][:3]}")
    return document


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="runtime_trials.joined", description=__doc__.split("\n")[0])
    parser.add_argument("--bundle", type=Path, required=True, help="a portable folder whose runtime has the run host")
    parser.add_argument("--out", type=Path, required=True, help="a new folder for all evidence")
    parser.add_argument("--arm", choices=tuple(launcher.MANAGED_ASSIGNMENT), default="Full")
    parser.add_argument("--engine-revision", help="commit of the published Engine in the folder (the one of its release tag)")
    args = parser.parse_args(argv)
    try:
        document = rehearse(args.out, bundle=args.bundle, arm=args.arm, revision=args.engine_revision)
    except (TrialError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"report": str(args.out / "report.json"), "behaviour": document["behaviour"],
                      "first_stop": document["observation"].get("first_stop"), "status": document["observation"].get("status"),
                      "controls": {k: v["state"] for k, v in document["controls"].items()}, "cuts": document["check"]["expected"],
                      "spend": document["check"]["spend"], "states": document["evaluation"]["states"],
                      "evaluator_separated": document["evaluation"]["isolation"]["separated"],
                      "leaks": len(document["leaks"]["found"]), "wall_s": document["wall_s"]}, indent=1))
    return 1 if document["behaviour"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
