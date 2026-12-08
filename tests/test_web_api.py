from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional
import unittest
from unittest import mock

import dxascalc.reflectivity as reflectivity_module
from dxascalc.reflectivity import ReflectivitySolution, enrich_with_intrinsic_resolution
from dxascalc.web_api import create_app


class WebApiTests(unittest.TestCase):
    def setUp(self):
        # Keep transport-contract tests independent of the optional, external
        # XOP executable.  A dedicated test below injects deterministic
        # intrinsic-resolution data at this same boundary.
        self.app = create_app(resolution_enricher=lambda _config, result: result)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def assert_strict_json(self, response):
        def reject_constant(value):
            raise AssertionError(f"Non-standard JSON number: {value}")

        body = json.loads(response.get_data(as_text=True), parse_constant=reject_constant)
        json.dumps(body, allow_nan=False)
        return body

    def test_invalid_geometry_cut_is_rejected_before_resolution_solver(self):
        enricher = mock.Mock(side_effect=AssertionError("invalid cuts must not reach the solver"))
        client = create_app(resolution_enricher=enricher).test_client()
        for geometry, alpha in (("bragg", 30), ("bragg", -30), ("laue", 80), ("laue", -80)):
            with self.subTest(geometry=geometry, alpha=alpha):
                response = client.post("/api/calculate", json={"geometry": geometry, "asymmetry_angle_deg": alpha})
                self.assertEqual(response.status_code, 422)
                issue = self.assert_strict_json(response)["issues"][0]
                self.assertEqual(issue["code"], "asymmetry_outside_geometry")
                self.assertEqual(issue["field"], "asymmetry_angle_deg")
        enricher.assert_not_called()

    def test_calculate_serializes_injected_intrinsic_resolution(self):
        captured = []

        def deterministic_enricher(config, result):
            captured.append((config, result))
            curve = {
                "x_axis": "energy_offset_ev",
                "x": [-2.0, 0.0, 2.0],
                "sigma": [0.0, 0.8, 0.0],
                "pi": [0.0, 0.6, 0.0],
                "selected": [0.0, 0.6, 0.0],
            }
            return replace(
                result,
                source_size_resolution_ev_fwhm=0.2,
                crystal_intrinsic_resolution_ev_fwhm=1.1,
                crystal_intrinsic_width_urad_fwhm=34.0,
                total_resolution_ev_fwhm=1.35,
                total_resolution_method="numerical_convolution",
                reflectivity_curve=curve,
                reflectivity_peak=0.6,
                reflectivity_integrated=1.2,
                reflectivity_model="test-fixture",
            )

        app = create_app(resolution_enricher=deterministic_enricher)
        app.config.update(TESTING=True)
        response = app.test_client().post(
            "/api/calculate",
            json={
                "geometry": "laue",
                "material": "Si",
                "h": 3,
                "k": 1,
                "l": 1,
                "source_size_um": 2.0,
                "crystal_thickness_um": 50.0,
                "polarization": "pi",
            },
        )

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        result = response.get_json()["result"]
        self.assertEqual(len(captured), 1)
        config, base_result = captured[0]
        self.assertEqual(config.geometry.value, "laue")
        self.assertEqual((config.h, config.k, config.l), (3, 1, 1))
        self.assertEqual(config.source_size_um, 2.0)
        self.assertEqual(config.crystal_thickness_um, 50.0)
        self.assertEqual(config.polarization.value, "pi")
        self.assertIsNone(base_result.crystal_intrinsic_resolution_ev_fwhm)

        self.assertEqual(result["source_size_resolution_ev_fwhm"], 0.2)
        self.assertEqual(result["crystal_intrinsic_resolution_ev_fwhm"], 1.1)
        self.assertEqual(result["crystal_intrinsic_width_urad_fwhm"], 34.0)
        self.assertEqual(result["total_resolution_ev_fwhm"], 1.35)
        self.assertEqual(result["total_resolution_method"], "numerical_convolution")
        self.assertEqual(result["reflectivity_peak"], 0.6)
        self.assertEqual(result["reflectivity_integrated"], 1.2)
        self.assertEqual(result["reflectivity_model"], "test-fixture")
        self.assertEqual(
            result["reflectivity_curve"],
            {
                "x_axis": "energy_offset_ev",
                "x": [-2.0, 0.0, 2.0],
                "sigma": [0.0, 0.8, 0.0],
                "pi": [0.0, 0.6, 0.0],
                "selected": [0.0, 0.6, 0.0],
            },
        )

    def test_enrichment_response_states_are_strict_json(self):
        solution = ReflectivitySolution(
            energy_offset_ev=(-2.0, -1.0, 0.0, 1.0, 2.0),
            sigma=(0.0, 0.5, 1.0, 0.5, 0.0),
            pi=(0.0, 0.5, 1.0, 0.5, 0.0),
            selected=(0.0, 0.5, 1.0, 0.5, 0.0),
            model="XOP test solution",
        )
        fallback = replace(
            solution,
            model="crystalpy flat fallback",
            warning_messages=(("flat_crystal_reflectivity_fallback", "XOP failed"),),
        )

        def solver(config):
            polarization = getattr(config.polarization, "value", config.polarization)
            return fallback if polarization == "pi" else solution

        app = create_app(
            resolution_enricher=lambda config, result: enrich_with_intrinsic_resolution(
                config, result, solver=solver
            )
        )
        app.config.update(TESTING=True)
        client = app.test_client()
        cases = (
            ("success", {"source_size_um": 0.0}, "XOP test solution", None),
            (
                "partial",
                {"source_size_um": 0.0, "pixel_size_um": 1.0e8},
                "XOP test solution",
                "resolution_enrichment_failed",
            ),
            (
                "fallback",
                {"source_size_um": 0.0, "polarization": "pi"},
                "crystalpy flat fallback",
                "flat_crystal_reflectivity_fallback",
            ),
            (
                "extreme",
                {"source_size_um": 1.0e308, "source_distance_m": 0.01},
                "XOP test solution",
                "source_size_resolution_unavailable",
            ),
        )
        for name, payload, model, warning_code in cases:
            with self.subTest(name=name):
                response = client.post("/api/calculate", json=payload)
                self.assertEqual(response.status_code, 200)
                result = self.assert_strict_json(response)["result"]
                self.assertEqual(result["reflectivity_model"], model)
                if warning_code is not None:
                    self.assertIn(
                        warning_code,
                        {warning["code"] for warning in result["warnings"]},
                    )
                if name == "extreme":
                    self.assertIsNone(result["source_size_resolution_ev_fwhm"])
                    self.assertIsNotNone(result["crystal_intrinsic_resolution_ev_fwhm"])
                if name == "partial":
                    self.assertIsNone(result["total_resolution_ev_fwhm"])

        class BusyGate:
            def acquire(self, *, timeout):
                return False

        with mock.patch.object(reflectivity_module, "_ENRICHMENT_CONCURRENCY", BusyGate()):
            busy = client.post("/api/calculate", json={})
        self.assertEqual(busy.status_code, 200)
        result = self.assert_strict_json(busy)["result"]
        self.assertEqual(result["reflectivity_model"], "unavailable")
        self.assertIn(
            "resolution_enrichment_busy",
            {warning["code"] for warning in result["warnings"]},
        )

    def test_nonfinite_enricher_result_returns_fielded_strict_json_error(self):
        def nonfinite_enricher(_config, result):
            return replace(result, source_size_resolution_ev_fwhm=math.inf)

        app = create_app(resolution_enricher=nonfinite_enricher)
        app.config.update(TESTING=True)
        response = app.test_client().post("/api/calculate", json={})

        self.assertEqual(response.status_code, 503)
        body = self.assert_strict_json(response)
        self.assertEqual(body["error"], "calculation_unavailable")
        self.assertEqual(body["issues"][0]["code"], "nonfinite_result")
        self.assertEqual(body["issues"][0]["field"], "source_size_resolution_ev_fwhm")

    def assert_invalid_configuration(
        self,
        response,
        *,
        code: Optional[str] = None,
        field: Optional[str] = None,
    ):
        self.assertEqual(response.status_code, 422, response.get_data(as_text=True))
        body = response.get_json()
        self.assertEqual(body["error"], "invalid_configuration")
        self.assertTrue(body["issues"])
        self.assertTrue(
            all(
                {"level", "code", "message", "field"} <= issue.keys()
                for issue in body["issues"]
            )
        )
        if code is not None:
            matching = [issue for issue in body["issues"] if issue["code"] == code]
            self.assertTrue(
                matching,
                f"missing issue code {code!r}; got {body['issues']!r}",
            )
            if field is not None:
                self.assertEqual(matching[0]["field"], field)
        return body

    def test_health_endpoint(self):
        response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_absorption_edge_catalog_uses_xraylib_kev_values(self):
        response = self.client.get("/api/absorption-edges")

        self.assertEqual(response.status_code, 200)
        elements = response.get_json()["elements"]
        self.assertEqual(len(elements), 100)
        self.assertEqual(
            [element["atomic_number"] for element in elements], list(range(1, 101))
        )
        manganese = elements[24]
        self.assertEqual(manganese["symbol"], "Mn")
        self.assertEqual(manganese["atomic_number"], 25)
        self.assertEqual(manganese["edges_kev"]["K"], 6.539)
        self.assertEqual(set(manganese["edges_kev"]), {"K", "L1", "L2", "L3"})

    def test_absorption_edge_catalog_omits_unavailable_shells(self):
        response = self.client.get("/api/absorption-edges")

        self.assertEqual(response.status_code, 200)
        elements = response.get_json()["elements"]
        self.assertEqual(elements[0]["symbol"], "H")
        self.assertEqual(set(elements[0]["edges_kev"]), {"K"})
        self.assertEqual(set(elements[2]["edges_kev"]), {"K", "L1"})

    def test_presets_include_legacy_safe_bragg_and_laue(self):
        response = self.client.get("/api/presets")

        self.assertEqual(response.status_code, 200)
        presets = response.get_json()["presets"]
        by_id = {preset["id"]: preset for preset in presets}

        legacy = by_id["bragg-si111-legacy-safe"]["config"]
        self.assertEqual(
            legacy,
            {
                "geometry": "bragg",
                "material": "Si",
                "h": 1,
                "k": 1,
                "l": 1,
                "energy_kev": 8.0,
                "source_distance_m": 1.2,
                "divergence_mrad": 1.2,
                "bending_radius_m": -2.0,
                "asymmetry_angle_deg": 0.0,
                "condition": "upper",
                "detector_distance_m": 1.5,
                "pixel_size_um": 55.0,
                "source_size_um": 1.5,
                "crystal_thickness_um": 200.0,
                "polarization": "unpolarized",
            },
        )
        self.assertTrue(
            any(preset["config"]["geometry"] == "laue" for preset in presets)
        )
        laue = by_id["laue-si111-example"]["config"]
        self.assertEqual(laue["crystal_thickness_um"], 50.0)
        self.assertEqual(laue["source_size_um"], 1.5)
        self.assertEqual(laue["polarization"], "unpolarized")

    def test_presets_include_allowed_si220_and_si311_in_both_geometries(self):
        response = self.client.get("/api/presets")

        self.assertEqual(response.status_code, 200)
        presets = response.get_json()["presets"]
        by_id = {preset["id"]: preset for preset in presets}

        expected = {
            "bragg-si220-example": (
                "bragg",
                (2, 2, 0),
                -2.0,
                "upper",
                200.0,
            ),
            "bragg-si311-example": (
                "bragg",
                (3, 1, 1),
                -2.0,
                "upper",
                200.0,
            ),
            "laue-si220-example": ("laue", (2, 2, 0), 2.0, "lower", 50.0),
            "laue-si311-example": ("laue", (3, 1, 1), 2.0, "lower", 50.0),
        }
        self.assertEqual(len(presets), len(by_id), "preset ids must be unique")
        self.assertTrue(expected.keys() <= by_id.keys())

        for preset_id, (
            geometry,
            hkl,
            radius,
            condition,
            thickness,
        ) in expected.items():
            with self.subTest(preset_id=preset_id):
                config = by_id[preset_id]["config"]
                self.assertEqual(config["geometry"], geometry)
                self.assertEqual(
                    (config["h"], config["k"], config["l"]),
                    hkl,
                )
                self.assertEqual(config["energy_kev"], 8.0)
                self.assertEqual(config["bending_radius_m"], radius)
                self.assertEqual(config["condition"], condition)
                self.assertEqual(config["source_size_um"], 1.5)
                self.assertEqual(config["crystal_thickness_um"], thickness)
                self.assertEqual(config["polarization"], "unpolarized")

                calculation = self.client.post("/api/calculate", json=config)
                self.assertEqual(
                    calculation.status_code,
                    200,
                    calculation.get_data(as_text=True),
                )
                result = calculation.get_json()["result"]
                self.assertGreater(result["bragg_angle_deg"], 0.0)
                self.assertLess(result["bragg_angle_deg"], 90.0)

    def test_empty_json_uses_default_calculation(self):
        response = self.client.post("/api/calculate", json={})

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(set(body), {"result"})
        self.assertGreater(body["result"]["d_spacing_angstrom"], 0)
        self.assertGreater(body["result"]["bragg_angle_deg"], 0)
        self.assertIsInstance(body["result"]["warnings"], list)
        self.assertIsInstance(body["result"]["assumptions"], list)

    def test_invalid_configuration_returns_structured_issues(self):
        response = self.client.post("/api/calculate", json={"energy_kev": -1})

        self.assert_invalid_configuration(
            response,
            code="invalid_energy",
            field="energy_kev",
        )

    def test_forbidden_reflection_returns_structured_issue(self):
        response = self.client.post(
            "/api/calculate",
            json={"material": "Si", "h": 2, "k": 2, "l": 2},
        )

        self.assert_invalid_configuration(
            response,
            code="forbidden_reflection",
            field="hkl",
        )

    def test_divergence_outside_nonperiodic_domain_is_rejected(self):
        response = self.client.post(
            "/api/calculate",
            json={"divergence_mrad": 7000},
        )

        self.assert_invalid_configuration(
            response,
            code="invalid_divergence",
            field="divergence_mrad",
        )

    def test_intrinsic_resolution_inputs_are_validated_at_the_api_boundary(self):
        cases = (
            (
                {"source_size_um": -0.01},
                "invalid_source_size",
                "source_size_um",
            ),
            (
                {"source_size_um": float("inf")},
                "invalid_source_size",
                "source_size_um",
            ),
            (
                {"crystal_thickness_um": 0.0},
                "invalid_crystal_thickness",
                "crystal_thickness_um",
            ),
            (
                {"crystal_thickness_um": float("nan")},
                "invalid_crystal_thickness",
                "crystal_thickness_um",
            ),
            (
                {"polarization": "circular"},
                "invalid_polarization",
                "polarization",
            ),
        )

        for payload, code, field in cases:
            with self.subTest(payload=payload):
                response = self.client.post("/api/calculate", json=payload)
                self.assert_invalid_configuration(
                    response,
                    code=code,
                    field=field,
                )

        point_source = self.client.post(
            "/api/calculate",
            json={"source_size_um": 0.0},
        )
        self.assertEqual(
            point_source.status_code,
            200,
            point_source.get_data(as_text=True),
        )

    def test_malformed_json_is_a_400_not_a_server_error(self):
        response = self.client.post(
            "/api/calculate",
            data='{"energy_kev":',
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body["error"], "invalid_json")
        self.assertIsInstance(body["message"], str)

    def test_deeply_nested_json_is_a_400_not_a_server_error(self):
        # Python's JSON decoder raises RecursionError, not ValueError, for
        # deep nesting, so Werkzeug does not convert it to a BadRequest.
        depth = 100_000
        for body_text in ("[" * depth + "]" * depth, '{"a":' * depth + "1" + "}" * depth):
            with self.subTest(kind=body_text[0]):
                response = self.client.post(
                    "/api/calculate",
                    data=body_text,
                    content_type="application/json",
                )

                self.assertEqual(response.status_code, 400)
                body = self.assert_strict_json(response)
                self.assertEqual(body["error"], "invalid_json")
                self.assertIsInstance(body["message"], str)

    def test_non_object_json_payloads_are_structured_422_errors(self):
        for payload in ([], "not an object", 17):
            with self.subTest(payload=payload):
                response = self.client.post("/api/calculate", json=payload)
                self.assert_invalid_configuration(
                    response,
                    code="invalid_payload_type",
                    field=None,
                )

    def test_unknown_config_key_is_a_structured_422_error(self):
        response = self.client.post(
            "/api/calculate",
            json={"unexpected_key": 123},
        )

        self.assert_invalid_configuration(
            response,
            code="unknown_field",
            field="unexpected_key",
        )
        self.assertIn("unexpected_key", response.get_json()["issues"][0]["message"])

    def test_numeric_strings_are_coerced_and_calculated(self):
        response = self.client.post(
            "/api/calculate",
            json={
                "geometry": "LAUE",
                "material": "ge",
                "h": "2",
                "k": "2",
                "l": "0",
                "energy_kev": "12.5",
                "source_distance_m": "8.75",
                "divergence_mrad": "1.35",
                "bending_radius_m": "-3.4",
                "asymmetry_angle_deg": "7.25",
                "condition": "LOWER",
                "detector_distance_m": "0.45",
                "pixel_size_um": "75",
                "source_size_um": "2.5",
                "crystal_thickness_um": "50",
                "polarization": "PI",
            },
        )

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        result = response.get_json()["result"]
        self.assertAlmostEqual(result["d_spacing_angstrom"], 2.0001752742728574)
        self.assertAlmostEqual(result["bragg_angle_deg"], 14.356066901355165)
        self.assertAlmostEqual(result["crystal_rotation_deg"], 97.10606690135516)

    def test_extreme_json_numbers_are_structured_422_errors(self):
        huge_400 = 10**400
        huge_200 = 10**200
        cases = (
            ({"energy_kev": float("nan")}, "invalid_energy", "energy_kev"),
            ({"energy_kev": float("inf")}, "invalid_energy", "energy_kev"),
            ({"energy_kev": float("-inf")}, "invalid_energy", "energy_kev"),
            ({"energy_kev": huge_400}, "invalid_energy", "energy_kev"),
            (
                {"source_distance_m": huge_400},
                "invalid_source_distance",
                "source_distance_m",
            ),
            ({"h": huge_400}, "invalid_hkl", "h"),
            ({"h": huge_200}, "invalid_hkl", "h"),
            ({"h": 1e200}, "invalid_hkl", "h"),
            ({"pixel_size_um": 5e-324}, "invalid_pixel_size", "pixel_size_um"),
        )

        for payload, code, field in cases:
            with self.subTest(code=code, field=field, value=payload[field]):
                response = self.client.post("/api/calculate", json=payload)
                self.assert_invalid_configuration(
                    response,
                    code=code,
                    field=field,
                )

        # Python's JSON decoder accepts an overflowing exponent as infinity;
        # it must still be validated by the calculation boundary, not become a
        # raw OverflowError or a 500 response.
        response = self.client.post(
            "/api/calculate",
            data='{"energy_kev": 1e400}',
            content_type="application/json",
        )
        self.assert_invalid_configuration(
            response,
            code="invalid_energy",
            field="energy_kev",
        )

    def test_non_json_request_is_rejected(self):
        response = self.client.post(
            "/api/calculate",
            data="energy_kev=8",
            content_type="text/plain",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "invalid_json")

    def test_app_does_not_serve_static_files_by_default(self):
        self.assertIsNone(self.app.static_folder)
        self.assertNotIn(
            "static", {rule.endpoint for rule in self.app.url_map.iter_rules()}
        )

    def test_optional_frontend_serves_assets_and_spa_routes(self):
        with TemporaryDirectory() as temporary_directory:
            build_directory = Path(temporary_directory)
            (build_directory / "assets").mkdir()
            (build_directory / "index.html").write_text(
                "<!doctype html><title>DXAS React app</title>",
                encoding="utf-8",
            )
            (build_directory / "assets" / "app.js").write_text(
                "window.DXAS_APP = true;",
                encoding="utf-8",
            )

            app = create_app(str(build_directory))
            app.config.update(TESTING=True)
            client = app.test_client()

            index_response = client.get("/")
            self.assertEqual(index_response.status_code, 200)
            self.assertIn(b"DXAS React app", index_response.data)
            index_response.close()

            asset_response = client.get("/assets/app.js")
            self.assertEqual(asset_response.status_code, 200)
            self.assertEqual(asset_response.data, b"window.DXAS_APP = true;")
            asset_response.close()

            for missing_asset in (
                "/assets/not-built.js",
                "/assets/not-built",
                "/brand/not-built.png",
                "/favicon.ico",
            ):
                with self.subTest(missing_asset=missing_asset):
                    missing_response = client.get(missing_asset)
                    self.assertEqual(missing_response.status_code, 404)
                    self.assertNotIn(b"DXAS React app", missing_response.data)
                    missing_response.close()

            spa_response = client.get("/calculator/setup")
            self.assertEqual(spa_response.status_code, 200)
            self.assertIn(b"DXAS React app", spa_response.data)
            spa_response.close()

    def test_spa_fallback_never_swallows_api_routes(self):
        with TemporaryDirectory() as temporary_directory:
            build_directory = Path(temporary_directory)
            (build_directory / "index.html").write_text(
                "<!doctype html><title>should not be an API response</title>",
                encoding="utf-8",
            )

            app = create_app(str(build_directory))
            app.config.update(TESTING=True)
            client = app.test_client()

            self.assertEqual(client.get("/api/health").status_code, 200)
            unknown_api_response = client.get("/api/not-a-real-endpoint")
            self.assertEqual(unknown_api_response.status_code, 404)
            self.assertNotIn(b"should not be an API response", unknown_api_response.data)


if __name__ == "__main__":
    unittest.main()
