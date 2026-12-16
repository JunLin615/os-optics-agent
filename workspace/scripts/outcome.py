"""Write or check deliverable/outcome.json, the terminal outcome of a design session.

    python scripts/outcome.py write --status DELIVERED|INFEASIBLE|BLOCKED --summary TEXT --run RUN
                                    [--project deliverable/project.json] [--reason TARGET=TEXT]...
                                    [--requirement JSON]... [--assumption TEXT]... [--node ID[@BRANCH]]...
                                    [--evidence PATH]... [--blocker TEXT] [--out deliverable/outcome.json]
    python scripts/outcome.py check [deliverable/outcome.json]

'write' reads the run's targets (value, unit, assessment) as the requirements, adds --requirement entries for
brief requirements no target measures ({"id": .., "value": .., "unit": .., "assessment": .., "reason": ..}),
lists committed nodes (--node) and the nodes still pending kit#137 (results/pending-nodes.jsonl), and records the
engine and catalog of the run. Every RUN given is evidence; the first is the run of the delivered Project.
A target whose id starts with 'assumed_' is the agent's working choice (a threshold it picked to steer a search), not
a requirement: it is listed under the assumptions with its value and assessment, never as a requirement.
It refuses an outcome that does not hold together:
  DELIVERED   the Project's hash equals the first run's, every requirement is MET or NOT_APPLICABLE, and the
              delivered Project carries no 'assumed_' target (remove it and rerun)
  INFEASIBLE  at least one requirement is UNMET or INDETERMINATE, each with a reason
  BLOCKED     --blocker names the missing capability
Schema: schemas/outcome.v1.schema.json. Prints one JSON line. Exit: 0 written/valid, 1 check found problems,
4 refused.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import PENDING_NODES, WORKSPACE, ScriptError, emit, fail, project_hash, rel, run_summary  # noqa: E402

STATUSES = ("DELIVERED", "INFEASIBLE", "BLOCKED")
ASSESSMENTS = ("MET", "UNMET", "INDETERMINATE", "NOT_APPLICABLE", "NOT_EVALUATED")
WORKING_CHOICE = "assumed_"  # id prefix of a target the agent chose to steer a search (never a user requirement)
FIELDS = ("schema", "schema_version", "status", "summary", "project", "runs", "requirements", "assumptions",
          "nodes", "evidence", "engine", "catalog")


def resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else WORKSPACE / path


def confined(path: Any) -> bool:
    """True for a relative path that stays inside the workspace (the verifier reads nothing else)."""
    return isinstance(path, str) and bool(path) and not Path(path).is_absolute() and ".." not in Path(path).parts \
        and ":" not in path


def working_choice(target_id: Any) -> bool:
    """True for the id of an agent-chosen target; a configuration run names it `<configuration>/<id>`."""
    return isinstance(target_id, str) and target_id.rsplit("/", 1)[-1].startswith(WORKING_CHOICE)


def problems_of(doc: dict[str, Any]) -> list[str]:
    """Structural and consistency problems of an outcome document (empty when it holds together)."""
    found = [f"missing field {name}" for name in FIELDS if name not in doc]
    if found:
        return found
    if doc["schema"] != "os-optics-agent.outcome" or doc["schema_version"] != 1:
        found.append("schema must be os-optics-agent.outcome, schema_version 1")
    status = doc["status"]
    if status not in STATUSES:
        found.append(f"status must be one of {STATUSES}")
    if not isinstance(doc["summary"], str) or not doc["summary"].strip():
        found.append("summary is empty")
    for name in ("requirements", "runs", "evidence", "assumptions", "nodes"):
        if not isinstance(doc[name], list):
            found.append(f"{name} must be a list")
    reqs = doc["requirements"] if isinstance(doc["requirements"], list) else []
    for req in reqs:
        if not isinstance(req, dict) or not req.get("id"):
            found.append("requirement without an id")
        elif req.get("assessment") not in ASSESSMENTS:
            found.append(f"requirement {req['id']}: assessment must be one of {ASSESSMENTS}")
        if isinstance(req, dict) and (working_choice(req.get("id")) or working_choice(req.get("target"))):
            found.append(f"requirement {req.get('id')}: an '{WORKING_CHOICE}' target is a working choice, "
                         "not a requirement")
    for path in doc["evidence"] if isinstance(doc["evidence"], list) else []:
        if not confined(path):
            found.append(f"evidence {path!r}: give a path inside the workspace, relative to it")
        elif not resolve(path).exists():
            found.append(f"evidence {path} does not exist")
    runs = [r for r in doc["runs"] if isinstance(r, dict)] if isinstance(doc["runs"], list) else []
    if isinstance(doc["runs"], list) and len(runs) != len(doc["runs"]):
        found.append("each run must be an object")
    for run in runs:
        if not confined(run.get("path")) or not (resolve(run["path"]) / "manifest.json").is_file():
            found.append(f"run {run.get('path')} is not a saved run")
    reqs = [r for r in reqs if isinstance(r, dict)]
    if status == "DELIVERED":
        project = doc["project"] if isinstance(doc["project"], dict) else {}
        if not confined(project.get("path")) or not resolve(project["path"]).is_file():
            found.append("DELIVERED needs the delivered Project file")
        elif not runs:
            found.append("DELIVERED needs a run of the delivered Project")
        elif not project.get("hash") or project.get("hash") != runs[0].get("project_hash"):
            found.append("the first run is not a run of the delivered Project (content hashes differ); rerun it")
        elif project_hash(resolve(project["path"])) != project["hash"]:
            found.append("the delivered Project changed after this outcome was written; rerun it and write again")
        open_reqs = [r.get("id") for r in reqs if r.get("assessment") not in ("MET", "NOT_APPLICABLE")]
        if open_reqs:
            found.append(f"DELIVERED with requirements not MET: {open_reqs}")
        if not reqs:
            found.append("DELIVERED with no requirements")
    elif status == "INFEASIBLE":
        unmet = [r for r in reqs if r.get("assessment") in ("UNMET", "INDETERMINATE")]
        if not unmet:
            found.append("INFEASIBLE names no UNMET or INDETERMINATE requirement")
        found += [f"requirement {r.get('id')}: give the reason it cannot be met" for r in unmet
                  if not str(r.get("reason") or "").strip()]
    elif status == "BLOCKED" and not str(doc.get("blocker") or "").strip():
        found.append("BLOCKED needs --blocker naming the missing capability")
    return found


def run_record(run: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    code, summary, err = run_summary(run)
    if not isinstance(summary, dict):
        raise ScriptError("SUMMARY_FAILED", f"os-optics-kit summary {rel(run)} failed", stderr=err)
    identity = summary.get("identity") or {}
    record = {"path": rel(run), "project_hash": identity.get("project_hash"),
              "result_hash": identity.get("result_hash"), "requirement_outcome": summary.get("requirement_outcome")}
    return record, summary


def pending_nodes() -> list[dict[str, Any]]:
    if not PENDING_NODES.is_file():
        return []
    nodes = []
    for line in PENDING_NODES.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        nodes.append({"id": None, "branch": item.get("branch"), "status": "PENDING_KIT_NODE",
                      "project_hash": item.get("project_hash")})
    return nodes


def write(args: argparse.Namespace) -> int:
    runs, summaries = [], []
    for run in args.run:
        record, summary = run_record(resolve(run).resolve())
        runs.append(record)
        summaries.append(summary)
    malformed = [item for item in args.reason if "=" not in item or not item.split("=", 1)[0].strip()]
    if malformed:
        raise ScriptError("BAD_ARGUMENT", f"--reason takes ID=TEXT; got {malformed[0]!r}")
    reasons = dict(item.split("=", 1) for item in args.reason)
    requirements, working = [], []
    if summaries:
        for target in summaries[0].get("targets") or []:
            tid = target.get("id")
            if working_choice(tid):
                working.append(target)
                continue
            requirements.append({"id": tid, "target": tid, "value": target.get("value"), "unit": target.get("unit"),
                                 "assessment": target.get("assessment"), "reason": reasons.pop(tid, None)})
    if working and args.status == "DELIVERED":
        raise ScriptError("WORKING_CHOICE_DELIVERED", "the delivered Project carries agent-chosen targets; remove them "
                          "from it and rerun it before delivering", targets=[t.get("id") for t in working])
    unit = lambda t: f" {t['unit']}" if t.get("unit") else ""  # noqa: E731
    assumptions = [f"working choice {t.get('id')} (agent-chosen, not a requirement): value {t.get('value')}{unit(t)}, "
                   f"{t.get('assessment')} in {runs[0]['path']}" for t in working] + list(args.assumption)
    for text in args.requirement:
        try:
            item = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ScriptError("REQUIREMENT_INVALID", f"--requirement is not JSON: {exc}") from exc
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ScriptError("REQUIREMENT_INVALID", "--requirement takes a JSON object with a string id")
        item.setdefault("value", None)
        item.setdefault("unit", None)
        item.setdefault("reason", reasons.pop(item.get("id"), None))
        requirements.append(item)
    if reasons:
        raise ScriptError("REASON_UNMATCHED", f"--reason names no requirement: {sorted(reasons)}")
    nodes = [{"id": ref.split("@", 1)[0], "branch": ref.split("@", 1)[1] if "@" in ref else None,
              "status": "COMMITTED"} for ref in args.node] + pending_nodes()
    project = None
    if args.project:
        path = resolve(args.project)
        project = {"path": rel(path), "hash": project_hash(path) if path.is_file() else None}
    identity = (summaries[0].get("identity") or {}) if summaries else {}
    doc = {"schema": "os-optics-agent.outcome", "schema_version": 1, "status": args.status,
           "summary": args.summary, "project": project, "runs": runs, "requirements": requirements,
           "assumptions": assumptions, "nodes": nodes,
           "evidence": [r["path"] for r in runs] + [rel(resolve(p)) for p in args.evidence],
           "engine": {"version": identity.get("engine_version"), "build_id": identity.get("engine_build_id")},
           "catalog": identity.get("catalog_version"), "blocker": args.blocker}
    found = problems_of(doc)
    if found:
        raise ScriptError("OUTCOME_INCONSISTENT", "the outcome does not hold together", problems=found)
    out = resolve(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    emit({"status": "WRITTEN", "out": rel(out), "outcome": args.status,
          "requirements": {r["id"]: r["assessment"] for r in requirements}, "nodes": len(nodes)})
    return 0


def check(args: argparse.Namespace) -> int:
    path = resolve(args.file)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScriptError("OUTCOME_UNREADABLE", f"{rel(path)}: {exc}") from exc
    found = problems_of(doc) if isinstance(doc, dict) else ["not a JSON object"]
    emit({"status": "VALID" if not found else "INVALID", "file": rel(path), "outcome": doc.get("status"),
          "problems": found})
    return 0 if not found else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--status", required=True, choices=STATUSES)
    w.add_argument("--summary", required=True)
    w.add_argument("--run", action="append", default=[], help="saved run; the first backs the requirements")
    w.add_argument("--project", default="deliverable/project.json")
    w.add_argument("--reason", action="append", default=[], metavar="ID=TEXT")
    w.add_argument("--requirement", action="append", default=[], metavar="JSON")
    w.add_argument("--assumption", action="append", default=[])
    w.add_argument("--node", action="append", default=[], metavar="ID[@BRANCH]")
    w.add_argument("--evidence", action="append", default=[])
    w.add_argument("--blocker")
    w.add_argument("--out", default="deliverable/outcome.json")
    c = sub.add_parser("check")
    c.add_argument("file", nargs="?", default="deliverable/outcome.json")
    args = parser.parse_args(argv)
    try:
        return write(args) if args.command == "write" else check(args)
    except ScriptError as exc:
        return fail(exc)


if __name__ == "__main__":
    sys.exit(main())
