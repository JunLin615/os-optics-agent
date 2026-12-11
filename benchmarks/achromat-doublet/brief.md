# Visible achromatic doublet, f = 100 mm

Design an achromatic objective for a collimated visible beam.

**Axis and image.** The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x ≥ 0 and declare the image plane as an observation `image` normal to the axis, behind the last lens. The scorer removes your sources and lights the lenses with its own collimated beams of the stated radius, centred on the axis at the first lens surface, one per field angle, starting 20 mm before that surface.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** At most two real refracting lens components (a cemented doublet counts as one); first to last surface vertex at most 15 mm; clear radius 5.6-12.7 mm on every surface (at least 1.4 times the beam radius, so the beams are not clipped).
- **R2.** Collimated beams of 4.0 mm 1/e² radius at 0° and 1° field, at the F, d and C lines (486.1327, 587.5618, 656.2725 nm): RMS spot radius at most 5 µm on the image plane for every field and line; focal length 98.5-101.5 mm from the 1° image height at the d line.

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
   "max": 15.0
  },
  "clear_radius_mm": {
   "min": 5.6,
   "max": 12.7
  },
  "text": "At most two real refracting lens components (a cemented doublet counts as one); first to last surface vertex at most 15 mm; clear radius 5.6-12.7 mm on every surface (at least 1.4 times the beam radius, so the beams are not clipped)."
 },
 {
  "id": "R2",
  "kind": "imaging",
  "image_observation": "image",
  "wavelengths_nm": [
   486.1327,
   587.5618,
   656.2725
  ],
  "fields_deg": [
   0.0,
   1.0
  ],
  "entrance_beam_radius_mm": 4.0,
  "source_gap_mm": 20.0,
  "spot_rms_um": {
   "max": 5.0
  },
  "efl_mm": {
   "min": 98.5,
   "max": 101.5
  },
  "efl_wavelength_nm": 587.5618,
  "text": "Collimated beams of 4.0 mm 1/e² radius at 0° and 1° field, at the F, d and C lines (486.1327, 587.5618, 656.2725 nm): RMS spot radius at most 5 µm on the image plane for every field and line; focal length 98.5-101.5 mm from the 1° image height at the d line."
 }
]
```
