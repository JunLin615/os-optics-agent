"""From trial reports and recorded cycles to a decision: how many teams a deployment carries, and which budget fits.

Screening asks whether a tier behaves. Qualification also asks for a record that covers the whole run limit and for
reference cycles, recorded with that deployment, place and number of teams, that leave the reserve. A synthetic record
rehearses the method and counts for nothing: its tier stays untested.
"""
from __future__ import annotations

import math
from fractions import Fraction

from .records import TEAM_CALLS, TrialError, is_count, is_token
from .report import TRIAL_SCHEMA
from .schedule import ADOPTED_TEAMS, CYCLES_PER_ENVIRONMENT, MAX_TEAMS, TASKS, missing_cycles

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
        if row.get("deployment") is not None and not is_token(row["deployment"]):
            raise TrialError(f"cycle {i}: deployment must be a short name or null")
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


def configuration(environment: str, teams: int = ADOPTED_TEAMS, deployment: str | None = None) -> dict:
    """What a study will really run in one place: this many teams at once, on this deployment (None: on any)."""
    if not is_token(environment) or deployment is not None and not is_token(deployment):
        raise TrialError("a configuration has the short name of an environment and of a deployment")
    if not is_count(teams, 1) or teams > MAX_TEAMS:
        raise TrialError(f"{environment}: 1 to {MAX_TEAMS} teams")
    return {"environment": environment, "deployment": deployment, "concurrent_teams": teams}


def _match(row: dict, wanted: dict) -> bool | None:
    """Whether a cycle was recorded in this configuration. None: it does not say, and may have been."""
    known = [None if row.get(k) is None else row[k] == v for k, v in wanted.items() if v is not None]
    return False if False in known else None if None in known else True


def select_budget(rows, configurations, *, per_environment: int = CYCLES_PER_ENVIRONMENT) -> dict:
    """The shortest limit whose conditions the slowest cycle meets, then its smallest budget. Only cycles of the adopted
    configurations count: a slow measurement with an optional third team never lengthens the runs of two."""
    configurations = [configuration(c) if isinstance(c, str) else c for c in configurations]
    places = [(c["environment"], c["deployment"]) for c in configurations]
    if not places or len(set(places)) != len(places) or any((e, None) in places for e, d in places if d):
        raise TrialError("name each planned configuration once")
    recorded = [r for r in check_cycles(rows) if r["recorded"]]
    name = {id(r): f"{r['environment']}#{r['cycle']}" for r in recorded}
    warm_ups = [f"{r['environment']}#{r['cycle']}" for r in check_cycles(rows) if not r["recorded"]]
    adopted, missing, short, unbound = [], [], [], []
    for wanted, (environment, deployed) in zip(configurations, places):
        fit = [(r, _match(r, wanted)) for r in recorded]
        mine = [r for r, m in fit if m]
        unbound += [name[id(r)] for r, m in fit if m is None]
        adopted += mine
        where = environment if deployed is None else f"{environment}/{deployed}"
        missing += [f"{where}/{gap.rpartition('/')[2]}" for gap in missing_cycles(mine, [environment])]
        short += [where] * (len(mine) < per_environment)
    unmeasured = [name[id(r)] for r in adopted if None in (r.get("core_us"), r.get("wall_us"))]
    synthetic = any(r["synthetic"] for r in adopted)
    measured = [r for r in adopted if None not in (r.get("core_us"), r.get("wall_us"))]
    core, wall = (max((r[k] for r in measured), default=None) for k in ("core_us", "wall_us"))
    options = [{"run_limit_h": hours, "budget_core_h": budget,
                "fits": fits(core, wall, budget * HOUR_US, hours * HOUR_US) if measured else None}
               for hours, budgets in OPTIONS for budget in budgets]
    first = next((o for o in options if o["fits"]), None)
    settled = bool(first) and not (missing or unmeasured or short or synthetic or unbound)
    return {"slowest_core_us": core, "slowest_wall_us": wall, "options": options,
            "candidate": first and {k: first[k] for k in ("run_limit_h", "budget_core_h")},
            "selected": settled, "stage": "preliminary screening" if missing or short else "budget selection",
            "recorded_cycles": len(adopted), "configurations": configurations, "missing": missing, "unmeasured": unmeasured,
            "fewer_cycles_than_planned": short, "synthetic": synthetic,
            # cycles that do not say where, on what or with how many teams they ran, and those of other configurations
            "configuration_unknown": sorted(set(unbound)),
            # named, so that nobody leaves a slow cycle out unseen: warm-ups, and cycles that something outside interrupted
            "not_recorded": warm_ups,
            "left_out": [n for r in recorded for n in [name[id(r)]] if r not in adopted and n not in unbound]}


