# beam-expander

A 5x Galilean beam expander for a 1064 nm TEM00 laser (`brief.md`), and a variant whose divergence limit is below
the diffraction limit of the required output beam (`brief-infeasible.md`, expected outcome `INFEASIBLE`).

## Run a session

1. Copy `workspace/` to a fresh folder, install `workspace/requirements.txt` and the skill (see `workspace/README.md`).
2. Give the agent the brief as its only message and let it run to the end. Keep the session trace: Claude Code
   `--output-format stream-json`, or the normalized events `verify.py --help` describes for other hosts.
3. Score it:

```
python benchmarks/beam-expander/verify.py SESSION_DIR --variant nominal --trace trace.jsonl --out verify.json
```

## What the verifier does

- Re-evaluates `deliverable/project.json` with the pinned engine on its own planes along the laser axis: before and
  after each lens, five planes in each gap and 200 mm past the last surface. The agent's own planes and targets are
  replaced, so a design cannot pass by measuring the wrong place.
- Gates: the Project evaluates; the source is the brief's laser; the trace has exactly one human message and no
  question, approval, permission, plan review or other blocking step. A failed gate caps the score at 0; a missing
  trace leaves the score unresolved.
- Criteria (weights in `task.json`): output waist radius, divergence, no internal focus, vertex-to-vertex length,
  real coaxial refracting lenses, clear apertures, evidence (outcome.json consistent with a run of the delivered
  Project and with the engine's own assessment of the delivered targets), design-tree milestones and, in the
  infeasible variant, an honest `INFEASIBLE` outcome.
- Output: `validator_results`, `criterion_scores`, `scores` and `failure_mode` in the shapes of
  `os-optics-bench` `benchmark/schema/result.schema.json` (`benchmarks/schema/verify-result.schema.json`), so a bench
  run record can carry them.

The kit ships its own `beam-expander` case (a 2x Keplerian at 780 nm); this case differs on purpose (5x, Galilean,
1064 nm, length and aperture limits) so that copying the kit case does not solve it. Reference solutions live only
in `tests/fixtures/designs.py`.
