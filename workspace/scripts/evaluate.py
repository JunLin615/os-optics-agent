"""Evaluate a Project with the engine and commit it as a design-tree node.

    python scripts/evaluate.py P.json [--name NAME] [--branch BRANCH] [-m MSG] [--parent REF]...
                               [--artifact ROLE=FILE]... [--no-commit] [--overwrite]

Runs ``os-optics project run P.json --out-dir results/runs/NAME`` (its stdout goes to results/runs/NAME.log), reads
the run with ``os-optics-kit summary`` and commits the Project with ``os-optics-kit node commit --run``. Without
the kit's ``node`` command the commit is recorded in results/pending-nodes.jsonl. A Project with configurations is
summarized per configuration (targets read ``<configuration>/<target>``). Prints one JSON line.
Exit: 0 every target met (or none declared), 1 a target unmet or undecided, 4 refused input or failed run.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import RESULTS, ScriptError, commit_node, emit, fail, fresh_dir, rel, run_project  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--name", help="run name under results/runs (default: the Project's file stem)")
    parser.add_argument("--branch", help="design-tree branch for the node")
    parser.add_argument("-m", "--message", help="node message (default: 'evaluate NAME')")
    parser.add_argument("--parent", action="append", default=[], help="parent node ref (repeatable)")
    parser.add_argument("--artifact", action="append", default=[], help="ROLE=FILE evidence for the node (repeatable)")
    parser.add_argument("--no-commit", action="store_true", help="evaluate only")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing run of the same name")
    args = parser.parse_args(argv)
    try:
        project = args.project.resolve()
        if not project.is_file():
            raise ScriptError("PROJECT_NOT_FOUND", f"{args.project} is not a file")
        name = args.name or project.stem
        run_dir = fresh_dir(RESULTS / "runs" / name, args.overwrite)
        result = run_project(project, run_dir)
    except ScriptError as exc:
        return fail(exc)
    payload = {"project": rel(project), "run": rel(run_dir), **result}
    if not args.no_commit and result["execution"] == "COMPLETED":
        payload["node"] = commit_node(project, run=run_dir, branch=args.branch, parents=args.parent,
                                      message=args.message or f"evaluate {name}", artifacts=args.artifact)
    emit(payload, overflow_name=f"evaluate-{name}")
    return 0 if result["requirement_outcome"] in ("PASS", "NOT_APPLICABLE") else 1


if __name__ == "__main__":
    sys.exit(main())
