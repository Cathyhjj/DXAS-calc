# DXASCalc scientific model contract

This document records the behavior that the refactored calculator preserves and
the assumptions that the user interface must communicate. It is deliberately
separate from presentation code so scientific decisions can be reviewed without
changing the web application.

## Units

The desktop web interface accepts photon energy in eV. The JSON API and v1
saved configuration files retain `energy_kev` in keV; conversion happens at the
interface boundary. Other public inputs use the units below:

| Quantity | Public unit | Internal unit |
| --- | --- | --- |
| Photon energy | eV in web UI; keV in API and saved files | keV |
| Source and detector distances | m | m |
| Full angular divergence | mrad | rad |
| Bending radius | m | m |
| Asymmetry angle | degree | rad |
| Detector pixel size | µm | m |
| Source-size FWHM | µm | m |
| Crystal thickness | µm | cm for XOP |

The reflectivity curve has an energy-offset axis in eV. Reflectivity is
dimensionless, so `reflectivity_integrated` is in eV. Width-like display values are
non-negative magnitudes. A second `*_signed_*` field preserves the orientation
or dispersion sign used by the legacy equations.

## Lattice constants

The geometry uses a = 5.431 Å for Si and a = 5.65735 Å for Ge. The Ge value is
the one xraylib 4.2.0 gives, which is also the crystal the XOP and crystalpy
reflectivity runs are built from, so the Bragg angle the geometry reports and
the one the reflectivity profile is centred on are the same. The legacy value,
5.65 Å, was 0.13 % short; it moved Ge Bragg angles by 0.007 to 0.04 degrees and the
energy at a given angle by 10 to 26 eV between 8 and 20 keV. Si keeps 5.431 Å,
within 0.0004 Å of both xraylib's 5.4307 Å and the CODATA 2018 value of
5.431020511 Å; that difference moves Si(111) at 8 keV by under 0.001 degrees.
A test fails if either constant drifts from xraylib by more than that.

## Bending-radius sign

The sign of the bending radius is part of the model and must not be discarded:

- positive and negative radii describe opposite curvature orientations;
- zero is invalid;
- the UI must accept both signs and explain the selected convention;
- a negative signed span or beam width is not rendered as a negative physical
  size. It is exposed separately as an orientation signal.

The previous Streamlit form rejected negative radii even though the original
Notebook calculator used them. That regression is intentionally removed.

The sign is a curvature in the diagram's frame, the same on both branches:

- Bragg upper: `R > 0` is concave toward the beam (a focusing bend, with a real
  focus once `R < 2 p / sin(theta + alpha)`);
- Bragg lower: the diagram is the mirror image, so the same `R > 0` is convex to
  its beam and the focus is virtual; `R < 0` is the focusing bend there;
- Laue, either branch: `R > 0` gives a real focus.

A Bragg lower result with radius `R` and asymmetry `alpha` therefore equals the
upper result with `-R` and `-alpha`; a Laue lower result equals the upper one
with `-alpha` and the same `R`. The ray trace checks these orientations through
the focus and the sign of the bend's effect on the energy span.

## Focus and image orientation

`geometric_focus_m` is signed. A positive focus is on the outgoing-beam side;
a negative value describes a virtual focus. If a positive detector distance is
beyond a positive focus, the signed image scale changes sign and the result is
marked `image_inverted=true`. The UI should describe this state in words rather
than presenting a negative beam size as an error.

## Resolution terminology

`detector_sampling_ev_per_pixel` is the energy interval sampled by one pixel;
it is not itself the total instrument energy resolution. The web API enriches
the pure geometry result with a crystal reflectivity profile, a Gaussian
source-size contribution, and a one-pixel detector top-hat. The reported
`total_resolution_ev_fwhm` is the interpolated FWHM after numerical convolution
of those three response functions.

The source-size term is the spread of energies that one detector pixel
receives from a source of finite size. A source point displaced by `delta`
across the beam reaches a fixed pixel through a different point of the bent
crystal, at a different glancing angle, so to first order

```text
source energy FWHM = E cot(theta) (source FWHM / p)
                     * |1 - q / (R N)| / |1 - q / geometric_focus|
```

