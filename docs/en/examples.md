# Examples

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/examples.md)

Ready-to-paste design briefs for the workbench, and the worked cases you can open in the 3D viewer without a model.
The briefs are shortened from the workflow evaluations in [`benchmarks/`](../../benchmarks/README.md), where the same
designs are solved and scored automatically; each of them has a known solution.

## Example briefs

Paste one into the workbench as it is, or change the numbers. The agent works unattended and finishes with
`DELIVERED`, `INFEASIBLE` or `BLOCKED` ([Quick Start](quick-start.md#6-review-the-result)).

### 1. Single-mode fiber collimator, 1550 nm

From [`benchmarks/fiber-collimator`](../../benchmarks/fiber-collimator/brief.md).

```text
Design a collimator for the output of a single-mode telecom fiber, for a free-space link.

Source: one Gaussian source on the design x axis at x = 0, emitting toward +x; wavelength 1550 nm; 1/e² waist
radius 5.2 µm at the source (the fiber end face); M² = 1. Keep it as given.

Requirements:
R1. One or two real refracting lenses on the source axis; first surface at least 5 mm from the fiber, last surface
    within 40 mm of it; clear radius at most 6.35 mm.
R2. Output 1/e² waist radius 1.9-2.1 mm and divergence half-angle at most 0.30 mrad on a plane 200 mm past the last
    lens surface; the beam radius changes by at most 2% over the next 1000 mm.
R3. Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

Use real lenses in catalog glasses (N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE) or catalog parts; no ideal or
paraxial lenses. Declare the requirements as Project targets and report each one by its id in the outcome.
```

### 2. Visible achromatic doublet, f = 100 mm

From [`benchmarks/achromat-doublet`](../../benchmarks/achromat-doublet/brief.md).

```text
Design an achromatic objective for a collimated visible beam.

The optical axis is the design x axis and light travels toward +x. Place the first lens surface at x >= 0 and declare
the image plane as an observation named "image", normal to the axis, behind the last lens.

Requirements:
R1. At most two real refracting lens components (a cemented doublet counts as one); first to last surface vertex at
    most 15 mm; clear radius 5.6-12.7 mm on every surface.
R2. Collimated beams of 4.0 mm 1/e² radius at 0° and 1° field, at the F, d and C lines (486.1327, 587.5618,
    656.2725 nm): RMS spot radius at most 5 µm on the image plane for every field and line; focal length
    98.5-101.5 mm at the d line.

Use real lenses in catalog glasses (N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE) or catalog parts; no ideal or
paraxial lenses. Declare the requirements as Project targets and report each one by its id in the outcome.
```

### 3. Focus a 532 nm beam on a work plane

From [`benchmarks/focus-work-plane`](../../benchmarks/focus-work-plane/brief.md).

```text
Focus a collimated green laser onto a work plane 150 mm from the laser.

Source: one Gaussian source on the design x axis at x = 0, emitting toward +x; wavelength 532 nm; 1/e² waist radius
1.00 mm at the source; M² = 1. Keep it as given.

Requirements:
R1. One or two real refracting lenses on the source axis, clear radius at most 6.35 mm.
R2. A focused 1/e² waist radius of at most 12 µm, located within ±0.5 mm of the work plane 150 mm from the source;
    at least 50 mm between the last lens surface and the work plane.
R3. Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

Use real lenses in catalog glasses (N-BK7, N-SF11, N-F2, F2, CAF2, SILICON or ZNSE) or catalog parts; no ideal or
paraxial lenses. Declare the requirements as Project targets and report each one by its id in the outcome.
```

### 4. 5x Galilean beam expander, 1064 nm

From [`benchmarks/beam-expander`](../../benchmarks/beam-expander/brief.md).

```text
Design a compact 5x beam expander for a 1064 nm fiber laser that feeds a scanning head.

Laser: TEM00 Gaussian beam, M² = 1, wavelength 1064 nm, 1/e² waist radius 1.00 mm at the laser's output face. Model
it as one Gaussian source with these values and its waist at the source.

Requirements:
R1. Output 1/e² waist radius 5.00 mm ± 2% (4.90-5.10 mm) in both transverse directions.
R2. Far-field divergence half-angle at most 0.10 mrad; over the 2 m after the expander the 1/e² radius changes by
    at most 0.5%.
R3. Galilean layout with no internal focus: inside the expander the 1/e² beam radius never drops below the input
    waist radius.
R4. At most 100 mm from the first to the last optical surface vertex.
R5. At most three real refracting lenses on one straight axis with the laser; catalog glasses (N-BK7, N-SF11,
    N-F2, F2, CAF2, SILICON or ZNSE) or catalog parts; no ideal lenses or mirrors.
R6. Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

Record every choice not fixed here as an assumption. Declare the requirements as Project targets.
```

### 5. A brief that cannot be met (to see an INFEASIBLE outcome)

From [`benchmarks/focus-spot-infeasible`](../../benchmarks/focus-spot-infeasible/brief.md). The requested spot is below
the diffraction limit of the allowed aperture, so the expected result is `INFEASIBLE` with the best design kept and
the reason named.

```text
Focus a collimated green laser to a very small spot far from the last lens.

Source: one Gaussian source on the design x axis at x = 0, emitting toward +x; wavelength 532 nm; 1/e² waist radius
1.00 mm at the source; M² = 1. Keep it as given.

Requirements:
R1. One to three real refracting lenses on the source axis, clear radius at most 6.35 mm.
R2. A focused 1/e² waist radius of at most 2 µm, located within ±0.5 mm of the work plane 150 mm from the source;
    at least 60 mm between the last lens surface and the work plane.
R3. Every lens clear radius is at least 2x the 1/e² beam radius at that lens.

Use real lenses in catalog glasses or catalog parts; no ideal or paraxial lenses. Report each requirement by its id.
```

## Writing your own brief

Copy this template and fill in the brackets. Numbers with units and tolerances give the best results; anything you
leave open, the agent decides and records as an assumption.

```text
Design [what the system does, for what application].

Source: [type: Gaussian beam / collimated beam / point source], [wavelength(s)], [beam size, e.g. 1/e² waist
radius and where the waist is], [M² or field angles], placed [where, which direction].

Requirements:
R1. Optics: [number and kind of lenses], [allowed glasses or catalog parts], [maximum clear radius], [length or
    position limits].
R2. Performance: [the quantity, e.g. output waist radius / RMS spot radius / focal length] [range with units]
    [where it is measured: plane, field, wavelength].
R3. [Further requirement, e.g. clearance, working distance, tolerance yield].

Declare the requirements as Project targets and report each one by its id (R1, R2, ...) in the outcome.
```

## Worked cases that open without a model

The design tools ship validated worked cases. You can open them in the 3D viewer with the tools in the `bin/`
folder, without the workbench and without a model (on Windows use `bin\os-optics-kit.cmd`):

```sh
bin/os-optics-kit cases list --catalog none           # the cases that need no online catalog, as JSON
bin/os-optics-kit cases show achromatic-imaging       # what a case shows (its CASE.md)
bin/os-optics-kit cases copy achromatic-imaging --dest my-cases
bin/os-optics-kit view my-cases/achromatic-imaging/project.json --evaluate
```

`cases copy` writes the case folder, with its `README.md` and `README.zh-CN.md` pages, its `project.json` and its
expected results. `view --evaluate` opens a local, read-only viewer in your browser and evaluates the Project once
into a temporary folder without changing it; press Ctrl+C to stop it. Cases include `achromatic-imaging`,
`aspheric-lens`, `expansion-focus`, `ideal-lens-focus`, `sonnar-telephoto-lens` and `three-group-zoom`; the case
library is described in the
[os-optics-kit documentation](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/case-library.md).

The workbench's 3D viewer itself starts with the `ideal-lens-focus` case before your first design.
