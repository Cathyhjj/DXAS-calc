"""Numerical contracts for the intrinsic crystal-resolution helpers.

The tests in this module deliberately exercise the small, dependency-free
numerical boundary.  The optional XOP executable is platform dependent, so it
must not be required for the normal unit-test suite.
"""

from __future__ import annotations

import importlib.util
import math
import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import dxascalc.reflectivity as reflectivity_module
from dxascalc import DXASConfig, GeometryType, calculate
from dxascalc.reflectivity import (
    ReflectivitySolution,
    combine_resolution_fwhm,
    enrich_with_intrinsic_resolution,
    interpolated_fwhm,
    solve_crystal_reflectivity,
    source_size_resolution_ev_fwhm,
    xop_asymmetry_angle_deg,
)


class InterpolatedFwhmTests(unittest.TestCase):
    def test_interpolates_crossings_on_a_nonuniform_grid(self) -> None:
        # Half maximum is crossed at -2/3 and 1.25.  Using the first and last
        # sampled points above half maximum would instead report 1.5, which is
        # the grid-dependent behavior of the legacy implementation.
        x = (-3.0, -1.0, 0.0, 0.5, 2.0, 5.0)
        y = (0.0, 0.25, 1.0, 0.75, 0.25, 0.0)

        self.assertAlmostEqual(interpolated_fwhm(x, y), 23.0 / 12.0, places=12)

    def test_uses_the_contiguous_lobe_containing_the_global_peak(self) -> None:
        # Bent-crystal curves can contain Pendellosung side lobes.  A distant
        # side lobe above half maximum must not inflate the main peak FWHM.
        x = tuple(float(value) for value in range(-3, 8))
        y = (0.0, 0.25, 0.75, 1.0, 0.75, 0.25, 0.0, 0.3, 0.6, 0.3, 0.0)

        self.assertAlmostEqual(interpolated_fwhm(x, y), 3.0, places=12)

    def test_is_invariant_to_positive_intensity_scaling(self) -> None:
        x = (-2.0, -1.0, 0.0, 1.0, 2.0)
        normalized = (0.0, 0.5, 1.0, 0.5, 0.0)
        scaled = tuple(17.25 * value for value in normalized)

        self.assertAlmostEqual(
            interpolated_fwhm(x, normalized),
            interpolated_fwhm(x, scaled),
            places=12,
        )

    def test_rejects_curves_that_cannot_define_a_finite_fwhm(self) -> None:
        invalid_cases = (
            ((), ()),
            ((0.0, 1.0), (0.0, 1.0)),
            ((0.0, 1.0, 2.0), (0.0, 1.0)),
            ((0.0, 1.0, 1.0), (0.0, 1.0, 0.0)),
            ((0.0, 2.0, 1.0), (0.0, 1.0, 0.0)),
            ((0.0, 1.0, 2.0), (0.0, 0.0, 0.0)),
            ((0.0, 1.0, 2.0), (0.0, -1.0, 0.0)),
            ((0.0, 1.0, math.inf), (0.0, 1.0, 0.0)),
            ((0.0, 1.0, 2.0), (0.0, math.nan, 0.0)),
        )

        for x, y in invalid_cases:
            with self.subTest(x=x, y=y):
                with self.assertRaises(ValueError):
                    interpolated_fwhm(x, y)


class ResolutionCombinationTests(unittest.TestCase):
    def test_combines_independent_fwhm_terms_in_quadrature(self) -> None:
        self.assertAlmostEqual(combine_resolution_fwhm(3.0, 4.0), 5.0)
        self.assertAlmostEqual(
            combine_resolution_fwhm(0.6, 0.8, 0.0),
            1.0,
        )

    def test_empty_and_zero_terms_produce_zero(self) -> None:
        self.assertEqual(combine_resolution_fwhm(), 0.0)
        self.assertEqual(combine_resolution_fwhm(0.0, 0.0), 0.0)

    def test_rejects_negative_or_nonfinite_widths(self) -> None:
        for term in (-1.0, math.nan, math.inf, -math.inf):
            with self.subTest(term=term):
                with self.assertRaises(ValueError):
                    combine_resolution_fwhm(1.0, term)


class XopConventionMappingTests(unittest.TestCase):
    def test_symmetric_cuts_map_to_zero_and_ninety_degrees_on_both_branches(self) -> None:
        for condition in ("upper", "lower"):
            with self.subTest(condition=condition):
                self.assertEqual(xop_asymmetry_angle_deg(GeometryType.BRAGG, 0.0, condition), 0.0)
                self.assertEqual(xop_asymmetry_angle_deg(GeometryType.LAUE, 0.0, condition), 90.0)

    def test_lower_branch_mirrors_the_cut(self) -> None:
        self.assertAlmostEqual(xop_asymmetry_angle_deg(GeometryType.BRAGG, 7.25, "upper"), 7.25)
        self.assertAlmostEqual(xop_asymmetry_angle_deg(GeometryType.BRAGG, 7.25, "lower"), -7.25)
        self.assertAlmostEqual(xop_asymmetry_angle_deg(GeometryType.LAUE, 7.25, "upper"), 97.25)
        self.assertAlmostEqual(xop_asymmetry_angle_deg(GeometryType.LAUE, 7.25, "lower"), 82.75)
        with self.assertRaises(ValueError):
            xop_asymmetry_angle_deg(GeometryType.BRAGG, 7.25, "sideways")

    def test_xop_incident_cosine_matches_the_drawn_crystal_rotation(self) -> None:
        # diff_pat reports |Gamma0| = |sin(theta + alpha_X)| (checked against
        # its diff_pat.par output).  The geometry's incident glancing angle to
        # the surface is the crystal rotation, so both must give the same
        # incident direction cosine; otherwise XOP models the mirrored cut.
        for geometry in ("bragg", "laue"):
            for condition in ("upper", "lower"):
                for alpha in (-9.0, -4.0, 4.0, 9.0):
                    with self.subTest(geometry=geometry, condition=condition, alpha=alpha):
                        config = DXASConfig(geometry=geometry, condition=condition, asymmetry_angle_deg=alpha)
                        result = calculate(config)
                        theta = math.radians(result.bragg_angle_deg)
                        xop_alpha = math.radians(xop_asymmetry_angle_deg(geometry, alpha, condition))
                        self.assertAlmostEqual(
                            abs(math.sin(theta + xop_alpha)),
                            abs(math.sin(math.radians(result.crystal_rotation_deg))),
                            places=12,
                        )


class SourceSizeResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = DXASConfig(
            energy_kev=8.0,
            source_distance_m=1.2,
            source_size_um=1.5,
        )

    def source_ev(self, config: DXASConfig) -> float:
        return source_size_resolution_ev_fwhm(config, calculate(config))

    @staticmethod
    def dispersion_ev(config: DXASConfig, angle_rad: float) -> float:
        theta = math.radians(calculate(config).bragg_angle_deg)
        return config.energy_kev * 1000.0 * angle_rad / math.tan(theta)

    def test_flat_symmetric_crystal_sees_the_source_from_its_image(self) -> None:
        # A flat Bragg crystal images the source at -p, so a pixel q beyond
        # the crystal sees it across source / (p + q), the textbook limit.  A
        # flat symmetric Laue crystal instead brings the fan to a real focus at
        # q = p, so the same pixel sees it across source / |p - q|.
        q = self.config.detector_distance_m
        for geometry, distance in (("bragg", 1.2 + q), ("laue", abs(1.2 - q))):
            config = replace(self.config, geometry=geometry, bending_radius_m=1.0e7)
            expected = self.dispersion_ev(config, 1.5e-6 / distance)
            with self.subTest(geometry=geometry):
                self.assertAlmostEqual(self.source_ev(config), expected, delta=1e-5 * expected)

    def test_detector_on_the_crystal_sees_the_source_over_p(self) -> None:
        # The former source / p term is this limit of the bent-crystal one.
        config = replace(self.config, detector_distance_m=1.0e-7)
        expected = self.dispersion_ev(config, 1.5e-6 / 1.2)
        self.assertAlmostEqual(self.source_ev(config), expected, delta=1e-5 * expected)

    def test_vanishes_where_the_detector_reaches_r_sin_theta(self) -> None:
        # Symmetric Bragg upper: N = sin(theta).  At q = R sin(theta) each
        # pixel takes one energy whichever source point the ray came from.
        theta = math.radians(calculate(self.config).bragg_angle_deg)
        config = replace(
            self.config,
            bending_radius_m=2.0,
            detector_distance_m=2.0 * math.sin(theta),
        )
        self.assertLess(self.source_ev(config), 1e-12)
        self.assertGreater(self.source_ev(replace(config, detector_distance_m=0.3)), 1e-3)

    def test_zero_source_size_is_the_point_source_limit(self) -> None:
        self.assertEqual(self.source_ev(replace(self.config, source_size_um=0.0)), 0.0)

    def test_scales_linearly_with_source_size(self) -> None:
        base = self.source_ev(self.config)
        self.assertAlmostEqual(
            self.source_ev(replace(self.config, source_size_um=3.0)), 2.0 * base, places=12
        )

    def test_finite_inputs_cannot_return_nonfinite_energy_resolution(self) -> None:
        extreme = replace(
            self.config,
            source_size_um=1.0e308,
            source_distance_m=0.01,
        )
        with self.assertRaisesRegex(ValueError, "source-size energy resolution"):
            source_size_resolution_ev_fwhm(extreme, calculate(replace(extreme, source_size_um=1.5)))


