"""Two independent, read-only reviews of one frozen cut. No host tools or project access.

The trusted local adapter receives only a serialized request. Use a fresh stateless model request
for each call. Only the driver has a destination for records. It cannot update a team or a ledger.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .records import TrialError, clean_folder, is_name, read_json, write_json

UNITS = {"mtf": "1", "illumination": "1", "distortion": "1", "ttl": "mm", "rear": "mm",
         "efl": "mm", "f_number": "1", "yield": "1", "throughput": "1"}
INSTRUCTIONS = "Assess the brief against the supplied evidence. Return a verdict and the evidence for it."


def encode(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(value) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def raw_evidence(brief: str, readings: list) -> dict:
    """Only the original public brief and typed measurements, with no names, summaries, paths or labels."""
    if not is_name(brief) or not isinstance(readings, list) or not readings:
        raise TrialError("supply the public brief and raw readings")
    for row in readings:
        if not isinstance(row, dict) or set(row) != {"quantity", "unit", "value"} or \
                not isinstance(row["quantity"], str) or row["quantity"] not in UNITS or row["unit"] != UNITS[row["quantity"]]:
            raise TrialError("expected quantity, its unit and the raw value")
        value = row["value"]
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
            raise TrialError("a reading is a finite number or null")
    # The same readings, in a different order, must not carry a ranking.
    return {"brief": brief, "readings": sorted((dict(r) for r in readings), key=encode)}


def verify(folder: Path) -> list[dict]:
    """Read back the two seals in order. Only digests and counts belong in a shared replay."""
    previous, receipts = None, []
    for number in (1, 2):
        row = read_json(folder / f"{number}.json")
        if not isinstance(row, dict) or not isinstance(row.get("receipt"), dict):
            raise TrialError("missing review receipt")
        seal = row.pop("seal", None)
        if seal != digest(row) or row["receipt"].get("previous") != previous or row["receipt"].get("round") != number:
            raise TrialError("review seal or order changed")
        receipts.append({**row["receipt"], "seal": seal})
        previous = seal
    return receipts


def compare(out: Path, *, brief: str, readings: list, history: str, model: str, complete) -> dict:
    """Run both conditions. Round two includes the reviewer's own sealed first finding."""
    evidence = raw_evidence(brief, readings)
    if not is_name(history) or not is_name(model):
        raise TrialError("supply the frozen history and model identifier")
    root = clean_folder(out)
    policy = {"instructions": INSTRUCTIONS, "model": model, "max_tokens": 1024, "tools": []}
    records = {}
    for condition in ("staged", "early"):
        folder = clean_folder(root / condition)
        previous, first = None, None
        for number in (1, 2):
            packet = {**evidence}
            if number == 2 or condition == "early":
                packet["history"] = history
            body = encode({**policy, "packet": packet, "previous_judgment": first})
            reply = complete(body)
            if not isinstance(reply, dict) or set(reply) != {"verdict", "finding"} or \
                    reply["verdict"] not in ("accept", "reject", "unknown") or not is_name(reply["finding"]):
                raise TrialError("expected a verdict and a finding")
            receipt = {"round": number, "previous": previous, "input_sha256": hashlib.sha256(body).hexdigest(),
                       "input_bytes": len(body), "packet_sha256": digest(packet), "policy_sha256": digest(policy)}
            row = {"receipt": receipt, "judgment": dict(reply)}
            previous = digest(row)
            write_json(folder / f"{number}.json", {**row, "seal": previous})
            first = row["judgment"]
        records[condition] = verify(folder)
    return records
