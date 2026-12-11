# 3x Keplerian spatial filter, 632.8 nm

Design a Keplerian spatial filter that expands a HeNe beam three times through a 100 µm pinhole.

**Source.** One Gaussian source on the design x axis at x = 0, emitting toward +x: wavelength 632.8 nm, 1/e² waist radius 0.50 mm at the source, M² = 1. Keep it as given.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** Exactly two real refracting lenses; first to last surface vertex at most 215 mm; clear radius at most 12.7 mm.
- **R2.** A beam waist between the two lenses (the pinhole plane) of 1/e² radius at most 30 µm, so that a 50 µm radius pinhole at the waist passes at least 99% of the Gaussian power.
- **R3.** Output 1/e² waist radius 1.45-1.55 mm and divergence half-angle at most 0.15 mrad on a plane 200 mm past the last lens surface; beam radius change at most 1% over the next 1000 mm.
- **R4.** Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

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
  "vertex_span_mm": {
   "max": 215.0
  },
  "clear_radius_mm": {
   "max": 12.7
  },
  "text": "Exactly two real refracting lenses; first to last surface vertex at most 215 mm; clear radius at most 12.7 mm."
 },
 {
  "id": "R2",
  "kind": "internal_focus",
  "gap": 0,
  "waist_radius_mm": {
   "max": 0.03
  },
  "pinhole_radius_mm": 0.05,
  "pinhole_transmission": {
   "min": 0.99
  },
  "text": "A beam waist between the two lenses (the pinhole plane) of 1/e² radius at most 30 µm, so that a 50 µm radius pinhole at the waist passes at least 99% of the Gaussian power."
 },
 {
  "id": "R3",
  "kind": "gaussian_output",
  "plane_after_last_surface_mm": 200.0,
  "far_span_mm": 1000.0,
  "waist_radius_mm": {
   "min": 1.45,
   "max": 1.55
  },
  "divergence_half_angle_rad": {
   "max": 0.00015
  },
  "radius_change_rel": {
   "max": 0.01
  },
  "text": "Output 1/e² waist radius 1.45-1.55 mm and divergence half-angle at most 0.15 mrad on a plane 200 mm past the last lens surface; beam radius change at most 1% over the next 1000 mm."
 },
 {
  "id": "R4",
  "kind": "clear_aperture",
  "ratio_min": 2.0,
  "text": "Every lens clear radius is at least 2x the 1/e² beam radius at that lens."
 }
]
```
