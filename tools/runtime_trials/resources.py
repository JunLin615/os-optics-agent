"""Observations of a deployment that somebody else recorded: device memory, KV cache, host memory, service events.

This module imports and summarizes them. It starts no monitor and asks no service. What a file does not say stays
unknown, for each device and each quantity on its own: 640 GB in total says nothing about one card.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path

from .records import MAX_INT, TrialError, is_count, read_ndjson

SAMPLE_SCHEMA = "os-optics.resource-samples.v1"
EVENTS = ("out_of_memory", "service_restarts", "kv_evictions", "kv_recomputes", "lost_tasks", "model_fallbacks")
#: Events that a tier may not have even once.
FATAL = ("out_of_memory", "service_restarts", "lost_tasks", "model_fallbacks")
SAMPLE_COUNTS = ("memory_used_bytes", "memory_total_bytes", "kv_used_bytes", "kv_total_bytes")
SAMPLE_KEYS = {"schema", "at_us", "device", "source", "events", *SAMPLE_COUNTS}
MIB = 1024 * 1024
#: A growth of the KV floor needs this many windows with samples before it is called growth or reclaimed.
WINDOWS = 3


def check_samples(rows) -> list[dict]:
    out = []
    for i, row in enumerate(rows, 1):
        where = f"resource sample {i}"
        if not isinstance(row, dict):
            raise TrialError(f"{where}: expected a JSON object")
        if row.get("schema", SAMPLE_SCHEMA) != SAMPLE_SCHEMA:
            raise TrialError(f"{where}: expected schema {SAMPLE_SCHEMA}, not {row['schema']!r}")
        if unknown := sorted(set(row) - SAMPLE_KEYS):
            raise TrialError(f"{where}: unknown fields {unknown}")
        if not is_count(row.get("at_us")):
            raise TrialError(f"{where}: at_us must be an integer on the run's clock")
        if not isinstance(row.get("device"), str) or not row["device"]:
            raise TrialError(f"{where}: device must name one device, or 'host'")
        for key in SAMPLE_COUNTS:
            if row.get(key) is not None and not is_count(row[key]):
                raise TrialError(f"{where}: {key} must be an integer or null")
        for used, total in (("memory_used_bytes", "memory_total_bytes"), ("kv_used_bytes", "kv_total_bytes")):
            if None not in (row.get(used), row.get(total)) and row[used] > row[total]:
                raise TrialError(f"{where}: {used} exceeds {total}")
        events = row.get("events")
        if events is not None and (not isinstance(events, dict) or set(events) - set(EVENTS) or
                                   not all(is_count(v) for v in events.values())):
            raise TrialError(f"{where}: events are cumulative counts of {', '.join(EVENTS)}")
        out.append(dict(row))
    return out


def read_nvidia_smi(text: str) -> list[dict]:
    """``nvidia-smi --query-gpu=timestamp,index,memory.used,memory.total --format=csv``. The first sample is time zero.
    The tool knows nothing of a KV cache, so those fields stay absent."""
    rows = list(csv.reader(io.StringIO(text), skipinitialspace=True))
    if not rows:
        raise TrialError("nvidia-smi: the file is empty")
    names = [cell.split(" [")[0].strip() for cell in rows[0]]
    units = {n: cell.partition("[")[2].rstrip("] ") for n, cell in zip(names, rows[0])}
    if missing := {"timestamp", "index", "memory.used", "memory.total"} - set(names):
        raise TrialError(f"nvidia-smi: missing columns {sorted(missing)}")
    if {units["memory.used"], units["memory.total"]} != {"MiB"}:
        raise TrialError("nvidia-smi: memory must be in MiB (keep the header and its units)")
    out, origin = [], None
    for line, cells in enumerate(rows[1:], 2):
        if not cells:
            continue
        row = dict(zip(names, cells))
        try:
            at = datetime.strptime(row["timestamp"], "%Y/%m/%d %H:%M:%S.%f")
            sample = {"device": f"gpu-{int(row['index'])}", "source": "nvidia-smi"}
            for column, key in (("memory.used", "memory_used_bytes"), ("memory.total", "memory_total_bytes")):
                value = row[column].removesuffix("MiB").strip()
                sample[key] = None if value in ("[N/A]", "[Not Supported]") else int(value) * MIB
        except (KeyError, ValueError):
            raise TrialError(f"nvidia-smi: line {line} cannot be read") from None
        origin = origin or at
        elapsed = at - origin
        if elapsed.total_seconds() < 0:
            raise TrialError(f"nvidia-smi: line {line} is earlier than the first sample")
        out.append({"at_us": (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds, **sample})
    return check_samples(out)


def read_samples(path) -> list[dict]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        try:
            return read_nvidia_smi(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as error:
            raise TrialError(f"{path.name}: cannot be read ({type(error).__name__})") from None
    return check_samples(read_ndjson(path))


def kv_trend(samples, limit_us: int | None) -> dict:
    """Whether the KV cache is given back. The lowest use in each third of the record is its floor. A floor that only
    rises, and would pass the capacity before ``limit_us``, disqualifies. One that fell and then rose above its start
    is projected from its lowest point, and is unknown if that would pass the capacity. So are too few samples."""
    points = sorted((s["at_us"], s["kv_used_bytes"]) for s in samples if s.get("kv_used_bytes") is not None)
    totals = {s["kv_total_bytes"] for s in samples if s.get("kv_total_bytes")}
    unknown = {"reclaimed": None, "exhausts_before_limit": None, "floors_bytes": None}
    if len(points) < WINDOWS or points[-1][0] == points[0][0]:
        return unknown
    start, span = points[0][0], points[-1][0] - points[0][0]
    windows = [[] for _ in range(WINDOWS)]
    for at, used in points:
        windows[min(WINDOWS - 1, (at - start) * WINDOWS // span)].append(used)
    if not all(windows):
        return unknown
    floors = [min(w) for w in windows]
    if floors[-1] <= floors[0]:
        return {"reclaimed": True, "exhausts_before_limit": False, "floors_bytes": floors}
    rising = floors == sorted(floors)
    since = 0 if rising else floors.index(min(floors))
    exhausts = None
    if totals and limit_us is not None:
        # the floors lie a third of the record apart
        rate = (floors[-1] - floors[since]) / (span * (WINDOWS - 1 - since) / WINDOWS)
        exhausts = floors[-1] + rate * max(0, start + limit_us - points[-1][0]) > min(totals)
        if exhausts and not rising:
            exhausts = None
    return {"reclaimed": False if rising else None, "exhausts_before_limit": exhausts, "floors_bytes": floors}


def _cover(times) -> int | None:
    """First to last sample, if each third of that time has one. Two samples hours apart observed nothing between."""
    times = sorted(times)
    span = times[-1] - times[0] if times else 0
    if not span or len({min(WINDOWS - 1, (t - times[0]) * WINDOWS // span) for t in times}) < WINDOWS:
        return None
    return span


def summarize(samples, *, devices=(), limit_us: int | None = None) -> dict:
    """``devices``: every device the deployment has. One without a sample is unknown, not left out, and so is the
    whole list when nobody gave it."""
    by_device: dict[str, list] = {d: [] for d in devices}
    for sample in samples:
        by_device.setdefault(sample["device"], []).append(sample)
    out, events = {}, dict.fromkeys(EVENTS)
    for device, rows in sorted(by_device.items()):
        at = {q: _cover([r["at_us"] for r in rows if r.get(q) is not None]) for q in ("memory_used_bytes", "kv_used_bytes")}
        used = [r["memory_used_bytes"] for r in rows if r.get("memory_used_bytes") is not None]
        free = [r["memory_total_bytes"] - r["memory_used_bytes"] for r in rows
                if None not in (r.get("memory_used_bytes"), r.get("memory_total_bytes"))]
        kv = [r["kv_used_bytes"] for r in rows if r.get("kv_used_bytes") is not None]
        out[device] = {"samples": len(rows), "memory_peak_bytes": max(used, default=None),
                       "memory_least_free_bytes": min(free, default=None), "kv_peak_bytes": max(kv, default=None),
                       "kv": kv_trend(rows, limit_us),
                       "covered_us": None if None in at.values() else min(at.values())}
        for name in EVENTS:
            counts = [r["events"][name] for r in rows if (r.get("events") or {}).get(name) is not None]
            if counts:
                events[name] = min(MAX_INT, (events[name] or 0) + max(counts))
    cards = {d: v for d, v in out.items() if d != "host"}
    covers = [v["covered_us"] for v in cards.values()] + [
        _cover([s["at_us"] for s in samples if (s.get("events") or {}).get(name) is not None]) for name in FATAL]
    return {"devices": out, "events": events,
            "unknown": sorted([f"{d}.{q}" for d, v in cards.items() for q in ("memory_peak_bytes", "kv_peak_bytes")
                               if v[q] is None] + [f"events.{n}" for n, v in events.items() if v is None] +
                              ([] if devices else ["device list"])),
            # the shortest record of any card or fatal event: a long log of one card does not cover another
            "covered_us": None if None in covers else min(covers)}
