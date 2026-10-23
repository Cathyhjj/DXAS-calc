"""Geometry invariants independent of the legacy scalar golden values."""

from dataclasses import replace
import math
import unittest

from dxascalc import DXASConfig, InvalidConfigurationError, calculate


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


class AsymmetricGeometryTests(unittest.TestCase):
    def test_bragg_width_matches_vector_projection_for_both_branches(self):
        # Project the illuminated surface segment onto the transverse exit
        # plane using vectors, then propagate its endpoints toward the focus.
        # No scalar sin(theta +/- alpha) exit formula is used in the oracle.
        for material, hkl, energy in (("Si", (1, 1, 1), 8), ("Ge", (2, 2, 0), 12.5)):
            for condition, branch in (("upper", 1), ("lower", -1)):
                for alpha in (-10, 0, 10):
                    for radius in (-2, 2):
                        for q in (0.01, 1.5):
                            config = DXASConfig(material=material, h=hkl[0], k=hkl[1], l=hkl[2],
                                                energy_kev=energy, condition=condition,
                                                asymmetry_angle_deg=alpha, bending_radius_m=radius,
                                                detector_distance_m=q)
                            with self.subTest(config=config):
                                result = calculate(config)
                                theta = math.radians(result.bragg_angle_deg)
                                surface_angle = math.radians(alpha) + branch * theta
                                surface = (math.cos(surface_angle), math.sin(surface_angle))
                                incoming = (1, 0)
                                outgoing = (math.cos(2 * branch * theta), math.sin(2 * branch * theta))
                                incident_width = 2 * config.source_distance_m * math.tan(config.divergence_mrad / 2000)
                                surface_length = incident_width / abs(cross(incoming, surface))
                                transverse_extent = surface_length * abs(cross(outgoing, surface))
                                magnification = 1 - q / result.geometric_focus_m
                                expected_width = transverse_extent * abs(magnification) * 1000
                                self.assertAlmostEqual(result.detector_beam_width_mm, expected_width, places=10)
                                expected_sampling = result.bent_energy_span_ev * config.pixel_size_um / (1000 * expected_width)
                                self.assertAlmostEqual(result.detector_sampling_ev_per_pixel, expected_sampling, places=10)
                                self.assertEqual(result.detector_beam_width_signed_mm < 0,
                                                 branch * magnification < 0)
                                self.assertEqual(result.image_inverted, magnification < 0)

    def test_reviewed_si111_asymmetric_case(self):
        result = calculate(DXASConfig(asymmetry_angle_deg=10))
        self.assertAlmostEqual(result.detector_beam_width_mm, 7.3100864889640835, places=10)
        self.assertAlmostEqual(result.detector_sampling_ev_per_pixel, 0.6959984284522668, places=10)

    def test_geometry_domain_rejects_grazing_and_wrong_face_cuts(self):
        theta = calculate(DXASConfig()).bragg_angle_deg
        for geometry, limit in (("bragg", theta), ("laue", 90 - theta)):
            for condition in ("upper", "lower"):
                for sign in (-1, 1):
                    valid = DXASConfig(geometry=geometry, condition=condition,
                                       asymmetry_angle_deg=sign * (limit - 1e-5))
                    self.assertTrue(math.isfinite(calculate(valid).detector_beam_width_mm))
                    for alpha in (limit, limit + 1e-5, 90, 180, 360):
                        with self.subTest(geometry=geometry, condition=condition, alpha=sign * alpha):
                            with self.assertRaises(InvalidConfigurationError) as error:
                                calculate(replace(valid, asymmetry_angle_deg=sign * alpha))
                            issue = error.exception.issues[0]
                            self.assertEqual(issue.code, "asymmetry_outside_geometry")
                            self.assertEqual(issue.field, "asymmetry_angle_deg")

    def test_backscattering_bragg_does_not_reject_obtuse_oriented_angles(self):
        # Si111 at theta=80 degrees. Bragg alpha=70 has oriented angles
        # 150 and 10 degrees: it is valid, unlike a Laue cut at alpha=15.
        base = DXASConfig(energy_kev=2.0075506567468886)
        self.assertAlmostEqual(calculate(base).bragg_angle_deg, 80, places=10)
        for condition in ("upper", "lower"):
            for sign in (-1, 1):
                self.assertGreater(calculate(replace(base, condition=condition,
                                                    asymmetry_angle_deg=sign * 70)).detector_beam_width_mm, 0)
                self.assertGreater(calculate(replace(base, geometry="laue", condition=condition,
                                                    asymmetry_angle_deg=sign * 5)).detector_beam_width_mm, 0)
                with self.assertRaises(InvalidConfigurationError):
                    calculate(replace(base, geometry="laue", condition=condition, asymmetry_angle_deg=sign * 15))


if __name__ == "__main__":
    unittest.main()
