"""Claude Code PreToolUse hook: refuse AskUserQuestion while the OS Optics design mode is autonomous.

In autonomous mode nobody waits to answer, so a question would stall the run. Exit code 2 refuses the call and
gives the model the reason (stderr); exit 0 lets it through (user-directed). The mode is the Kit's
(`os-optics-kit mode`: OS_OPTICS_DESIGN_MODE, else the Kit settings file, else autonomous), read through the Kit
in this Python, else the workspace's .venv, else the `os-optics-kit` command; when none answers, the Kit's default
(autonomous) applies.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
PROBE = "from os_optics_kit import design_mode; print(design_mode.current())"
REASON = (
    "Design mode is Autonomous (os-optics-kit mode): nobody is waiting to answer, so AskUserQuestion is refused "
    "and no answer will come. Do not wait or ask in another form. Take the most reasonable reading, record it as an "
    "assumption, keep another reading as a branch when it matters, and continue the design. Leave undone, and name "
    "in your final message, only an action the user alone may authorise. Instructions the user sends still apply."
)


def _run(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=20, cwd=WORKSPACE)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def mode() -> str:
    try:
        from os_optics_kit import design_mode
        return design_mode.current()
    except Exception:  # noqa: BLE001 - not importable here: try the workspace's environment
        pass
    for python in (WORKSPACE / ".venv" / "bin" / "python", WORKSPACE / ".venv" / "Scripts" / "python.exe"):
        if python.is_file():
            out = _run([str(python), "-c", PROBE])
            if out and out.strip():
                return out.strip()
    kit = shutil.which("os-optics-kit")
    if kit:
        out = _run([kit, "mode"])
        try:
            return json.loads(out or "")["mode"]
        except (ValueError, KeyError, TypeError):
            pass
    return "autonomous"


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        call = {}
    if isinstance(call, dict) and call.get("tool_name") not in (None, "AskUserQuestion"):
        return 0
    if mode() != "autonomous":
        return 0
    print(REASON, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
