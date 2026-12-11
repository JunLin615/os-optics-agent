# Three-position zoom beam expander, 632.8 nm

Design one zoom beam expander whose moving lenses give three magnifications of a HeNe beam.

**Source.** One Gaussian source on the design x axis at x = 0, emitting toward +x: wavelength 632.8 nm, 1/e² waist radius 0.30 mm at the source, M² = 1. Keep it as given.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One Project with configurations m2, m3 and m4 that differ only in lens positions: output 1/e² waist radius 0.60, 0.90 and 1.20 mm (±3%) on a plane 200 mm past the last lens surface, beam radius change at most 2% over the next 1000 mm, in each; two or three lenses, last surface within 210 mm of the source, in each.
- **R2.** Real refracting lenses only, clear radius at most 12.7 mm.

Use real lenses only (custom prescriptions in a catalog glass, or catalog parts. A custom lens uses N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE with its maker's Sellmeier data; the scorer evaluates with its own copy of that data in 20 °C, 101325 Pa air); no ideal or paraxial lenses, mirrors or other parts. Declare the requirements as Project targets where a metric exists.

Report every requirement in `deliverable/outcome.json` under its id above (R1, R2, ...) with its best value, assessment and reason. Work unattended: nobody will answer a question. Deliver the design, or finish as INFEASIBLE or BLOCKED with the unmet requirements and your best Project and its runs kept.

## Requirements (machine-readable)

```json
[
 {
  "id": "R1",
  "kind": "configurations",
  "configuration_ids": [
   "m2",
   "m3",
   "m4"
  ],
  "lenses": {
   "min": 2,
   "max": 3,
   "last_vertex_mm": {
    "max": 210.0
   }
  },
  "gaussian_output": {
   "plane_after_last_surface_mm": 200.0,
   "far_span_mm": 1000.0,
   "radius_change_rel": {
    "max": 0.02
   }
  },
  "per_configuration": {
   "m2": {
    "waist_radius_mm": {
     "min": 0.582,
     "max": 0.618
    }
   },
   "m3": {
    "waist_radius_mm": {
     "min": 0.873,
     "max": 0.927
    }
   },
   "m4": {
    "waist_radius_mm": {
     "min": 1.164,
     "max": 1.236
    }
   }
  },
  "text": "One Project with configurations m2, m3 and m4 that differ only in lens positions: output 1/e² waist radius 0.60, 0.90 and 1.20 mm (±3%) on a plane 200 mm past the last lens surface, beam radius change at most 2% over the next 1000 mm, in each; two or three lenses, last surface within 210 mm of the source, in each."
 },
 {
  "id": "R2",
  "kind": "lenses",
  "min": 2,
  "max": 3,
  "clear_radius_mm": {
   "max": 12.7
  },
  "text": "Real refracting lenses only, clear radius at most 12.7 mm."
 }
]
```