class ResolutionEnrichmentTests(unittest.TestCase):
    @staticmethod
    def _deterministic_solver(_config: DXASConfig) -> ReflectivitySolution:
        return ReflectivitySolution(
            energy_offset_ev=(-2.0, -1.0, 0.0, 1.0, 2.0),
            sigma=(0.0, 0.4, 0.8, 0.4, 0.0),
            pi=(0.0, 0.5, 1.0, 0.5, 0.0),
            selected=(0.0, 0.5, 1.0, 0.5, 0.0),
            model="deterministic-test-model",
            warning_messages=(),
        )

    def test_enrichment_derives_crystal_metrics_and_serializable_curve(self) -> None:
        config = DXASConfig(source_size_um=0.0, polarization="pi")
        base = calculate(config)
        result = enrich_with_intrinsic_resolution(
            config,
            base,
            solver=self._deterministic_solver,
        )

        self.assertAlmostEqual(
            result.crystal_intrinsic_resolution_ev_fwhm,
            2.0,
            places=12,
        )
        expected_angular_width_urad = (
            2.0
            / (
                config.energy_kev
                * 1000.0
                / math.tan(math.radians(base.bragg_angle_deg))
            )
            * 1e6
        )
        self.assertAlmostEqual(
            result.crystal_intrinsic_width_urad_fwhm,
            expected_angular_width_urad,
            places=10,
        )
        self.assertEqual(result.source_size_resolution_ev_fwhm, 0.0)
        self.assertEqual(result.reflectivity_peak, 1.0)
        self.assertAlmostEqual(result.reflectivity_integrated, 2.0, places=12)
        self.assertEqual(result.reflectivity_model, "deterministic-test-model")
        self.assertIn("convolution", result.total_resolution_method)
        self.assertGreaterEqual(result.total_resolution_ev_fwhm, 2.0)
        self.assertEqual(
            result.reflectivity_curve,
            {
                "x_axis": "energy_offset_ev",
                "x": [-2.0, -1.0, 0.0, 1.0, 2.0],
                "sigma": [0.0, 0.4, 0.8, 0.4, 0.0],
                "pi": [0.0, 0.5, 1.0, 0.5, 0.0],
                "selected": [0.0, 0.5, 1.0, 0.5, 0.0],
                "display_points": 5,
                "source_points": 5,
            },
        )

    def test_finite_source_broadens_total_but_not_crystal_intrinsic_width(self) -> None:
        point_config = DXASConfig(source_size_um=0.0)
        finite_config = replace(point_config, source_size_um=100.0)
        point = enrich_with_intrinsic_resolution(
            point_config,
            calculate(point_config),
            solver=self._deterministic_solver,
        )
        finite = enrich_with_intrinsic_resolution(
            finite_config,
            calculate(finite_config),
            solver=self._deterministic_solver,
        )

        self.assertEqual(
            point.crystal_intrinsic_resolution_ev_fwhm,
            finite.crystal_intrinsic_resolution_ev_fwhm,
        )
        self.assertGreater(finite.source_size_resolution_ev_fwhm, 0.0)
        self.assertGreater(
            finite.total_resolution_ev_fwhm,
            point.total_resolution_ev_fwhm,
        )

    def test_solver_failure_preserves_geometry_and_reports_unavailable(self) -> None:
        def failing_solver(
            _config: DXASConfig,
        ) -> ReflectivitySolution:
            raise RuntimeError("synthetic solver failure")

        config = DXASConfig()
        base = calculate(config)
        result = enrich_with_intrinsic_resolution(
            config,
            base,
            solver=failing_solver,
        )

        self.assertEqual(result.d_spacing_angstrom, base.d_spacing_angstrom)
        self.assertEqual(result.reflectivity_model, "unavailable")
        self.assertIsNone(result.crystal_intrinsic_resolution_ev_fwhm)
        self.assertIsNone(result.total_resolution_ev_fwhm)
        issue = next(
            warning
            for warning in result.warnings
            if warning.code == "reflectivity_unavailable"
        )
        self.assertIn("synthetic solver failure", issue.message)

    def test_total_convolution_failure_keeps_valid_intrinsic_results(self) -> None:
        # An enormous but finite detector pixel trips the convolution safety
        # cap.  The crystal solution is still valid and must remain available
        # even though a total instrument FWHM cannot be reported.
        config = DXASConfig(pixel_size_um=1.0e8, source_size_um=0.0)
        result = enrich_with_intrinsic_resolution(
            config,
            calculate(config),
            solver=self._deterministic_solver,
        )

        self.assertAlmostEqual(
            result.crystal_intrinsic_resolution_ev_fwhm,
            2.0,
            places=12,
        )
        self.assertIsNotNone(result.reflectivity_curve)
        self.assertEqual(result.reflectivity_peak, 1.0)
        self.assertIsNone(result.total_resolution_ev_fwhm)
        self.assertTrue(
            any(
                warning.code == "resolution_enrichment_failed"
                for warning in result.warnings
            )
        )

    def test_source_width_overflow_keeps_finite_crystal_results(self) -> None:
        config = DXASConfig(source_size_um=1.0e308, source_distance_m=0.01)
        result = enrich_with_intrinsic_resolution(
            config,
            calculate(config),
            solver=self._deterministic_solver,
        )

        self.assertEqual(result.reflectivity_model, "deterministic-test-model")
        self.assertEqual(result.crystal_intrinsic_resolution_ev_fwhm, 2.0)
        self.assertIsNotNone(result.reflectivity_curve)
        self.assertIsNone(result.source_size_resolution_ev_fwhm)
        self.assertIsNone(result.total_resolution_ev_fwhm)
        self.assertTrue(
            any(
                warning.code == "source_size_resolution_unavailable"
                and warning.field == "source_size_um"
                for warning in result.warnings
            )
        )
        json.dumps(result.to_dict(), allow_nan=False)

    def test_nonfinite_unused_polarization_curve_is_not_serialized(self) -> None:
        def invalid_solver(_config: DXASConfig) -> ReflectivitySolution:
            return replace(
                self._deterministic_solver(_config),
                pi=(0.0, 0.5, math.inf, 0.5, 0.0),
            )

        config = DXASConfig(polarization="sigma")
        result = enrich_with_intrinsic_resolution(
            config,
            calculate(config),
            solver=invalid_solver,
        )
        self.assertEqual(result.reflectivity_model, "unavailable")
        self.assertIsNone(result.reflectivity_curve)
        self.assertTrue(
            any(warning.code == "reflectivity_unavailable" for warning in result.warnings)
        )
        json.dumps(result.to_dict(), allow_nan=False)

    def test_laue_result_discloses_unmodeled_borrmann_spatial_term(self) -> None:
        config = DXASConfig(
            geometry=GeometryType.LAUE,
            bending_radius_m=2.0,
            crystal_thickness_um=50.0,
        )
        result = enrich_with_intrinsic_resolution(
            config,
            calculate(config),
            solver=self._deterministic_solver,
        )

        warning = next(
            item
            for item in result.warnings
            if item.code == "laue_borrmann_spatial_broadening_not_modeled"
        )
        self.assertEqual(warning.field, "crystal_thickness_um")
        self.assertIsNotNone(result.crystal_intrinsic_resolution_ev_fwhm)