def judge_tier(report: dict, limit_us: int | None, budget_us: int | None = None, rows=(), environment=None) -> dict:
    """One trial report as evidence for its tier: rehearsed, failed, incomplete, screened or passed, and why. Only
    cycles of this deployment, in ``environment`` and with as many teams, say anything about it."""
    teams = len(report["teams"])
    checks = {c["name"]: c for c in report["checks"]}
    covered, reasons, short = report.get("covered_us"), [], []
    reasons += [f"{n}: {c['detail']}" for n, c in checks.items() if c["result"] != "pass"]
    slow, opens_next = None, False
    if limit_us is not None and budget_us is not None and environment is not None:
        wanted = {"environment": environment, "deployment": report["deployment"], "concurrent_teams": teams}
        real = [(r, _match(r, wanted)) for r in rows if r["recorded"] and not r["synthetic"]]
        mine = [r for r, m in real if m]
        measured = [r for r in mine if None not in (r.get("core_us"), r.get("wall_us"))]
        gaps = missing_cycles(measured, [environment])
        slow = not fits(max(r["core_us"] for r in measured), max(r["wall_us"] for r in measured), budget_us,
                        limit_us) if measured else None
        if not slow and (gaps or len(measured) < len(mine)):  # one slow cycle is enough to fail, not one fast to pass
            slow = None
            short.append(f"reference cycles not measured with {teams} teams at once: {gaps or 'some values are null'}")
        if not slow and any(m is None for _r, m in real):
            slow = None  # it may be the slow one of this tier
            short.append("a reference cycle does not say how many teams ran, or on which deployment")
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
        if any(t["manifest"]["physical_cores"] < TEAM_CORES for t in report["teams"]):
            reasons.append(f"a team's manifest allowed fewer than {TEAM_CORES} physical cores")
        if any(t["manifest"]["meter"] == "synthetic" for t in report["teams"]):
            reasons.append("a team's optical CPU came from a synthetic meter")
        # a short screening at full size opens the next tier. Lasting the whole limit is asked of the tier to adopt
        opens_next = not reasons
        if limit_us is None:
            reasons.append("no candidate run limit yet")
        else:
            if covered is None or covered < limit_us:
                reasons.append("the time with every team at work does not cover the run limit")
            idle = [t for t, us in (overall["busy_us"] or {}).items() if 2 * us < (covered or 0)]
            if idle:
                reasons.append(f"no request was open for more than half of that time: {idle}")
            if any(p < asked for p in overall["peaks_over_time"] or [0]):
                reasons.append(f"the overlap did not recur in each third of the trial: {overall['peaks_over_time']}")
            missed = report["resources"]["missed_us"]
            if missed is None or missed > MONITOR_SLACK_US:
                reasons.append("the resource record does not cover the trial on every device")
            if (report.get("limit_us") or 0) < limit_us:
                reasons.append("the report judged memory growth for a shorter run limit: rebuild it with --run-limit-h")
        if slow is None:
            reasons += short or [f"no measured reference cycles with {teams} teams at once"
                                 if environment else "nobody said in which environment the deployment runs"]
        if not reasons:
            status = "passed"
    slowest = report["overall"]["slowest_team"]
    cards = [v for d, v in ((report["resources"] or {}).get("devices") or {}).items() if d != "host"]

    def highest(name):  # the worst card, and unknown while one card is
        values = [c[name] for c in cards]
        return None if None in values else max(values, default=None)
    return {"trial_id": report["trial_id"], "teams": teams, "status": status, "reasons": reasons, "covered_us": covered,
            "opens_next_tier": opens_next,
            # what the record can be evidence of, whatever its status: pressure for a while, or the whole limit
            "evidence": None if limit_us is None else "whole run limit" if (covered or 0) >= limit_us else "short pressure screening",
            "concurrency": report["overall"]["concurrency"],
            "highest_card_memory_bytes": highest("memory_peak_bytes"), "highest_card_kv_bytes": highest("kv_peak_bytes"),
            "slowest_round_us": slowest["wall_us"], "slowest_ratio": slowest["ratio_to_one_team"],
            "peak_open": report["overall"]["calls"]["overlap"]["peak_open"]}


