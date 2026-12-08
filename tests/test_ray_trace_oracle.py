"""An independent ray trace of the bent crystal, checked against the calculator.

The calculator works with closed-form, first-order expressions.  This module
traces rays instead, so a shared mistake in those expressions cannot hide in
both places.  The frame is the workbench diagram's
(``frontend/src/lib/opticsGeometry.js``): crystal centre at the origin, source
at ``(+p, 0)``, central incident ray along ``-x``, crystal tangent at
``pi + crystal_rotation`` and central outgoing ray at ``pi + 2*side*theta``.
Lattice planes bisect the central rays and turn rigidly with the bent surface;
each ray's energy follows Bragg's law against the planes where it lands, and it
leaves as the mirror image of its incident direction about those planes, which
holds for reflection (Bragg) and transmission (Laue) alike.  Thickness,
refraction and elastic strain are ignored: this is pure ray geometry, the same
scope as the calculator.

In this frame a positive app radius is a curvature ``kappa = +1/R`` in Bragg
and ``kappa = -1/R`` in Laue; both are the app's "real focus" convention.
"""

from dataclasses import replace
import math
import unittest

from dxascalc import DXASConfig, calculate
from dxascalc.reflectivity import source_size_resolution_ev_fwhm

HC_KEV_ANGSTROM = 12.3984428  # the calculator's own constant


def rotate(v, angle):
    c, s = math.cos(angle), math.sin(angle)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def scale(v, k):
    return (k * v[0], k * v[1])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n)


class TracedCrystal:
    def __init__(self, config, result):
        self.theta = math.radians(result.bragg_angle_deg)
        self.d_spacing = result.d_spacing_angstrom
        self.rotation = math.radians(result.crystal_rotation_deg)
        bragg = config.geometry == "bragg"
        upper = config.condition == "upper"
        self.side = (1.0 if upper else -1.0) * (1.0 if bragg else -1.0)
        self.kappa = (1.0 if bragg else -1.0) / config.bending_radius_m
        self.tangent0 = (math.cos(math.pi + self.rotation), math.sin(math.pi + self.rotation))
        self.normal0 = rotate(self.tangent0, math.pi / 2)
        self.plane0 = math.pi + self.side * self.theta
        out = math.pi + 2.0 * self.side * self.theta
        self.exit_axis = (math.cos(out), math.sin(out))
        self.source = (config.source_distance_m, 0.0)

    def point(self, u):
        k = self.kappa
        return add(scale(self.normal0, (1.0 - math.cos(u * k)) / k),
                   scale(self.tangent0, math.sin(u * k) / k))

    def landing(self, source, direction):
        """Arc length ``u`` where a ray from ``source`` meets the surface."""
        u = 0.0
        for _ in range(80):
            gap = sub(self.point(u), source)
            tangent = rotate(self.tangent0, u * self.kappa)
            step = ((gap[0] * direction[1] - gap[1] * direction[0])
                    / (tangent[0] * direction[1] - tangent[1] * direction[0]))
            u -= step
            if abs(step) < 1e-16:
                break
        return u

    def trace(self, source, u):
        """Landing point, outgoing direction and energy (keV) of one ray."""
        point = self.point(u)
        incoming = unit(sub(point, source))
        in_angle = math.atan2(incoming[1], incoming[0])
        planes = self.plane0 + u * self.kappa
        energy = HC_KEV_ANGSTROM / (2.0 * self.d_spacing * abs(math.sin(in_angle - planes)))
        out_angle = 2.0 * planes - in_angle
        return point, (math.cos(out_angle), math.sin(out_angle)), energy

    def ray_at(self, angle, source=None):
        source = self.source if source is None else source
        u = self.landing(source, rotate((-1.0, 0.0), angle))
        return self.trace(source, u)

    def on_detector(self, point, direction, q, normal=None):
        """Signed position on a detector line ``q`` along the exit axis."""
        normal = self.exit_axis if normal is None else normal
        centre = scale(self.exit_axis, q)
        s = dot(sub(centre, point), normal) / dot(direction, normal)
        hit = add(point, scale(direction, s))
        return dot(sub(hit, centre), rotate(normal, math.pi / 2))

    def energy_at_pixel(self, source, w, q, footprint):
        """Energy (keV) a source point sends to the detector position ``w``."""
        def miss(u):
            point, direction, _ = self.trace(source, u)
            return self.on_detector(point, direction, q) - w

        low, high = -footprint, footprint
        f_low = miss(low)
        for _ in range(200):
            middle = 0.5 * (low + high)
            f_mid = miss(middle)
            if (f_mid > 0.0) == (f_low > 0.0):
                low, f_low = middle, f_mid
            else:
                high = middle
        return self.trace(source, 0.5 * (low + high))[2]

    def focus(self):
        eps = 1e-7
        p1, v1, _ = self.ray_at(eps)
        p2, v2, _ = self.ray_at(-eps)
        det = v1[0] * (-v2[1]) - v1[1] * (-v2[0])
        gap = sub(p2, p1)
        s = (gap[0] * (-v2[1]) - gap[1] * (-v2[0])) / det
        return dot(add(p1, scale(v1, s)), self.exit_axis)


