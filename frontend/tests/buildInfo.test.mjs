import assert from "node:assert/strict";
import test from "node:test";

import { resolveBuildInfo } from "../build-info.mjs";

test("labels the build v0.YYYYMMDD.HHMM.<sha> on the Chicago clock", () => {
  const sha = "67d06".padEnd(40, "0");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-12-19T04:03:00Z", APP_BUILD_SHA: sha }).label, "v0.20261218.2203.67d06");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-07-01T00:07:00-05:00", APP_BUILD_SHA: sha }).label, "v0.20260701.0007.67d06");
});

test("shows the build time on the Chicago clock in the tooltip date", () => {
  const sha = "67d06".padEnd(40, "0");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-12-19T04:03:09Z", APP_BUILD_SHA: sha }).date, "2026-12-18 22:03:09 CST");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-07-01T05:07:00Z", APP_BUILD_SHA: sha }).date, "2026-07-01 00:07:00 CDT");
});
