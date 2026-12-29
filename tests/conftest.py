"""Shared fixtures: a fresh copy of the starter workspace, script runners and a delivered reference workspace."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO / "workspace"
VERIFY = REPO / "benchmarks" / "beam-expander" / "verify.py"
TRACES = Path(__file__).resolve().parent / "fixtures" / "traces"
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))

import designs  # noqa: E402


@pytest.fixture
def tmp_path(request, tmp_path):
    """Keep Windows launcher data under its real path budget even for long test names."""
    if sys.platform != "win32" or not request.path.name.startswith("test_launcher_"):
        yield tmp_path
        return
    # Respect a deliberately short --basetemp. Otherwise avoid pytest's session and case names.
    parents = [tmp_path.parent, Path(tempfile.gettempdir())]
    if os.environ.get("SystemRoot"):
        parents.append(Path(os.environ["SystemRoot"]) / "Temp")
    for parent in sorted(parents, key=lambda p: len(str(p))):
        try:
            directory = tempfile.TemporaryDirectory(dir=parent, prefix="")
        except OSError:
            continue
        with directory as folder:
            yield Path(folder)
        return
    raise OSError("No writable Windows temporary folder for launcher tests")


def copy_workspace(dest: Path) -> Path:
    shutil.copytree(WORKSPACE, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def run(cmd: list, cwd: Path, env_extra: dict | None = None) -> tuple[int, dict | None, str]:
    env = dict(os.environ, OS_OPTICS_NODE="0", PYTHONIOENCODING="utf-8")
    env.update(env_extra or {})
    proc = subprocess.run([sys.executable, *map(str, cmd)], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", env=env)
    lines = proc.stdout.strip().splitlines()
    payload = None
    if lines:
        try:
            payload = json.loads(lines[-1])
        except json.JSONDecodeError:
            payload = None
    return proc.returncode, payload, proc.stdout + proc.stderr


def script(ws: Path, name: str, *args, env_extra: dict | None = None) -> tuple[int, dict | None, str]:
    """Run a starter script; assert the contract: one JSON line of at most 4 KB on stdout."""
    env = {**os.environ, "OS_OPTICS_NODE": "0", "PYTHONIOENCODING": "utf-8", **(env_extra or {})}
    proc = subprocess.run([sys.executable, f"scripts/{name}", *map(str, args)], cwd=ws, capture_output=True,
                          text=True, encoding="utf-8", env=env)
    lines = proc.stdout.splitlines()
    assert len(lines) == 1, f"{name}: one stdout line expected, got {len(lines)}: {proc.stdout[-1500:]} {proc.stderr[-1500:]}"
    assert len(lines[0].encode("utf-8")) <= 4096, f"{name} printed more than 4 KB"
    return proc.returncode, json.loads(lines[0]), proc.stdout + proc.stderr


def verify(ws: Path, *args, out: Path | None = None) -> tuple[int, dict]:
    out = out or ws.parent / f"{ws.name}-verify.json"
    code, line, text = run([VERIFY, ws, "--out", out, *args], ws.parent)
    assert line is not None, text[-2000:]
    return code, json.loads(out.read_text(encoding="utf-8"))


def write_project(ws: Path, project: dict, path: str = "deliverable/project.json") -> Path:
    target = ws / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(project, indent=1), encoding="utf-8")
    return target


def deliver(ws: Path, project: dict, status: str = "DELIVERED", *extra: str) -> Path:
    """Write the Project, run it on two branches and write outcome.json, as an agent would."""
    write_project(ws, designs.galilean(l2_x=100.0), "results/start.json")
    code, _, text = script(ws, "evaluate.py", "results/start.json", "--name", "start", "--branch", "first-order")
    assert code in (0, 1), text
    write_project(ws, project)
    code, _, text = script(ws, "evaluate.py", "deliverable/project.json", "--name", "final", "--branch", "main",
                           "--parent", "first-order")
    assert code in (0, 1), text
    code, payload, text = script(ws, "outcome.py", "write", "--status", status, "--summary", "5x Galilean expander",
                                 "--run", "results/runs/final", "--assumption", "N-BK7 singlets", *extra)
    assert code == 0, text
    return ws


@pytest.fixture(autouse=True)
def english_launcher_messages(monkeypatch):
    """The launcher's messages follow the system language; tests that read them expect English unless they choose."""
    monkeypatch.setenv("OSO_LANG", "en")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return copy_workspace(tmp_path / "ws")


@pytest.fixture(scope="session")
def delivered(tmp_path_factory) -> Path:
    """A workspace that solved the nominal brief (built once per session; tests must not modify it)."""
    return deliver(copy_workspace(tmp_path_factory.mktemp("delivered") / "ws"), designs.galilean())
