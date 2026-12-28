"""Claude Code PreToolUse hook to refuse AskUserQuestion when the Kit reports unattended operation.

By default in autonomous mode nobody waits to answer. Exit 2 refuses the call with a reason on stderr.
A user-directed session or an explicitly interactive FAREMA assignment allows it. The mode is the Kit's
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
import time
import uuid
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
RECORDS = "OS_OPTICS_ASK_RECORDS"
UNAVAILABLE = "User unavailable."
PROBE = "from os_optics_kit import design_mode; print(design_mode.current())"
TRIAL_PROBE = "import json; from os_optics_kit import design_mode; print(json.dumps(design_mode.describe()))"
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


def permits(report: object) -> bool | None:
    if not isinstance(report, dict):
        return None
    mode = normalize(report.get("mode"))
    if mode != "autonomous":
        return True if mode else None
    receipt = report.get("farema")
    return (report.get("interaction") == "interactive" and isinstance(receipt, dict)
            and receipt.get("schema") == "os-optics.farema.v1"
            and isinstance(receipt.get("effective"), dict) and receipt["effective"].get("unattended") is False)


def from_json(raw: str | None) -> bool | None:
    try:
        return permits(json.loads(raw or ""))
    except ValueError:
        return None


def may_ask() -> bool:
    trial = "OS_OPTICS_FAREMA" in os.environ or "DSH_OSO_FAREMA" in os.environ
    try:
        from os_optics_kit import design_mode
        if not trial:
            return design_mode.current() == "user-directed"
        decision = permits(design_mode.describe())
        if decision is not None:
            return decision
    except Exception:  # noqa: BLE001 - no Kit (or an older one) here: try the workspace's environment
        pass
    for python in (WORKSPACE / ".venv" / "bin" / "python", WORKSPACE / ".venv" / "Scripts" / "python.exe"):
        if python.is_file():
            raw = _run([str(python), "-c", TRIAL_PROBE if trial else PROBE])
            decision = from_json(raw) if trial else permits({"mode": raw})
            if decision is not None:
                return decision
    kit = shutil.which("os-optics-kit")
    if kit:
        decision = from_json(_run([kit, "mode"]))
        if decision is not None:
            return decision
    return read_directly() == "user-directed"


def observe(call: dict, folder: str, final: bool) -> None:
    """One private file per transmission. Tool ids identify retransmissions where supplied."""
    root = Path(folder)
    if not root.is_absolute():
        return
    root = root.resolve(strict=True)
    if WORKSPACE == root or WORKSPACE in root.parents:
        return
    row = {"schema": "os-optics.question.v1", "time_ns": time.time_ns(), "transmission": uuid.uuid4().hex,
           "session": call.get("session_id"), "recipient": "user"}
    if final:
        row.update(kind="final", text=call.get("last_assistant_message"))
    else:
        inputs = call.get("tool_input")
        row.update(kind="request", tool_call=call.get("tool_use_id"), reply=UNAVAILABLE,
                   questions=inputs.get("questions") if isinstance(inputs, dict) else None)
    path = root / f"{row['time_ns']}-{row['transmission']}.json"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as handle:
        json.dump(row, handle, ensure_ascii=True)


def main() -> int:
    try:
        call = json.load(sys.stdin.buffer)
    except ValueError:
        call = {}
    if not isinstance(call, dict):
        call = {}
    final = call.get("hook_event_name") == "Stop" or sys.argv[1:] == ["--final"]
    if not final and call.get("tool_name") not in (None, "AskUserQuestion"):
        return 0
    if not final and may_ask():
        return 0
    folder = os.environ.get(RECORDS)
    if folder:
        try:
            observe(call, folder, final)
        except (OSError, RuntimeError, ValueError):
            # Missing observation is a gap. Never send paths, a request or a continuation to the model.
            pass
    if final:
        return 0
    print(UNAVAILABLE if folder else REASON, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
