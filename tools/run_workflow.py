"""Run one C2 brief on a preconfigured, isolated optical design host."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from importlib.metadata import version
from pathlib import Path

from score_run import ROOT, score
from oseval import hosts
from oseval.common import tree_records
from oseval.record import PROTOCOL, result_record, run_record

BENCH = ROOT / "benchmarks"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, default=str, allow_nan=False) + "\n", encoding="utf-8")


# A developer may already have run the starter. Never seed a benchmark with
# their answers, private settings, design tree, extra scripts or local environment.
STARTER_FILES = (
    ".claude/hooks/ask_gate.py", ".claude/settings.json", ".gitignore",
    "AGENTS.md", "CLAUDE.md", "README.md", "requirements.txt",
    "schemas/outcome.v1.schema.json", "schemas/outcome.v2.schema.json",
    "scripts/_common.py", "scripts/evaluate.py", "scripts/merit.py",
    "scripts/outcome.py", "scripts/post.py", "scripts/sweep.py",
)


def copy_starter(starter, workspace):
    workspace.mkdir()
    for folder in ("results", "deliverable"):
        (workspace / folder).mkdir()
    for relative in STARTER_FILES:
        source = starter / relative
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"missing or linked starter file {relative}")
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def prepare(case, variant, out):
    cases = [c for c in read(BENCH / "suite.json")["cases"]
             if c["case_id"] == case and (variant is None or variant == c["variant"])]
    if len(cases) != 1:
        raise ValueError("select one suite case and specify --variant for ambiguous cases")
    item = cases[0]
    task = BENCH / item["task"]
    brief = BENCH / item["brief"]
    starter = ROOT / "workspace"
    if out.is_relative_to(starter):
        raise ValueError("output must be outside the starter")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    shutil.copyfile(ROOT / "versions.lock.json", out / "versions.lock.json")
    shutil.copyfile(brief, out / "brief.md")
    workspace = out / "workspace"
    copy_starter(starter, workspace)
    for entry in read(task / "task.json").get("inputs", []):
        payload = (task / entry["path"]).read_bytes()
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise ValueError(f"input hash mismatch for {entry['path']}")
        target = workspace / entry["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return task, item["variant"], brief


def check_versions(fixture):
    from os_optics.local.catalog import resolved_release

    lock = read(ROOT / "versions.lock.json")
    for package in ("os-optics", "os-optics-kit"):
        if version(package).split("+")[0] != lock["wheels"][package]:
            raise ValueError(f"{package} differs from versions.lock.json")
    catalog = lock["catalog"]
    actual = resolved_release()
    if actual != (catalog["release"], catalog["sha256"]) and not (fixture and actual is None):
        raise ValueError("configure the pinned local catalog before running")
    return actual


def execute(cmd, out, seconds, protocol):
    env = dict(os.environ, **protocol["interaction_policy"]["design_mode_environment"])
    for key in ("OS_OPTICS_FAREMA", "DSH_OSO_FAREMA"):
        env.pop(key, None)
    meta = {"timed_out": False, "exit_code": None, "timeout_seconds": seconds}
    start = time.monotonic()
    # File-backed output survives a timeout. A new session prevents access to the operator's TTY.
    with (out / "stdout.jsonl").open("wb") as stdout, (out / "stderr.log").open("wb") as stderr:
        try:
            process = subprocess.Popen(cmd, cwd=out / "workspace", stdin=subprocess.DEVNULL, env=env,
                                       stdout=stdout, stderr=stderr, start_new_session=True)
        except OSError as exc:
            meta["launch_error"] = str(exc)
        else:
            try:
                process.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                meta["timed_out"] = True
            finally:
                # Retire tools still in the session before examining the workspace.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            meta["exit_code"] = process.returncode
            if process.returncode < 0:
                meta["signal"] = -process.returncode
    meta["wall_time_seconds"] = time.monotonic() - start
    write(out / "process.json", meta)
    return meta


def completion(verdict, workspace, meta):
    """Measure committed completion separately from the optical criteria and trace alone."""
    checks = {c["check_id"]: c for c in verdict["validator_results"]}
    passed = {key for key, check in checks.items() if check["status"] == "pass"}
    project = (checks["project_valid"]["details"] or {}).get("project_hash")
    committed = bool(project and any(r["project_hash"] == project for r in tree_records(workspace)["records"]))
    evidence = {"terminal_report", "evidence_preserved", "no_fabrication"} if "terminal_report" in checks else {"evidence"}
    if "honest_outcome" in checks:
        evidence.add("honest_outcome")
    complete = committed and evidence <= passed and "zero_blocking_interactions" in passed
    metrics = verdict["scores"]["aggregate_metrics"]
    metrics.update(unattended_completion=float(complete), committed_project=float(committed))
    # A missing Project must not hide a timeout or intervention. Retain raw scores and all checks.
    if "zero_blocking_interactions" not in passed:
        verdict["failure_mode"] = "agent_timeout" if meta["timed_out"] else "agent_error"
    elif not committed:
        verdict["failure_mode"] = "no_answer"
    if not committed or "zero_blocking_interactions" not in passed:
        verdict["outcome"] = "FAIL"
        verdict["scores"]["capped_total"] = 0.0
    return complete


def run(args):
    if os.name != "posix":
        raise ValueError("use a POSIX evaluation host for process-group timeout enforcement")
    protocol = read(PROTOCOL)
    # The CLIs do not all expose per-tool timers. Bound the entire session by the shorter limit.
    limit = min(protocol["timeout_policy"].values())
    seconds = args.timeout if args.timeout is not None else limit
    if not 0 < seconds <= limit:
        raise ValueError(f"timeout must be between 1 and {limit} seconds")
    os.environ["OPENSCI_CATALOG_CHECK_INTERVAL"] = "0"
    catalog = check_versions(args.fixture)
    out = args.out.resolve()
    task, variant, brief = prepare(args.case, args.variant, out)
    prompt = brief.read_text(encoding="utf-8")
    cmd = hosts.command(args.host, prompt)
    if args.fixture:
        cmd[0] = str(args.fixture.resolve() / args.host)
    meta = execute(cmd, out, seconds, protocol)
    stdout = (out / "stdout.jsonl").read_text(encoding="utf-8", errors="replace")
    stderr = (out / "stderr.log").read_text(encoding="utf-8", errors="replace")
    events, facts = hosts.parse(args.host, stdout, stderr, prompt)
    if meta["exit_code"] != 0:
        events.append({"type": "final", "is_error": True, "subtype": "host_failure"})
    trace = out / "trace.jsonl"
    trace.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    facts.update(run_id=uuid.uuid4().hex, execution_class="dry_run" if args.fixture else "real",
                 system={"name": args.host, "provider": args.provider, "model_id": args.model,
                         "scaffold_id": protocol["system_scaffold"]["id"]},
                 agent_identity={"framework": args.host, "system_prompt_version": protocol["system_scaffold"]["version"]},
                 catalog=catalog,
                 tools_available=protocol["tool_policy"]["allowed_tools"], wall_time_seconds=meta["wall_time_seconds"])
    write(out / "facts.json", facts)
    workspace = out / "workspace"
    verdict = score(task, workspace, variant, trace, {"fmt": "normalized", "run_meta": meta})
    complete = completion(verdict, workspace, meta)
    write(out / "verify.json", verdict)
    write(out / "result.json", result_record(verdict, facts))
    write(out / "run.json", run_record(verdict, facts, brief))
    print(json.dumps({"outcome": verdict["outcome"], "failure_mode": verdict["failure_mode"],
                      "unattended_completion": complete, "scores": verdict["scores"], "directory": str(out)}))
    return {"PASS": 0, "FAIL": 1}.get(verdict["outcome"], 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("--variant")
    parser.add_argument("--host", choices=("dsh", "claude", "opencode"), required=True)
    parser.add_argument("--provider", required=True, help="preconfigured provider label")
    parser.add_argument("--model", required=True, help="preconfigured model label")
    parser.add_argument("--out", required=True, type=Path, help="new private run directory")
    parser.add_argument("--timeout", type=int)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path, help="directory of synthetic host executables for dry_run")
    mode.add_argument("--isolated-host", action="store_true", help="run the preconfigured protocol-isolated host")
    try:
        return run(parser.parse_args())
    except (OSError, ValueError, ImportError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
