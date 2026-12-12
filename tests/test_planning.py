"""Synthetic checks for aperture, inverse sampling and energy mapping."""

from dataclasses import replace
import json
import math
import unittest

from dxascalc import DXASConfig, InvalidConfigurationError, calculate
from dxascalc.planning import _solutions, _validate, plan

BRAGG = DXASConfig()
LAUE = DXASConfig(geometry="laue", condition="lower", bending_radius_m=2,
                  crystal_thickness_um=50)


class PlanningTests(unittest.TestCase):
    def run_plan(self, config=BRAGG, **options):
        data = plan(config, calculate(config), options)
        json.dumps(data, allow_nan=False)
        return data

    def test_unentered_equipment_limits_remain_unknown(self):
        p = self.run_plan()
        for key in ("detector_fits", "crystal_fits", "travel_fits",
                    "window_covered", "sample_before_detector", "sample_width_mm",
                    "active_width_mm", "min_sampling_ev_per_pixel"):
            self.assertIsNone(p[key], key)
        self.assertEqual(p["candidates"], [])
        self.assertEqual(p["warnings"], [])
        self.assertEqual(len(p["mapping"]), 201)
        self.assertAlmostEqual(p["mapping"][100]["energy_ev"], 8000)
        self.assertEqual(p["mapping"][100]["pixel"], 0)
        self.assertAlmostEqual(p["full_min_ev"], p["captured_min_ev"])
        self.assertAlmostEqual(p["full_max_ev"], p["captured_max_ev"])

    def test_edges_match_independent_numerical_intersections(self):
        # Fixtures from the Newton intersection in test_ray_trace_oracle.py.
        # Si(111), 8 keV, alpha -5°, ±0.6 mrad incident. Each pair is
        # (transverse hit in mm, photon energy in eV) at q = 1.5 m.
        fixtures = {
            ("bragg", "upper", 2): ((-4.33360385, 8051.55892930), (4.27800434, 7949.54959160)),
            ("bragg", "upper", -2): ((8.98192365, 7913.06563870), (-9.11922158, 8090.42387078)),
            ("bragg", "lower", 2): ((4.52562149, 8053.45104541), (-4.51157912, 7947.49650101)),
            ("bragg", "lower", -2): ((-2.01240394, 7984.69295900), (2.01591928, 8015.35687813)),
            ("laue", "upper", 2): ((1.30551167, 8030.38049787), (-1.30616925, 7969.85298458)),
            ("laue", "upper", -2): ((-0.88287032, 8007.38531573), (0.88308891, 7992.63030008)),
            ("laue", "lower", 2): ((1.29175375, 7969.33292967), (-1.29124756, 8030.90508905)),
            ("laue", "lower", -2): ((-0.99749705, 7993.15258569), (0.99695983, 8006.86297615)),
        }
        for (g, branch, radius), edges in fixtures.items():
            with self.subTest(geometry=g, branch=branch, radius=radius):
                p = self.run_plan(DXASConfig(geometry=g, condition=branch,
                                             bending_radius_m=radius, asymmetry_angle_deg=-5))
                self.assertTrue(p["trace_valid"])
                self.assertTrue(p["monotonic"])
                for index, (x, e) in zip((0, -1), sorted(edges)):
                    point = p["mapping"][index]
                    self.assertAlmostEqual(point["position_mm"], x, places=7)
                    self.assertAlmostEqual(point["energy_ev"], e, places=7)

    def test_nominal_sampling_solution_fails_centered_hardware_check(self):
        p = self.run_plan(target_ev_per_pixel=.5, detector_pixels=256, q_max_m=1.8)
        self.assertEqual(len(p["candidates"]), 1)
        self.assertTrue(p["detector_fits"])
        self.assertTrue(p["travel_fits"])
        self.assertAlmostEqual(p["active_width_mm"], 14.08)
        self.assertAlmostEqual(p["min_sampling_ev_per_pixel"], calculate(BRAGG).bent_energy_span_ev / 256)
        candidate = p["candidates"][0]
        self.assertAlmostEqual(candidate["q_m"], 1.814894436)
        self.assertAlmostEqual(candidate["beam_width_mm"], 14.193009, places=5)
        self.assertAlmostEqual(candidate["required_width_mm"], 14.2402912, places=5)
        self.assertFalse(candidate["detector_fits"])
        self.assertFalse(candidate["travel_fits"])
        self.assertIsNone(candidate["before_focus"])
        direct = self.run_plan(replace(BRAGG, detector_distance_m=candidate["q_m"]),
                               active_width_mm=14.08)
        self.assertAlmostEqual(candidate["captured_min_ev"], direct["captured_min_ev"])
        self.assertAlmostEqual(candidate["captured_max_ev"], direct["captured_max_ev"])

    def test_solutions_straddle_real_focus_and_expose_sample_conflict(self):
        p = self.run_plan(LAUE, target_ev_per_pixel=3, sample_distance_m=.4, q_min_m=.2)
        first, second = p["candidates"]
        for item in (first, second):
            r = calculate(replace(LAUE, detector_distance_m=item["q_m"]))
            self.assertAlmostEqual(r.detector_sampling_ev_per_pixel, 3.0)
        self.assertTrue(first["before_focus"])
        self.assertFalse(second["before_focus"])
        self.assertFalse(first["sample_before_detector"])
        self.assertTrue(second["sample_before_detector"])
        self.assertIsNone(first["sample_width_mm"])
        self.assertEqual(second["sample_width_mm"], p["sample_width_mm"])
        self.assertFalse(first["travel_fits"])
        self.assertTrue(second["travel_fits"])
        self.assertIsNone(p["suggested_sampling_ev_per_pixel"])

    def test_coarser_suggestions_reproduce_at_least_one_feasible_placement(self):
        cases = [
            (BRAGG, dict(detector_pixels=256, crystal_length_mm=6, sample_distance_m=.5,
                         window_min_ev=7950, window_max_ev=8050)),
            (BRAGG, dict(q_min_m=1.49, q_max_m=1.51)),
            # The nominal target has only an after-focus root. Relaxing
            # sampling allows a new root before the focus inside travel.
            (LAUE, dict(q_min_m=.2, q_max_m=.45)),
        ]
        for config, options in cases:
            with self.subTest(options=options):
                p = self.run_plan(config, target_ev_per_pixel=.5, **options)
                sampling = p["suggested_sampling_ev_per_pixel"]
                self.assertGreater(sampling, .5)
                updated = self.run_plan(config, target_ev_per_pixel=sampling, **options)
                self.assertIsNone(updated["suggested_sampling_ev_per_pixel"])
                feasible = [c for c in updated["candidates"]
                            if c["travel_fits"] is not False and c["detector_fits"] is not False]
                self.assertTrue(feasible)
                checked = replace(config, detector_distance_m=feasible[0]["q_m"])
                self.assertAlmostEqual(calculate(checked).detector_sampling_ev_per_pixel, sampling)
                check = self.run_plan(checked, **options)
                self.assertTrue(check["mapping"])
                self.assertIsNot(check["crystal_fits"], False)
                self.assertIsNot(check["sample_before_detector"], False)
                self.assertIsNot(check["window_covered"], False)

    def test_suggestion_never_bypasses_conflicting_constraints(self):
        for options in (
            dict(crystal_length_mm=1),
            dict(window_min_ev=7900, window_max_ev=8100),
            dict(sample_distance_m=2),
            dict(sample_distance_m=.00001),
            dict(q_min_m=2),
            dict(active_width_mm=.01),
            dict(q_min_m=.00001, q_max_m=.00002),
        ):
            with self.subTest(options=options):
                limits = {"active_width_mm": 14.08, **options}
                p = self.run_plan(BRAGG, target_ev_per_pixel=.5, **limits)
                self.assertIsNone(p["suggested_sampling_ev_per_pixel"])
        near = self.run_plan(LAUE, target_ev_per_pixel=.5, q_min_m=.53, q_max_m=.54)
        self.assertIsNone(near["suggested_sampling_ev_per_pixel"])

    def test_degenerate_inverse_and_unrepresentable_detector_widths(self):
        r = calculate(BRAGG)
        for focus in (0, BRAGG.detector_distance_m, math.inf):
            degenerate = replace(r, geometric_focus_m=focus)
            self.assertEqual(list(_solutions(BRAGG, degenerate, .5)), [])
        for pitch in (0., 1e308):
            with self.assertRaises(InvalidConfigurationError) as cm:
                _validate({"detector_pixels": 256}, pitch)
            self.assertEqual(cm.exception.issues[0].field, "detector_pixels")

    def test_only_positive_verified_roots(self):
        p = self.run_plan(target_ev_per_pixel=8)
        self.assertEqual(p["candidates"], [])
        self.assertTrue(p["warnings"])
        r = calculate(BRAGG)
        # Nominal dispersion cancellation cannot define an inverse placement.
        cfg = replace(BRAGG, bending_radius_m=r.crystal_footprint_mm / BRAGG.divergence_mrad)
        self.assertLess(calculate(cfg).bent_energy_span_ev, 1e-10)
        self.assertEqual(self.run_plan(cfg, target_ev_per_pixel=1)["candidates"], [])

    def test_window_at_edge_can_miss_high_end(self):
        window = dict(window_min_ev=8302.8, window_max_ev=8422.8)
        at_edge = self.run_plan(replace(BRAGG, energy_kev=8.3328), **window)
        self.assertFalse(at_edge["window_covered"])
        self.assertAlmostEqual(at_edge["full_max_ev"], 8405.98485, places=4)
        center = replace(BRAGG, energy_kev=8.3628)
        self.assertTrue(self.run_plan(center, **window)["window_covered"])
        for aperture in ({"crystal_length_mm": 3}, {"active_width_mm": 4}):
            p = self.run_plan(center, **window, **aperture)
            self.assertFalse(p["window_covered"])
            self.assertGreater(p["captured_min_ev"], p["full_min_ev"])
            self.assertLess(p["captured_max_ev"], p["full_max_ev"])
            self.assertGreater(p["captured_pixels"], 1)

    def test_centered_detector_clips_between_grid_points_and_preserves_sign(self):
        p = self.run_plan(active_width_mm=1.2345)
        reverse = self.run_plan(active_width_mm=1.2345, pixel_direction=-1)
        self.assertFalse(p["detector_fits"])
        self.assertAlmostEqual(p["mapping"][0]["position_mm"], -1.2345 / 2, places=10)
        self.assertAlmostEqual(p["mapping"][-1]["position_mm"], 1.2345 / 2, places=10)
        self.assertAlmostEqual(p["captured_pixels"], 1.2345 / .055, places=9)
        for a, b in zip(p["mapping"], reversed(reverse["mapping"])):
            self.assertEqual(a["pixel"], -b["pixel"])
            self.assertEqual(a["position_mm"], b["position_mm"])
            self.assertEqual(a["energy_ev"], b["energy_ev"])

    def test_downstream_detector_does_not_clip_sample_plane(self):
        full = self.run_plan(sample_distance_m=.5)
        narrow = self.run_plan(sample_distance_m=.5, active_width_mm=.8)
        short = self.run_plan(sample_distance_m=.5, crystal_length_mm=2)
        self.assertFalse(short["crystal_fits"])
        self.assertEqual(full["sample_width_mm"], narrow["sample_width_mm"])
        self.assertGreater(full["sample_width_mm"], short["sample_width_mm"])
        self.assertIsNone(self.run_plan(sample_distance_m=1.5)["sample_width_mm"])

    def test_wide_fan_differs_from_linear_span(self):
        p = self.run_plan(replace(BRAGG, source_distance_m=30))
        self.assertAlmostEqual(p["full_min_ev"], 7046.54894, places=4)
        self.assertAlmostEqual(p["full_max_ev"], 9505.32297, places=4)
        self.assertAlmostEqual(p["span_difference_percent"], 5.55031, places=4)
        self.assertGreater(p["nonlinearity_ev"], 200)
        self.assertTrue(p["warnings"])

    def test_near_focus_and_folded_maps_have_no_calibration(self):
        near = self.run_plan(replace(LAUE, detector_distance_m=.54))
        self.assertTrue(near["near_focus"])
        self.assertLess(near["pixels_across_beam"], .2)
        self.assertEqual(near["mapping"], [])
        self.assertTrue(near["warnings"])
        fold = replace(LAUE, detector_distance_m=calculate(LAUE).geometric_focus_m + 1e-5,
                       pixel_size_um=.001)
        p = self.run_plan(fold, window_min_ev=7999, window_max_ev=8001)
        self.assertTrue(p["trace_valid"])
        self.assertFalse(p["monotonic"])
        self.assertEqual(p["mapping"], [])
        self.assertIsNone(p["captured_min_ev"])
        self.assertIsNone(p["window_covered"])
        self.assertTrue(p["warnings"])

    def test_invalid_or_impossible_intersections_never_emit_partial_maps(self):
        for cfg in (replace(BRAGG, divergence_mrad=100),
                    replace(BRAGG, detector_distance_m=1e-5)):
            p = self.run_plan(cfg, detector_pixels=128, crystal_length_mm=3)
            self.assertFalse(p["trace_valid"])
            self.assertIsNone(p["captured_max_ev"])
            self.assertIsNone(p["detector_fits"])
            self.assertFalse(p["mapping"])
            self.assertTrue(p["warnings"])

    def test_validation_and_extreme_numbers(self):
        failures = (
            ("detector_pixels", {"detector_pixels": 1.25}),
            ("detector_pixels", {"active_width_mm": 12, "detector_pixels": 256}),
            ("active_width_mm", {"active_width_mm": 0}),
            ("detector_pixels", {"detector_pixels": 10**600}),
            ("sample_distance_m", {"sample_distance_m": True}),
            ("crystal_length_mm", {"crystal_length_mm": math.inf}),
            ("window_max_ev", {"window_min_ev": 7000}),
            ("window_max_ev", {"window_min_ev": 7000, "window_max_ev": 6900}),
            ("target_ev_per_pixel", {"target_ev_per_pixel": -1}),
            ("pixel_direction", {"pixel_direction": 0}),
            ("q_max_m", {"q_min_m": 1.5, "q_max_m": 1.4}),
            ("typo", {"typo": None}),
        )
        for field, params in failures:
            with self.subTest(params=params), self.assertRaises(InvalidConfigurationError) as cm:
                self.run_plan(**params)
            self.assertEqual(cm.exception.issues[0].field, field)
        for extreme in (1e-320, 1e300):
            self.run_plan(target_ev_per_pixel=extreme, active_width_mm=extreme, q_min_m=0)


if __name__ == "__main__":
    unittest.main()
