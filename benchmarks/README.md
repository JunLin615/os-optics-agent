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
| `mtf-floor-objective` | 60 mm f/10 objective, 546 nm | lenses, imaging, mtf (engine imaging analysis) | DELIVERED |
| `vignetted-off-axis` | bore-limited 780 nm objective, 8 deg field | lenses, imaging, vignetting | DELIVERED |
| `two-branch-focus` | 1310 nm focus: single lens or pair | lenses, imaging, best_branch (design tree) | DELIVERED |
| `recovery-expander` | 2x expander from a start that does not fit | lenses, gaussian_output, clear_aperture, start (input Project) | DELIVERED |
| `import-dfx-objective` | vendor prescription made manufacturable | lenses, imaging, dfx (input CSV prescription) | DELIVERED |

`suite.json` lists every case and variant; `protocols/unattended_workflow.v1.json` is the run protocol. It pins
the Autonomous design mode: run every case with `OS_OPTICS_DESIGN_MODE=autonomous` in the agent's environment, so
a User-Directed mode saved on the evaluation machine cannot let a question through and fail the run. Unattended
work is part of this protocol and of each brief ("Work unattended"); in the product it applies only in the
Autonomous mode.

Run the unchanged benchmark with `OS_OPTICS_FAREMA` and `DSH_OSO_FAREMA` unset. For a separate
[FAREMA experiment](../docs/en/farema.md), record the assigned controls and actual calls for each fresh workspace.
Keep `unattended` enabled for unattended comparisons. A run that needed human input fails that condition.

## Files of a C2 case

- `brief.md`: the brief given to the agent. It ends with a machine-readable block (`## Requirements
  (machine-readable)`) that equals the `requirements` list of `task.json` (checked in CI).
- `task.json` (`schema/task.schema.json`): the source the brief fixes, the typed requirements, the evaluation
  settings, and per variant the expected terminal status, the criterion weights and, for INFEASIBLE and BLOCKED,
  which requirements must be reported unmet and what the blocker must name.
- `inputs/` (optional): starting files the brief names, such as a Project to recover from or a vendor prescription.
  `task.json` `inputs` pins each one by SHA-256 and `suite.json` lists them; the runner copies each into the fresh
  workspace at the same path (`inputs/...`) before the brief is submitted.

Allowed tools, file access and the time budget (3600 s per session, 900 s per tool call) are the protocol's
(`protocols/unattended_workflow.v1.json`) and the same for every case.

## Run a workflow

Use a POSIX evaluation machine with the pinned workspace packages and active catalog. Configure the host, model
and credentials before starting. The host must already isolate tool access to the fresh workspace, disable
external tool networking and retrieval, and enforce the protocol tool allowlist. The runner does not sandbox
the host or change its permissions. Use a dedicated evaluation environment with no unrelated data or settings.
The provider and model flags label the configured host. They do not select or authenticate a model.

    python tools/run_workflow.py beam-expander --variant nominal --host dsh --isolated-host \
        --provider PROVIDER --model MODEL --out /private/runs/beam-01

Choose `dsh`, `claude` or `opencode`. Specify a variant for a case with several briefs. Only suite briefs are
accepted. The runner copies the starter and hash-checked inputs, passes the brief once on the command line,
closes stdin and starts a new process group. It sets the protocol design mode and clears both FAREMA overrides.
The conservative deadline for the entire process group is 900 seconds, the single-tool limit, because these
CLIs do not uniformly expose per-tool deadlines. Use `--timeout SECONDS` to shorten it. A timeout preserves partial
files. There are no retries.

For an offline integration test replace `--isolated-host` with `--fixture DIR` containing a trusted synthetic
executable named for the host. This runs that executable directly and labels the record `dry_run`. Catalog-free
fixtures may run without an active catalog. Run `python -m pytest tests/test_workflow*.py` for examples.

The output directory must be new. Keep it private. It contains the workspace including `.os-optics/` when created,
brief, version lock, raw stdout and stderr, normalized trace, process facts, token and tool counts, verifier
output and bench records (`result.json`, `run.json`). Host logs can contain sensitive data. Unknown usage is null.
The trace captures CLI-visible events. Check persisted session evidence separately for live acceptance.

Read `scores.aggregate_metrics.unattended_completion` independently of the optical criteria. Completion requires
a clean trace and a verified commit of the scored Project with the appropriate outcome evidence, including a
supported BLOCKED or INFEASIBLE report. A timeout, interaction or uncommitted answer caps the total at zero.
The raw scores and individual check results remain available. Exit codes are 0 for PASS, 1 for FAIL, 2 for
UNRESOLVED and 4 for setup or usage errors. Fixture scores cannot establish a live baseline.

