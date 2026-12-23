"""From trial reports and recorded cycles to a decision: how many teams a deployment carries, and which budget fits.

Screening asks whether a tier behaves. Qualification also asks for a record that covers the whole run limit and for
reference cycles, recorded at that number of teams, that leave the reserve. A synthetic record rehearses the method and
counts for nothing: its tier stays untested.
"""
from __future__ import annotations

import math
from fractions import Fraction

from .records import TrialError, is_count, is_token
from .schedule import CYCLES_PER_ENVIRONMENT, MAX_TEAMS, TASKS, missing_cycles

CALIBRATION_SCHEMA = "os-optics.calibration.v1"
HOUR_US = 3_600_000_000
#: Run limit in hours -> optical budgets in core hours, in the order they are tried.
OPTIONS = ((2, (4, 6)), (3, (6, 8)), (4, (8,)))
CYCLES = 3
TEAM_CORES = 4


def check_cycles(rows) -> list[dict]:
    out, seen = [], set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not is_token(row.get("environment")) or row.get("task") not in TASKS:
            raise TrialError(f"cycle {i}: needs an environment and a task of {', '.join(TASKS)}")
        if not is_count(row.get("cycle")) or type(row.get("synthetic")) is not bool:
            raise TrialError(f"cycle {i}: needs its number and whether it is synthetic")
        for key in ("core_us", "wall_us"):
            if row.get(key) is not None and not is_count(row[key], 1):
                raise TrialError(f"cycle {i}: {key} must be a positive integer, or null when it was not measured")
        if row.get("concurrent_teams") is not None and not is_count(row["concurrent_teams"], 1):
            raise TrialError(f"cycle {i}: concurrent_teams must be a positive integer or null")
        key = row["environment"], row["cycle"]
        if key in seen:
            raise TrialError(f"cycle {i}: {row['environment']} has cycle {row['cycle']} twice")
        seen.add(key)
        out.append({**row, "recorded": row.get("recorded", True)})
    return out


def fits(core_us: int, wall_us: int, budget_us: int, limit_us: int) -> bool:
    """Three cycles within 80% of both limits, and a budget four cores can spend in time. Integers, never rounded."""
    return (10 * CYCLES * core_us <= 8 * budget_us and 10 * CYCLES * wall_us <= 8 * limit_us and
            budget_us <= TEAM_CORES * limit_us)


def select_budget(rows, environments, *, per_environment: int = CYCLES_PER_ENVIRONMENT) -> dict:
    """The shortest limit whose conditions the slowest cycle meets, then its smallest budget."""
    recorded = [r for r in check_cycles(rows) if r["recorded"]]
    missing = missing_cycles(recorded, environments)
    unmeasured = [f"{r['environment']}#{r['cycle']}" for r in recorded if None in (r.get("core_us"), r.get("wall_us"))]
    short = [e for e in environments if sum(r["environment"] == e for r in recorded) < per_environment]
    synthetic = any(r["synthetic"] for r in recorded)
    measured = [r for r in recorded if None not in (r.get("core_us"), r.get("wall_us"))]
    core, wall = (max((r[k] for r in measured), default=None) for k in ("core_us", "wall_us"))
    options = [{"run_limit_h": hours, "budget_core_h": budget,
                "fits": fits(core, wall, budget * HOUR_US, hours * HOUR_US) if measured else None}
               for hours, budgets in OPTIONS for budget in budgets]
    first = next((o for o in options if o["fits"]), None)
    settled = bool(first) and not (missing or unmeasured or short or synthetic)
    return {"slowest_core_us": core, "slowest_wall_us": wall, "options": options,
            "candidate": first and {k: first[k] for k in ("run_limit_h", "budget_core_h")},
            "selected": settled, "missing": missing, "unmeasured": unmeasured,
            "fewer_cycles_than_planned": short, "synthetic": synthetic}