where `q` is the detector distance, `R` the signed bending radius and `N` the
focus numerator, `sin(s*theta - alpha)` for Bragg and `cos(alpha - s*theta)`
for Laue. It reduces to `source / (p + q)` for a flat Bragg crystal, to
`source / |p - q|` for a flat symmetric Laue crystal (whose polychromatic
focus is at `q = p`), and to `source / p` with the detector on the crystal; it
vanishes at `q = R N` (`R sin(theta)` for symmetric Bragg), the detector
distance at which source size stops limiting the resolution. Earlier
versions used `source / p` everywhere, which is only that on-crystal limit:
it overstated the source term about 2 times for the Bragg presets and 8 to 13
times for the Laue presets, and in the beamline-scale setups checked (p = 30 m)
it was off by factors from 0.4 to 7 in either direction.
The legacy notebook (`DXAS_calculator.py`) has the same bent-crystal form,
derived through a virtual source of size `source * f / p`, but with the sign of
its `q / (R sin(theta))` term reversed. The ray trace in
`tests/test_ray_trace_oracle.py` moves the source point and follows the energy
that reaches one pixel; it agrees with this expression to 1e-4 over every
traced branch, radius sign and asymmetry.

The estimated total excludes fabrication errors and a measured detector PSF.
Laue also excludes a separate detector-space Borrmann-fan term. An experimental
line-spread function can therefore differ from this model.

The source term depends only on the geometry and source size. The API computes
it before waiting for a crystal solver, so it survives solver failure and
worker saturation. If source broadening or convolution fails, valid crystal
metrics remain available. Unavailable terms and any total that depends on them
are `null`, with a specific warning. Responses use strict JSON.

## Legacy compatibility and resolved assumptions

The refactored geometry retains the `dxas_core.py` numerical baseline except
for the corrected asymmetric Bragg detector projection and the Laue detector
plane described below. This is a compatibility baseline, not an experimental
validation claim.

For Bragg, let `s = +1` for upper and `s = -1` for lower, `theta` be the
positive Bragg angle, and `alpha` the signed asymmetry. The surface tangent is
at `alpha + s*theta` to the incident ray and the exit ray is at `2*s*theta`.
Projecting the illuminated surface segment onto the plane perpendicular to
the exit ray gives:

```text
signed detector width = (1 - q / geometric_focus)
                        * signed surface footprint * sin(theta - s*alpha)
```

The previous `sin(theta)` exit projection was valid only for symmetric Bragg.
The corrected factor is positive within the physical cut domain and retains
the legacy lower-branch signed footprint. Symmetric Bragg results are
unchanged. Detector sampling and the convolved total resolution inherit the
corrected beam width.

Laue uses the same detector plane, perpendicular to the outgoing central ray,
which is also how the workbench draws the detector:

```text
signed detector width = (1 - q / geometric_focus)
                        * signed surface footprint * cos(alpha - s*theta)
```

The legacy code divided this by a further `cos(2*theta)`. That factor projects
the exit beam onto a plane perpendicular to the *incident* beam instead, which
no other part of the model assumes; it widened every Laue result by
`1/cos(2*theta)` (14 % for Si(111) at 8.333 keV) and diverged at
`theta = 45 degrees`. An independent ray trace of the bent crystal
(`tests/test_ray_trace_oracle.py`) reproduces the corrected width on the plane
normal to the outgoing ray and the legacy width only on the plane normal to the
incident ray. Removing this projection multiplies the Laue width magnitude
by `|cos(2*theta)|` wherever the legacy formula was finite. The sampling
interval scales inversely with width. The total FWHM must be recomputed by
convolution because the crystal and source terms have different dependences.

The Laue bent-span equation keeps the legacy plus sign,

```text
effective divergence = divergence + footprint / bending radius
```

A legacy comment suggested it might need a minus sign. It does not: the sign
of `footprint / R` only has meaning together with the radius convention the
focus equation uses, and a ray trace of the bent crystal
(`tests/test_ray_trace_oracle.py`), with the curvature that reproduces the Laue
focus on every branch, also reproduces this span, sign and magnitude, on both
Laue branches. A minus sign would contradict the focus the same result reports.
What remains a convention rather than a check is which physical bend `R > 0`
names; the section on the bending-radius sign states it.