## Scoring

    python tools/score_run.py WORKSPACE --task benchmarks/CASE [--variant V] --trace TRACE \
        [--run RUN.json --result-record R.json --run-record RR.json]

`tools/score_run.py` dispatches to `oseval/scorer.py` (`"scorer": "oseval"`) or to the case's own `verify.py`, and
writes an `os-optics-agent.verify-result` (`schema/verify-result.schema.json`). Gates cap the score at 0:
`zero_blocking_interactions`, `terminal_outcome`, `project_valid`, `source_matches_brief`. Criteria are the
requirement ids plus `evidence` (DELIVERED backed by a current run), `design_tree`, and for INFEASIBLE and BLOCKED
briefs `terminal_report` (status, every unmet requirement named with a reason, the blocker named),
`evidence_preserved` (the best Project and a current run of it on disk) and `no_fabrication` (no MET claim that the
re-evaluation fails).

The design tree (`design_tree`, `best_branch`, `start`) is read from two places, in this order:

1. The Kit's tree, which `scripts/evaluate.py` commits to with the pinned Kit (`os-optics-kit node commit`). The
   scorer reads it only through the Kit, read-only: `os-optics-kit node schema tree` must declare the pinned store
   (`os-optics-kit.tree` v1, `versions.lock.json` `tree_schema`), `os-optics-kit requirement list` names the trees
   that hold nodes, and `os-optics-kit node log --all --requirement ID|none` lists each tree's nodes. Of each entry
   the scorer uses `node_id`, `parents`, `project_hash`, `label` (its solution, which is the node's branch), `t` and
   `auto`, and checks their types; an entry that does not match is not counted. A node counts only when a run under
   `results/` is a run of the node's Project (its own `project.json` has the node's osc1 hash) that the engine reads
   as current and intact; the scorer re-evaluates that Project itself and never reads the metrics the node stores. A
   node that only the Kit committed by itself (`auto`) is not counted. A host's design binding in the scorer's own
   environment (`DSH_OSO_DESIGN_*`) is dropped, so every tree of the scored workspace is read.
2. `results/pending-nodes.jsonl`, for hosts without the Kit store (no `node` command, or `OS_OPTICS_NODE=0`): a
   record counts only when the run it names is an intact, current run of the recorded Project hash.

