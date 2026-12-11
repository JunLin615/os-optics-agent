"""Shared helpers for the workspace scripts: run the engine and the kit quietly, print one compact JSON line, and
commit design-tree nodes when the installed kit has ``os-optics-kit node`` (kit#137).

Every script prints exactly one JSON line on stdout. Full outputs (run directories, study tables, logs) stay under
``results/``. Nothing here prints a run file.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

WORKSPACE = Path(__file__).resolve().parents[1]
RESULTS = WORKSPACE / "results"
PENDING_NODES = RESULTS / "pending-nodes.jsonl"
MAX_LINE_BYTES = 4000  # context budget: one line well under ~4 KB
TAIL_BYTES = 600


class ScriptError(Exception):
    """A refusal the script reports as its JSON line (exit 4)."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def _dumps(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def emit(payload: dict[str, Any], *, overflow_name: str = "last-output") -> None:
    """Print ``payload`` as one JSON line; above the budget, keep it in results/ and print a pointer instead."""
    line = _dumps(payload)
    if len(line.encode("utf-8")) > MAX_LINE_BYTES:
        RESULTS.mkdir(parents=True, exist_ok=True)
        full = RESULTS / f"{overflow_name}.json"
        full.write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        brief = {k: payload[k] for k in ("status", "requirement_outcome", "node", "best") if k in payload}
        brief.update({"truncated": True, "full": rel(full)})
        line = _dumps(brief)
    print(line, flush=True)


def fail(exc: ScriptError) -> int:
    emit({"status": "ERROR", "error": {"code": exc.code, "message": exc.message, **exc.details}})
    return 4


def rel(path: Path | str) -> str:
    path = Path(path).resolve()
    try:
        return path.relative_to(WORKSPACE).as_posix()
    except ValueError:
        return path.as_posix()


def tail(text: str) -> str:
    text = text.strip()
    return text if len(text) <= TAIL_BYTES else "..." + text[-TAIL_BYTES:]


def _tool(module: str, args: Iterable[Any], *, log: Path | None = None, cwd: Path | None = None) -> tuple[int, Any, str]:
    """Run ``python -m MODULE ARGS``; return (exit code, parsed stdout JSON or None, stderr tail).

    ``python -m`` keeps the call on the interpreter that runs this script (Windows and Linux alike).
    """
    cmd = [sys.executable, "-m", module, *[str(a) for a in args]]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(proc.stdout + ("\n--- stderr ---\n" + proc.stderr if proc.stderr else ""), encoding="utf-8")
    parsed = None
    out = proc.stdout.strip()
    if out:
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            last = out.splitlines()[-1]
            try:
                parsed = json.loads(last)
            except json.JSONDecodeError:
                parsed = None
    return proc.returncode, parsed, tail(proc.stderr)


def kit(*args: Any, **kw: Any) -> tuple[int, Any, str]:
    return _tool("os_optics_kit", args, **kw)


def engine(*args: Any, **kw: Any) -> tuple[int, Any, str]:
    return _tool("os_optics", args, **kw)


