"""Shared helpers for the workspace scripts: run the engine and the kit quietly, print one compact JSON line, and
commit design-tree nodes when the installed kit has ``os-optics-kit node`` (kit#137).

Every script prints exactly one JSON line on stdout. Full outputs (run directories, study tables, logs) stay under
``results/`` of the data root (``DATA_ROOT``). Nothing here prints a run file.

Design binding: an agent host that bound this conversation to a design passes it in the environment (``BINDING_ENV``,
the names and grammar of the Kit's ``design_scope``). The Kit commands run here inherit it and read and write that
design's own stores. The data root is the binding's working folder (``DSH_OSO_DESIGN_DIR``: absolute and inside the
workspace, one per design and working copy), else the workspace: ``results/`` (runs, studies, pending node records)
and ``deliverable/`` live there, and relative paths printed or read by the scripts are relative to it. A malformed
binding is refused, never ignored. A finished run is offered to the Live channel through the Kit's ``live.adopt``
module (best effort, never fatal).
"""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

WORKSPACE = Path(__file__).resolve().parents[1]
MAX_LINE_BYTES = 4000  # context budget: one line well under ~4 KB
TAIL_BYTES = 600

#: The design binding a host passes (os_optics_kit.design_scope): id, workspace, variant, base node, source and the
#: working copy's own folder.
DESIGN_ENV, WORKSPACE_ENV, VARIANT_ENV, BASE_ENV, SOURCE_ENV, DIR_ENV = (
    "DSH_OSO_DESIGN_ID", "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
    "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR")
BINDING_ENV = (DESIGN_ENV, WORKSPACE_ENV, VARIANT_ENV, BASE_ENV, SOURCE_ENV, DIR_ENV)
#: A design id and a variant name (the design tree's branch grammar).
DESIGN_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_SOURCE = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}(?:@[0-9a-f]{6,64})?")
#: The Kit module that publishes a finished ordinary run to the Live channel (absent on older kits).
ADOPT_MODULE = "os_optics_kit.live.adopt"
ADOPT_TIMEOUT_S = 180