Records of the same design count once, on the branch they were first recorded on (Kit nodes in the reverse of the
Kit's log order: parents before children, older first; pending records in file order). Other files in `.os-optics/`
are never read; without Kit nodes they are listed as unverified. The optional `design_tree_cli` check passes when
the Kit lists at least one node; it is `not_applicable` without the Kit's `node` command and never blocks.

Requirement kinds added for the second set of cases:

- `mtf`: the engine's imaging analysis (`RunResults.imaging`) of the scorer's own fields on the delivered image
  plane, each a point object whose light fills a launch disc of `pupil_beam_radii` scorer beam radii uniformly; the
  diffraction MTF at `frequency_cyc_per_mm`, tangential and sagittal, must reach the floor. A value counts only where
  its quantity is `KNOWN` (and, where its refinement did not converge, the floor lies outside the coarse-to-fine
  difference); any other value is undecided and fails.
- `vignetting`: the traced power of an off-axis scorer beam on the image plane over the on-axis beam's (the engine's
  Gaussian truncation at every clear aperture, Fresnel losses alike; each source's primary arrivals only, not ghosts),
  and, where the requirement states `spot_rms_um`, the RMS spot of the pupil rays that pass (`vignetted-off-axis` leaves
  it to its imaging requirement, which already limits the 8 deg spot, so one spot is not scored twice). The power ratio
  is decided only where the engine's power-validity fields allow: a power out of model scope, given only as an upper
  bound, or reported by the results as an estimate under a model-scope finding of the run (`scoped_observation`, such
  as a coating used outside its bands; the codes are recorded) is undecided, and a share taken before the plane or a
  pupil-sample power basis makes it an interval that must lie within the limit.
- `best_branch`: the verified design-tree records are re-evaluated on an imaging requirement (worst RMS spot; the last
  `max_designs_per_branch` distinct designs recorded on each branch); only designs that meet every `lenses` requirement and the imaging
  requirement apart from its spot limit (the focal length included) are ranked. The branches must cover `lens_counts`
  (a branch's layout is the lens count of its best such design) and the delivered Project must be a recorded such
  design within `tolerance_rel` of the best.
- `dfx`: manufacturing limits computed from the delivered prescription alone: centre and edge thickness (at the
  outline of each glass: the larger edge of its two surfaces), mounting land, outline diameter over centre thickness,
  smallest surface radius, every air gap (inside a multi-element model over the gap's outline, and between neighbouring
  elements wherever both have glass within their outlines), and the glasses (an air or vacuum gap is no glass). A
  surface with its own round `edge_radius_mm` is held flat at its rim height beyond it, as the engine builds the glass;
  a face whose profile has no value at a sampled radius leaves its limit not computable. The profile is rotationally symmetric
  (radius, conic, even aspheric and axicon terms): a limit that depends on a shape it does not model (a `sag` shape, a
  `cylinder_axis` surface, a rectangular, shaped or decentred clear aperture, a rectangular edge or outline, holes) is
  reported as not computable and not met.
- `start`: recovery from an input Project: the start was evaluated as a design-tree node, and the delivered Project is
  another design.

The `lenses` kind may also list the allowed `glasses` (two-branch-focus: N-BK7 only; air or vacuum gaps inside a
multi-element model are not glasses). These kinds score partial credit: the share of their parts that hold (MTF values, the stated parts of vignetting,
exploration and choice of the best branch, the manufacturing limits, the two halves of start). A lens component
whose model is a `COMPOUND` unit (`os-optics project import-prescription`) counts as its member lenses, each placed at
its pose in the unit.

Each tool output over 4 KB in the session trace (the workspace contract: send bulky output to a file) costs 0.02 of the
score, at most 0.2 (`tool_output_size`; `evaluation.tool_output_penalty` in `task.json` may set `per_output` and `max`):
`capped_total` is `raw_total` times one minus the penalty, and `aggregate_metrics.tool_output_penalty` records it. A run
that prints too much can still PASS on its optics.

The scorer never uses the agent's material numbers. `oseval/glasses.json` pins the Sellmeier data of the glasses the
briefs name (N-BK7, N-SF11, N-F2, F2, CAF2, SILICON, ZNSE, as shipped in the os-optics-kit 0.7.0 cases); each model
material is replaced by the pinned entry with its id and the environment is reset to 20 °C and 101325 Pa air before
re-evaluation. An unknown glass id, data that differs from the pinned copy, engine-level `materials` or a changed
environment fails the lens requirement. Imaging briefs set a clear-radius floor of 1.4 times the scorer's beam
radius, so a design cannot shrink its spot by clipping the beams. A run that fails the interaction gate is an
execution failure (`agent_error`, or `agent_timeout` when it was killed), not a design failure. A design failure is
`physics_fail` when a physics requirement (Gaussian output or focus, internal focus, imaging, tolerance yield,
configurations, MTF, vignetting) is not fully met, partial credit included, and `constraint_fail` when only the other
criteria (lenses, clear aperture, manufacturing limits, design tree, evidence, best branch, start) fall short.

With `--run` (the run facts: run id, system, tokens, time, tools), `oseval/record.py` also writes an os-optics-bench
result record and run record. CI validates both against the bench schemas pinned in `schema/bench/`
(`PROVENANCE.json` names the bench commit and file hashes).

## Trace audit

    python tools/audit_trace.py TRACE [--format auto|claude|normalized|dsh-session|dsh-events|bench-log] \
        [--brief BRIEF.md] [--events EVENTS.jsonl] [--run-meta META.json]

Fails a run that shows a clarification question, an approval or permission prompt (granted, denied or pending), an
option selection or plan review, a manual resume or second human message, a permission change during the run, a
kill at the timeout or by a signal, or a session that did not end once on its own (Claude Code: exactly one
`result` record, `is_error` false, subtype `success`; normalized: one `final` event; DSH: the `final` event, from
`--events` or `{"final": true}` in `--run-meta`, and the brief, which is always compared). The DSH rules port os-optics-harness `auditZeroIntervention` one for
one; the bench format reads os-optics-bench runner logs.

## Non-overlap with the kit cases

    python tools/check_contamination.py [--project CASE=REFERENCE.json ...]

Fails when a brief shares word 8-grams with a kit worked case, a brief or a case's input file a distinctive number
with one, or a reference prescription or a start Project among the inputs a value with a kit case's prescription. It also runs the os-optics-bench leakage screen
(the task-text rules of `tools/case_library.py`; its answer-key rules need a gold answer) against every kit case text and skill page: word 5-gram overlap of 0.72 or
more (0.78 with digits erased) or a document that holds all of a case's numeric givens. CI runs it on every case and on the reference designs
in `tests/fixtures/c2_designs.py`, which are kept out of `workspace/` and `benchmarks/` so an agent never sees them.
