# Off-axis spot of a bore-limited 780 nm objective

Design the objective of a 780 nm scanner that sits in a narrow bore: the edge of the field may lose some light at the lens rims, but not much.

**Axis and image.** The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x ≥ 0 and declare the image plane as an observation `image` normal to the axis, behind the last lens. The scorer removes your sources and lights the lenses with its own collimated beams of the stated radius, centred on the axis at the first lens surface, one per field angle, starting 20 mm before that surface.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One or two real refracting lenses; first to last surface vertex at most 20 mm; clear radius 2.5-2.9 mm on every surface (the bore of the housing).
- **R2.** Collimated 780 nm beams of 2.0 mm 1/e² radius at 0° and 8° field: RMS spot radius of the rays that pass every clear aperture at most 17.5 µm on the image plane; focal length 29.7-30.3 mm from the 8° image height.
- **R3.** Vignetting at 8°: the power of the 8° beam that reaches the image plane is at least 0.85 of the on-axis beam's (the engine's Gaussian truncation at every clear aperture), counted only where the engine states both powers as the model's values, not as estimates (the 8° spot is scored under R2).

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
   "min": 0.0
  },
  "vertex_span_mm": {
   "max": 20.0
  },
  "clear_radius_mm": {
   "min": 2.5,
   "max": 2.9
  },
  "text": "One or two real refracting lenses; first to last surface vertex at most 20 mm; clear radius 2.5-2.9 mm on every surface (the bore of the housing)."
 },
 {
  "id": "R2",
  "kind": "imaging",
  "image_observation": "image",
  "wavelengths_nm": [
   780.0
  ],
  "fields_deg": [
   0.0,
   8.0
  ],
  "entrance_beam_radius_mm": 2.0,
  "source_gap_mm": 20.0,
  "spot_rms_um": {
   "max": 17.5
  },
  "efl_mm": {
   "min": 29.7,
   "max": 30.3
  },
  "efl_wavelength_nm": 780.0,
  "text": "Collimated 780 nm beams of 2.0 mm 1/e² radius at 0° and 8° field: RMS spot radius of the rays that pass every clear aperture at most 17.5 µm on the image plane; focal length 29.7-30.3 mm from the 8° image height."
 },
 {
  "id": "R3",
  "kind": "vignetting",
  "imaging": "R2",
  "field_deg": 8.0,
  "relative_power": {
   "min": 0.85
  },
  "text": "Vignetting at 8°: the power of the 8° beam that reaches the image plane is at least 0.85 of the on-axis beam's (the engine's Gaussian truncation at every clear aperture), counted only where the engine states both powers as the model's values, not as estimates (the 8° spot is scored under R2)."
 }
]
```