@unittest.skipUnless(
    os.environ.get("DXASCALC_RUN_XOP_INTEGRATION") == "1",
    "set DXASCALC_RUN_XOP_INTEGRATION=1 to run external XOP regressions",
)
class XopReferenceIntegrationTests(unittest.TestCase):
    """Opt-in regression against independently recorded ``diff_pat`` output."""

    def test_asymmetric_bragg_total_matches_independent_fine_grid_convolution(self) -> None:
        from tests.xop_convolution_reference import direct_fine_grid_total

        for condition in ("upper", "lower"):
            for alpha in (-10.0, 10.0):
                with self.subTest(condition=condition, alpha=alpha):
                    config = DXASConfig(condition=condition, asymmetry_angle_deg=alpha)
                    geometry = calculate(config)
                    actual = enrich_with_intrinsic_resolution(config, geometry)
                    expected, pixel_ev = direct_fine_grid_total(config, geometry)
                    self.assertIn("xop", actual.reflectivity_model.lower())
                    self.assertIsNotNone(actual.total_resolution_ev_fwhm)
                    self.assertAlmostEqual(geometry.detector_sampling_ev_per_pixel, pixel_ev, places=10)
                    self.assertTrue(math.isclose(actual.total_resolution_ev_fwhm, expected, rel_tol=1e-4),
                                    f"Production FWHM {actual.total_resolution_ev_fwhm} != independent {expected}")

    def test_diff_pat_reports_the_incident_and_exit_cosines_the_geometry_draws(self) -> None:
        import re
        import subprocess
        import tempfile

        import xraylib
        from xoppylib.crystals.tools import bragg_calc2
        from xoppylib.xoppy_util import locations

        executable = Path(locations.home_bin()) / "diff_pat"
        for geometry, index in (("bragg", 0), ("laue", 1)):
            for condition in ("upper", "lower"):
                with self.subTest(geometry=geometry, condition=condition):
                    config = DXASConfig(geometry=geometry, condition=condition, asymmetry_angle_deg=8.0)
                    result = calculate(config)
                    theta = math.radians(result.bragg_angle_deg)
                    alpha = math.radians(config.asymmetry_angle_deg)
                    branch = 1.0 if condition == "upper" else -1.0
                    if geometry == "bragg":
                        incident, exit_ = math.sin(theta + branch * alpha), math.sin(theta - branch * alpha)
                    else:
                        incident, exit_ = math.cos(alpha + branch * theta), math.cos(alpha - branch * theta)
                    with tempfile.TemporaryDirectory() as directory:
                        bragg_calc2(descriptor="Si", hh=1, kk=1, ll=1, temper=1.0, emin=7900.0,
                                    emax=8100.0, estep=1.0, ANISO_SEL=0,
                                    fileout=str(Path(directory) / "xcrystal.bra"),
                                    material_constants_library=xraylib, verbose=False)
                        subprocess.run(
                            [str(executable)],
                            input=reflectivity_module._xop_input(
                                geometry_index=index,
                                thickness_um=config.crystal_thickness_um,
                                asymmetry_angle_deg=xop_asymmetry_angle_deg(geometry, 8.0, condition),
                                energy_ev=8000.0,
                                scan_half_width_urad=200.0,
                                radius_m=config.bending_radius_m,
                            ),
                            text=True, cwd=directory, capture_output=True, timeout=30, check=True,
                        )
                        report = (Path(directory) / "diff_pat.par").read_text(errors="replace")
                    gamma0 = float(re.search(r"Gamma0 =.*?=\s*(\S+)", report).group(1))
                    gamma_h = float(re.search(r"GammaH =.*?=\s*(\S+)", report).group(1))
                    self.assertAlmostEqual(abs(gamma0), incident, places=3)
                    self.assertAlmostEqual(abs(gamma_h), exit_, places=3)

    def test_lower_branch_crystal_width_equals_its_mirrored_upper_setup(self) -> None:
        # Bragg lower (alpha, R) is the mirror of upper (-alpha, -R) and Laue
        # lower (alpha, R) of upper (-alpha, R): same footprint, focus and
        # spans, so the crystal response width must match too.
        pairs = (
            ({"condition": "lower", "asymmetry_angle_deg": 10.0, "bending_radius_m": 2.0},
             {"condition": "upper", "asymmetry_angle_deg": -10.0, "bending_radius_m": -2.0}),
            ({"geometry": "laue", "condition": "lower", "asymmetry_angle_deg": 15.0,
              "bending_radius_m": 2.0, "crystal_thickness_um": 300.0},
             {"geometry": "laue", "condition": "upper", "asymmetry_angle_deg": -15.0,
              "bending_radius_m": 2.0, "crystal_thickness_um": 300.0}),
        )
        for lower, upper in pairs:
            with self.subTest(lower=lower):
                reflectivity_module._solve_cached.cache_clear()
                results = []
                for overrides in (lower, upper):
                    config = DXASConfig.from_mapping(overrides)
                    results.append(enrich_with_intrinsic_resolution(config, calculate(config)))
                self.assertIn("xop", results[0].reflectivity_model.lower())
                self.assertAlmostEqual(results[0].crystal_footprint_mm, results[1].crystal_footprint_mm, places=9)
                self.assertTrue(math.isclose(results[0].crystal_intrinsic_resolution_ev_fwhm,
                                             results[1].crystal_intrinsic_resolution_ev_fwhm, rel_tol=1e-9))

    def test_profiles_broader_than_the_initial_scan_still_use_xop(self) -> None:
        # Penetration through 200 um at 30 keV and grazing incidence at
        # alpha=-13.5 deg both clip the initial t/R scan window.
        for overrides in ({"energy_kev": 30.0}, {"asymmetry_angle_deg": -13.5}):
            with self.subTest(**overrides):
                reflectivity_module._solve_cached.cache_clear()
                config = DXASConfig.from_mapping(overrides)
                result = enrich_with_intrinsic_resolution(config, calculate(config))

                self.assertIn("xop", result.reflectivity_model.lower())
                self.assertFalse(
                    any(warning.code == "flat_crystal_reflectivity_fallback" for warning in result.warnings)
                )
                self.assertIsNotNone(result.crystal_intrinsic_resolution_ev_fwhm)
                self.assertIsNotNone(result.total_resolution_ev_fwhm)

    def test_symmetric_laue_width_is_insensitive_to_radius_and_says_so(self) -> None:
        # diff_pat echoes the radius it was given, yet its isotropic
        # Penning-Polder strain gradient for symmetric Laue is ~1e-14 cm^-1, so
        # the width is the same from R = 1e7 m to 0.5 m. A small cut makes the
        # radius matter again, which shows the radius does reach the solver.
        widths = {}
        for alpha in (0.0, 10.0):
            for radius in (1.0e7, 0.5):
                reflectivity_module._solve_cached.cache_clear()
                config = DXASConfig.from_mapping(
                    {"geometry": "laue", "crystal_thickness_um": 200.0,
                     "bending_radius_m": radius, "asymmetry_angle_deg": alpha}
                )
                result = enrich_with_intrinsic_resolution(config, calculate(config))
                self.assertIn("xop", result.reflectivity_model.lower())
                widths[alpha, radius] = result.crystal_intrinsic_resolution_ev_fwhm
                codes = [warning.code for warning in result.warnings]
                self.assertEqual("laue_symmetric_bending_not_modeled" in codes, alpha == 0.0)
        self.assertTrue(math.isclose(widths[0.0, 1.0e7], widths[0.0, 0.5], rel_tol=1e-3))
        self.assertGreater(abs(widths[10.0, 1.0e7] - widths[10.0, 0.5]), 0.5)

    def test_si_reflections_match_xop_diff_pat_v1_8_reference(self) -> None:
        fixture_path = (
            Path(__file__).parent
            / "fixtures"
            / "xop_diff_pat_v1_8_reference.json"
        )
        reference = json.loads(fixture_path.read_text(encoding="utf-8"))
        relative_tolerance = reference["relative_tolerance"]

        for case in reference["cases"]:
            with self.subTest(case=case["id"]):
                config = DXASConfig.from_mapping(case["config"])
                result = enrich_with_intrinsic_resolution(config, calculate(config))

                self.assertIn("xop", result.reflectivity_model.lower())
                for field in (
                    "crystal_intrinsic_width_urad_fwhm",
                    "crystal_intrinsic_resolution_ev_fwhm",
                    "reflectivity_peak",
                ):
                    actual = getattr(result, field)
                    self.assertIsNotNone(actual)
                    self.assertTrue(math.isfinite(actual))
                    self.assertTrue(
                        math.isclose(
                            actual,
                            case[field],
                            rel_tol=relative_tolerance,
                            abs_tol=1e-12,
                        ),
                        f"{case['id']} {field}: {actual!r} != {case[field]!r}",
                    )

                curve = result.reflectivity_curve
                self.assertEqual(curve["x_axis"], "energy_offset_ev")
                lengths = {
                    len(curve[name])
                    for name in ("x", "sigma", "pi", "selected")
                }
                self.assertEqual(len(lengths), 1)
                self.assertEqual(lengths.pop(), 2501)
                self.assertEqual(curve["display_points"], 2501)
                self.assertEqual(curve["source_points"], 10001)
                for sigma, pi, selected in zip(
                    curve["sigma"],
                    curve["pi"],
                    curve["selected"],
                ):
                    self.assertAlmostEqual(selected, (sigma + pi) / 2.0)