## Validation boundary

The calculation layer rejects configurations before evaluating formulas when:

- all Miller indices are zero;
- a Si or Ge reflection is systematically absent in the diamond-cubic lattice
  (indices must be all odd, or all even with a sum divisible by four);
- the requested energy cannot satisfy Bragg's law for the selected plane;
- the canonical asymmetry cut is outside `|alpha| < theta` for Bragg or
  `|alpha| < 90 degrees - theta` for Laue; grazing boundaries and periodic
  aliases are excluded before invoking the reflectivity solver;
- a distance, pixel size, or crystal thickness is non-positive;
- source size is negative, or polarization is not sigma, pi, or unpolarized;
- the full divergence is not in the non-periodic geometric domain between zero
  and pi radians;
- the bending radius is zero;
- the crystal footprint, focus, or detector-sampling equation approaches a
  singularity.

Validation errors are structured (`field`, `code`, `message`) so the web app can
place each message beside the control that needs attention.

Bragg cuts are not additionally restricted by the Laue limit: for example,
`theta = 80 degrees, alpha = 70 degrees` is a valid Bragg cut with oriented
incidence/exit angles of 150 and 10 degrees. Vector-projection tests cover both
branches, both curvature signs, both asymmetry signs and image inversion.

## Crystal reflectivity and intrinsic-width workflow

The enabled adapter maps material, reflection, energy, geometry, asymmetry,
thickness, meridional radius, and polarization into XOPPY `diff_pat`. Every run
uses a private temporary directory, an argument-list subprocess with a timeout,
bounded solver and full-enrichment concurrency with a finite queue wait, and a
32-entry cache keyed by scientific inputs. Bragg uses XOP's multilamellar
bent-crystal model; Laue uses its Penning–Polder model.
In XOP's convention,
symmetric Bragg maps to a 0° plane/surface angle and symmetric Laue maps to 90°,
and the sign of XOP's angle selects the grazing beam: `diff_pat` reports the
incident direction cosine |Γ0| = |sin(θ + α_X)| in both geometries, so a
positive Bragg α_X makes the exit beam grazing.

The application's asymmetry angle is a signed lab-frame rotation, so the lower
branch is the mirror image of the upper branch with the opposite cut. In Bragg
the upper branch enters at θ + α and leaves at θ − α, the lower branch enters
at θ − α and leaves at θ + α; in Laue the upper branch has γ0 = cos(α + θ),
γh = cos(α − θ) and the lower branch the reverse. With s = +1 for upper and
−1 for lower, XOP therefore receives s·α for Bragg and 90° + s·α for Laue
(the crystalpy fallback uses the same convention). A mapping that ignores the
branch models the mirrored cut: the incident-angle acceptance then scales by
|b| = sin(θ + α)/sin(θ − α) instead of its inverse, a factor of 5.5 for
Si(111) at 8 keV with α = 10°. The opt-in XOP tests read Γ0 and Γh back from
`diff_pat.par` for all four geometry/branch combinations and check that each
lower-branch setup reproduces the crystal width of its mirrored upper setup.

The current elasticity mapping retains the legacy isotropic Poisson ratio 0.22,
an effectively flat sagittal radius, and the meridional radius magnitude. The
application's radius sign mirrors the energy-offset axis. If `diff_pat` cannot
run, crystalpy provides an explicitly labeled flat-perfect-crystal fallback;
that fallback does not claim bending-strain broadening.

### Angular scan and numerical limits

XOP starts with 10,001 points over ±max(400, 200 + 3 t/|R|) µrad, capped at
±20,000 µrad, with thickness t in µm and radius R in m. The default Bragg
step is 0.1 µrad. The initial estimate omits penetration broadening and
asymmetric refraction shifts. A profile can have two well-defined half-height
crossings while much of its integrated intensity lies outside the window.

