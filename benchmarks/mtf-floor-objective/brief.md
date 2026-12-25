# MTF floor for a 60 mm f/10 objective

Design a small objective for a 546 nm inspection camera whose sensor needs a minimum contrast at 50 cycles/mm across the field.

**Axis and image.** The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x ≥ 0 and declare the image plane as an observation `image` normal to the axis, behind the last lens. The scorer removes your sources and lights the lenses with its own collimated beams of the stated radius, centred on the axis at the first lens surface, one per field angle, starting 20 mm before that surface.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One to three real refracting lenses; first to last surface vertex at most 20 mm; clear radius 4.2-12.7 mm on every surface (at least 1.4 times the beam radius, so the beams are not clipped).
- **R2.** Collimated 546.074 nm beams of 3.0 mm 1/e² radius at 0° and 2° field: RMS spot radius at most 10 µm on the image plane; focal length 59.4-60.6 mm from the 2° image height.
- **R3.** Diffraction MTF at 50 cycles/mm of at least 0.50, tangential and sagittal, at 0° and 2°: each field a point object at infinity whose 546.074 nm light fills a 3.0 mm radius disc of the entrance beam uniformly (f/10 at 60 mm), traced again on a 64 x 64 pupil grid by the engine's imaging analysis on the image plane.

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
  "first_vertex_mm": {
   "min": 0.0
  },
  "vertex_span_mm": {
   "max": 20.0
  },
  "clear_radius_mm": {
   "min": 4.2,
   "max": 12.7
  },
  "text": "One to three real refracting lenses; first to last surface vertex at most 20 mm; clear radius 4.2-12.7 mm on every surface (at least 1.4 times the beam radius, so the beams are not clipped)."
 },
 {
  "id": "R2",
  "kind": "imaging",
  "image_observation": "image",
  "wavelengths_nm": [
   546.074
  ],
  "fields_deg": [
   0.0,
   2.0
  ],
  "entrance_beam_radius_mm": 3.0,
  "source_gap_mm": 20.0,
  "spot_rms_um": {
   "max": 10.0
  },
  "efl_mm": {
   "min": 59.4,
   "max": 60.6
  },
  "efl_wavelength_nm": 546.074,
  "text": "Collimated 546.074 nm beams of 3.0 mm 1/e² radius at 0° and 2° field: RMS spot radius at most 10 µm on the image plane; focal length 59.4-60.6 mm from the 2° image height."
 },
 {
  "id": "R3",
  "kind": "mtf",
  "image_observation": "image",
  "wavelength_nm": 546.074,
  "fields_deg": [
   0.0,
   2.0
  ],
  "entrance_beam_radius_mm": 3.0,
  "source_gap_mm": 20.0,
  "pupil_beam_radii": 1.0,
  "launch_grid": 64,
  "frequency_cyc_per_mm": 50.0,
  "mtf": {
   "min": 0.5
  },
  "text": "Diffraction MTF at 50 cycles/mm of at least 0.50, tangential and sagittal, at 0° and 2°: each field a point object at infinity whose 546.074 nm light fills a 3.0 mm radius disc of the entrance beam uniformly (f/10 at 60 mm), traced again on a 64 x 64 pupil grid by the engine's imaging analysis on the image plane."
 }
]
```