@unittest.skipUnless(
    importlib.util.find_spec("xoppylib") is not None
    and importlib.util.find_spec("xraylib") is not None,
    "xoppylib and xraylib are required to exercise the XOP adapter",
)
class XopScanWindowTests(unittest.TestCase):
    """Drive the XOP adapter with a synthetic diff_pat, not the executable."""

    def setUp(self) -> None:
        reflectivity_module._solve_cached.cache_clear()

    def tearDown(self) -> None:
        reflectivity_module._solve_cached.cache_clear()

    def solve_with_synthetic_profile(
        self, fwhm_urad: float, fallback=None, nan_within_urad=None, config=None
    ):
        sigma_urad = fwhm_urad / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        scans = []

        def fake_diff_pat(_args, *, input, cwd, **_kwargs):
            lines = input.splitlines()
            low, high, points = float(lines[8]), float(lines[9]), int(lines[10])
            scans.append((low, high))
            rows = []
            for index in range(points):
                angle = low + (high - low) * index / (points - 1)
                value = math.exp(-0.5 * (angle / sigma_urad) ** 2)
                if nan_within_urad is not None and abs(angle) < nan_within_urad:
                    value = math.nan
                rows.append(f"{angle:.9g} 0 0 0 0 {value:.12g} {value:.12g}")
            (Path(cwd) / "diff_pat.dat").write_text("\n".join(rows) + "\n")
            return mock.Mock(returncode=0, stdout="", stderr="")

        fallback_behavior = (
            {"side_effect": AssertionError("a clipped XOP scan must be widened, not replaced")}
            if fallback is None
            else {"return_value": fallback}
        )
        config = config or DXASConfig()
        angle = calculate(config).bragg_angle_deg
        with TemporaryDirectory() as fake_bin:
            name = "diff_pat.exe" if reflectivity_module.platform.system() == "Windows" else "diff_pat"
            (Path(fake_bin) / name).touch()
            with (
                mock.patch("xoppylib.xoppy_util.locations.home_bin", return_value=fake_bin),
                mock.patch("xoppylib.crystals.tools.bragg_calc2"),
                mock.patch.object(reflectivity_module.subprocess, "run", side_effect=fake_diff_pat),
                mock.patch.object(reflectivity_module, "_solve_with_crystalpy", **fallback_behavior),
            ):
                solution = solve_crystal_reflectivity(config, angle)
        return solution, scans, angle

    def test_clipped_principal_lobe_widens_the_scan_instead_of_falling_back(self) -> None:
        # Broader than the default +/-500 urad scan, as for a thick bent
        # crystal at high energy where penetration adds t*cot(theta)/R.
        solution, scans, angle = self.solve_with_synthetic_profile(2500.0)

        self.assertIn("XOPPY", solution.model)
        self.assertEqual(scans, [(-500.0, 500.0), (-1000.0, 1000.0), (-2000.0, 2000.0)])
        expected_ev = 8000.0 * 2500.0e-6 / math.tan(math.radians(angle))
        self.assertTrue(
            math.isclose(
                interpolated_fwhm(solution.energy_offset_ev, solution.selected),
                expected_ev,
                rel_tol=1e-3,
            )
        )

    def test_profile_inside_the_initial_scan_runs_xop_once(self) -> None:
        solution, scans, _angle = self.solve_with_synthetic_profile(100.0)

        self.assertIn("XOPPY", solution.model)
        self.assertEqual(scans, [(-500.0, 500.0)])

    def test_exhausted_widening_budget_keeps_the_flat_crystal_fallback(self) -> None:
        fallback = ReflectivitySolution(
            energy_offset_ev=(-1.0, 0.0, 1.0),
            sigma=(0.0, 1.0, 0.0),
            pi=(0.0, 1.0, 0.0),
            selected=(0.0, 1.0, 0.0),
            model="crystalpy flat fallback",
        )
        with mock.patch.object(reflectivity_module, "_XOP_WIDENING_BUDGET_SECONDS", 0.0):
            solution, scans, _angle = self.solve_with_synthetic_profile(2500.0, fallback)

        self.assertEqual(solution.model, "crystalpy flat fallback")
        self.assertEqual(scans, [(-500.0, 500.0)])

    def test_symmetric_laue_warns_that_the_width_ignores_the_bending_radius(self) -> None:
        cases = ((0.0, True), (0.3, True), (-0.3, True), (10.0, False))
        for alpha, warned in cases:
            with self.subTest(alpha=alpha):
                reflectivity_module._solve_cached.cache_clear()
                config = DXASConfig.from_mapping(
                    {"geometry": "laue", "asymmetry_angle_deg": alpha, "bending_radius_m": 0.5}
                )
                solution, _scans, _angle = self.solve_with_synthetic_profile(100.0, config=config)
                codes = [code for code, _ in solution.warning_messages]
                self.assertEqual("laue_symmetric_bending_not_modeled" in codes, warned)
        reflectivity_module._solve_cached.cache_clear()
        solution, _scans, _angle = self.solve_with_synthetic_profile(100.0)
        self.assertNotIn(
            "laue_symmetric_bending_not_modeled",
            [code for code, _ in solution.warning_messages],
        )

    def test_diff_pat_timeout_fallback_is_not_cached_and_xop_is_retried(self) -> None:
        # A transient diff_pat timeout (a busy host) must not pin the flat
        # fallback for these inputs: the next request runs XOP again and only
        # that success enters the cache.
        fallback = ReflectivitySolution(
            energy_offset_ev=(-1.0, 0.0, 1.0),
            sigma=(0.0, 1.0, 0.0),
            pi=(0.0, 1.0, 0.0),
            selected=(0.0, 1.0, 0.0),
            model="crystalpy flat fallback",
            warning_messages=(("flat_crystal_reflectivity_fallback", "XOP failed"),),
        )
        runs = []

        def diff_pat(args, *, input, cwd, timeout, **_kwargs):
            runs.append(timeout)
            if len(runs) == 1:
                raise reflectivity_module.subprocess.TimeoutExpired(args, timeout)
            lines = input.splitlines()
            low, high, points = float(lines[8]), float(lines[9]), int(lines[10])
            rows = []
            for index in range(points):
                angle = low + (high - low) * index / (points - 1)
                value = math.exp(-0.5 * (angle / 40.0) ** 2)
                rows.append(f"{angle:.9g} 0 0 0 0 {value:.12g} {value:.12g}")
            (Path(cwd) / "diff_pat.dat").write_text("\n".join(rows) + "\n")
            return mock.Mock(returncode=0, stdout="", stderr="")

        config = DXASConfig()
        angle = calculate(config).bragg_angle_deg
        with TemporaryDirectory() as fake_bin:
            name = "diff_pat.exe" if reflectivity_module.platform.system() == "Windows" else "diff_pat"
            (Path(fake_bin) / name).touch()
            with (
                mock.patch("xoppylib.xoppy_util.locations.home_bin", return_value=fake_bin),
                mock.patch("xoppylib.crystals.tools.bragg_calc2"),
                mock.patch.object(reflectivity_module.subprocess, "run", side_effect=diff_pat),
                mock.patch.object(
                    reflectivity_module, "_solve_with_crystalpy", return_value=fallback
                ) as secondary,
            ):
                first = solve_crystal_reflectivity(config, angle)
                cached_after_fallback = reflectivity_module._solve_cached.cache_info().currsize
                second = solve_crystal_reflectivity(config, angle)
                third = solve_crystal_reflectivity(config, angle)

        self.assertEqual(first.model, "crystalpy flat fallback")
        self.assertEqual(cached_after_fallback, 0)
        self.assertIn("XOPPY", second.model)
        self.assertIs(third, second)
        self.assertEqual(len(runs), 2)
        self.assertEqual(secondary.call_count, 1)
        self.assertEqual(reflectivity_module._solve_cached.cache_info().currsize, 1)


    def test_non_finite_rows_fail_the_xop_run_instead_of_being_skipped(self) -> None:
        # diff_pat writes NaN rows for some thick, nearly flat asymmetric
        # Bragg cuts. Skipping them joins the profile across the gap and
        # reports a far narrower lobe, so the run must count as failed.
        fallback = ReflectivitySolution(
            energy_offset_ev=(-1.0, 0.0, 1.0),
            sigma=(0.0, 1.0, 0.0),
            pi=(0.0, 1.0, 0.0),
            selected=(0.0, 1.0, 0.0),
            model="crystalpy flat fallback",
        )
        solution, scans, _angle = self.solve_with_synthetic_profile(
            100.0, fallback, nan_within_urad=20.0
        )

        self.assertEqual(solution.model, "crystalpy flat fallback")
        self.assertEqual(len(scans), 1)


