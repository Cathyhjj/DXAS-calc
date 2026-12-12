import { test } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";

// Exercise the production trace builder without starting Plotly or requiring a DOM.
const bundle = await build({
  entryPoints: ["src/components/ReflectivityPlot.jsx"],
  bundle: true, write: false, format: "esm", jsx: "automatic",
  external: ["./PlotlyFigure.jsx"], loader: { ".css": "empty" },
});
const { responseFigure } = await import(
  `data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].contents).toString("base64")}`
);
const curve = {
  x: [-1, 0, 1], selected: [0, 0.25, 0], sigma: [0, 0.4, 0], pi: [0, 0.1, 0],
  half_height_ev: [-0.5, 0.5],
  total: {
    x: [-2, -1, 0, 1, 2], normalized: [0, 0.5, 1, 0.5, 0], half_height_ev: [-1, 1],
  },
};
const result = { reflectivity_curve: curve, total_resolution_ev_fwhm: 2 };

test("absolute reflectivity retains the polarization curves and draws the true half height", () => {
  const fig = responseFigure(result, "unpolarized", false, true);
  assert.deepEqual(fig.data.map((trace) => trace.y), [curve.selected, curve.sigma, curve.pi, [0.125, 0.125]]);
  assert.deepEqual(fig.data.at(-1).x, curve.half_height_ev);
  assert.equal(fig.layout.yaxis.title.text, "Reflectivity");
  assert.equal(fig.data[0].line.simplify, false);
});

test("width comparison uses independent total grid, peak scaling and optional markers", () => {
  const fig = responseFigure(result, "unpolarized", true, true);
  assert.deepEqual(fig.data.map((trace) => trace.x), [curve.x, curve.total.x, curve.half_height_ev, curve.total.half_height_ev]);
  assert.deepEqual(fig.data.map((trace) => trace.y), [[0, 1, 0], curve.total.normalized, [0.5, 0.5], [0.5, 0.5]]);
  assert.equal(fig.layout.yaxis.title.text, "Normalized response");
  assert.equal(responseFigure(result, "unpolarized", true, false).data.length, 2);
  assert.equal(curve.selected[1], 0.25);
});

test("missing, malformed or unavailable totals do not fabricate comparison data", () => {
  for (const partial of [
    { ...result, total_resolution_ev_fwhm: null },
    { ...result, reflectivity_curve: { ...curve, total: undefined } },
    { ...result, reflectivity_curve: { ...curve, total: { ...curve.total, normalized: [0, 0, null, 0, 0] } } },
  ]) {
    const fig = responseFigure(partial, "unpolarized", true, true);
    assert.equal(fig.canCompare, false);
    assert.equal(fig.normalized, false);
    assert.deepEqual(fig.data[0].y, curve.selected);
  }
});
