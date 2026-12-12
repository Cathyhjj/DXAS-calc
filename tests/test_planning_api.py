"""HTTP contract for planning and single-point study requests, without XOP."""

from dataclasses import replace
import json
import unittest
from unittest.mock import Mock

from dxascalc import CalculationIssue, DXASConfig
from dxascalc.web_api import create_app


ENDPOINTS = ("/api/plan", "/api/evaluate")


def _enrich(config, result):
    """Distinctive synthetic response and provenance for transport checks."""
    return replace(
        result,
        reflectivity_curve={"x": [-1, 0, 1], "selected": [0, 1, 0]},
        reflectivity_integrated=1.0,
        reflectivity_model="synthetic crystal",
        total_resolution_ev_fwhm=1.75,
        total_resolution_method="synthetic convolution",
        warnings=result.warnings + (
            CalculationIssue("warning", "synthetic_notice", "Test response only."),
        ),
    )


class PlanningApiTests(unittest.TestCase):
    def setUp(self):
        self.enricher = Mock(side_effect=_enrich)
        app = create_app(resolution_enricher=self.enricher)
        app.config.update(TESTING=True)
        self.client = app.test_client()
        self.payload = {
            "config": {"energy_kev": 8.0, "detector_distance_m": 1.5},
            "options": {"detector_pixels": 256, "target_ev_per_pixel": 0.5},
        }

    def body(self, response, status=200):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True)[:500])
        self.assertEqual(response.mimetype, "application/json")
        # The default Python JSON parser accepts NaN and Infinity. Re-encoding
        # the entire parsed response in strict mode also catches 1e999.
        payload = json.loads(response.get_data(as_text=True))
        json.dumps(payload, allow_nan=False)
        return payload

    def test_plan_returns_full_geometry_and_never_calls_enricher(self):
        plan = self.body(self.client.post("/api/plan", json=self.payload))["result"]
        self.assertNotIn("reflectivity_curve", plan)
        self.assertNotIn("total_resolution_ev_fwhm", plan)
        self.assertAlmostEqual(plan["active_width_mm"], 14.08)
        self.assertTrue(plan["detector_fits"])
        self.assertEqual(len(plan["mapping"]), 201)
        self.assertAlmostEqual(plan["mapping"][100]["energy_ev"], 8000)
        candidate, = plan["candidates"]
        self.assertAlmostEqual(candidate["q_m"], 1.814894436)
        self.assertFalse(candidate["detector_fits"])
        self.enricher.assert_not_called()

    def test_evaluate_enriches_once_and_only_returns_compact_results(self):
        plan = self.body(self.client.post("/api/plan", json=self.payload))["result"]
        result = self.body(self.client.post("/api/evaluate", json=self.payload))["result"]
        self.enricher.assert_called_once()
        config, geometry = self.enricher.call_args.args
        self.assertEqual(config, DXASConfig.from_mapping(self.payload["config"]))
        self.assertEqual(result["bent_energy_span_ev"], geometry.bent_energy_span_ev)
        self.assertEqual(result["total_resolution_ev_fwhm"], 1.75)
        self.assertEqual(result["total_resolution_method"], "synthetic convolution")
        self.assertEqual(result["reflectivity_model"], "synthetic crystal")
        self.assertEqual(result["reflectivity_integrated"], 1.0)
        self.assertIn("synthetic_notice", [w["code"] for w in result["warnings"]])
        self.assertNotIn("reflectivity_curve", result)
        self.assertNotIn("mapping", result["plan"])
        plan.pop("mapping")
        self.assertEqual(result["plan"], plan)

    def test_optional_limits_and_unavailable_trace_keep_valid_geometry(self):
        for route in ENDPOINTS:
            with self.subTest(route=route):
                result = self.body(self.client.post(
                    route, json={"config": {"divergence_mrad": 100}},
                ))["result"]
                plan = result if route == "/api/plan" else result["plan"]
                self.assertFalse(plan["trace_valid"])
                self.assertIsNone(plan["detector_fits"])
                self.assertIsNone(plan["captured_max_ev"])
                self.assertGreater(plan["beam_width_mm"], 0)
                self.assertTrue(plan["warnings"])
        self.enricher.assert_called_once()

    def test_flat_calculation_contract_stays_separate(self):
        result = self.body(self.client.post(
            "/api/calculate", json=self.payload["config"],
        ))["result"]
        self.assertNotIn("plan", result)
        self.assertEqual(result["reflectivity_curve"]["selected"], [0, 1, 0])
        problem = self.body(self.client.post("/api/calculate", json=self.payload), 422)
        self.assertEqual({i["field"] for i in problem["issues"]}, {"config", "options"})
        self.enricher.assert_called_once()

    def test_invalid_envelopes_and_malformed_json_are_rejected_before_solver(self):
        for route in ENDPOINTS:
            for payload in ({}, {"config": []}, {"config": {}, "options": None},
                            {"config": {}, "options": {}, "extra": 1}, {"energy_kev": 8}):
                with self.subTest(route=route, payload=payload):
                    body = self.body(self.client.post(route, json=payload), 400)
                    self.assertEqual(body["error"], "invalid_json")
            for data, content_type in (("{", "application/json"), ("{}", "text/plain")):
                with self.subTest(route=route, data=data):
                    body = self.body(self.client.post(route, data=data, content_type=content_type), 400)
                    self.assertEqual(body["error"], "invalid_json")
            body = self.body(self.client.post(route, json=[]), 422)
            self.assertEqual(body["issues"][0]["code"], "invalid_payload_type")
        self.enricher.assert_not_called()

    def test_field_errors_precede_enrichment_on_both_endpoints(self):
        invalid = [
            ({"options": {"detector_pixels": 1.5}}, "detector_pixels"),
            ({"options": {"detector_pixels": 4, "active_width_mm": 3}}, "detector_pixels"),
            ({"options": {"pixel_direction": False}}, "pixel_direction"),
            ({"options": {"window_min_ev": 7000}}, "window_max_ev"),
            ({"options": {"target_ev_per_pixel": 0}}, "target_ev_per_pixel"),
            ({"options": {"unknown": 1}}, "unknown"),
            ({"config": {"detector_pixels": 256}}, "detector_pixels"),
            ({"config": {"bending_radius_m": 0}}, "bending_radius_m"),
        ]
        for route in ENDPOINTS:
            for patch, field in invalid:
                with self.subTest(route=route, patch=patch):
                    problem = self.body(self.client.post(route, json={"config": {}, **patch}), 422)
                    self.assertEqual(problem["error"], "invalid_configuration")
                    self.assertEqual(problem["issues"][0]["field"], field)
                    self.assertEqual(problem["issues"][0]["level"], "error")
            huge = '{"config": {}, "options": {"active_width_mm": 1e999}}'
            problem = self.body(self.client.post(route, data=huge, content_type="application/json"), 422)
            self.assertEqual(problem["issues"][0]["field"], "active_width_mm")
        self.enricher.assert_not_called()

    def test_nonfinite_enrichment_returns_a_structured_error(self):
        self.enricher.side_effect = lambda _, r: replace(r, total_resolution_ev_fwhm=float("inf"))
        problem = self.body(self.client.post("/api/evaluate", json=self.payload), 503)
        self.assertEqual(problem["error"], "calculation_unavailable")
        self.assertEqual(problem["issues"][0]["code"], "nonfinite_result")
        self.assertEqual(problem["issues"][0]["field"], "total_resolution_ev_fwhm")
        self.enricher.assert_called_once()


if __name__ == "__main__":
    unittest.main()