@unittest.skipUnless(
    importlib.util.find_spec("crystalpy") is not None,
    "crystalpy is required to exercise the flat-crystal fallback",
)
@unittest.skipUnless(
    importlib.util.find_spec("xraylib") is not None,
    "xraylib supplies the lattice constants the reflectivity solver uses",
)
class LatticeConstantTests(unittest.TestCase):
    def test_geometry_and_reflectivity_use_the_same_crystal(self) -> None:
        # The Bragg angle, footprint and focus come from the calculator's own
        # lattice constants; the XOP/crystalpy profile comes from xraylib's.
        # Ge was 5.65 A against xraylib's 5.65735 A, a 0.13 % d-spacing gap
        # that moved Ge Bragg angles by 0.007-0.04 degrees (10-26 eV, 8-20 keV).
        import xraylib

        from dxascalc.calculator import _LATTICE_CONSTANT_ANGSTROM
        from dxascalc.models import Material

        ge = xraylib.Crystal_GetCrystal("Ge")["a"]
        self.assertAlmostEqual(_LATTICE_CONSTANT_ANGSTROM[Material.GE], ge, delta=1e-5)
        # Si keeps 5.431 A, within 0.0004 A of xraylib's 5.4307 A and of the
        # CODATA 2018 value 5.431020511 A; that gap moves Si(111) at 8 keV by
        # under 0.001 degrees.
        si = xraylib.Crystal_GetCrystal("Si")["a"]
        self.assertAlmostEqual(_LATTICE_CONSTANT_ANGSTROM[Material.SI], si, delta=4e-4)


