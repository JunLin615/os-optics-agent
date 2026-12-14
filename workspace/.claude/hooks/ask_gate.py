"""Claude Code PreToolUse hook: refuse AskUserQuestion while the OS Optics design mode is autonomous.

In autonomous mode nobody waits to answer, so a question would stall the run. Exit code 2 refuses the call and
gives the model the reason (stderr); exit 0 lets it through (user-directed). The mode is the Kit's
(`os-optics-kit mode`: OS_OPTICS_DESIGN_MODE, else `design_mode` in the Kit settings file, else autonomous), read
through the Kit in this Python, else the workspace's .venv, else the `os-optics-kit` command, else read here by the
same rules, so an explicit User-Directed choice holds even where the Kit cannot be reached.
"""
from __future__ import annotations

import json
import os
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


#: the Kit's names for the modes (`design_mode._ALIASES`): English in any case with '-', '_' or a space, or Chinese
ALIASES = {"autonomous": "autonomous", "自主设计": "autonomous", "user-directed": "user-directed",
           "user_directed": "user-directed", "userdirected": "user-directed", "用户主导": "user-directed"}


def normalize(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    word = value.strip()
    return ALIASES.get(word.lower().replace(" ", "-"), ALIASES.get(word))


def read_directly() -> str:
    """The Kit's precedence, read without the Kit."""
    override = normalize(os.environ.get("OS_OPTICS_DESIGN_MODE"))
    if override:
        return override
    named = os.environ.get("OS_OPTICS_USER_SETTINGS", "")
    path = Path(named).expanduser() if named.strip() else Path.home() / ".os-optics" / "settings.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig")).get("design_mode")
    except (OSError, ValueError, AttributeError):
        saved = None
    return normalize(saved) or "autonomous"


def _run(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=20, cwd=WORKSPACE)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def mode() -> str:
    try:
        from os_optics_kit import design_mode
        return design_mode.current()  # a Kit without design_mode raises ImportError: next source
    except Exception:  # noqa: BLE001 - no Kit (or an older one) here: try the workspace's environment
        pass
    for python in (WORKSPACE / ".venv" / "bin" / "python", WORKSPACE / ".venv" / "Scripts" / "python.exe"):
        if python.is_file():
            found = normalize(_run([str(python), "-c", PROBE]))
            if found:
                return found
    kit = shutil.which("os-optics-kit")
    if kit:
        out = _run([kit, "mode"])
        try:
            found = normalize(json.loads(out or "")["mode"])
        except (ValueError, KeyError, TypeError):
            found = None
        if found:
            return found
    return read_directly()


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