1. Check the outermost 0.25% of samples at each end of the selected curve.
   If either end band exceeds 0.5% of the peak, double the angular range.
   An initial scan that passes this check needs no second solve.
2. Each wider scan keeps the initial angular spacing to within rounding,
   preserving narrow dips between fringes. Continue until both end bands
   pass and the trapezoidal integral changes by at most 0.25% relative to
   the larger of the last two integrals. The solver limits are 80,001 points,
   ±20,000 µrad and a 15-second scan budget starting with the first run.
3. After widening, check the total FWHM separately for the current source
   and detector. Recompute the convolution using the final profile cropped
   to the previous window. A change above 0.25% or an undefined comparison
   width raises `total_resolution_window_sensitive`. This diagnostic does
   not trigger another scan.

If a limit or interruption prevents convergence but a complete principal
lobe is available, the result carries `reflectivity_window_limited`. The
**Crystal response** panel labels the integral **Window integral**. The
next request retries interrupted scans. The angular cap also generates
`reflectivity_scan_capped`. These checks detect sensitivity to the chosen
window. They do not establish experimental accuracy.

An incomplete XOP grid or any non-finite row invalidates that run. Discarding
individual rows could join two lobes across a gap. If no usable XOP profile
has both half-height crossings, the adapter tries the labeled crystalpy
fallback. A non-finite fallback curve is also rejected.

### Widths and display curves

The selected intensity is σ, π, or their arithmetic mean for unpolarized
light. Both the intrinsic and total FWHM use linear interpolation at the two
half-height crossings of the connected lobe containing the global maximum.
This excludes disconnected Pendellösung side lobes. All metrics and the
zero-padded NumPy FFT convolutions use the full grid.

In `POST /api/calculate`, `reflectivity_curve` contains the common energy
offsets `x`, absolute `sigma`, `pi` and `selected` intensities, and point
counts. When available, `half_height_ev` gives the selected curve's two
crossings. After successful convolution, `reflectivity_curve.total` contains
its own padded `x` grid, peak-normalized intensity `normalized`, the two
crossings `half_height_ev` and the original `source_points` count. Both
display grids retain at most 2,501 points. They preserve the endpoints,
peak and samples bracketing each principal half-height crossing. Spacing
can therefore vary across a displayed profile.

**Reflectivity** shows absolute crystal intensities. **Compare widths**
scales the crystal and total curves to their own peaks for a shape comparison.
**FWHM markers** use the full-grid crossings in either view. The scalar
peak and integral always describe the selected absolute crystal response.

### Regression checks

For the default Bragg Si(111) setup at 27.3 keV, the ±500 µrad scan ends
just below half maximum. Extending to ±4,000 µrad at 0.1 µrad spacing changes
the integral from 107.823 to 178.266 eV and the total FWHM from 190.995 to
196.205 eV, while the intrinsic FWHM stays at 193.710 eV. The opt-in XOP
suite checks the widened result. It also checks that plotted curves reproduce
the full-grid FWHM for the six Si reference setups, including Si(220) with
its narrow sub-half-height gaps.

An opt-in integration test checks asymmetric Si(111) Bragg at alpha ±10° on
both branches against a 40001-point real XOP scan, independently constructed
response kernels, direct linear convolution and half-height interpolation
(relative tolerance 1e-4). The test requires XOP, so a fallback cannot silently
pass. It validates numerical propagation of the corrected detector term;
the branch-to-XOP cut mapping is checked separately, as described above.

Production pins XOPPY 1.0.53, xraylib 4.2.0, crystalpy 0.0.25, and six 1.17.0.
The response model string also records the solver versions used at runtime. Reference fixtures
cover Si(111), Si(220), and Si(311) in Bragg and Laue geometries. The scientific
basis and model boundary follow the
[official XOP crystal guidance](https://ftp.esrf.fr/scisoft/xop2.3/doc/WebHelp/functions/x_ray_optics.htm),
the [ID24 energy-resolution treatment](https://journals.iucr.org/s/issues/2016/01/00/ie5146/),
and the response-convolution method described by
[Huang et al.](https://www.nature.com/articles/s41598-020-65225-4).