class CrystalpyFallbackTests(unittest.TestCase):
    def test_overflowing_fallback_curve_is_rejected_not_zeroed(self) -> None:
        points = 101
        deviations = [(index - 50) * 1.0e-6 for index in range(points)]
        intensity = [math.exp(-0.5 * (value / 10.0e-6) ** 2) for value in deviations]
        intensity[45:56] = [math.nan] * 11
        fake = mock.Mock(return_value=({"intensityS": intensity, "intensityP": intensity}, None, deviations))
        with mock.patch("crystalpy.util.calc_xcrystal.calc_xcrystal_angular_scan", fake):
            with self.assertRaises(reflectivity_module.ReflectivityUnavailableError):
                reflectivity_module._solve_with_crystalpy(
                    material="Si", h=1, k=1, l=1, energy_ev=8000.0, geometry="bragg",
                    asymmetry_angle_deg=-10.0, condition="upper", thickness_um=1000.0,
                    radius_m=1.0e4, polarization="sigma", bragg_angle_deg=14.3,
                    primary_error=reflectivity_module.ReflectivityUnavailableError("XOP failed"),
                )
        fake.assert_called_once()


    def test_above_half_lobe_count_counts_separate_runs(self) -> None:
        self.assertEqual(reflectivity_module._above_half_lobe_count((0.0, 1.0, 0.0)), 1)
        self.assertEqual(
            reflectivity_module._above_half_lobe_count((0.6, 0.1, 1.0, 0.2, 0.7, 0.7, 0.0)), 3
        )
        self.assertEqual(reflectivity_module._above_half_lobe_count((0.0, 0.0)), 0)


@unittest.skipUnless(
    importlib.util.find_spec("crystalpy") is not None,
    "crystalpy is required to exercise the flat-crystal fallback",
)
class LaueFallbackWidthTests(unittest.TestCase):
    def test_flat_laue_fallback_reports_the_fringe_envelope_not_one_fringe(self) -> None:
        # Si(111), 8 keV, symmetric Laue, 50 um: the flat curve splits into five
        # above-half Pendellösung lobes, and the lobe at the global maximum is
        # 0.167 eV wide.  A 13-thickness Hann average over +-1.2 Pendellösung
        # lengths (18.3 um) on a 4001-point scan gives 1.017 eV, close to the
        # 1.08 eV Darwin width 2*|chi_h|/sin(2 theta) * E/tan(theta).  XOP's
        # Penning-Polder model gives 1.43 eV for this crystal at R = 1e7 m.
        result = calculate(
            DXASConfig(geometry="laue", crystal_thickness_um=50.0, bending_radius_m=1.0e7)
        )
        solution = reflectivity_module._solve_with_crystalpy(
            material="Si", h=1, k=1, l=1, energy_ev=8000.0, geometry="laue",
            asymmetry_angle_deg=0.0, condition="upper", thickness_um=50.0,
            radius_m=1.0e7, polarization="sigma", bragg_angle_deg=result.bragg_angle_deg,
            primary_error=reflectivity_module.ReflectivityUnavailableError("XOP failed"),
        )
        width = interpolated_fwhm(solution.energy_offset_ev, solution.selected)
        self.assertAlmostEqual(width, 1.02, delta=0.05)
        self.assertEqual(reflectivity_module._above_half_lobe_count(solution.selected), 1)
        self.assertIn("Pendellösung-averaged", solution.model)
        self.assertIn(
            "laue_pendellosung_averaged", [code for code, _ in solution.warning_messages]
        )

    def test_thin_single_lobe_laue_fallback_is_not_averaged(self) -> None:
        result = calculate(
            DXASConfig(geometry="laue", crystal_thickness_um=5.0, bending_radius_m=1.0e7)
        )
        solution = reflectivity_module._solve_with_crystalpy(
            material="Si", h=1, k=1, l=1, energy_ev=8000.0, geometry="laue",
            asymmetry_angle_deg=0.0, condition="upper", thickness_um=5.0,
            radius_m=1.0e7, polarization="sigma", bragg_angle_deg=result.bragg_angle_deg,
            primary_error=reflectivity_module.ReflectivityUnavailableError("XOP failed"),
        )
        self.assertNotIn("averaged", solution.model)
        self.assertAlmostEqual(
            interpolated_fwhm(solution.energy_offset_ev, solution.selected), 1.70, delta=0.05
        )


