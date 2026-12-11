"""Score one unattended workflow run of a benchmark case, deterministically, with the pinned engine.

    python tools/score_run.py WORKSPACE --task benchmarks/CASE [--variant V] [--trace FILE]
                              [--trace-format F] [--events FILE] [--run-meta FILE]
                              [--out FILE] [--run FILE --result-record FILE --run-record FILE]

Dispatches on ``task.json``: ``"scorer": "oseval"`` cases go to ``benchmarks/oseval/scorer.py``; the C1 case
(beam-expander) keeps its own ``verify.py``. Both write an ``os-optics-agent.verify-result`` (default
``WORKSPACE/results/score.json``). With ``--run`` (a JSON file of run facts: run_id, system, agent_identity, tokens,
wall_time_seconds, tools, ...) it also writes the os-optics-bench result record and run record
(``benchmarks/oseval/record.py``). Prints one JSON line; exit 0 PASS, 1 FAIL, 2 UNRESOLVED, 4 usage error.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
from oseval.trace_audit import FORMATS  # noqa: E402


def score(task_dir: Path, workspace: Path, variant: str | None = None, trace: Path | None = None,
          trace_options: dict | None = None) -> dict:
    task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    variant = variant or next(iter(task["variants"]))
    if variant not in task["variants"]:
        raise ValueError(f"{task['case_id']} has no variant {variant!r} (has {sorted(task['variants'])})")
    if task.get("scorer") == "oseval":
        from oseval.scorer import score as oseval_score

        return oseval_score(task_dir, workspace, variant, trace, trace_options)
    spec = importlib.util.spec_from_file_location(f"verify_{task['case_id'].replace('-', '_')}", task_dir / "verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify(workspace, variant, trace)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--task", type=Path, required=True, help="benchmarks/<case> (holds task.json)")
    parser.add_argument("--variant")
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--trace-format", default="auto", choices=("auto",) + FORMATS)
    parser.add_argument("--events", type=Path, help="dsh --json stdout events of the run (DSH traces)")
    parser.add_argument("--run-meta", type=Path, help='process facts {"timed_out": bool, "signal": str|null}')
    parser.add_argument("--out", type=Path)
    parser.add_argument("--run", type=Path, help="run facts (JSON) for the bench records")
    parser.add_argument("--result-record", type=Path)
    parser.add_argument("--run-record", type=Path)
    args = parser.parse_args(argv)
    if not args.workspace.is_dir() or not (args.task / "task.json").is_file():
        print(json.dumps({"status": "ERROR", "error": "WORKSPACE must be a directory and --task a case directory"}))
        return 4
    task = json.loads((args.task / "task.json").read_text(encoding="utf-8"))
    options = None
    if task.get("scorer") == "oseval":
        variant = task["variants"].get(args.variant or next(iter(task["variants"]))) or {}
        brief = args.task / variant["brief"] if variant.get("brief") else None
        options = {"fmt": args.trace_format, "events": args.events,
                   "brief": brief.read_text(encoding="utf-8") if brief and brief.is_file() else None,
                   "run_meta": json.loads(args.run_meta.read_text(encoding="utf-8")) if args.run_meta else None}
    try:
        result = score(args.task.resolve(), args.workspace.resolve(), args.variant, args.trace, options)
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}))
        return 4
    out = args.out or args.workspace / "results" / "score.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8")
    written = {"verify_result": str(out)}
    if args.run:
        from oseval.record import result_record, run_record

        facts = json.loads(args.run.read_text(encoding="utf-8"))
        verdict = json.loads(json.dumps(result, default=str))
        brief = args.task / task["variants"][verdict["variant"]]["brief"]
        try:
            docs = ((args.result_record, result_record(verdict, facts)),
                    (args.run_record, run_record(verdict, facts, brief) if args.run_record else None))
        except ValueError as exc:
            print(json.dumps({"status": "ERROR", "error": str(exc)}))
            return 4
        for path, doc in docs:
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
                written[path.name] = str(path)
    print(json.dumps({"outcome": result["outcome"], "case_id": result["case_id"], "variant": result["variant"],
                      "failure_mode": result["failure_mode"],
                      "scores": {k: result["scores"][k] for k in ("raw_total", "capped_total")},
                      "failed": [r["check_id"] for r in result["validator_results"] if r["status"] == "fail"],
                      "unresolved": [r["check_id"] for r in result["validator_results"] if r["status"] == "unresolved"],
                      "written": written}, separators=(",", ":"), default=str))
    return {"PASS": 0, "FAIL": 1}.get(result["outcome"], 2)


if __name__ == "__main__":
    sys.exit(main())
