# Planning a DXAS setup

The planner estimates which part of a dispersed fan reaches a centered
detector. Start from a calculated configuration, enter any known hardware
limits, and check both ends of the requested energy range. Choosing **Center**
sets the central energy to the window midpoint. Check the new traced range
after applying it, since a bent crystal can disperse energy asymmetrically.

For example, Ni K at 8,332.8 eV with offsets −30 to +90 eV requests
8,302.8–8,422.8 eV. Using the 8 keV Bragg Si(111) preset and changing only
the central energy to the Ni K edge gives an ideal range of approximately
8,261.5–8,406.0 eV. Centering at 8,362.8 eV gives 8,290.8–8,436.7 eV before
clipping. Detector and crystal apertures can reduce either range.

## API

`POST /api/plan` expects a `config` object with the usual
[`/api/calculate` inputs](../README.md) and an optional `options` object.
It returns the geometry plan in `result` without starting XOP. The equivalent
Python call is `plan(config, calculate(config), options)` from
`dxascalc.planning`. The supplied configuration must match the result.

```json
{
  "config": {"energy_kev": 8.0},
  "options": {
    "detector_pixels": 256,
    "crystal_length_mm": 10,
    "q_min_m": 0.4,
    "q_max_m": 2.2,
    "target_ev_per_pixel": 0.5,
    "window_min_ev": 7950,
    "window_max_ev": 8050,
    "sample_distance_m": 0.35,
    "pixel_direction": 1
  }
}
```

Every option is optional. Omitted or null limits stay unchecked. The detector
accepts either a positive integer `detector_pixels` or positive
`active_width_mm`. Pixel count is converted with the configured pitch.
The two energy limits are absolute eV and must be supplied together in
increasing order. The minimum q may be zero. All other lengths, energies
and the target sampling interval must be positive. Pixel direction is +1
by default and also accepts −1. Invalid options result in a field-specific
validation issue.

`POST /api/evaluate` accepts the same request and evaluates one setup with
the response solver. It returns scalar calculation results and model
provenance, with planning results under `result.plan`. The detailed
reflectivity curve and the detector map are omitted to reduce transfer
during parameter sweeps.

## Inverse placement

Let ΔE be the first-order span, a the pixel pitch, f the signed geometric
focus, W₀ the width projected normal to the outgoing central ray at q = 0,
and s the target eV/px. With consistent length units,

```text
W(q) = W₀ |1 − q/f|
W_target = ΔE a / s
q = f (1 ± W_target/W₀)
```

The planner tests both roots with the forward calculator. It reports only
positive, nonsingular placements reproducing the target. A real focus can
give a solution on each side. For a virtual focus `before_focus` is null.
The candidate list includes placements with hardware conflicts so that a
user can inspect the limitations. Check the individual fit flags at each
candidate. Preview or recalculate the candidate to obtain its modeled
resolution. The sampling interval alone cannot predict the convolved FWHM.

For an active detector width D the nominal sampling must satisfy
s ≥ ΔE a / D to accept the full first-order width. This lower bound is
`min_sampling_ev_per_pixel`. The separate centered fit check accounts for
an asymmetric fan. At 8 keV in the default Bragg configuration, s = 0.5
eV/px gives q ≈ 1.81489 m. The nominal width is 14.193 mm, and the ideal
rays need 14.240 mm when centered. A 256 × 55 µm sensor has 14.080 mm
available and clips the fan.

When every nominal root either exceeds travel or clips the centered
detector, the planner may offer a coarser `suggested_sampling_ev_per_pixel`.
Each ray's displacement is linear in q. The planner intersects the permitted
intervals from all 201 rays with the entered travel, sample position and
the distances giving coarser sampling. It tries up to two points per side
of the focus and checks the inverse solutions again with the forward
calculator and the ray trace. In this example a target near 0.51026 eV/px
allows the 256-pixel sensor to collect the full fan.

At least one root must satisfy every entered constraint, have an ordered
energy map and span at least one pixel. Inspect both roots when available.
The suggestion is a bounded search and carries no optimality guarantee.
A null value means no alternative was requested or verified. Keep the
full returned precision when applying it, especially with narrow travel.

## Trace and aperture conventions

The calculation samples the point source's full divergence with 201 angles,
including the central ray. It intersects each ray with a circular arc whose
center tangent is oriented at π + crystal rotation. The signed curvature
κ is +1/R for Bragg and −1/R for Laue in the workbench coordinate system.
Lattice planes turn with the crystal. Each landing point supplies a local
Bragg energy and an outgoing direction by reflection about those planes.
The conventions follow the [scientific model](SCIENTIFIC_MODEL.md).

For incident offset a₀, central rotation ρ, arc length u and local rotation
φ = κu, the intersection satisfies

```text
cos(ρ − a₀) − cos(ρ − a₀ + φ) = κ p sin(a₀).
```

The implementation solves the quadratic in tan(φ/2) using the continuous
root through the center. It rejects missing or grazing intersections,
turns of 90° or more, changes of diffraction branch and backward rays.
A configuration can have valid first-order results while the ray trace
fails. In that case the plan gives a warning and leaves dependent results
unavailable.

- `full_min_ev` and `full_max_ev` span the full traced incident fan.
  `span_difference_percent` is the absolute first-order span error relative
  to the traced span. The 1% notice is a diagnostic threshold.
- `required_length_mm` and `required_width_mm` are twice the maximum
  absolute crystal arc distance and detector displacement over the full
  fan. Both apertures are centered at the central ray. The two fit flags
  test the full fan independently, even when the other aperture clips it.
- `captured_min_ev` and `captured_max_ev` describe rays passing both entered
  apertures. For an ordered fan both boundary angles are refined by
  bisection, then the retained interval is sampled again. `window_covered`
  checks this geometric interval only. Travel, sampling and sample-plane
  conflicts remain separate.
- `sample_distance_m` is measured along the central outgoing ray from the
  crystal. `sample_width_mm` is the traced geometric extent on a plane
  normal to that ray, including crystal clipping. The sample must precede
  the detector. This extent omits source size and broadening.
- `pixels_across_beam` uses the nominal detector width. `near_focus` flags a
  beam narrower than the pitch, which can also arise with coarse pixels.
  `captured_pixels` is the traced retained width in pitch units, a continuous
  value. A subpixel fan cannot support a useful position calibration.
- `mapping` gives ideal rays ordered by fractional pixel offset from the
  center. Positive `position_mm` points 90° counterclockwise from the
  outgoing central ray. Reversing `pixel_direction` reverses the sign of
  pixel offsets only. `nonlinearity_ev` is the largest sampled deviation
  from the straight line through the captured endpoints. A folded or
  degenerate map, subpixel width or failed trace leaves the map empty.
  Monotonicity is checked at the sampled points.

These examples and the regression tests check numerical consistency.
Illumination, mechanical clearances, measured optical aberrations, alignment,
detector PSF and experimental energy calibration require independent checks.