class EnumSpellingTests(unittest.TestCase):
    def test_mixed_case_enums_reach_the_source_term_and_solver(self) -> None:
        # calculate() accepts "Upper" and " LAUE " case-insensitively, so the
        # source-size term and the solver must read them the same way; the
        # source term used to raise "'Upper' is not a valid Condition".
        for geometry in ("bragg", "laue"):
            canonical = DXASConfig(geometry=geometry, condition="upper")
            expected = source_size_resolution_ev_fwhm(canonical, calculate(canonical))
            spelled = DXASConfig(geometry=f" {geometry.upper()} ", condition="Upper")
            result = calculate(spelled)
            self.assertAlmostEqual(
                source_size_resolution_ev_fwhm(spelled, result), expected, places=12
            )

        captured = {}

        def fake_solve(**arguments):
            captured.update(arguments)
            raise reflectivity_module._ReflectivityBusyError("stop")

        config = DXASConfig(material="si", geometry="Laue", condition="LOWER", polarization="Sigma")
        with mock.patch.object(reflectivity_module, "_solve_cached", side_effect=fake_solve):
            with self.assertRaises(reflectivity_module._ReflectivityBusyError):
                solve_crystal_reflectivity(config, 14.3)
        self.assertEqual(
            (captured["material"], captured["geometry"], captured["condition"], captured["polarization"]),
            ("Si", "laue", "lower", "sigma"),
        )


class ReflectivityResourceBoundTests(unittest.TestCase):
    def test_full_resolution_solution_cache_has_a_bounded_memory_footprint(self) -> None:
        self.assertEqual(reflectivity_module._solve_cached.cache_info().maxsize, 32)

    def test_fft_convolution_preserves_the_legacy_same_correlation(self) -> None:
        with mock.patch.object(
            reflectivity_module.np.fft,
            "rfft",
            wraps=reflectivity_module.np.fft.rfft,
        ) as rfft:
            actual = reflectivity_module._convolve_same(
                (1.0, 2.0, 3.0, 4.0),
                (0.2, 0.3, 0.5),
            )

        expected = (1.3, 2.3, 3.3, 1.8)
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=12)
        self.assertEqual(rfft.call_count, 2)

    def test_busy_enrichment_fails_fast_and_permits_are_released(self) -> None:
        semaphore = reflectivity_module._ENRICHMENT_CONCURRENCY
        original_timeout = reflectivity_module._ENRICHMENT_ACQUIRE_TIMEOUT_SECONDS
        self.assertTrue(semaphore.acquire(timeout=0.0))
        self.assertTrue(semaphore.acquire(timeout=0.0))
        reflectivity_module._ENRICHMENT_ACQUIRE_TIMEOUT_SECONDS = 0.01
        try:
            config = DXASConfig()
            busy = enrich_with_intrinsic_resolution(config, calculate(config))
        finally:
            reflectivity_module._ENRICHMENT_ACQUIRE_TIMEOUT_SECONDS = original_timeout
            semaphore.release()
            semaphore.release()

        self.assertTrue(
            any(warning.code == "resolution_enrichment_busy" for warning in busy.warnings)
        )

        def failing_solver(_config: DXASConfig) -> ReflectivitySolution:
            raise RuntimeError("expected failure")

        for _ in range(3):
            failed = enrich_with_intrinsic_resolution(
                config,
                calculate(config),
                solver=failing_solver,
            )
            self.assertTrue(
                any(warning.code == "reflectivity_unavailable" for warning in failed.warnings)
            )
            self.assertFalse(
                any(warning.code == "resolution_enrichment_busy" for warning in failed.warnings)
            )


class ReflectivityCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        reflectivity_module._solve_cached.cache_clear()

    def tearDown(self) -> None:
        reflectivity_module._solve_cached.cache_clear()

    def test_fallback_is_retried_and_replaced_by_cached_xop_success(self) -> None:
        config = DXASConfig()
        angle = calculate(config).bragg_angle_deg
        xop = ReflectivitySolution(
            energy_offset_ev=(-1.0, 0.0, 1.0),
            sigma=(0.0, 1.0, 0.0),
            pi=(0.0, 1.0, 0.0),
            selected=(0.0, 1.0, 0.0),
            model="XOP bent crystal",
        )
        fallback = replace(
            xop,
            model="crystalpy flat fallback",
            warning_messages=(("flat_crystal_reflectivity_fallback", "XOP failed"),),
        )
        with (
            mock.patch.object(
                reflectivity_module,
                "_solve_with_xop",
                side_effect=(TimeoutError("temporary timeout"), xop),
            ) as primary,
            mock.patch.object(
                reflectivity_module,
                "_solve_with_crystalpy",
                return_value=fallback,
            ) as secondary,
        ):
            first = solve_crystal_reflectivity(config, angle)
            self.assertEqual(reflectivity_module._solve_cached.cache_info().currsize, 0)
            second = solve_crystal_reflectivity(config, angle)
            third = solve_crystal_reflectivity(config, angle)

        self.assertEqual(first.model, "crystalpy flat fallback")
        self.assertEqual(first.warning_messages[0][0], "flat_crystal_reflectivity_fallback")
        self.assertEqual(second.model, "XOP bent crystal")
        self.assertFalse(second.warning_messages)
        self.assertIs(third, second)
        self.assertEqual(primary.call_count, 2)
        self.assertEqual(secondary.call_count, 1)
        self.assertEqual(reflectivity_module._solve_cached.cache_info().currsize, 1)

    def test_busy_solver_does_not_start_unbounded_fallback(self) -> None:
        semaphore = reflectivity_module._SOLVER_CONCURRENCY
        self.assertTrue(semaphore.acquire(timeout=0.0))
        self.assertTrue(semaphore.acquire(timeout=0.0))
        try:
            with (
                mock.patch.object(reflectivity_module, "_SOLVER_ACQUIRE_TIMEOUT_SECONDS", 0.01),
                mock.patch.object(reflectivity_module, "_solve_with_xop") as primary,
                mock.patch.object(reflectivity_module, "_solve_with_crystalpy") as secondary,
            ):
                config = DXASConfig()
                with self.assertRaisesRegex(
                    reflectivity_module.ReflectivityUnavailableError,
                    "solver is busy",
                ):
                    solve_crystal_reflectivity(config, calculate(config).bragg_angle_deg)
                primary.assert_not_called()
                secondary.assert_not_called()
        finally:
            semaphore.release()
            semaphore.release()


if __name__ == "__main__":
    unittest.main()