class ScriptError(Exception):
    """A refusal the script reports as its JSON line (exit 4)."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _real(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return Path(os.path.abspath(path))


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` or below it (case-insensitive where the platform is)."""
    a, b = os.path.normcase(str(child)), os.path.normcase(str(parent))
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def binding(environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    """The design this process is bound to, ``{"design", "workspace"?, "variant"?, "base"?, "source"?, "dir"?}``, or
    None when no design id is set. A malformed value is refused (``DESIGN_ID_INVALID``): an unreadable binding must
    never fall back to the workspace-wide records; so is a working folder (``dir``) that is not absolute or not inside
    the workspace (the Kit's ``design_scope`` rule). A binding to a design of another workspace folder than this one is
    refused (``DESIGN_WORKSPACE_MISMATCH``, as the Kit refuses it)."""
    env = os.environ if environ is None else environ
    values = {name: (env.get(name) or "").strip() or None for name in BINDING_ENV}
    design = values[DESIGN_ENV]
    if design is None:
        return None
    problems = [name for name, pattern in ((DESIGN_ENV, DESIGN_ID), (VARIANT_ENV, DESIGN_ID), (SOURCE_ENV, _SOURCE))
                if values[name] is not None and not pattern.fullmatch(values[name])]
    if values[WORKSPACE_ENV] is not None and not Path(values[WORKSPACE_ENV]).is_absolute():
        problems.append(WORKSPACE_ENV)
    folder = values[DIR_ENV]
    if folder is not None and not (Path(folder).is_absolute() and (
            values[WORKSPACE_ENV] is None or _inside(_real(Path(folder)), _real(Path(values[WORKSPACE_ENV]))))):
        problems.append(DIR_ENV)
    if problems:
        raise ScriptError("DESIGN_ID_INVALID", f"the design binding in the environment is malformed: {problems[0]}",
                          variable=problems[0])
    if values[WORKSPACE_ENV] is not None and not _same_folder(Path(values[WORKSPACE_ENV]), WORKSPACE):
        # The Kit's design_scope.bound_workspace refusal: these scripts write this workspace's results and node
        # commits, never into a design that lives in another workspace (nor that design's reviews into this one).
        raise ScriptError("DESIGN_WORKSPACE_MISMATCH", f"design {design} lives in {values[WORKSPACE_ENV]}, not "
                          f"{WORKSPACE.as_posix()}; run that workspace's scripts", design=design,
                          workspace=values[WORKSPACE_ENV])
    if folder is not None and not _inside(_real(Path(folder)), WORKSPACE):
        # without a bound workspace the working folder must still be one of this workspace's (never another folder)
        raise ScriptError("DESIGN_ID_INVALID", f"the design binding in the environment is malformed: {DIR_ENV} is "
                          f"not inside {WORKSPACE.as_posix()}", variable=DIR_ENV)
    found = {"design": design, "workspace": values[WORKSPACE_ENV], "variant": values[VARIANT_ENV],
             "base": values[BASE_ENV], "source": values[SOURCE_ENV],
             "dir": _real(Path(folder)).as_posix() if folder is not None else None}
    return {k: v for k, v in found.items() if v is not None}


def _data_root() -> tuple[Path, ScriptError | None]:
    """The data root (the binding's working folder, else the workspace); with the refusal of a malformed binding."""
    try:
        bound = binding()
    except ScriptError as exc:
        return WORKSPACE, exc
    return (Path((bound or {})["dir"]) if (bound or {}).get("dir") else WORKSPACE), None


#: Where this process writes its outputs and reads relative paths: a bound working copy's own folder, else the
#: workspace. ``results/`` (runs, studies, pending node records) and ``deliverable/`` are under it.
DATA_ROOT, _BINDING_ERROR = _data_root()
RESULTS = DATA_ROOT / "results"
PENDING_NODES = RESULTS / "pending-nodes.jsonl"


def require_binding() -> dict[str, Any] | None:
    """``binding()`` as this process read it at start; raises its refusal when it is malformed or names another
    workspace."""
    if _BINDING_ERROR is not None:
        raise _BINDING_ERROR
    return binding()


def _dumps(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def emit(payload: dict[str, Any], *, overflow_name: str = "last-output") -> None:
    """Print ``payload`` as one UTF-8 JSON line; above the budget, keep it in results/ and print a pointer instead."""
    line = _dumps(payload)
    if len(line.encode("utf-8")) > MAX_LINE_BYTES:
        RESULTS.mkdir(parents=True, exist_ok=True)
        full = RESULTS / f"{overflow_name}.json"
        full.write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        brief = {k: payload[k] for k in ("status", "requirement_outcome", "node", "best") if k in payload}
        brief.update({"truncated": True, "full": rel(full)})
        line = _dumps(brief)
    if hasattr(sys.stdout, "reconfigure"):  # Windows gives a pipe the ANSI code page: not every name can be written
        sys.stdout.reconfigure(encoding="utf-8")
    print(line, flush=True)


def fail(exc: ScriptError) -> int:
    KIT_STEPS.close(within=0)  # no step follows: do not wait for what it is loading
    emit({"status": "ERROR", "error": {"code": exc.code, "message": exc.message, **exc.details}})
    return 4


def rel(path: Path | str) -> str:
    """``path`` relative to the data root (the workspace when unbound), else absolute (never relative to a folder the
    caller does not work in)."""
    path = Path(path).resolve()
    try:
        return path.relative_to(DATA_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def tail(text: str) -> str:
    text = text.strip()
    return text if len(text) <= TAIL_BYTES else "..." + text[-TAIL_BYTES:]


#: One OpenBLAS thread for this script and the processes it starts, unless the environment names a count (the bundled
#: Python does the same): the Engine is as fast, and each process spares about a second of CPU and most of its memory.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

#: What the helper process of ``KitSteps`` runs. It reads one request a line on stdin, ``[module, args, folder]``, runs
#: it as ``python -m module args`` in that folder, and answers one line on stdout, ``[exit code, stdout, stderr]``.
_STEPS = """
import contextlib, io, json, os, runpy, sys, traceback
requests, answers = os.fdopen(os.dup(0)), os.fdopen(os.dup(1), "w")
os.dup2(os.open(os.devnull, os.O_RDWR), 0)  # a step has no input, and only its answer goes to the script
os.dup2(2, 1)
for name in sys.argv[1:]:
    try:
        __import__(name)
    except Exception:
        pass  # the step that needs it reports it
for line in requests:
    module, args, folder = json.loads(line)
    out, err = (io.TextIOWrapper(io.BytesIO(), "utf-8", "backslashreplace", "\\n", write_through=True)
                for _ in range(2))
    code = 0
    os.lseek(2, 0, 0)
    os.ftruncate(2, 0)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            os.chdir(folder)
            sys.argv[:] = [module, *args]
            runpy.run_module(module, run_name="__main__", alter_sys=True)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 1
            if code and code is not exc.code:
                print(exc.code, file=err)
        except Exception:
            code = 1
            traceback.print_exc()
    texts = [text.buffer.getvalue().decode("utf-8", "replace") for text in (out, err)]
    print(json.dumps([code, *texts]), file=answers, flush=True)
"""


class KitSteps:
    """Runs Kit and Engine commands one after another in one helper process, so that the Engine (more than a second to
    import) is loaded once for all of them. ``run`` answers as ``subprocess.run([python, "-m", module, *args])`` does,
    also when a step ends the process: the next step then gets a new one. The process ends with the script."""

    #: Loaded when the process starts, while the script does something else (an Engine run).
    PRELOAD = ("os_optics.local", "os_optics.results")

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.errors: Any = None

    def start(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        self.close()
        # what a step's own processes, and a step that ends this one, leave on stderr
        self.errors = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen([sys.executable, "-c", _STEPS, *self.PRELOAD], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.errors)

    def close(self, *, within: float | None = None) -> None:
        """End the process: when its step is done, or by force after ``within`` seconds."""
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            with contextlib.suppress(OSError):
                proc.stdin.close()  # the end of its requests: it exits
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(within)
        finally:  # also on a second Ctrl-C
            proc.kill()
            proc.wait()
        proc.stdout.close()
        self.errors.close()

    def run(self, module: str, args: Iterable[str], *, cwd: Path | None = None,
            timeout: float | None = None) -> subprocess.CompletedProcess:
        self.start()
        proc, cmd, late = self.proc, [sys.executable, "-m", module, *args], threading.Event()
        timer = threading.Timer(timeout or 0, lambda: (late.set(), proc.kill()))
        if timeout is not None:
            timer.start()
        try:
            proc.stdin.write(json.dumps([module, cmd[3:], os.path.abspath(cwd or os.curdir)]).encode() + b"\n")
            proc.stdin.flush()
            answer = proc.stdout.readline()
        except OSError:  # the process is gone
            answer = b""
        except BaseException:  # Ctrl-C reaches the step too: time to clean up (a sweep gives its workers 10 s)
            self.close(within=15)
            raise
        finally:
            timer.cancel()
        if late.is_set():
            self.close(within=0)
            raise subprocess.TimeoutExpired(cmd, timeout)
        answered = answer.endswith(b"\n")
        code, out, err = json.loads(answer) if answered else (proc.wait(), "", "")
        self.errors.seek(0)
        err = self.errors.read() + err
        if not answered:
            self.close()
        return subprocess.CompletedProcess(cmd, code, out, err)


KIT_STEPS = KitSteps()
atexit.register(KIT_STEPS.close)


def _own_process(module: str, args: Iterable[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", module, *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=cwd)


def _tool(module: str, args: Iterable[Any], *, log: Path | None = None, cwd: Path | None = None,
          run: Any = _own_process) -> tuple[int, Any, str]:
    """Run ``python -m MODULE ARGS``; return (exit code, parsed stdout JSON or None, stderr tail).

    ``python -m`` keeps the call on the interpreter that runs this script (Windows and Linux alike).
    """
    proc = run(module, [str(a) for a in args], cwd=cwd)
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


def kit_step(*args: Any, **kw: Any) -> tuple[int, Any, str]:
    """``kit`` for a command that needs no process of its own (``KitSteps``)."""
    return kit(*args, run=KIT_STEPS.run, **kw)


def engine(*args: Any, **kw: Any) -> tuple[int, Any, str]:
    return _tool("os_optics", args, **kw)


def engine_step(*args: Any, **kw: Any) -> tuple[int, Any, str]:
    """``engine`` for a command that needs no process of its own (``KitSteps``)."""
    return engine(*args, run=KIT_STEPS.run, **kw)


def log_of(out_dir: Path) -> Path:
    """The log beside an output folder: NAME.log for NAME, also when the name has a dot (f2.8: f2.8.log)."""
    return out_dir.with_name(out_dir.name + ".log")


def _lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unreserve(lock: Path, fd: int) -> None:
    if os.name == "nt":  # an open file cannot be removed there; one that another command holds stays
        os.close(fd)
    with contextlib.suppress(OSError):
        lock.unlink()
    if os.name != "nt":
        os.close(fd)


def reserve(path: Path) -> None:
    """Keep the output folder ``path`` for this process until it ends: two commands with one name at the same time
    (two projects called ``project.json`` have the same default name) would mix their files, and one of them would
    report the other's numbers. The system frees the lock of a command that was killed."""
    lock = path.with_name(f".{path.name}.lock")
    for _ in range(5):
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError:
            return  # the folder itself cannot be written either: the run says so
        try:
            _lock(fd)
        except (BlockingIOError, PermissionError):
            os.close(fd)
            raise ScriptError("OUTPUT_IN_USE", f"another command is writing {rel(path)} now; choose another --name, "
                                               "or wait until it has finished") from None
        except OSError:  # a file system without locks
            os.close(fd)
            return
        with contextlib.suppress(OSError):
            if os.path.samestat(os.fstat(fd), os.stat(lock)):
                atexit.register(_unreserve, lock, fd)
                return
        os.close(fd)  # its last holder removed the file meanwhile


def fresh_dir(path: Path, overwrite: bool) -> Path:
    require_binding()  # nothing is written under a binding that cannot be read
    path.parent.mkdir(parents=True, exist_ok=True)
    reserve(path)
    if path.exists() and any(path.iterdir()):
        if not overwrite:
            raise ScriptError("OUTPUT_EXISTS", f"{rel(path)} exists; pass --overwrite or choose another --name")
        shutil.rmtree(path)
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
        **({"not_run": {cid: str(why)[:300] for cid, why in summary["not_run"].items()}} if summary.get("not_run") else {}),
        "engine": identity.get("engine_build_id") or identity.get("engine_version"),
        "catalog": identity.get("catalog_version"),
    }


STATUS_ORDER = ("ERROR", "FAIL", "OUT_OF_MODEL", "INDETERMINATE", "UNKNOWN", "WARNING", "PASS", "NOT_APPLICABLE")


def _worst(values: Iterable[Any]) -> Any:
    """The worst status among ``values``: ERROR, then FAIL, then a missing or unrecognised status, then the rest."""
    values = list(values)
    for hard in ("ERROR", "FAIL"):
        if hard in values:
            return hard
    unknown = [v for v in values if v not in STATUS_ORDER]
    if unknown:
        return unknown[0] if unknown[0] is not None else "UNKNOWN"
    return next((v for v in STATUS_ORDER if v in values), None)


def run_summary(run_dir: Path, **kw: Any) -> tuple[int, Any, str]:
    """``os-optics-kit summary`` of a run directory.

    A run of a Project with configurations keeps each configuration's results in ``configurations/<id>/`` and the kit
    summarizes those, not the whole run. Such a run is summarized per configuration and merged: every target appears
    as ``<configuration>/<target>``, the status and requirement outcome are the worst of the configurations (one the
    Engine could not run has no results: ERROR), and the identity's project hash is that of the whole Project."""
    code, summary, err = kit_step("summary", run_dir, **kw)
    configs = run_dir / "configurations"
    if isinstance(summary, dict) or not configs.is_dir():
        return code, summary, err
    parts, failed = {}, {}
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["configurations"]:
        cid, sub = entry["configuration_id"], run_dir / entry["directory"]
        if not (sub / "manifest.json").is_file():
            failed[cid] = "; ".join(p.get("message") or "" for p in entry.get("problems") or [])
            continue
        sub_code, part, sub_err = kit_step("summary", sub)
        if not isinstance(part, dict):
            return sub_code, None, sub_err
        parts[cid] = part
    if not parts:
        return code, summary, err
    first = next(iter(parts.values()))
    executions = [((p.get("outcome") or {}).get("execution") or {}).get("outcome") for p in parts.values()]
    errors = ["ERROR"] * len(failed)
    identity = {k: v for k, v in (first.get("identity") or {}).items() if k != "configuration_id"}
    identity.update({"project_hash": manifest["project"]["project_hash"]["digest"], "result_hash": None,
                     "trace_hash": None, "input_hash": manifest["engine_input_hash"], "engine_input_hash": manifest["engine_input_hash"],
                     "configuration_ids": [*parts, *failed]})
    merged = {
        "status": _worst([*errors, *(p.get("status") for p in parts.values())]),
        "requirement_outcome": _worst([*errors, *(p.get("requirement_outcome") for p in parts.values())]),
        "outcome": {"execution": {"outcome": "FAILED" if failed else
                                  next((e for e in executions if e != "COMPLETED"), "COMPLETED")}},
        "targets": [{**t, "id": f"{cid}/{t.get('id') or t.get('target_id')}"}
                    for cid, p in parts.items() for t in p.get("targets") or []],
        "model_scope_issues": [i for p in parts.values() for i in p.get("model_scope_issues") or []],
        "identity": identity,
        "configurations": {cid: {"status": p.get("status"), "requirement_outcome": p.get("requirement_outcome"),
                                 "result_hash": (p.get("identity") or {}).get("result_hash")}
                           for cid, p in parts.items()},
        "not_run": failed,
    }
    return 0, merged, err


def configuration_metrics(run_dir: Path) -> Path | None:
    """The metrics file ``node commit`` takes for a run of a Project with configurations (it refuses the run itself):
    NAME.metrics.json beside the run, with the targets of ``run_summary``. None when the run has no such summary."""
    _, summary, _ = run_summary(run_dir)
    if not isinstance(summary, dict) or "configurations" not in summary:
        return None
    path = run_dir.with_name(run_dir.name + ".metrics.json")
    keys = ("id", "metric", "value", "unit", "bounds", "status", "assessment")
    path.write_text(_dumps({**summary["identity"], "metrics": [{k: t.get(k) for k in keys} for t in summary["targets"]]})
                    + "\n", encoding="utf-8")
    return path


def run_project(project: Path, run_dir: Path) -> dict[str, Any]:
    """One engine run of ``project`` into ``run_dir`` (its stdout goes to RUN.log), then the kit summary.

    The run keeps a process of its own: the Live channel ends a run's attempt when its process exits. The process for
    the Kit's steps loads the Engine meanwhile."""
    log = log_of(run_dir)
    KIT_STEPS.start()
    code, out, err = engine("project", "run", project, "--out-dir", run_dir, log=log)
    if not (run_dir / "manifest.json").exists():
        problems = (out.get("problems") if isinstance(out, dict) else None) or []  # the Engine's refusal, on stdout
        raise ScriptError("RUN_FAILED", f"os-optics project run exited {code} without a run directory", problems=[
            {"code": p.get("code"), "message": str(p.get("message"))[:600]} for p in problems[:3]], stderr=err,
            log=rel(log))
    if code in (0, 1, 2):  # the calculation completed (targets met, unmet or undetermined): a result to show
        publish_run(run_dir, project, log=log)
    code, summary, err = run_summary(run_dir)
    if not isinstance(summary, dict):
        raise ScriptError("SUMMARY_FAILED", f"os-optics-kit summary exited {code}", stderr=err)
    return compact_summary(summary)


def publish_run(run_dir: Path, project: Path, *, log: Path | None = None) -> dict[str, Any] | None:
    """Offer a finished run to the Live channel: ``python -m os_optics_kit.live.adopt RUN_DIR --project P``, which
    publishes it like a ``live run`` attempt for this conversation and design (the Kit decides what is eligible and
    never publishes a run twice). Best effort and quiet: the Kit's one-line answer is appended to ``log``, and a kit
    without the module, a failure or a timeout only means nothing was published. Never raises."""
    answer: dict[str, Any] | None = None
    try:
        proc = KIT_STEPS.run(ADOPT_MODULE, [str(run_dir), "--project", str(project)], cwd=WORKSPACE,
                             timeout=ADOPT_TIMEOUT_S)
        lines = proc.stdout.strip().splitlines()
        parsed = json.loads(lines[-1]) if lines else None
        answer = parsed if isinstance(parsed, dict) else None
        if answer is None:
            answer = {"status": "SKIPPED", "reason": f"exit {proc.returncode}: {tail(proc.stderr)[-200:]}"}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        answer = {"status": "SKIPPED", "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}
    if log is not None:
        try:
            with log.open("a", encoding="utf-8") as fh:
                fh.write("\n--- live publication ---\n" + _dumps(answer) + "\n")
        except OSError:
            pass
    return answer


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
        code, _, _ = kit_step("node", "--help")
        _NODE_AVAILABLE = code == 0
    return _NODE_AVAILABLE


def commit_node(project: Path, *, message: str, run: Path | None = None, metrics: Path | None = None,
                branch: str | None = None, parents: Iterable[str] = (), artifacts: Iterable[str] = ()) -> dict[str, Any]:
    """Commit ``project`` as a design-tree node, or record the commit for later when ``node`` is not available.

    The arguments follow kit#137: ``node commit P.json [--branch B] [--parent REF]... [-m MSG]
    [--metrics M.json | --run RUN] [--artifact ROLE=FILE]...``; a relative artifact file is relative to the data root,
    as ``post.py`` prints it. Never raises: a failed commit is reported, not fatal.
    """
    parents, artifacts = list(parents), list(artifacts)
    has_node = node_available()
    args: list[Any] = ["node", "commit", project]
    if branch:
        args += ["--branch", branch]
    for parent in parents:
        args += ["--parent", parent]
    args += ["-m", message]
    if has_node and run is not None and (run / "configurations").is_dir():
        run, metrics = None, configuration_metrics(run) or metrics
    if run is not None:
        args += ["--run", run]
    elif metrics is not None:
        args += ["--metrics", metrics]
    for artifact in artifacts:
        role, equals, file = artifact.partition("=")
        if has_node and equals:  # the kit runs in the workspace, not in the data root
            artifact = f"{role}={DATA_ROOT / file}"
        args += ["--artifact", artifact]
    if not has_node:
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
    code, out, err = kit_step(*args, cwd=WORKSPACE)
    node_id = None
    if isinstance(out, dict):
        node_id = out.get("node_id") or (out.get("node") or {}).get("node_id") or out.get("id")
    if code != 0 or not node_id:
        code_name = out.get("error", {}).get("code") if isinstance(out, dict) and isinstance(out.get("error"), dict) else None
        return {"id": None, "status": "COMMIT_FAILED", "branch": branch, "exit": code, "code": code_name, "stderr": err}
    return {"id": node_id, "status": "COMMITTED", "branch": branch}