def fresh_dir(path: Path, overwrite: bool) -> Path:
    if path.exists() and any(path.iterdir()):
        if not overwrite:
            raise ScriptError("OUTPUT_EXISTS", f"{rel(path)} exists; pass --overwrite or choose another --name")
        shutil.rmtree(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def compact_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """The few fields of ``os-optics-kit summary`` an agent needs to quote a result."""
    targets = {}
    for target in summary.get("targets") or []:
        targets[target.get("id") or target.get("target_id")] = {
            "value": target.get("value"),
            "unit": target.get("unit"),
            "assessment": target.get("assessment"),
        }
    execution = (summary.get("outcome") or {}).get("execution") or {}
    identity = summary.get("identity") or {}
    return {
        "status": summary.get("status"),
        "requirement_outcome": summary.get("requirement_outcome"),
        "execution": execution.get("outcome"),
        "targets": targets,
        "model_scope_issues": len(summary.get("model_scope_issues") or []),
        "engine": identity.get("engine_build_id") or identity.get("engine_version"),
        "catalog": identity.get("catalog_version"),
    }


def run_project(project: Path, run_dir: Path) -> dict[str, Any]:
    """One engine run of ``project`` into ``run_dir`` (its stdout goes to RUN.log), then the kit summary."""
    code, _, err = engine("project", "run", project, "--out-dir", run_dir, log=run_dir.with_suffix(".log"))
    if not (run_dir / "manifest.json").exists():
        raise ScriptError("RUN_FAILED", f"os-optics project run exited {code} without a run directory", stderr=err)
    code, summary, err = kit("summary", run_dir)
    if not isinstance(summary, dict):
        raise ScriptError("SUMMARY_FAILED", f"os-optics-kit summary exited {code}", stderr=err)
    return compact_summary(summary)


def project_hash(project: Path) -> str | None:
    try:
        from os_optics.local import load_project

        return load_project(project).content_hash()
    except Exception:  # noqa: BLE001 - identity is informative here; the engine run decides validity
        return None


_NODE_AVAILABLE: bool | None = None


def node_available() -> bool:
    """True when the installed kit has the ``node`` command (kit#137). OS_OPTICS_NODE=0 forces the fallback."""
    global _NODE_AVAILABLE
    if os.environ.get("OS_OPTICS_NODE") == "0":
        return False
    if _NODE_AVAILABLE is None:
        code, _, _ = kit("node", "--help")
        _NODE_AVAILABLE = code == 0
    return _NODE_AVAILABLE


def commit_node(project: Path, *, message: str, run: Path | None = None, metrics: Path | None = None,
                branch: str | None = None, parents: Iterable[str] = (), artifacts: Iterable[str] = ()) -> dict[str, Any]:
    """Commit ``project`` as a design-tree node, or record the commit for later when ``node`` is not available.

    The arguments follow kit#137: ``node commit P.json [--branch B] [--parent REF]... [-m MSG]
    [--metrics M.json | --run RUN] [--artifact ROLE=FILE]...``. Never raises: a failed commit is reported, not fatal.
    """
    parents, artifacts = list(parents), list(artifacts)
    args: list[Any] = ["node", "commit", project]
    if branch:
        args += ["--branch", branch]
    for parent in parents:
        args += ["--parent", parent]
    args += ["-m", message]
    if run is not None:
        args += ["--run", run]
    elif metrics is not None:
        args += ["--metrics", metrics]
    for artifact in artifacts:
        args += ["--artifact", artifact]
    if not node_available():
        record = {
            "t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "PENDING_KIT_NODE",
            "project": rel(project),
            "project_hash": project_hash(project),
            "branch": branch,
            "parents": list(parents),
            "message": message,
            "run": rel(run) if run else None,
            "metrics": rel(metrics) if metrics else None,
            "artifacts": list(artifacts),
            "argv": ["os-optics-kit", *[rel(a) if isinstance(a, Path) else str(a) for a in args]],
        }
        PENDING_NODES.parent.mkdir(parents=True, exist_ok=True)
        with PENDING_NODES.open("a", encoding="utf-8") as fh:
            fh.write(_dumps(record) + "\n")
        return {"id": None, "status": "PENDING_KIT_NODE", "branch": branch, "pending": rel(PENDING_NODES)}
    code, out, err = kit(*args, cwd=WORKSPACE)
    node_id = None
    if isinstance(out, dict):
        node_id = out.get("node_id") or (out.get("node") or {}).get("node_id") or out.get("id")
    if code != 0 or not node_id:
        code_name = out.get("error", {}).get("code") if isinstance(out, dict) and isinstance(out.get("error"), dict) else None
        return {"id": None, "status": "COMMIT_FAILED", "branch": branch, "exit": code, "code": code_name, "stderr": err}
    return {"id": node_id, "status": "COMMITTED", "branch": branch}