# Small divergences keep the first-order calculator and the exact trace within
# a fraction of a percent; the cases span both geometries, both branches, both
# radius signs, asymmetric cuts, a real and a virtual focus, and Si and Ge.
CASES = [
    dict(geometry=g, condition=c, material=m, h=h, k=k, l=l, energy_kev=e,
         asymmetry_angle_deg=a, bending_radius_m=r, source_distance_m=p,
         detector_distance_m=q, divergence_mrad=0.4)
    for g in ("bragg", "laue")
    for c in ("upper", "lower")
    for (m, h, k, l, e) in (("Si", 1, 1, 1, 8.333), ("Ge", 2, 2, 0, 12.5), ("Si", 3, 1, 1, 20.0))
    for a in (-6.0, 0.0, 6.0)
    for r in (-3.0, 1.5, 12.0)
    for (p, q) in ((1.2, 0.6), (30.0, 2.5))
]


def traced_cases():
    for fields in CASES:
        config = DXASConfig(**fields)
        result = calculate(config)
        # First order in footprint / radius is the calculator's own scope.
        if result.crystal_footprint_mm / 1000.0 < 0.01 * abs(config.bending_radius_m):
            yield config, result


class RayTraceOracleTests(unittest.TestCase):
    def test_the_paraxial_case_list_still_covers_every_branch(self):
        covered = {(c.geometry, c.condition) for c, _ in traced_cases()}
        self.assertEqual(len(covered), 4)
        self.assertGreater(sum(1 for _ in traced_cases()), 100)

    def test_focus_matches_the_traced_crossing_of_neighbouring_rays(self):
        for config, result in traced_cases():
            with self.subTest(config=config):
                traced = TracedCrystal(config, result).focus()
                self.assertAlmostEqual(result.geometric_focus_m, traced,
                                       delta=1e-5 * max(1.0, abs(traced)))

    def test_footprint_and_energy_span_match_the_edge_rays(self):
        for config, result in traced_cases():
            with self.subTest(config=config):
                crystal = TracedCrystal(config, result)
                half = config.divergence_mrad / 2000.0
                (pa, _, ea), (pb, _, eb) = crystal.ray_at(half), crystal.ray_at(-half)
                footprint_mm = 1000.0 * math.hypot(*sub(pa, pb))
                span_ev = 1000.0 * abs(ea - eb)
                self.assertAlmostEqual(result.crystal_footprint_mm, footprint_mm,
                                       delta=1e-3 * footprint_mm)
                self.assertAlmostEqual(result.bent_energy_span_ev, span_ev,
                                       delta=2e-3 * span_ev + 1e-6)

    def test_detector_width_is_taken_normal_to_the_outgoing_ray(self):
        for config, result in traced_cases():
            if abs(result.geometric_focus_m - config.detector_distance_m) < 0.05:
                continue
            with self.subTest(config=config):
                crystal = TracedCrystal(config, result)
                half = config.divergence_mrad / 2000.0
                q = config.detector_distance_m
                edges = [crystal.ray_at(a) for a in (half, -half)]
                exit_plane = abs(crystal.on_detector(*edges[0][:2], q)
                                 - crystal.on_detector(*edges[1][:2], q)) * 1000.0
                self.assertAlmostEqual(result.detector_beam_width_mm, exit_plane,
                                       delta=5e-3 * exit_plane + 1e-9)

    def test_legacy_laue_width_belonged_to_a_detector_facing_the_source(self):
        # The former Laue width carried an extra 1/cos(2 theta).  The trace
        # reproduces it only on a plane normal to the incident beam.
        config = DXASConfig(geometry="laue", divergence_mrad=0.4)
        result = calculate(config)
        crystal = TracedCrystal(config, result)
        half = config.divergence_mrad / 2000.0
        q = config.detector_distance_m
        edges = [crystal.ray_at(a) for a in (half, -half)]
        facing_source = abs(crystal.on_detector(*edges[0][:2], q, normal=(-1.0, 0.0))
                            - crystal.on_detector(*edges[1][:2], q, normal=(-1.0, 0.0))) * 1000.0
        legacy = result.detector_beam_width_mm / math.cos(2.0 * math.radians(result.bragg_angle_deg))
        self.assertAlmostEqual(legacy, facing_source, delta=5e-3 * facing_source)
        self.assertGreater(legacy, result.detector_beam_width_mm * 1.1)

    def test_source_size_term_is_the_traced_energy_spread_at_one_pixel(self):
        # Move the source point across the beam and follow the energy that
        # reaches the central pixel.  The calculator's source-size FWHM is that
        # slope times the source FWHM.
        for config, result in traced_cases():
            if abs(result.geometric_focus_m - config.detector_distance_m) < 0.05:
                continue
            with self.subTest(config=config):
                crystal = TracedCrystal(config, result)
                q = config.detector_distance_m
                point, direction, _ = crystal.ray_at(0.0)
                w = crystal.on_detector(point, direction, q)
                footprint = result.crystal_footprint_mm / 1000.0
                h = 1e-7
                energies = [
                    crystal.energy_at_pixel((config.source_distance_m, delta), w, q, footprint)
                    for delta in (h, -h)
                ]
                slope_ev_per_m = abs(energies[0] - energies[1]) * 1000.0 / (2.0 * h)
                traced = slope_ev_per_m * config.source_size_um * 1.0e-6
                self.assertAlmostEqual(source_size_resolution_ev_fwhm(config, result), traced,
                                       delta=1e-4 * traced + 1e-9)

    def test_former_source_over_p_term_missed_the_bend(self):
        # The former term, E cot(theta) source / p, ignored q and R.  For the
        # Si(111) default it overstated the traced spread about twofold.
        config = DXASConfig(source_size_um=15.0)
        result = calculate(config)
        former = (config.energy_kev * 1000.0 * 15.0e-6 / config.source_distance_m
                  / math.tan(math.radians(result.bragg_angle_deg)))
        self.assertGreater(former / source_size_resolution_ev_fwhm(config, result), 1.9)

    def test_lower_branch_is_the_mirror_image_the_radius_sign_doc_states(self):
        # Bragg lower (alpha, R) mirrors Bragg upper (-alpha, -R); Laue lower
        # (alpha, R) mirrors Laue upper (-alpha, R).
        fields = ("geometric_focus_m", "crystal_footprint_mm", "bent_energy_span_ev",
                  "detector_beam_width_mm", "detector_sampling_ev_per_pixel")
        for geometry, radius_sign in (("bragg", -1.0), ("laue", 1.0)):
            for alpha in (-6.0, 0.0, 6.0):
                for radius in (-3.0, 1.5, 12.0):
                    lower = calculate(DXASConfig(geometry=geometry, condition="lower",
                                                 asymmetry_angle_deg=alpha, bending_radius_m=radius))
                    upper = calculate(DXASConfig(geometry=geometry, condition="upper",
                                                 asymmetry_angle_deg=-alpha,
                                                 bending_radius_m=radius_sign * radius))
                    with self.subTest(geometry=geometry, alpha=alpha, radius=radius):
                        for field in fields:
                            self.assertAlmostEqual(getattr(lower, field), getattr(upper, field),
                                                   delta=1e-9 * max(1.0, abs(getattr(upper, field))))

    def test_the_bend_widens_or_narrows_the_span_as_the_trace_does(self):
        # This is what settles the Laue "divergence + footprint / R" sign: the
        # trace widens or narrows each branch exactly as the closed form does.
        # The radius is long enough that footprint / R stays below the
        # divergence, so the bend changes the span without reversing it.
        # A positive radius is a lab-frame curvature, so it narrows Bragg
        # upper but widens Bragg lower, whose diagram is the mirror image.
        expected = {("bragg", "upper"): False, ("bragg", "lower"): True,
                    ("laue", "upper"): True, ("laue", "lower"): True}
        for (geometry, condition), wider in expected.items():
            config = DXASConfig(geometry=geometry, condition=condition,
                                divergence_mrad=0.4, bending_radius_m=20.0)
            result = calculate(config)
            crystal = TracedCrystal(config, result)
            half = config.divergence_mrad / 2000.0
            bent = abs(crystal.ray_at(half)[2] - crystal.ray_at(-half)[2]) * 1000.0
            with self.subTest(geometry=geometry, condition=condition):
                self.assertEqual(bent > result.flat_energy_span_ev, wider)
                self.assertEqual(result.bent_energy_span_ev > result.flat_energy_span_ev, wider)
                self.assertAlmostEqual(result.bent_energy_span_ev, bent, delta=1e-3 * bent)

if __name__ == "__main__":
    unittest.main()
