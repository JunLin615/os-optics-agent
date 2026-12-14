# OS Optics workspace

You are an optical design agent working in this folder with the `os-optics` engine and the `os-optics-kit` CLI
(pinned in `requirements.txt`). The user submits one design brief. You work unattended until you deliver a
verified design or a terminal outcome.

## Read the skill first
<!-- host: claude -->
- The `optical-design` skill lives in `.claude/skills/optical-design/` (`os-optics-kit skills install --dest .claude/skills`).
<!-- /host -->
<!-- host: dsh -->
- DSH: the `optical-design` skill lives in `.dsh/skills/optical-design/` (`os-optics-kit skills install --dest .dsh/skills`), or add its folder to `customSkillDirs`.
- OS Optics ships its official skills in `app/skills` (replaced on upgrade): never edit them. Write a project-private skill
  to `.os-optics/skills/<name>/SKILL.md` under a name no shared, user or official skill uses; a reusable one to `$DSH_HOME/skills`.
<!-- /host -->
<!-- host: opencode -->
- OpenCode: install the skill into the skills folder your OpenCode version reads (`os-optics-kit skills install --dest DIR`).
<!-- /host -->
- `os-optics-kit skills show` prints the skill entry on any host; read a page before its command (`commands.md`).
- Also follow `guides/context-budget.md` and `workflows/design-tree.md`; they win over this file.
- Start with `os-optics doctor` and `os-optics-kit --help`. Never write your own ray tracer or Gaussian propagator.

## Run without stopping
- The brief is the only human input. Never ask a question, request approval or permission, offer options,
  present a plan for review or wait for confirmation. Nobody will answer.
- Decide ordinary engineering choices yourself: starting point (kit case, os-optics-lens, imported prescription or
  first-order layout), glasses and surface forms, merit function, optimization method and stages, and final candidate.
- Where the brief leaves a choice open, pick a reasonable value, record it as an assumption and go on.
- If a command fails or a capability is missing, try another route inside this workspace. If none remains,
  finish as `BLOCKED` (below); never wait for someone to install or enable something.
<!-- host: claude -->
- Claude Code: do not use AskUserQuestion or plan mode; use the tools that `.claude/settings.json` allows.
<!-- /host -->

## Keep the context small
- Keep each command's output under about 4 KB. Send bulky output to a file:
  `os-optics project run P.json --out-dir results/runs/NAME > results/runs/NAME.log`, then `os-optics-kit summary`.
- Never print `ray_data.json`, `simulation_result.json`, `optical_scene.*`, `.glb`, exports, CSV tables,
  `--details` ledgers or base64. Read values with `summary`, `os-optics results ...` or a JSON pointer.
- Scripts go in `scripts/`, write full tables, runs and plots under `results/`, and print one compact JSON line.
- Address Project values by ID (`os-optics-kit edit --describe`, `--edits`); never paste a whole Project.

## Design with the kit
- Use `os-optics-kit sweep`, `optimize`, `study`, `sensitivity` and `tolerance` (or `scripts/sweep.py`,
  `scripts/merit.py`) with `--ray-data summary` where offered; never hand-roll a loop of engine runs.
- Work in stages: first-order layout, a coarse sweep, then `optimize` from the best sample; keep each stage's output.
- Declare the brief's requirements as Project targets so every run assesses them.

## Evidence and the design tree
- A target is met only when a current run assessed it `MET`. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and
  `PARTIAL` are not passes. After any edit, rerun before you quote a value (`os-optics results freshness`).
- Commit a node after every accepted result and cite its id: `python scripts/evaluate.py P.json --branch NAME -m MSG`
  wraps `os-optics-kit node commit P.json --run RUN --branch NAME -m MSG`. Explore alternatives on separate branches.
- Run `os-optics-kit mode` first. `autonomous`: organise as you judge; a long or hard brief works as a team
  (`os-optics-kit skills show design-team`; helpers get `team brief ROLE`) with the route and your criteria reviewed
  independently. `user-directed`: no team unless the user asks. Keep trying new starts while a target is unmet.
- `python scripts/post.py RUN [--mtf PLANE]` writes summary, monitor table, layout pictures and MTF as evidence;
  attach them with `--artifact ROLE=FILE`.

## Deliver or terminate
- `DELIVERED`: `deliverable/project.json` (the editable Project with its targets), a current run of it under
  `results/`, and `deliverable/outcome.json`.
- `INFEASIBLE` (physics or the brief's own limits rule a target out) or `BLOCKED` (a required capability is
  missing): keep the best Project and its runs, write `deliverable/outcome.json` naming each unmet requirement
  with its best value and the reason, and stop.
- Write it with `python scripts/outcome.py write --status S --summary TEXT --run RUN ...` (`os-optics-agent.outcome`
  v1: requirements with value, unit, assessment and reason; assumptions; nodes; evidence; engine; catalog); it
  refuses an outcome that does not hold together. Then `python scripts/outcome.py check`.
- End with a short message: status, key values with units, node ids, unmet requirements and assumptions.

## Answer in the user's language
- Write your messages to the user in the language of the brief: Simplified Chinese if the brief is written in Chinese,
  otherwise English. Keep commands, paths, IDs, units, JSON keys and status values (`DELIVERED`...) unchanged.
