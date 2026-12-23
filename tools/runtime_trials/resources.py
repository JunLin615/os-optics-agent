"""Observations of a deployment that somebody else recorded: device memory, KV cache, host memory, service events.

This module imports and summarizes them. It starts no monitor and asks no service. What a file does not say stays
unknown, for each device and each quantity on its own: 640 GB in total says nothing about one card.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path

from .records import MAX_INT, TrialError, is_count, is_name, read_ndjson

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
        if not is_name(row.get("device")):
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


def read_nvidia_smi(text: str, start_us: int) -> list[dict]:
    """``nvidia-smi --query-gpu=timestamp,index,memory.used,memory.total --format=csv``. ``start_us`` is the
    time of the first sample on the clock of the model calls, negative if the monitor started first. Samples before that
    clock's zero are left out. The tool knows nothing of a KV cache, so those fields stay absent."""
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
        at_us = start_us + (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
        if at_us >= 0:
            out.append({"at_us": at_us, **sample})
    return check_samples(out)


def is_csv(path) -> bool:
    return Path(path).suffix.lower() == ".csv"


def read_samples(path, start_us: int | None = None) -> list[dict]:
    path = Path(path)
    if is_csv(path):
        if start_us is None:
            raise TrialError(f"{path.name}: say when its first sample was taken, on the clock of the model calls")
        try:
            return read_nvidia_smi(path.read_text(encoding="utf-8-sig"), start_us)
        except (OSError, UnicodeDecodeError) as error:
            raise TrialError(f"{path.name}: cannot be read ({type(error).__name__})") from None
    return check_samples(read_ndjson(path))


def kv_trend(samples, limit_us: int | None) -> dict:
    """Whether the KV cache is given back. The lowest use in each third of the record is its floor. Growth is what the
    floor gained since the middle third: a cache that fills once at the start and then stays level does not grow. Only the
    time after the last sample is projected, because what was measured until then is known to have fitted.

    A floor that only rises, and would pass the capacity before ``limit_us``, disqualifies. The answer is unknown if the
    floor fell before it rose, or stood still during the last third, and would still pass it, or with too few samples."""
    points = sorted((s["at_us"], s["kv_used_bytes"]) for s in samples if s.get("kv_used_bytes") is not None)
    totals = {s["kv_total_bytes"] for s in samples if s.get("kv_total_bytes")}
    unknown = {"reclaimed": None, "exhausts_before_limit": None, "floors_bytes": None}
    if len(points) < WINDOWS or points[-1][0] == points[0][0]:
        return unknown
    start, end = points[0][0], points[-1][0]
    windows = [[] for _ in range(WINDOWS)]
    for at, used in points:
        windows[min(WINDOWS - 1, (at - start) * WINDOWS // (end - start))].append((used, at))
    if not all(windows):
        return unknown
    low = [min(w) for w in windows]  # the lowest use of each third, and when it was first reached
    floors = [used for used, _at in low]
    if floors[-1] <= floors[0] or floors[-1] <= floors[-2]:
        return {"reclaimed": True if floors[-1] <= floors[0] else None, "exhausts_before_limit": False, "floors_bytes": floors}
    rising, exhausts = floors == sorted(floors), None
    if totals and limit_us is not None:
        (before, since), (floor, at) = low[-2:]
        rate = (floor - before) / (at - since)
        # where the floor stands at the last sample: this growth would put it there, unless a later sample was lower
        level = min(used + rate * (end - then) for used, then in windows[-1])
        rate = (level - before) / (end - since)
        exhausts = level + rate * max(0, start + limit_us - end) > min(totals)
        if exhausts and (not rising or any(used <= floor and then > at for used, then in windows[-1])):
            exhausts = None
    return {"reclaimed": False if rising else None, "exhausts_before_limit": exhausts, "floors_bytes": floors}


def _missed(times, window) -> int | None:
    """How much of the start or the end of ``window`` the samples leave unobserved, whichever is more. Null unless each
    third of it has a sample: two samples hours apart observed nothing between, and a record of another time nothing."""
    if window is None:
        return None
    start, end = window
    inside = [t for t in times if start <= t <= end]
    if len({min(WINDOWS - 1, (t - start) * WINDOWS // (end - start)) for t in inside}) < WINDOWS:
        return None
    return max(min(inside) - start, end - max(inside))


def summarize(samples, *, devices=(), limit_us: int | None = None, window=None) -> dict:
    """``devices``: every device the deployment has. One without a sample is unknown, not left out, and so is the
    whole list when nobody gave it. ``window``: when every team was at work, on the same clock."""
    by_device: dict[str, list] = {d: [] for d in devices}
    for sample in samples:
        by_device.setdefault(sample["device"], []).append(sample)
    out, events, reset = {}, dict.fromkeys(EVENTS), []
    for device, rows in sorted(by_device.items()):
        missed = [_missed([r["at_us"] for r in rows if r.get(q) is not None], window)
                  for q in ("memory_used_bytes", "kv_used_bytes")]
        used = [r["memory_used_bytes"] for r in rows if r.get("memory_used_bytes") is not None]
        free = [r["memory_total_bytes"] - r["memory_used_bytes"] for r in rows
                if None not in (r.get("memory_used_bytes"), r.get("memory_total_bytes"))]
        kv = [r["kv_used_bytes"] for r in rows if r.get("kv_used_bytes") is not None]
        out[device] = {"samples": len(rows), "memory_peak_bytes": max(used, default=None),
                       "memory_least_free_bytes": min(free, default=None), "kv_peak_bytes": max(kv, default=None),
                       # from the trial's start, not the monitor's: loading the model is no growth of the trial
                       "kv": kv_trend([r for r in rows if window is None or window[0] <= r["at_us"] <= window[1]], limit_us),
                       "missed_us": None if None in missed else max(missed)}
        for name in EVENTS:
            counts = [r["events"][name] for r in sorted(rows, key=lambda r: r["at_us"]) if (r.get("events") or {}).get(name) is not None]
            if counts != sorted(counts):  # a cumulative counter that falls was started again, with what it counted
                reset.append(f"{device}.{name} went backwards")
            if counts:
                events[name] = min(MAX_INT, (events[name] or 0) + max(counts))
    cards = {d: v for d, v in out.items() if d != "host"}
    missed = [v["missed_us"] for v in cards.values()] + [
        _missed([s["at_us"] for s in samples if (s.get("events") or {}).get(name) is not None], window) for name in FATAL]
    return {"devices": out, "events": events,
            "unknown": sorted([f"{d}.{q}" for d, v in cards.items() for q in ("memory_peak_bytes", "kv_peak_bytes")
                               if v[q] is None] + [f"events.{n}" for n, v in events.items() if v is None] +
                              reset + ([] if set(devices) - {"host"} else ["device list"])),
            # the worst record of any card or fatal event: a long log of one card does not cover another
            "missed_us": None if None in missed else max(missed)}
