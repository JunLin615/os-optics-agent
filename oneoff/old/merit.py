"""Multi-stage optimization of a custom merit function on the kit's evaluation adapter.

    python scripts/merit.py SPEC.json [--name NAME] [--branch BRANCH] [-m MSG] [--parent REF]...
                            [--no-commit] [--overwrite]

SPEC (``os-optics-agent.merit-spec`` v1; paths relative to the spec):

    {"schema": "os-optics-agent.merit-spec", "schema_version": 1, "project": "P.json",
     "variables":   [{"name": "l2_x", "unit": "mm", "nominal": 100, "bounds": [80, 120], "scale": 1,
                      "ops": [{"op": "set_component_pose", "instance_id": "L2", "position_mm": ["$value", 0, 0]}]}],
     "objectives":  [{"name": "waist", "source": {"target": "output_waist"}, "goal": 5.0, "scale": 0.05}],
     "constraints": [{"name": "collimated", "source": {"target": "collimation"}, "maximum": 1e-4, "scale": 1e-5}],
     "stages": [{"name": "spacing", "variables": ["l2_x"], "method": "bounded", "max_evaluations": 40},
                {"name": "all", "variables": ["l2_x", "r2"], "method": "Powell", "max_evaluations": 120}]}

Sources, goals and scales are those of ``os-optics-kit optimize`` (``os-optics-kit skills show optimize``). Each
stage varies its variables from the best point so far and holds the rest; ``method`` is ``bounded`` (one variable),
``Powell`` or ``Nelder-Mead``. The merit is ``merit()`` below: edit it for another figure of merit. Every evaluation
goes through one ``EvaluationSession`` of the engine; nothing is ray traced here.

Writes results/merit/NAME/{history.jsonl, result.json, best-project.json with its modulator pattern files, best-run/}
and commits the best Project with its run. Prints one JSON line. Exit: 0 best point feasible, 1 not feasible, 4 refused spec.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import RESULTS, ScriptError, commit_node, emit, fail, fresh_dir, rel, run_project  # noqa: E402

METHODS = ("bounded", "Powell", "Nelder-Mead")


def merit(result: dict[str, Any]) -> float:
    """Figure of merit of one adapter result (lower is better).

    Default: the adapter's residual objective, i.e. the weighted squared objective errors plus the squared
    constraint violations. An invalid candidate (refused edit, engine error, unavailable quantity) is large.
    """
    value = result.get("residual_objective")
    if not result.get("valid") or value is None or not math.isfinite(value):
        return 1e12
    return float(value)


def load_spec(path: Path) -> dict[str, Any]:
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScriptError("SPEC_INVALID", f"{path}: {exc}") from exc
    if spec.get("schema") != "os-optics-agent.merit-spec" or spec.get("schema_version") != 1:
        raise ScriptError("SPEC_INVALID", "schema must be os-optics-agent.merit-spec, schema_version 1")
    names = [v.get("name") for v in spec.get("variables") or []]
    if not names or len(set(names)) != len(names):
        raise ScriptError("SPEC_INVALID", "variables: give at least one, with unique names")
    for var in spec["variables"]:
        if "nominal" not in var:
            raise ScriptError("SPEC_INVALID", f"variable {var['name']}: give its nominal (the base Project's value)")
    stages = spec.get("stages") or [{"name": "all", "variables": names, "method": "Powell"}]
    for stage in stages:
        unknown = set(stage.get("variables") or []) - set(names)
        if not stage.get("variables") or unknown:
            raise ScriptError("SPEC_INVALID", f"stage {stage.get('name')}: unknown or missing variables {sorted(unknown)}")
        if stage.get("method", "Powell") not in METHODS:
            raise ScriptError("SPEC_INVALID", f"stage {stage.get('name')}: method must be one of {METHODS}")
        if stage.get("method") == "bounded" and len(stage["variables"]) != 1:
            raise ScriptError("SPEC_INVALID", f"stage {stage.get('name')}: method bounded takes one variable")
    spec["stages"] = stages
    return spec


def copy_patterns(project: dict[str, Any], source: Path, target: Path) -> None:
    """The modulator pattern files of ``project`` from folder ``source`` to ``target``: a Project names them without a
    folder, and the Engine reads them beside it."""
    for component in project["components"]:
        pattern = component.get("modulator_pattern") or {}
        for item in (pattern, *(pattern.get("subpixel_fields") or [])):
            if item.get("file_name"):
                shutil.copyfile(source / item["file_name"], target / item["file_name"])


def build_adapter(spec: dict[str, Any], base: Path):
    from os_optics.local import EvaluationSession
    from os_optics_kit.study.evaluation_adapter import Adapter, Constraint, Objective, Problem, Variable

    project = json.loads(base.read_text(encoding="utf-8"))
    variables = [Variable(v["name"], v["ops"], tuple(v["bounds"]), nominal=float(v["nominal"]),
                          scale=float(v.get("scale", 1.0)), unit=v.get("unit")) for v in spec["variables"]]
    objectives = [Objective(o["name"], o["source"], goal=float(o.get("goal", 0.0)), scale=float(o.get("scale", 1.0)),
                            weight=float(o.get("weight", 1.0))) for o in spec.get("objectives") or []]
    constraints = [Constraint(c["name"], c["source"], minimum=c.get("minimum"), maximum=c.get("maximum"),
                              scale=float(c.get("scale", 1.0))) for c in spec.get("constraints") or []]
    try:
        return Adapter(Problem(project=project, variables=variables, objectives=objectives, constraints=constraints),
                       EvaluationSession(pattern_dir=base.parent))
    except Exception as exc:  # noqa: BLE001 - ProblemError and engine refusals become one refusal line
        raise ScriptError("SPEC_INVALID", f"{type(exc).__name__}: {exc}") from exc


def optimize(adapter, spec: dict[str, Any], history_path: Path) -> tuple[dict[str, float], dict[str, Any], list[dict]]:
    from scipy.optimize import minimize, minimize_scalar

    bounds = dict(zip([v["name"] for v in spec["variables"]], adapter.bounds()))
    best_x = {v["name"]: float(v["nominal"]) for v in spec["variables"]}
    best = {"merit": math.inf, "result": None}
    evaluations = 0
    stage_reports = []
    with history_path.open("w", encoding="utf-8") as history:

        def score(x: dict[str, float], stage: str) -> float:
            nonlocal evaluations
            evaluations += 1
            result = adapter.evaluate(x).as_dict()
            value = merit(result)
            history.write(json.dumps({"n": evaluations, "stage": stage, "x": x, "merit": value,
                                      "feasible": result.get("feasible"), "valid": result.get("valid")},
                                     allow_nan=False, default=str) + "\n")
            if value < best["merit"]:
                best.update(merit=value, result=result)
                best_x.update(x)
            return value

        score(dict(best_x), "nominal")
        for stage in spec["stages"]:
            names, method = stage["variables"], stage.get("method", "Powell")
            budget = int(stage.get("max_evaluations", 60))
            start = dict(best_x)
            before = best["merit"]

            def f(values, names=names, start=start, stage=stage["name"]):
                x = dict(start)
                x.update({n: float(v) for n, v in zip(names, values if hasattr(values, "__len__") else [values])})
                return score(x, stage)

            if method == "bounded":
                lo, hi = bounds[names[0]]
                minimize_scalar(lambda v: f([v]), bounds=(lo, hi), method="bounded", options={"maxiter": budget, "xatol": 1e-6})
            else:
                minimize(f, [start[n] for n in names], method=method, bounds=[bounds[n] for n in names],
                         options={"maxfev": budget, "xtol": 1e-6, "ftol": 1e-12} if method == "Powell"
                         else {"maxfev": budget, "xatol": 1e-6, "fatol": 1e-12})
            stage_reports.append({"stage": stage["name"], "method": method, "variables": names,
                                  "merit_before": before, "merit_after": best["merit"]})
    return best_x, {"merit": best["merit"], "result": best["result"], "evaluations": evaluations}, stage_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--name")
    parser.add_argument("--branch")
    parser.add_argument("-m", "--message")
    parser.add_argument("--parent", action="append", default=[])
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        spec = load_spec(args.spec)
        base = (args.spec.parent / spec["project"]).resolve()
        if not base.is_file():
            raise ScriptError("PROJECT_NOT_FOUND", f"{rel(base)} is not a file")
        name = args.name or args.spec.stem
        out = fresh_dir(RESULTS / "merit" / name, args.overwrite)
        out.mkdir(parents=True, exist_ok=True)
        adapter = build_adapter(spec, base)
        best_x, best, stages = optimize(adapter, spec, out / "history.jsonl")
        if best["result"] is None or not best["result"].get("valid"):
            reason = (best["result"] or {}).get("reason") or {}  # of the nominal candidate, the first of equals
            raise ScriptError("NO_VALID_CANDIDATE", "no candidate could be evaluated",
                              reason=str(reason.get("message"))[:600], history=rel(out / "history.jsonl"))
        best_project = out / "best-project.json"
        candidate = adapter.candidate(best_x)
        copy_patterns(candidate, base.parent, out)
        best_project.write_text(json.dumps(candidate, indent=1) + "\n", encoding="utf-8")
        feasible = best["result"].get("feasible")
        (out / "result.json").write_text(json.dumps({"schema": "os-optics-agent.merit-result", "schema_version": 1,
                                                     "best": best_x, "merit": best["merit"], "feasible": feasible,
                                                     "evaluations": best["evaluations"], "stages": stages,
                                                     "candidate": best["result"]}, indent=1, default=str) + "\n",
                                         encoding="utf-8")
        run_dir = out / "best-run"
        check = run_project(best_project, run_dir)
    except ScriptError as exc:
        return fail(exc)
    except Exception as exc:  # noqa: BLE001 - anything unexpected is still one JSON line, not a traceback
        return fail(ScriptError("UNEXPECTED", f"{type(exc).__name__}: {exc}"[:400]))
    payload = {"status": "DONE", "out": rel(out), "best": {k: round(v, 9) for k, v in best_x.items()},
               "merit": best["merit"], "feasible": feasible, "evaluations": best["evaluations"],
               "stages": [{"stage": s["stage"], "merit": s["merit_after"]} for s in stages],
               "best_project": rel(best_project), "run": rel(run_dir),
               "requirement_outcome": check["requirement_outcome"], "targets": check["targets"]}
    if not args.no_commit and check["execution"] == "COMPLETED":
        payload["node"] = commit_node(best_project, run=run_dir, branch=args.branch, parents=args.parent,
                                      message=args.message or f"merit {name}: best of {best['evaluations']} evaluations")
    emit(payload, overflow_name=f"merit-{name}")
    return 0 if feasible else 1


if __name__ == "__main__":
    sys.exit(main())