def judge_tier(report: dict, limit_us: int | None, budget_us: int | None = None, rows=()) -> dict:
    """One trial report as evidence for its tier: rehearsed, failed, incomplete, screened or passed, and why."""
    teams = len(report["teams"])
    checks = {c["name"]: c for c in report["checks"]}
    covered, reasons = report.get("covered_us"), []
    reasons += [f"{n}: {c['detail']}" for n, c in checks.items() if c["result"] != "pass"]
    slow = None
    if limit_us is not None and budget_us is not None:
        mine = [r for r in rows if r.get("concurrent_teams") == teams and r["recorded"] and not r["synthetic"]]
        if mine and all(None not in (r.get("core_us"), r.get("wall_us")) for r in mine):
            slow = not fits(max(r["core_us"] for r in mine), max(r["wall_us"] for r in mine), budget_us, limit_us)
    if report["synthetic"]:
        status = "rehearsed"
        reasons.append("synthetic: it exercises the method and says nothing about a deployment")
    elif slow or any(c["result"] == "fail" for c in checks.values()):
        status = "failed"
        if slow:
            reasons.append("the slowest recorded cycle leaves no 20% reserve for three cycles")
    elif any(c["result"] == "unknown" for c in checks.values()):
        status = "incomplete"
    else:
        status = "screened"
        if limit_us is None:
            reasons.append("no candidate run limit yet")
        elif covered is None or covered < limit_us:
            reasons.append("the record does not cover the run limit")
        if slow is None:
            reasons.append(f"no measured reference cycles with {teams} teams at once")
        if not reasons:
            status = "passed"
    slowest = report["overall"]["slowest_team"]
    return {"trial_id": report["trial_id"], "teams": teams, "status": status, "reasons": reasons, "covered_us": covered,
            "slowest_round_us": slowest["wall_us"], "slowest_ratio": slowest["ratio_to_one_team"],
            "peak_open": report["overall"]["calls"]["overlap"]["peak_open"]}


ORDER = ("incomplete", "screened", "passed")


def calibrate(deployment: str, reports, *, run_limit_h: int | None = None, budget_core_h: int | None = None,
              cycles=(), repeats: int | None = None) -> dict:
    """The table row of one deployment. A failed trial of a tier outweighs a good one: a slow or broken trial is never
    dropped in favour of a better one. Leave it out only by stating a new calibration of a changed deployment."""
    if not is_token(deployment):
        raise TrialError("name the deployment")
    if any(v is not None and (type(v) is not int or v < 1) for v in (run_limit_h, budget_core_h, repeats)):
        raise TrialError("the run limit, budget and repeats are positive integers")
    limit_us, budget_us = (None if v is None else v * HOUR_US for v in (run_limit_h, budget_core_h))
    rows, by_teams, names = check_cycles(cycles), {}, set()
    for report in reports:
        if report.get("deployment") != deployment:
            raise TrialError(f"trial {report.get('trial_id')} belongs to {report.get('deployment')!r}, not {deployment}")
        if len({t["manifest"]["model_ref"] for t in report["teams"]}) != 1:
            raise TrialError(f"trial {report['trial_id']} mixes models")
        if report["trial_id"] in names:
            raise TrialError(f"trial {report['trial_id']} is given twice")
        names.add(report["trial_id"])
        by_teams.setdefault(len(report["teams"]), []).append(judge_tier(report, limit_us, budget_us, rows))
    tiers = []
    for teams in range(1, MAX_TEAMS + 1):
        judged = by_teams.pop(teams, [])
        real = [j["status"] for j in judged if j["status"] != "rehearsed"]
        status = "failed" if "failed" in real else max(real, key=ORDER.index, default="untested")
        tiers.append({"teams": teams, "status": status, "trials": judged})
    if by_teams:
        raise TrialError(f"at most {MAX_TEAMS} teams at once")
    stable = 0
    for row in tiers:
        if row["status"] != "passed":
            break
        stable = row["teams"]
    days = None
    if stable and run_limit_h and repeats:
        days = round(float(Fraction(math.ceil(Fraction(9 * repeats, stable)) * run_limit_h, 24)), 3)
    return {"schema": CALIBRATION_SCHEMA, "deployment": deployment, "run_limit_h": run_limit_h,
            "budget_core_h": budget_core_h, "tiers": tiers, "stable_teams": stable or None,
            "result": "qualified" if stable >= 2 else "limited" if stable == 1 else "not qualified", "net_days": days}
