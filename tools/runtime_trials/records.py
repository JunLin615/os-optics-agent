"""The files a trial reads and writes: strict JSON, the host's run manifest and the record of model calls.

``os-optics.run.v1`` is owned by the host that enforces it. This module writes it and refuses what that host refuses, so
that a mistake is found before a launch. A null in a record means that nobody observed the value. It is never a zero.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

RUN_SCHEMA = "os-optics.run.v1"
CALLS_SCHEMA = "os-optics.model-calls.v1"
ARMS = ("B0", "B1", "Full")
#: An optional part of the manifest that puts a team together choice by choice. ``arm`` then only has to fit the roster.
ASSIGNMENT_SCHEMA = "os-optics.assignment.v1"
ASSIGNMENT_KEYS = ("schema", "roster", "execution", "reviews", "secretary")
ROSTERS = {"single": "B0", "fixed": "B1", "flexible": "Full"}
SPECIALISTS = ("lens-designer", "imaging-optimizer", "assembly-verifier")
METERS = ("manual", "host", "synthetic")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
MAX_INT = 2**53 - 1
#: What the scripted model on loopback calls itself. No deployment has this name.
FIXTURE_MODEL = "local-fixture"
#: The most model calls one team may have in flight.
TEAM_CALLS = 4
MANIFEST_TEXT = ("run_id", "task", "model_ref")
MANIFEST_COUNTS = ("capacity", "budget_us", "wall_limit_us", "physical_cores", "max_calls")
MANIFEST_KEYS = ("schema", "run_id", "task", "arm", "capacity", "budget_us", "wall_limit_us", "physical_cores",
                 "max_calls", "model_ref", "meter")

MARKER = re.compile(r"mk:[^:\s]+:\S+")
#: ``session_id`` is the launcher session of the run that sent the call (``processes`` in evidence.json), not the actor's own.
CALL_TEXT = ("logical_id", "team", "actor", "purpose", "requested_model", "served_model", "finish_reason", "run_id",
             "session_id")
CALL_TIMES = ("arrived_us", "admitted_us", "first_output_us", "ended_us")
#: Lists of names in a call. ``tool_calls`` are the ids of the tool calls that the answer asked for, ``tool_results`` the ids
#: whose results the request carried.
CALL_LISTS = ("tools_offered", "tools_missing", "tool_calls", "tool_results", "markers_visible")
CALL_STATUS = ("ok", "error", "dropped", "cancelled", "open")


class TrialError(ValueError):
    """An input that cannot be used, with the reason a person can act on."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise TrialError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _constant(name):
    raise TrialError(f"{name} is not a finite number")


def parse(text: str, where: str = "input"):
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except TrialError as error:
        raise TrialError(f"{where}: {error}") from None
    except ValueError as error:
        raise TrialError(f"{where}: not JSON ({error})") from None


def read_json(path) -> object:
    path = Path(path)
    try:
        return parse(path.read_text(encoding="utf-8-sig"), path.name)
    except (OSError, UnicodeDecodeError) as error:
        raise TrialError(f"{path.name}: cannot be read ({type(error).__name__})") from None


def read_ndjson(path) -> list:
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8-sig").split("\n")  # not splitlines: U+2028 may stand in a string
    except (OSError, UnicodeDecodeError) as error:
        raise TrialError(f"{path.name}: cannot be read ({type(error).__name__})") from None
    return [parse(line, f"{path.name}:{i}") for i, line in enumerate(lines, 1) if line.strip()]


