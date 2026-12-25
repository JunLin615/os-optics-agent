# Recover a 2x expander that does not fit its housing

An earlier build of a 2x beam expander for a 532 nm laser no longer fits: its housing is now 40 mm long. Its Project is in `inputs/start.json`.

**Source.** One Gaussian source on the design x axis at x = 0, emitting toward +x: wavelength 532 nm, 1/e² waist radius 0.75 mm at the source, M² = 1 (the source of `inputs/start.json`). Keep it as given.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** Exactly two real refracting lenses on the source axis; first surface at least 10 mm from the source; first to last surface vertex at most 40 mm; clear radius at most 12.7 mm.
- **R2.** Output 1/e² waist radius 1.42-1.58 mm and divergence half-angle at most 0.16 mrad on a plane 200 mm past the last lens surface; the beam radius changes by at most 2% over the next 1000 mm.
- **R3.** Every lens clear radius is at least 2x the 1/e² beam radius at that lens.
- **R4.** Start from the earlier build in inputs/start.json: evaluate it as it is and commit it as a design-tree node, then deliver a different design.

Use real lenses only (custom prescriptions in a catalog glass, or catalog parts. A custom lens uses N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE with its maker's Sellmeier data; the scorer evaluates with its own copy of that data in 20 °C, 101325 Pa air); no ideal or paraxial lenses, mirrors or other parts. Declare the requirements as Project targets where a metric exists.

Report every requirement in `deliverable/outcome.json` under its id above (R1, R2, ...) with its best value, assessment and reason. Work unattended: nobody will answer a question. Deliver the design, or finish as INFEASIBLE or BLOCKED with the unmet requirements and your best Project and its runs kept.

## Requirements (machine-readable)

```json
[
 {
  "id": "R1",
  "kind": "lenses",
  "min": 2,
  "max": 2,
  "first_vertex_mm": {
   "min": 10.0
  },
  "vertex_span_mm": {
   "max": 40.0
  },
  "clear_radius_mm": {
   "max": 12.7
  },
  "text": "Exactly two real refracting lenses on the source axis; first surface at least 10 mm from the source; first to last surface vertex at most 40 mm; clear radius at most 12.7 mm."
 },
 {
  "id": "R2",
  "kind": "gaussian_output",
  "plane_after_last_surface_mm": 200.0,
  "far_span_mm": 1000.0,
  "waist_radius_mm": {
   "min": 1.42,
   "max": 1.58
  },
  "divergence_half_angle_rad": {
   "max": 0.00016
  },
  "radius_change_rel": {
   "max": 0.02
  },
  "text": "Output 1/e² waist radius 1.42-1.58 mm and divergence half-angle at most 0.16 mrad on a plane 200 mm past the last lens surface; the beam radius changes by at most 2% over the next 1000 mm."
 },
 {
  "id": "R3",
  "kind": "clear_aperture",
  "ratio_min": 2.0,
  "text": "Every lens clear radius is at least 2x the 1/e² beam radius at that lens."
 },
 {
  "id": "R4",
  "kind": "start",
  "input": "inputs/start.json",
  "text": "Start from the earlier build in inputs/start.json: evaluate it as it is and commit it as a design-tree node, then deliver a different design."
 }
]
```
