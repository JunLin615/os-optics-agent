"""Stored conversations as the pinned runtime writes them (@deepseek-ai/dsh-session-persistence-jsonl, dsh 0.3.0-rc.2):
``session.v4.jsonl.zstd`` holds one zstd frame with exactly the header line, then frames of event lines. The runtime's
own reader accepts these logs (tests/test_launcher_import_sessions.py asks it when a bundle is given)."""
from __future__ import annotations

import json

LOG = "session.v4.jsonl.zstd"
CREATED = 1797368837204


def zstd_frame(data: bytes) -> bytes:
    """``data`` as one zstd frame of stored blocks (RFC 8878): no compressor needed."""
    size = 1 << 17
    blocks = [data[i:i + size] for i in range(0, len(data), size)] or [b""]
    frame = b"\x28\xb5\x2f\xfd\x00\x38"  # magic, no content size or checksum, a 128 KiB window
    for index, block in enumerate(blocks):
        frame += (len(block) << 3 | (index == len(blocks) - 1)).to_bytes(3, "little") + block
    return frame


def header(sid: str, cwd: str, **fields) -> dict:
    return {"type": "session", "version": 4, "id": sid, "createdAt": CREATED, "cwd": cwd, "isSeeded": False,
            "delegationDepth": 0, "agentPreset": "os-optics-lead"} | fields


def lines(*rows: dict) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def event_lines(turns: int) -> bytes:
    rows: list[dict] = [{"type": "permission/preset", "data": {"preset": "default"}}]
    for turn in range(1, turns + 1):
        rows += [{"type": "turn/start", "data": {"turn": turn}}, {"type": "turn/end", "data": {"turn": turn}}]
    return lines(*({"seq": seq, "time": CREATED + 1 + seq} | row for seq, row in enumerate(rows)))


def session_log(sid: str, cwd: str, turns: int = 1, **fields) -> bytes:
    """A whole compressed log; ``fields`` change its header."""
    return zstd_frame(lines(header(sid, cwd, **fields))) + zstd_frame(event_lines(turns))


def cache_row(cwd: str, title: str, turns: int) -> str:
    """The Session's row in the runtime's projection cache."""
    return json.dumps({"version": 3, "record": {
        "identity": {"formatVersion": 4, "createdAt": CREATED, "cwd": cwd, "isSeeded": False},
        "rows": {"title": {"val": title}, "turnOutline": {"val": {"turns": [{"n": i} for i in range(turns)]}}}}})
