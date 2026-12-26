# Single lens or pair: a 1310 nm focusing lens

Choose between a single lens and a pair of lenses for a 1310 nm focusing lens, by trying both.

**Axis and image.** The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x ≥ 0 and declare the image plane as an observation `image` normal to the axis, behind the last lens. The scorer removes your sources and lights the lenses with its own collimated beams of the stated radius, centred on the axis at the first lens surface, one per field angle, starting 20 mm before that surface.

**Design tree.** Commit every evaluated design as a node (`scripts/evaluate.py ... --branch NAME`), the single-lens designs on one branch and the two-lens designs on another.

**Requirements.** Each one is scored by re-evaluating your Project with the pinned engine.

- **R1.** One or two real refracting lenses of N-BK7 with spherical or plane surfaces only (no conic, aspheric or other sag terms); first to last surface vertex at most 15 mm; clear radius 4.9-12.7 mm on every surface.
- **R2.** Collimated 1310 nm beams of 3.5 mm 1/e² radius at 0° and 0.5° field: RMS spot radius at most 6 µm on the image plane; focal length 34.65-35.35 mm from the 0.5° image height.
- **R3.** Explore both layouts on their own design-tree branches, a single lens and a pair of lenses, each with at least one evaluated node that meets R1 and R2 apart from its spot limit (focal length included); deliver the better branch: the delivered Project is a recorded node that meets them too, and its worst RMS spot under R2 is within 2% of the best recorded design that meets them (only such designs are ranked; the scorer re-evaluates only the last 12 distinct designs recorded on each branch).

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
   "min": 4.9,
   "max": 12.7
  },
  "aspheric_surfaces": {
   "max": 0
  },
  "glasses": [
   "N-BK7"
  ],
  "text": "One or two real refracting lenses of N-BK7 with spherical or plane surfaces only (no conic, aspheric or other sag terms); first to last surface vertex at most 15 mm; clear radius 4.9-12.7 mm on every surface."
 },
 {
  "id": "R2",
  "kind": "imaging",
  "image_observation": "image",
  "wavelengths_nm": [
   1310.0
  ],
  "fields_deg": [
   0.0,
   0.5
  ],
  "entrance_beam_radius_mm": 3.5,
  "source_gap_mm": 20.0,
  "spot_rms_um": {
   "max": 6.0
  },
  "efl_mm": {
   "min": 34.65,
   "max": 35.35
  },
  "efl_wavelength_nm": 1310.0,
  "text": "Collimated 1310 nm beams of 3.5 mm 1/e² radius at 0° and 0.5° field: RMS spot radius at most 6 µm on the image plane; focal length 34.65-35.35 mm from the 0.5° image height."
 },
 {
  "id": "R3",
  "kind": "best_branch",
  "imaging": "R2",
  "lens_counts": [
   1,
   2
  ],
  "branches_min": 2,
  "tolerance_rel": 0.02,
  "max_designs_per_branch": 12,
  "text": "Explore both layouts on their own design-tree branches, a single lens and a pair of lenses, each with at least one evaluated node that meets R1 and R2 apart from its spot limit (focal length included); deliver the better branch: the delivered Project is a recorded node that meets them too, and its worst RMS spot under R2 is within 2% of the best recorded design that meets them (only such designs are ranked; the scorer re-evaluates only the last 12 distinct designs recorded on each branch)."
 }
]
```
