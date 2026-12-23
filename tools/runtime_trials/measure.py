"""What a set of model calls shows: attempts, overlap, latency, queueing, truncation, retries and identity.

An attempt is open from its arrival at the service to its end. It is in service from its admission. The two differ by the
queue, and a host that sends four requests to a service that runs one at a time has four open and one in service.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

#: Below this many values the report also lists them all.
SMALL_SAMPLE = 20


def peak(intervals) -> int:
    """The most intervals open at once. One that ends when another starts does not overlap it."""
    edges = sorted([(start, 1) for start, end in intervals if end > start] +
                   [(end, -1) for start, end in intervals if end > start])
    level = best = 0
    for _at, change in edges:
        level += change
        best = max(best, level)
    return best


def distribution(values, total: int | None = None) -> dict:
    """Median, tail and largest value by rank, with how many of ``total`` were never observed."""
    values = sorted(v for v in values if v is not None)
    out = {"count": len(values), "unknown": 0 if total is None else total - len(values), "median_us": None,
           "p90_us": None, "max_us": None}
    if values:
        def rank(q):
            return values[max(0, math.ceil(q * len(values)) - 1)]
        out |= {"median_us": rank(0.5), "p90_us": rank(0.9), "max_us": values[-1]}
        if len(values) < SMALL_SAMPLE:
            out["values_us"] = values
    return out


def _span(calls, start: str, end: str) -> list[tuple[int, int]]:
    return [(c[start], c[end]) for c in calls if c.get(start) is not None and c.get(end) is not None]


def _between(calls, start: str, end: str) -> dict:
    return distribution([e - s for s, e in _span(calls, start, end)], len(calls))


def overlap(calls) -> dict:
    """Overlap is an observation: null when an interval it needs is missing, never the number that was asked for."""
    unfinished = [c["call_id"] for c in calls if c.get("ended_us") is None]
    opened, served = _span(calls, "arrived_us", "ended_us"), _span(calls, "admitted_us", "ended_us")
    return {"peak_open": peak(opened) if opened and not unfinished else None,
            "peak_in_service": peak(served) if served and len(served) == len(calls) else None,
            "without_end": len(unfinished)}


def retries(calls) -> dict:
    """Attempts of one logical call. A repeat is allowed once, and only after an attempt that gave no result."""
    groups, unknown = defaultdict(list), 0
    for c in calls:
        if c.get("logical_id") is None:
            unknown += 1
        else:
            groups[c.get("team"), c["logical_id"]].append(c)
    repeated, after_result, more_than_one, unresolved = 0, 0, 0, 0
    for attempts in groups.values():
        attempts.sort(key=lambda c: c["arrived_us"])
        repeated += len(attempts) - 1
        after_result += sum(1 for c in attempts[:-1] if c["status"] == "ok")
        more_than_one += len(attempts) > 2
        unresolved += attempts[-1]["status"] != "ok"
    return {"logical_calls": len(groups), "repeated_attempts": repeated, "after_a_result": after_result,
            "calls_with_more_than_one_retry": more_than_one, "calls_without_a_result": unresolved,
            "attempts_of_unknown_call": unknown}


def identity(calls, model_ref: str | None = None) -> dict:
    """The model asked for and the model that answered, for every purpose, the host's own auxiliary calls included."""
    rows = Counter((c.get("purpose"), c.get("requested_model"), c.get("served_model")) for c in calls)
    answered = [c for c in calls if c["status"] == "ok"]
    expected = {model_ref} if model_ref else {c["requested_model"] for c in answered if c.get("requested_model")}
    return {"seen": [{"purpose": p, "requested": r, "served": s, "attempts": n} for (p, r, s), n in
                     sorted(rows.items(), key=lambda kv: tuple(str(x) for x in kv[0]))],
            "expected": sorted(expected),
            "other_model": sorted({m for c in calls for m in (c.get("requested_model"), c.get("served_model"))
                                   if m is not None and expected and m not in expected}),
            "unknown": sum(1 for c in answered if c.get("served_model") is None),
            "auxiliary_calls": sum(1 for c in calls if c.get("purpose") == "auxiliary"),
            "purpose_unknown": sum(1 for c in calls if c.get("purpose") is None)}


def truncation(calls) -> dict:
    """An answer stopped at its limit says so. A cut input does not, so it needs the service's or the material's word."""
    known = [c for c in calls if c.get("input_cut") is not None]
    return {"answers_at_limit": sum(1 for c in calls if c.get("finish_reason") == "length"),
            "finish_unknown": sum(1 for c in calls if c["status"] == "ok" and c.get("finish_reason") is None),
            "inputs_cut": sum(1 for c in known if c["input_cut"]), "input_unknown": len(calls) - len(known)}


def tools(calls) -> dict:
    offered = defaultdict(set)
    unknown = 0
    for c in calls:
        if c.get("tools_offered") is None:
            unknown += 1
        else:
            offered[c.get("actor") or "auxiliary"].update(c["tools_offered"])
    return {"offered": {k: sorted(v) for k, v in sorted(offered.items())},
            "wanted_but_not_offered": sorted({n for c in calls for n in c.get("tools_missing") or ()}),
            "unknown": unknown}


def summarize(calls, model_ref: str | None = None) -> dict:
    status = Counter(c["status"] for c in calls)
    longest = max((c["input_bytes"] for c in calls if c.get("input_bytes") is not None), default=None)
    return {"attempts": len(calls), "status": dict(sorted(status.items())), "overlap": overlap(calls),
            "queue": _between(calls, "arrived_us", "admitted_us"),
            "first_response": _between(calls, "arrived_us", "first_output_us"),
            "completion": _between(calls, "arrived_us", "ended_us"),
            "retries": retries(calls), "truncation": truncation(calls), "identity": identity(calls, model_ref),
            "tools": tools(calls), "longest_input_bytes": longest}


def slowest_team(walls: dict, baseline_us: int | None = None) -> dict:
    """``walls``: team -> wall clock of its slowest cycle, or null. One unknown team leaves the slowest unknown."""
    if not walls or any(v is None for v in walls.values()):
        return {"team": None, "wall_us": None, "ratio_to_one_team": None}
    team = max(sorted(walls), key=lambda k: walls[k])
    ratio = round(walls[team] / baseline_us, 3) if baseline_us else None
    return {"team": team, "wall_us": walls[team], "ratio_to_one_team": ratio}