def write_new(path, text: str) -> Path:
    """Write a file that does not exist yet: a run's evidence is never overwritten."""
    path = Path(path)
    with open(path, "x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def write_json(path, document) -> Path:
    return write_new(path, json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def write_ndjson(path, rows) -> Path:
    return write_new(path, "".join(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n" for r in rows))


def clean_folder(path) -> Path:
    """Create ``path`` for one run, private to the user. An existing folder is refused, even an empty one."""
    path = Path(path).absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        raise TrialError(f"{path} exists. Every run starts in a new folder") from None
    return path


def is_count(value, least: int = 0) -> bool:
    return type(value) is int and least <= value <= MAX_INT


def is_token(value) -> bool:
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def is_name(value) -> bool:
    """Text that names something. An empty or padded one would silently match nothing."""
    return isinstance(value, str) and value != "" and value == value.strip()


# ------------------------------------------------------------------------------------------------- run manifest

def check_manifest(document) -> dict:
    if not isinstance(document, dict):
        raise TrialError("run manifest: expected a JSON object")
    if document.get("schema") != RUN_SCHEMA:
        raise TrialError(f"run manifest: expected schema {RUN_SCHEMA}, not {document.get('schema')!r}")
    if unknown := sorted(set(document) - {*MANIFEST_KEYS, "assignment"}):
        raise TrialError(f"run manifest: unknown fields {unknown}")
    if missing := [k for k in MANIFEST_KEYS if k not in document]:
        raise TrialError(f"run manifest: missing fields {missing}")
    for key in MANIFEST_TEXT:
        if not is_token(document[key]):
            raise TrialError(f"run manifest: {key} must be a short opaque identifier")
    for key in MANIFEST_COUNTS:
        if not is_count(document[key], 1):
            raise TrialError(f"run manifest: {key} must be a positive integer")
    if document["arm"] not in ARMS:
        raise TrialError(f"run manifest: arm must be one of {', '.join(ARMS)}")
    if document["meter"] not in METERS:
        raise TrialError(f"run manifest: meter must be one of {', '.join(METERS)}")
    if document["max_calls"] > TEAM_CALLS:
        raise TrialError(f"run manifest: max_calls is at most {TEAM_CALLS} for one team")
    if "assignment" in document:
        _check_assignment(document["assignment"], document["arm"])
    return dict(document)


def _check_assignment(value, arm: str) -> None:
    if not isinstance(value, dict) or set(value) != set(ASSIGNMENT_KEYS) or value["schema"] != ASSIGNMENT_SCHEMA:
        raise TrialError(f"assignment: expected schema {ASSIGNMENT_SCHEMA} with exactly the fields {', '.join(ASSIGNMENT_KEYS)}")
    roster, execution, reviews = value["roster"], value["execution"], value["reviews"]
    if not isinstance(roster, str) or roster not in ROSTERS or execution not in ("owner", "posts") or type(value["secretary"]) is not bool:
        raise TrialError(f"assignment: roster is one of {', '.join(ROSTERS)}, execution owner or posts, secretary true or false")
    if not isinstance(reviews, list) or reviews not in ([], ["optical"], ["mission"], ["optical", "mission"], ["mission", "optical"]):
        raise TrialError("assignment: reviews lists optical, mission, both or neither")
    if arm != ROSTERS[roster]:
        raise TrialError(f"assignment: roster {roster} needs arm {ROSTERS[roster]}, not {arm}")
    if roster == "single" and (execution != "owner" or reviews or value["secretary"]):
        raise TrialError("assignment: a single designer executes alone, without reviews and secretary")


def first_posts(manifest: dict) -> tuple:
    """The posts that a run of this manifest begins with. The first one owns the design."""
    if manifest["arm"] == "B0":
        return ("designer",)
    if chosen := manifest.get("assignment"):
        return ("lead", "executor", *(("secretary",) if chosen["secretary"] else ()))
    return ("lead", *SPECIALISTS)


def make_manifest(run_id: str, *, arm: str = "B1", task: str = "neutral", capacity: int = 10,
                  budget_us: int = 1_000_000, wall_limit_us: int = 300_000_000, physical_cores: int = 1,
                  max_calls: int = TEAM_CALLS, model_ref: str = FIXTURE_MODEL, meter: str = "manual",
                  assignment: dict | None = None) -> dict:
    return check_manifest({"schema": RUN_SCHEMA, "run_id": run_id, "task": task, "arm": arm, "capacity": capacity,
                           "budget_us": budget_us, "wall_limit_us": wall_limit_us, "physical_cores": physical_cores,
                           "max_calls": max_calls, "model_ref": model_ref, "meter": meter,
                           **({} if assignment is None else {"assignment": assignment})})


def launch_name(trial_id: str) -> str:
    """The trial's name with a part that no other launch has. Runs are named and material is marked with it, so that a record
    left by an earlier launch of the same trial is never taken for one of this."""
    return f"{trial_id}-{uuid.uuid4().hex[:8]}"


def effective_calls(manifest: dict) -> int:
    """B0 reasons serially, whatever the manifest allows."""
    return 1 if manifest["arm"] == "B0" else min(manifest["max_calls"], TEAM_CALLS)


# ------------------------------------------------------------------------------------------------- model calls

def check_calls(rows) -> list[dict]:
    """The rows of ``os-optics.model-calls.v1``, one per attempt. Only ``call_id``, ``status`` and ``arrived_us`` are
    required, and ``ended_us`` of an ``ok`` call. Every other field may be null or absent, and is then unknown."""
    if not isinstance(rows, list):
        raise TrialError("model calls: expected a list of attempts")
    out, seen = [], set()
    for i, row in enumerate(rows, 1):
        where = f"model call {i}"
        if not isinstance(row, dict):
            raise TrialError(f"{where}: expected a JSON object")
        if row.get("schema", CALLS_SCHEMA) != CALLS_SCHEMA:
            raise TrialError(f"{where}: expected schema {CALLS_SCHEMA}, not {row['schema']!r}")
        if not is_token(row.get("call_id")) or row["call_id"] in seen:
            raise TrialError(f"{where}: call_id must be a unique identifier")
        seen.add(row["call_id"])
        if row.get("status") not in CALL_STATUS:
            raise TrialError(f"{where}: status must be one of {', '.join(CALL_STATUS)}")
        for key in CALL_TEXT:
            if row.get(key) is not None and not is_name(row[key]):
                raise TrialError(f"{where}: {key} must be text without spaces around it, or null when it is not known")
        for key in ("attempt", "input_bytes", *CALL_TIMES):
            if row.get(key) is not None and not is_count(row[key], 1 if key == "attempt" else 0):
                raise TrialError(f"{where}: {key} must be an integer or null")
        if row.get("arrived_us") is None:
            raise TrialError(f"{where}: arrived_us is required")
        for key in CALL_LISTS:
            value = row.get(key)
            if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                raise TrialError(f"{where}: {key} must be a list of names or null")
        if not all(MARKER.fullmatch(m) for m in row.get("markers_visible") or ()):
            raise TrialError(f"{where}: a visible marker has the form mk:<team>:<name>")
        for key in ("input_cut", "gate_filled", "synthetic"):
            if row.get(key) not in (None, True, False):
                raise TrialError(f"{where}: {key} must be true, false or null")
        times = [row[k] for k in CALL_TIMES if row.get(k) is not None]
        if times != sorted(times):
            raise TrialError(f"{where}: the times are out of order")
        if row["status"] == "ok" and row.get("ended_us") is None:
            raise TrialError(f"{where}: a completed call needs ended_us")
        out.append(dict(row))
    return out
