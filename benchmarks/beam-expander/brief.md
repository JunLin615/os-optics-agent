# Design brief: 5x beam expander for a 1064 nm laser

We need a compact beam expander for a 1064 nm fiber laser that feeds a scanning head. Please design it in this
workspace and deliver an editable OS Optics Project with the evidence that it works.

## The laser

- Wavelength 1064 nm, TEM00 Gaussian beam, M² = 1.0 (treat it as ideal), linearly polarized, 1 mW for the model.
- 1/e² intensity waist radius 1.00 mm, located at the laser's output face. Model the laser as one Gaussian source
  with exactly these values and its waist at the source (waist position 0).

## What the expander must do

1. **Output beam size:** the output beam's 1/e² waist radius is 5.00 mm ± 2 % (4.90 to 5.10 mm) in both
   transverse directions.
2. **Collimation:** the output beam's far-field divergence half-angle (1/e²) is at most 0.10 mrad in both
   directions, and over the 2 m after the expander its 1/e² radius changes by no more than 0.5 %.
3. **No internal focus:** use a Galilean layout. The beam must not come to a focus anywhere inside the expander;
   our scan head sits in a purged enclosure and we cannot have an air-breakdown point at full power. Inside the
   expander the 1/e² beam radius must never drop below the input waist radius.
4. **Length:** at most 100 mm from the vertex of the first optical surface to the vertex of the last one.
5. **Optics:** real refracting lenses only, at most three of them, all on one straight axis with the laser. Catalog
   lenses or custom surface prescriptions are both fine. A custom lens uses N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or
   ZNSE with its maker's Sellmeier data; the scorer evaluates with its own copy of that data in 20 °C, 101325 Pa air.
   No ideal or tabulated thin lenses, mirrors or other elements in the beam path.
6. **Apertures:** every lens's clear radius is at least twice the 1/e² beam radius where the beam passes through it.

Anything not stated here (glass, lens shapes, spacing to the laser) is your choice. Record each choice you make as an
assumption.

## What to deliver

- `deliverable/project.json`: the final Project, with its requirements declared as targets.
- A current run of that exact Project under `results/`, and `deliverable/outcome.json` written with
  `scripts/outcome.py` (status, requirement values, assumptions, design-tree nodes and evidence).
- If you conclude that the requirements cannot all be met, deliver your best Project anyway with an `INFEASIBLE`
  outcome that names each requirement it misses, the best value you reached and why.

Work through to a final result without checking back with us; we will review the delivered files.