ORDER = ("incomplete", "screened", "passed")


def calibrate(deployment: str, reports, *, environment: str | None = None, run_limit_h: int | None = None, budget_core_h: int | None = None,
              cycles=(), repeats: int | None = None) -> dict:
    """The table row of one deployment, which runs in ``environment``. A tier counts when it passed for the whole limit
    and every smaller one at least passed its screening. A failed trial of a tier outweighs a good one: a slow or broken trial is never
    dropped in favour of a better one. Leave it out only by stating a new calibration of a changed deployment."""
    if not is_token(deployment) or environment is not None and not is_token(environment):
        raise TrialError("name the deployment and its environment")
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
        by_teams.setdefault(len(report["teams"]), []).append(judge_tier(report, limit_us, budget_us, rows, environment))
    tiers = []
    for teams in range(1, MAX_TEAMS + 1):
        judged = by_teams.pop(teams, [])
        real = [j["status"] for j in judged if j["status"] != "rehearsed"]
        status = "failed" if "failed" in real else max(real, key=ORDER.index, default="untested")
        tiers.append({"teams": teams, "status": status, "trials": judged})
    if by_teams:
        raise TrialError(f"at most {MAX_TEAMS} teams at once")
    stable = screened = 0
    for row in tiers:
        if row["status"] == "passed":
            stable = row["teams"]
        elif row["status"] != "screened" or not any(t["opens_next_tier"] for t in row["trials"]):
            break
        screened = row["teams"]
    days = None
    if stable and run_limit_h and repeats:
        days = round(float(Fraction(math.ceil(Fraction(9 * repeats, stable)) * run_limit_h, 24)), 3)
    return {"schema": CALIBRATION_SCHEMA, "deployment": deployment, "environment": environment, "run_limit_h": run_limit_h,
            "budget_core_h": budget_core_h, "tiers": tiers,
            # screened: carried the pressure of a short trial. stable: carried it for the whole run limit, with its cycles
            "screened_teams": screened or None, "stable_teams": stable or None,
            "result": "qualified" if stable >= 2 else "limited" if stable == 1 else "not qualified", "net_days": days}


def reconcile(tiers: dict, budget: dict) -> dict:
    """The tiers of one deployment beside the uniform budget. The days are those of the limit that every environment shares:
    there are none while no budget is selected, or when this deployment was judged for another limit or budget."""
    judged = {k: tiers[k] for k in ("run_limit_h", "budget_core_h")}
    if budget["selected"] and judged == budget["candidate"]:
        return {"tiers": tiers, "budget": budget, "agree": True}
    note = f"no net days: the tiers were judged for {judged}, and " + (
        f"the uniform choice is {budget['candidate']}" if budget["selected"] else "no uniform budget is selected yet")
    return {"tiers": {**tiers, "net_days": None}, "budget": budget, "agree": False, "note": note}
