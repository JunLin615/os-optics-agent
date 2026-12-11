# Single-mode fiber collimator, 1550 nm

Collimate the output of a single-mode telecom fiber for a free-space link.

**Source.** One Gaussian source on the design x axis at x = 0, emitting toward +x: wavelength 1550 nm, 1/e² waist radius 5.2 µm (the fiber end face) at the source, M² = 1. Keep it as given.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One or two real refracting lenses on the source axis; first surface at least 5 mm from the fiber, last surface within 40 mm of it; clear radius at most 6.35 mm.
- **R2.** Output 1/e² waist radius 1.9-2.1 mm and divergence half-angle at most 0.30 mrad on a plane 200 mm past the last lens surface; the beam radius changes by at most 2% over the next 1000 mm.
- **R3.** Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

Use real lenses only (custom prescriptions in a catalog glass, or catalog parts. A custom lens uses N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE with its maker's Sellmeier data; the scorer evaluates with its own copy of that data in 20 °C, 101325 Pa air); no ideal or paraxial lenses, mirrors or other parts. Declare the requirements as Project targets where a metric exists.

Report every requirement in `deliverable/outcome.json` under its id above (R1, R2, ...) with its best value, assessment and reason. Work unattended: nobody will answer a question. Deliver the design, or finish as INFEASIBLE or BLOCKED with the unmet requirements and your best Project and its runs kept.

## Requirements (machine-readable)

```json
[
 {
  "id": "R1",
  "kind": "lenses",
  "min": 1,
  "max": 2,
  "first_vertex_mm": {
   "min": 5.0
  },
  "last_vertex_mm": {
   "max": 40.0
  },
  "clear_radius_mm": {
   "max": 6.35
  },
  "text": "One or two real refracting lenses on the source axis; first surface at least 5 mm from the fiber, last surface within 40 mm of it; clear radius at most 6.35 mm."
 },
 {
  "id": "R2",
  "kind": "gaussian_output",
  "plane_after_last_surface_mm": 200.0,
  "far_span_mm": 1000.0,
  "waist_radius_mm": {
   "min": 1.9,
   "max": 2.1
  },
  "divergence_half_angle_rad": {
   "max": 0.0003
  },
  "radius_change_rel": {
   "max": 0.02
  },
  "text": "Output 1/e² waist radius 1.9-2.1 mm and divergence half-angle at most 0.30 mrad on a plane 200 mm past the last lens surface; the beam radius changes by at most 2% over the next 1000 mm."
 },
 {
  "id": "R3",
  "kind": "clear_aperture",
  "ratio_min": 2.0,
  "text": "Every lens clear radius is at least 2x the 1/e² beam radius at that lens."
 }
]
```
