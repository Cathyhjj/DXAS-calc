import assert from "node:assert/strict";
import test from "node:test";

import { resolveBuildInfo } from "../build-info.mjs";

test("labels the build v0.YYYYMMDD.HHMM.<sha> on the Chicago clock", () => {
  const sha = "67d06".padEnd(40, "0");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-12-19T04:03:00Z", APP_BUILD_SHA: sha }).label, "v0.20261218.2203.67d06");
  assert.equal(resolveBuildInfo({ APP_BUILD_DATE: "2026-07-01T00:07:00-05:00", APP_BUILD_SHA: sha }).label, "v0.20260701.0007.67d06");
});
