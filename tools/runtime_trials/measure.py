"""What a set of model calls shows: attempts, overlap, latency, queueing, truncation, retries and identity.

An attempt is open from its arrival at the service to its end. It is in service from its admission. The two differ by the
queue, and a host that sends four requests to a service that runs one at a time has four open and one in service.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

#: Below this many values the report also lists them all.
SMALL_SAMPLE = 20


#: A team is at work while it has a request open, and between two requests that are no further apart than this.
PAUSE_US = 300_000_000

#: How the common chat APIs name an answer that was cut at its limit, and one that ended by itself.
CUT = {"length", "max_tokens", "max_output_tokens"}
FINISHED = {"stop", "tool_calls", "function_call", "end_turn", "tool_use", "stop_sequence"}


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


def _merge(spans, gap: int = 0) -> list[tuple[int, int]]:
    """The union of ``spans``. Two that are at most ``gap`` apart become one."""
    out: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if out and start - out[-1][1] <= gap:
            out[-1] = out[-1][0], max(out[-1][1], end)
        else:
            out.append((start, end))
    return out


def window(calls, teams) -> tuple[int, int] | None:
    """The longest time in which every one of ``teams`` was at work without a pause of more than PAUSE_US. Requests hours
    apart do not cover the hours between them, and one team that goes on alone does not extend the time."""
    common = None
    for team in teams:
        mine = _merge(_span([c for c in calls if c.get("team") == team], "arrived_us", "ended_us"), PAUSE_US)
        common = mine if common is None else [(max(a, c), min(b, d)) for a, b in common for c, d in mine
                                              if min(b, d) > max(a, c)]
    return max(((a, b) for a, b in common or () if b > a), key=lambda w: (w[1] - w[0], -w[0]), default=None)


def busy(calls, start: int, end: int) -> int:
    """How long at least one of ``calls`` was open between ``start`` and ``end``."""
    return sum(max(0, min(b, end) - max(a, start)) for a, b in _merge(_span(calls, "arrived_us", "ended_us")))


def together(calls, start: int = 0, end: int | None = None) -> dict:
    """The most different work calls open at once between ``start`` and ``end``. Two attempts of one call are one call, and
    the host's own auxiliary calls are none, although both take a place under the call limit. ``unsure`` counts the rows that
    do not say which call or purpose they had, or when they ended: the true number may be higher."""
    groups, unsure = defaultdict(list), 0
    for c in calls:
        if end is not None and c["arrived_us"] >= end or c.get("ended_us") is not None and c["ended_us"] <= start:
            continue
        if c.get("purpose") == "auxiliary":
            continue
        if None in (c.get("purpose"), c.get("logical_id"), c.get("ended_us")):
            unsure += 1
            continue
        stop = c["ended_us"] if end is None else min(c["ended_us"], end)
        groups[c.get("team"), c["logical_id"]].append((max(c["arrived_us"], start), stop))
    return {"peak": peak([span for spans in groups.values() for span in _merge(spans)]), "unsure": unsure}


def reached(seen: dict, want: int) -> bool | None:
    """Whether ``together`` shows ``want`` calls at once."""
    return True if seen["peak"] >= want else None if seen["unsure"] else False


def peaks(calls, start: int, end: int, parts: int = 3) -> list[int]:
    """The most different work calls open at once in each equal part of the time from ``start`` to ``end``."""
    edges = [start + (end - start) * n // parts for n in range(parts + 1)]
    return [together(calls, low, high)["peak"] for low, high in zip(edges, edges[1:])]


def retries(calls) -> dict:
    """Attempts of one logical call. A repeat is allowed once, and only after an attempt that ended without a result. One that
    the client had left may end later in the service's record: it is counted, and is no violation."""
    groups, unknown, failed = defaultdict(list), 0, 0
    for c in calls:
        if c.get("logical_id") is None:
            unknown += 1
            failed += c["status"] != "ok"
        else:
            groups[c.get("team"), c["logical_id"]].append(c)
    repeated, after_result, more_than_one, unresolved, early, left = 0, 0, 0, 0, 0, 0
    for attempts in groups.values():
        attempts.sort(key=lambda c: c["arrived_us"])
        # a record may hold only the last attempt and say that it was the third
        number = max(len(attempts), *(c.get("attempt") or 1 for c in attempts))
        repeated += number - 1
        after_result += sum(1 for c in attempts[:-1] if c["status"] == "ok")
        for before, after in zip(attempts, attempts[1:]):
            if before.get("ended_us") is not None and after["arrived_us"] < before["ended_us"]:
                early += before["status"] != "cancelled"
                left += before["status"] == "cancelled"
        more_than_one += number > 2
        unresolved += all(c["status"] != "ok" for c in attempts)
    return {"logical_calls": len(groups), "repeated_attempts": repeated, "after_a_result": after_result,
            "calls_with_more_than_one_retry": more_than_one, "before_the_end_of_an_attempt": early,
            "before_a_cancelled_attempt_ended": left, "calls_without_a_result": unresolved,
            "attempts_of_unknown_call": unknown, "failed_attempts_of_unknown_call": failed}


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
    """An answer stopped at its limit says so, in the words of its API. A word that is not known here is unknown, not
    a normal end. A cut input does not say so, and needs the service's or the material's word."""
    ends = [str(c.get("finish_reason") or "").lower() for c in calls]
    known = [c for c in calls if c.get("input_cut") is not None]
    return {"answers_at_limit": sum(e in CUT for e in ends),
            "finish_unknown": sum(1 for c, e in zip(calls, ends) if c["status"] == "ok" and e not in CUT | FINISHED),
            "inputs_cut": sum(1 for c in known if c["input_cut"]), "input_unknown": len(calls) - len(known)}


def tools(calls) -> dict:
    offered = defaultdict(set)
    unknown = 0
    for c in calls:
        unknown += c.get("tools_offered") is None or c.get("tools_missing") is None
        if c.get("tools_offered") is not None:
            offered[c.get("actor") or "auxiliary"].update(c["tools_offered"])
    return {"offered": {k: sorted(v) for k, v in sorted(offered.items())}, "returns": tool_returns(calls),
            "wanted_but_not_offered": sorted({n for c in calls for n in c.get("tools_missing") or ()}),
            "unknown": unknown}


def tool_returns(calls) -> dict:
    """Tool calls that an answer asked for, and those whose result came back in a later request of the same actor. An
    offered tool proves neither."""
    work = sorted((c for c in calls if c.get("purpose") != "auxiliary"), key=lambda c: c["arrived_us"])
    asked, returned = {}, set()
    for c in work:
        returned |= {(c.get("actor"), i) for i in c.get("tool_results") or ()
                     if asked.get((c.get("actor"), i), c["arrived_us"] + 1) <= c["arrived_us"]}
        if c["status"] == "ok":
            asked |= {(c.get("actor"), i): c["ended_us"] for i in c.get("tool_calls") or ()}
    return {"asked": len(asked), "returned": len(returned),
            "unknown": sum(c.get("tool_results") is None or c["status"] == "ok" and c.get("tool_calls") is None for c in work)}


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
