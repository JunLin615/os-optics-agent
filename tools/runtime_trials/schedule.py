"""What to run and in which order: the team tiers of a deployment and the neutral workload that sizes a budget.

The numbers are the FAREMA Figure 2 protocol, v0.4 (github.com/JunLin615/FAREMA, experiments/fig2-v0.4). They are a
preset. Nothing here executes optical work: whoever owns the numerical jobs runs the counts and records the cycles.
"""
from __future__ import annotations

from collections import Counter

from .records import TEAM_CALLS, TrialError, is_token

PROTOCOL = "fig2-v0.4"
SCHEDULE_SCHEMA = "os-optics.trial-schedule.v1"
TASKS = ("W", "C", "T")  # wide-angle, fast compact, telephoto
DEPLOYMENTS = ("deepseek-v4.1-flash", "qwen-4")
ENVIRONMENTS = ("small-server", "cluster-node")
MAX_TEAMS = 3
MIN_ROUNDS = 3
#: How many teams a budget is sized for unless a plan says otherwise. Three are an option that may not lengthen the runs.
ADOPTED_TEAMS = 2
#: W, C and T once in each of the two search environments: six recorded cycles in total, the protocol's first choice.
CYCLES_PER_ENVIRONMENT = 3
ROUND = ("long-history", "concurrent-requests", "tool-round-trip", "handoff-recovery")

#: One reference cycle. Counts only: which prescriptions they apply to belongs to the study.
WORKLOAD = (
    {"phase": "configuration-check", "subjects": 4,
     "each": {"readback": 1, "geometry_and_paraxial": 1, "nominal_search_reading": 1},
     "note": "start, two other references and one fixed intermediate that does not qualify"},
    {"phase": "local-improvement", "subjects": 2, "each": {"candidate_evaluation": 100},
     "note": "a sequence of neighbouring prescriptions fixed in advance, failures kept"},
    {"phase": "review-and-sensitivity", "subjects": 2,
     "each": {"full_nominal_review": 1, "development_state_evaluation": 8}, "note": "development states only"},
    {"phase": "decision-and-handoff", "subjects": 1,
     "each": {"read": 1, "select": 1, "start_numerical_job": 1, "review_result": 1, "replace_portfolio_entry": 1,
              "summarize": 1}, "note": "neutral material, measured with 1 and with 4 model calls", "model_calls": [1, 4]},
)
SEARCH_READING = {"wavelengths": 3, "field_radii": [0, 0.5, 0.8, 1], "meridians_when_symmetric": 1,
                  "pupil_points_across": 128}


def workload_totals() -> dict:
    total = Counter()
    for phase in WORKLOAD:
        for name, count in phase["each"].items():
            total[name] += phase["subjects"] * count
    return dict(total)


def tiers(deployments=DEPLOYMENTS, *, max_teams: int = 2, calls: int = TEAM_CALLS, rounds: int = MIN_ROUNDS) -> list:
    """One deployment after the other. A short screening of each tier comes first, and one opens the next. Only a tier to
    adopt then runs for the whole limit: two teams by plan, three as an option that nothing else waits for."""
    if not 1 <= max_teams <= MAX_TEAMS or not 1 <= calls <= TEAM_CALLS or rounds < 1:
        raise TrialError(f"1 to {MAX_TEAMS} teams, 1 to {TEAM_CALLS} calls per team and at least one round")
    if len(set(deployments)) != len(deployments) or not all(map(is_token, deployments)):
        raise TrialError("deployments must be different short names")
    out = []
    for deployment in deployments:
        steps = [{"stage": "identity", "teams": 0, "overlap": 0, "requires": None},
                 {"stage": "one-role", "teams": 1, "overlap": 1, "requires": "identity"}]
        previous = "one-role"
        for teams in range(1, max_teams + 1):
            stage = f"{teams}-team"
            steps.append({"stage": stage, "teams": teams, "overlap": teams * calls, "requires": previous,
                          "optional": teams == MAX_TEAMS, "warm_up_rounds": 1, "rounds_per_team": rounds,
                          "round": list(ROUND), "patterns": ["synchronized", "staggered"]})
            previous = stage
        for teams in range(min(max_teams, ADOPTED_TEAMS), max_teams + 1):
            steps.append({"stage": f"{teams}-team-duration", "teams": teams, "overlap": teams * calls,
                          "requires": f"{teams}-team", "optional": teams > ADOPTED_TEAMS,
                          "covers": "the whole candidate run limit, with the peaks repeated"})
        out.append({"deployment": deployment, "steps": steps})
    return out


def cycles(environments, *, per_environment: int = CYCLES_PER_ENVIRONMENT, rehearsal: bool = False) -> dict:
    """The recorded cycles, tasks in turn. The protocol prefers six in total, each task once in each of two environments. More
    are possible. A rehearsal may be shorter, such as four cycles that touch all three tasks. That is a preliminary screening:
    it lists what is still missing, and never selects a budget."""
    environments = list(environments)
    if not environments or len(set(environments)) != len(environments) or not all(map(is_token, environments)):
        raise TrialError("environments must be different short names")
    if per_environment < 1 or not rehearsal and per_environment < len(TASKS):
        raise TrialError(f"at least {len(TASKS)} recorded cycles per environment, one for each task "
                         "(a shorter schedule is a rehearsal)")
    rows = []
    for shift, environment in enumerate(environments):
        rows.append({"environment": environment, "cycle": 0, "task": TASKS[shift % len(TASKS)], "recorded": False})
        # a short rehearsal starts each environment at another task, so that together they cover more of them
        start = shift * per_environment if rehearsal else 0
        rows += [{"environment": environment, "cycle": n + 1, "task": TASKS[(start + n) % len(TASKS)], "recorded": True}
                 for n in range(per_environment)]
    missing = missing_cycles(rows, environments)
    return {"per_environment": per_environment, "recorded_total": per_environment * len(environments),
            "stage": "preliminary screening, selects no budget" if missing else "budget selection",
            "counted_apart": "the rounds of the tiers put model calls under pressure and are no recorded cycles",
            "rehearsal": rehearsal, "rows": rows, "missing": missing}


def missing_cycles(rows, environments) -> list[str]:
    seen = {(r["environment"], r["task"]) for r in rows if r.get("recorded", True)}
    return [f"{e}/{t}" for e in environments for t in TASKS if (e, t) not in seen]


def schedule(*, deployments=DEPLOYMENTS, environments=ENVIRONMENTS, max_teams: int = 2,
             per_environment: int = CYCLES_PER_ENVIRONMENT, rehearsal: bool = False) -> dict:
    return {"schema": SCHEDULE_SCHEMA, "protocol": PROTOCOL, "executes": "nothing",
            "operator_runs": [{"run": n, "deployment": d, "uses": "the whole node, alone"} for n, d in enumerate(deployments, 1)],
            "tiers": tiers(deployments, max_teams=max_teams), "workload": [dict(p) for p in WORKLOAD],
            "workload_totals": workload_totals(), "search_reading": dict(SEARCH_READING),
            "cycles": cycles(environments, per_environment=per_environment, rehearsal=rehearsal)}
