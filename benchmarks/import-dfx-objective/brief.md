# Make a vendor's 100 mm objective manufacturable

A lens vendor quoted a two-element 100 mm objective; its prescription is `inputs/vendor-objective.csv` (an os-optics `csv-surface-table/1` file). Our optics shop cannot make it as drawn. Start from that prescription and deliver an objective that the shop can make and that meets the image requirements.

**Axis and image.** The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x ≥ 0 and declare the image plane as an observation `image` normal to the axis, behind the last lens. The scorer removes your sources and lights the lenses with its own collimated beams of the stated radius, centred on the axis at the first lens surface, one per field angle, starting 20 mm before that surface.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** Exactly two real refracting singlets (as two lens components or as the two members of an imported unit); first to last surface vertex at most 16 mm; clear radius 7.0-12.7 mm on every surface.
- **R2.** Collimated d-line (587.5618 nm) beams of 5.0 mm 1/e² radius at 0° and 1.5° field: RMS spot radius at most 3.5 µm on the image plane; focal length 99-101 mm from the 1.5° image height.
- **R3.** Manufacturing limits of the optics shop: centre thickness at least 3.0 mm; edge thickness at least 2.0 mm at the element's outline (its edge radius); outline radius at least 0.8 mm beyond the largest clear radius; outline diameter at most 7 times the centre thickness; every surface radius at least 25 mm in magnitude (plane allowed); air gap between the elements at least 0.5 mm everywhere within their outlines; glasses N-BK7, N-SF11, N-F2 or F2 only.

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
   "min": 0.0
  },
  "vertex_span_mm": {
   "max": 16.0
  },
  "clear_radius_mm": {
   "min": 7.0,
   "max": 12.7
  },
  "text": "Exactly two real refracting singlets (as two lens components or as the two members of an imported unit); first to last surface vertex at most 16 mm; clear radius 7.0-12.7 mm on every surface."
 },
 {
  "id": "R2",
  "kind": "imaging",
  "image_observation": "image",
  "wavelengths_nm": [
   587.5618
  ],
  "fields_deg": [
   0.0,
   1.5
  ],
  "entrance_beam_radius_mm": 5.0,
  "source_gap_mm": 20.0,
  "spot_rms_um": {
   "max": 3.5
  },
  "efl_mm": {
   "min": 99.0,
   "max": 101.0
  },
  "efl_wavelength_nm": 587.5618,
  "text": "Collimated d-line (587.5618 nm) beams of 5.0 mm 1/e² radius at 0° and 1.5° field: RMS spot radius at most 3.5 µm on the image plane; focal length 99-101 mm from the 1.5° image height."
 },
 {
  "id": "R3",
  "kind": "dfx",
  "center_thickness_mm": {
   "min": 3.0
  },
  "edge_thickness_mm": {
   "min": 2.0
  },
  "edge_land_mm": {
   "min": 0.8
  },
  "diameter_to_thickness": {
   "max": 7.0
  },
  "radius_abs_mm": {
   "min": 25.0
  },
  "air_gap_mm": {
   "min": 0.5
  },
  "glasses": [
   "N-BK7",
   "N-SF11",
   "N-F2",
   "F2"
  ],
  "text": "Manufacturing limits of the optics shop: centre thickness at least 3.0 mm; edge thickness at least 2.0 mm at the element's outline (its edge radius); outline radius at least 0.8 mm beyond the largest clear radius; outline diameter at most 7 times the centre thickness; every surface radius at least 25 mm in magnitude (plane allowed); air gap between the elements at least 0.5 mm everywhere within their outlines; glasses N-BK7, N-SF11, N-F2 or F2 only."
 }
]
```
