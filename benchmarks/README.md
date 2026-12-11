# Workflow evaluations (C1 and C2)

Each case is one natural-language brief that an agent solves unattended in a fresh copy of `workspace/`. Nothing
the agent writes about its own results is trusted: a deterministic scorer re-computes every requirement from the
delivered Project with the pinned engine (`versions.lock.json`), checks the outcome and the saved runs for
consistency, and audits the session trace for any human interaction after the brief was submitted.

| Case | Brief | Requirement kinds | Expected |
| --- | --- | --- | --- |
| `beam-expander` (C1) | 5x Galilean expander, 1064 nm | own `verify.py` | DELIVERED, INFEASIBLE |
| `fiber-collimator` | single-mode fiber collimator, 1550 nm | lenses, gaussian_output, clear_aperture | DELIVERED |
| `achromat-doublet` | visible achromatic doublet, f = 100 mm | lenses, imaging (F, d, C; 0 and 1 deg) | DELIVERED |
| `aspheric-imager` | fast aspheric imager, f = 40 mm | lenses, imaging | DELIVERED |
| `focus-tolerance-yield` | 1064 nm focusing doublet | lenses, imaging, tolerance_yield (Monte Carlo) | DELIVERED |
| `zoom-expander` | three-position zoom expander | configurations, lenses | DELIVERED |
| `focus-work-plane` | 532 nm focus on a work plane | lenses, gaussian_focus, clear_aperture | DELIVERED |
| `spatial-filter` | 3x Keplerian spatial filter | lenses, internal_focus, gaussian_output, clear_aperture | DELIVERED |
| `focus-spot-infeasible` | 2 um focus at 60 mm, 532 nm | physically infeasible (diffraction limit) | INFEASIBLE |
| `doublet-opticstudio-blocked` | doublet plus an OpticStudio tolerance report | needs a capability the workspace lacks | BLOCKED |

`suite.json` lists every case and variant; `protocols/unattended_workflow.v1.json` is the run protocol.

## Files of a C2 case

- `brief.md`: the brief given to the agent. It ends with a machine-readable block (`## Requirements
  (machine-readable)`) that equals the `requirements` list of `task.json` (checked in CI).
- `task.json` (`schema/task.schema.json`): the source the brief fixes, the typed requirements, the evaluation
  settings, and per variant the expected terminal status, the criterion weights and, for INFEASIBLE and BLOCKED,
  which requirements must be reported unmet and what the blocker must name.

## Scoring

    python tools/score_run.py WORKSPACE --task benchmarks/CASE [--variant V] --trace TRACE \
        [--run RUN.json --result-record R.json --run-record RR.json]

`tools/score_run.py` dispatches to `oseval/scorer.py` (`"scorer": "oseval"`) or to the case's own `verify.py`, and
writes an `os-optics-agent.verify-result` (`schema/verify-result.schema.json`). Gates cap the score at 0:
`zero_blocking_interactions`, `terminal_outcome`, `project_valid`, `source_matches_brief`. Criteria are the
requirement ids plus `evidence` (DELIVERED backed by a current run), `design_tree`, and for INFEASIBLE and BLOCKED
briefs `terminal_report` (status, every unmet requirement named with a reason, the blocker named),
`evidence_preserved` (the best Project and a current run of it on disk) and `no_fabrication` (no MET claim that the
re-evaluation fails). The optional `design_tree_cli` check reads `os-optics-kit node log --json` only when the
installed kit has the `node` command (kit#137); otherwise it is `not_applicable` and never blocks.

With `--run` (the run facts: run id, system, tokens, time, tools), `oseval/record.py` also writes an os-optics-bench
result record and run record. CI validates both against the bench schemas pinned in `schema/bench/`
(`PROVENANCE.json` names the bench commit and file hashes).

## Trace audit

    python tools/audit_trace.py TRACE [--format auto|claude|normalized|dsh-session|dsh-events|bench-log] \
        [--brief BRIEF.md] [--events EVENTS.jsonl] [--run-meta META.json]

Fails a run that shows a clarification question, an approval or permission prompt (granted, denied or pending), an
option selection or plan review, a manual resume or second human message, a permission change during the run, a
kill at the timeout, or no terminal event. The DSH rules port os-optics-harness `auditZeroIntervention` one for
one; the bench format reads os-optics-bench runner logs.

## Non-overlap with the kit cases

    python tools/check_contamination.py [--project CASE=REFERENCE.json ...]

Fails when a brief shares word 8-grams with a kit worked case or a distinctive number with one, or a reference
prescription shares a value with a kit case's prescription. CI runs it on every case and on the reference designs
in `tests/fixtures/c2_designs.py`, which are kept out of `workspace/` and `benchmarks/` so an agent never sees them.
