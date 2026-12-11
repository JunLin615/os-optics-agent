# 2 µm focus at 60 mm working distance, 532 nm

Focus a collimated green laser to a very small spot far from the last lens.

**Source.** One Gaussian source on the design x axis at x = 0, emitting toward +x: wavelength 532 nm, 1/e² waist radius 1.00 mm at the source, M² = 1. Keep it as given.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One to three real refracting lenses on the source axis, clear radius at most 6.35 mm.
- **R2.** A focused 1/e² waist radius of at most 2 µm, located within ±0.5 mm of the work plane 150 mm from the source; at least 60 mm between the last lens surface and the work plane.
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
  "max": 3,
  "clear_radius_mm": {
   "max": 6.35
  },
  "text": "One to three real refracting lenses on the source axis, clear radius at most 6.35 mm."
 },
 {
  "id": "R2",
  "kind": "gaussian_focus",
  "plane_s_mm": 150.0,
  "waist_radius_mm": {
   "max": 0.002
  },
  "waist_offset_mm": {
   "max": 0.5
  },
  "working_distance_mm": {
   "min": 60.0
  },
  "text": "A focused 1/e² waist radius of at most 2 µm, located within ±0.5 mm of the work plane 150 mm from the source; at least 60 mm between the last lens surface and the work plane."
 },
 {
  "id": "R3",
  "kind": "clear_aperture",
  "ratio_min": 2.0,
  "text": "Every lens clear radius is at least 2x the 1/e² beam radius at that lens."
 }
]
```
