"""Run a kit parameter sweep and commit its best sample as a design-tree node.

    python scripts/sweep.py SPEC.json [--name NAME] [--base P.json] [--workers N|auto] [--branch BRANCH]
                            [-m MSG] [--parent REF]... [--no-commit] [--overwrite]

Runs ``os-optics-kit sweep SPEC.json --out results/sweeps/NAME --ray-data summary --workers auto`` (full stdout in
results/sweeps/NAME.log; table.csv and every sample under the study directory), then commits the best sample's
Project with its run. SPEC follows the kit's sweep spec (``os-optics-kit skills show sweep``); give it an
``objective`` so the kit ranks the samples. Prints one JSON line.
Exit: 0 a best feasible sample, 1 none feasible, 4 refused spec or failed study.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import RESULTS, ScriptError, commit_node, emit, fail, fresh_dir, kit_step, log_of, rel  # noqa: E402


def compact_best(best: dict | None) -> dict | None:
    if not best:
        return None
    params = {name: entry.get("value") if isinstance(entry, dict) else entry
              for name, entry in (best.get("parameters") or {}).items()}
    objective = best.get("objective") or {}
    return {"sample_id": best.get("sample_id"), "outcome": best.get("outcome"), "parameters": params,
            "objective": {"column": objective.get("column"), "value": objective.get("value"), "unit": objective.get("unit")}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--name", help="study name under results/sweeps (default: the spec's file stem)")
    parser.add_argument("--base", type=Path, help="base Project (overrides the spec's base_project)")
    parser.add_argument("--workers", default="auto", help="worker processes: N, or auto (default: the kit picks at most "
                        "4, as the samples and the machine allow); results do not depend on it")
    parser.add_argument("--branch", help="design-tree branch for the best sample's node")
    parser.add_argument("-m", "--message", help="node message")
    parser.add_argument("--parent", action="append", default=[], help="parent node ref (repeatable)")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.spec.is_file():
            raise ScriptError("SPEC_NOT_FOUND", f"{args.spec} is not a file")
        name = args.name or args.spec.stem
        study = fresh_dir(RESULTS / "sweeps" / name, args.overwrite)
        cmd: list = ["sweep", args.spec.resolve(), "--out", study, "--ray-data", "summary", "--workers", args.workers]
        if args.base:
            cmd += ["--base", args.base.resolve()]
        code, out, err = kit_step(*cmd, log=log_of(study))
        if isinstance(out, dict) and out.get("no_result"):  # every sample ended in ERROR: the kit exits 4 (after 0.10.0)
            first = out["no_result"].get("first") or {}
            problems = (first.get("error") or {}).get("problems") or []
            raise ScriptError("NO_RESULT", "no sample could be evaluated; samples/*/sample.json states each error",
                              study=rel(study), errors=out["no_result"].get("errors"), first={
                                  "sample_id": first.get("sample_id"),
                                  "problems": [str(p.get("message"))[:400] for p in problems[:3]]})
        if not isinstance(out, dict) or code not in (0, 1):
            raise ScriptError("SWEEP_FAILED", f"os-optics-kit sweep exited {code}", stderr=err, log=rel(log_of(study)))
    except ScriptError as exc:
        return fail(exc)
    counts = out.get("counts") or {}
    best = compact_best(out.get("best"))
    payload = {"status": out.get("status"), "study": rel(study), "requested": counts.get("requested"),
               "by_outcome": {k: v for k, v in (counts.get("by_outcome") or {}).items() if v},
               "feasible": out.get("feasible"), "best": best, "no_feasible": out.get("no_feasible") is not None}
    if best and not args.no_commit:
        sample = study / "samples" / best["sample_id"]
        run = sample / "run"
        payload["node"] = commit_node(sample / "project.json", run=run if (run / "manifest.json").exists() else None,
                                      branch=args.branch, parents=args.parent,
                                      message=args.message or f"sweep {name}: best sample {best['sample_id']}")
        payload["best"]["project"] = rel(sample / "project.json")
    emit(payload, overflow_name=f"sweep-{name}")
    return 0 if best and code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
