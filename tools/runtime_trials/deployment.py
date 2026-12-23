"""From trial reports and recorded cycles to a decision: how many teams a deployment carries, and which budget fits.

Screening asks whether a tier behaves. Qualification also asks for a record that covers the whole run limit and for
reference cycles, recorded at that number of teams, that leave the reserve. A synthetic record rehearses the method and
counts for nothing: its tier stays untested.
"""
from __future__ import annotations

import math
from fractions import Fraction

from .records import TEAM_CALLS, TrialError, is_count, is_token
from .report import TRIAL_SCHEMA
from .schedule import CYCLES_PER_ENVIRONMENT, MAX_TEAMS, TASKS, missing_cycles

CALIBRATION_SCHEMA = "os-optics.calibration.v1"
HOUR_US = 3_600_000_000
#: Run limit in hours -> optical budgets in core hours, in the order they are tried.
OPTIONS = ((2, (4, 6)), (3, (6, 8)), (4, (8,)))
CYCLES = 3
TEAM_CORES = 4
#: A monitor samples at intervals, so its record may leave this much of the trial's start or end out.
MONITOR_SLACK_US = 60_000_000


def check_cycles(rows) -> list[dict]:
    out, seen = [], set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not is_token(row.get("environment")) or row.get("task") not in TASKS:
            raise TrialError(f"cycle {i}: needs an environment and a task of {', '.join(TASKS)}")
        if not is_count(row.get("cycle")) or type(row.get("synthetic")) is not bool:
            raise TrialError(f"cycle {i}: needs its number and whether it is synthetic")
        if type(row.get("recorded", True)) is not bool:
            raise TrialError(f"cycle {i}: recorded is true, or false for a warm-up")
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
            "selected": settled, "environments": list(environments), "missing": missing, "unmeasured": unmeasured,
            "fewer_cycles_than_planned": short, "synthetic": synthetic}


def judge_tier(report: dict, limit_us: int | None, budget_us: int | None = None, rows=()) -> dict:
    """One trial report as evidence for its tier: rehearsed, failed, incomplete, screened or passed, and why."""
    teams = len(report["teams"])
    checks = {c["name"]: c for c in report["checks"]}
    covered, reasons, short = report.get("covered_us"), [], []
    reasons += [f"{n}: {c['detail']}" for n, c in checks.items() if c["result"] != "pass"]
    slow, mine = None, []
    if limit_us is not None and budget_us is not None:
        mine = [r for r in rows if r.get("concurrent_teams") == teams and r["recorded"] and not r["synthetic"]]
        measured = [r for r in mine if None not in (r.get("core_us"), r.get("wall_us"))]
        gaps = missing_cycles(measured, sorted({r["environment"] for r in mine}))
        slow = not fits(max(r["core_us"] for r in measured), max(r["wall_us"] for r in measured), budget_us,
                        limit_us) if measured else None
        if not slow and (gaps or len(measured) < len(mine)):  # one slow cycle is enough to fail, not one fast to pass
            slow = None
            short.append(f"reference cycles not measured with {teams} teams at once: {gaps or 'some values are null'}")
        if not slow and any(r.get("concurrent_teams") is None for r in rows if r["recorded"] and not r["synthetic"]):
            slow = None  # it may be the slow one of this tier
            short.append("a reference cycle does not say how many teams ran")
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
        status, overall = "screened", report["overall"]
        asked, full = overall["requested_overlap"], TEAM_CALLS * teams
        if asked < full:
            reasons.append(f"the trial asked for {asked} calls at once, the tier needs {full}")
        if limit_us is None:
            reasons.append("no candidate run limit yet")
        else:
            if covered is None or covered < limit_us:
                reasons.append("the time with every team at work does not cover the run limit")
            if any(p < asked for p in overall["peaks_over_time"] or [0]):
                reasons.append(f"the overlap did not recur in each third of the trial: {overall['peaks_over_time']}")
            missed = report["resources"]["missed_us"]
            if missed is None or missed > MONITOR_SLACK_US:
                reasons.append("the resource record does not cover the trial on every device")
            if (report.get("limit_us") or 0) < limit_us:
                reasons.append("the report judged memory growth for a shorter run limit: rebuild it with --run-limit-h")
        if any(t["manifest"]["physical_cores"] < TEAM_CORES for t in report["teams"]):
            reasons.append(f"a team had fewer than {TEAM_CORES} physical cores")
        if any(t["manifest"]["meter"] == "synthetic" for t in report["teams"]):
            reasons.append("a team's optical CPU came from a synthetic meter")
        if slow is None:
            reasons += short or [f"no measured reference cycles with {teams} teams at once"]
        if not reasons:
            status = "passed"
    slowest = report["overall"]["slowest_team"]
    return {"trial_id": report["trial_id"], "teams": teams, "status": status, "reasons": reasons, "covered_us": covered,
            "cycle_environments": sorted({r["environment"] for r in mine}),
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
    rows, by_teams, names, models = check_cycles(cycles), {}, set(), set()
    for report in reports:
        if not isinstance(report, dict) or report.get("schema") != TRIAL_SCHEMA:
            raise TrialError(f"not a trial report ({TRIAL_SCHEMA})")
        # a rehearsal belongs to no deployment, and leaves its tier untested
        if report["deployment"] != deployment and not (report["synthetic"] and report["deployment"] is None):
            raise TrialError(f"trial {report.get('trial_id')} belongs to {report.get('deployment')!r}, not {deployment}")
        if len({t["manifest"]["model_ref"] for t in report["teams"]}) != 1:
            raise TrialError(f"trial {report['trial_id']} mixes models")
        if report["trial_id"] in names:
            raise TrialError(f"trial {report['trial_id']} is given twice")
        names.add(report["trial_id"])
        if not report["synthetic"]:
            models.add(report["teams"][0]["manifest"]["model_ref"])
        if len(models) > 1:
            raise TrialError(f"the trials name different models: {sorted(models)}")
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
