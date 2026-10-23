import assert from "node:assert/strict";
import { after, afterEach, before, test } from "node:test";
import { mkdtemp, rm } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";
import { JSDOM } from "jsdom";
import { DEFAULT_CONFIG, serializeConfiguration } from "../src/lib/configurationFile.js";

// Mount the real App, session, controls and OpticsCanvas. Only the external
// Plotly renderer is replaced: jsdom has no SVG layout or pointer geometry.
// Actual Plotly dragging is additionally verified in the browser.
const dom = new JSDOM("<!doctype html><div id='root'></div>", { url: "http://localhost/", pretendToBeVisual: true });
for (const key of ["window", "document", "navigator", "HTMLElement", "Event", "MouseEvent", "KeyboardEvent"])
  Object.defineProperty(globalThis, key, { configurable: true, value: dom.window[key] });
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.requestAnimationFrame = dom.window.requestAnimationFrame.bind(dom.window);
globalThis.cancelAnimationFrame = dom.window.cancelAnimationFrame.bind(dom.window);
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
dom.window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
dom.window.HTMLElement.prototype.scrollIntoView = function () {};
const { createElement, act } = await import("react");
const { createRoot } = await import("react-dom/client");
let App, temp, root, requests, nextCalculation;
const originalFetch = globalThis.fetch;
const query = (selector) => document.querySelector(selector);
const response = (payload, status = 200) => ({ ok: status === 200, status, json: async () => payload });
const resultFor = () => ({ bragg_angle_deg: 14.3078, crystal_rotation_deg: 14.3078, geometric_focus_m: -0.2,
  focus_kind: "virtual", image_inverted: false, bent_energy_span_ev: 129, detector_beam_width_mm: 12,
  detector_sampling_ev_per_pixel: 0.59, warnings: [], assumptions: [] });
const success = () => response({ result: resultFor() });
const readDistance = (target) => Number(query(`[data-testid='${target}-distance-readout']`).getAttribute("aria-valuenow"));
const click = async (element) => { assert.ok(element); await act(async () => element.click()); };
const button = (text) => [...document.querySelectorAll("button")].find((node) => node.textContent.trim() === text);
const edit = async (id, value) => {
  const input = document.getElementById(id);
  assert.ok(input, id);
  await act(async () => {
    Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(input, String(value));
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const diagramEnd = async (target) => {
  await act(async () => query(`[data-testid='${target}-distance-readout']`).dispatchEvent(
    new KeyboardEvent("keydown", { key: "End", bubbles: true })));
};
const recalculate = async () => click(query(".header-actions .primary-action"));
const reset = async () => {
  await click(query("button[aria-label='Open application menu']"));
  await click(button("Reset default setup"));
};
const assertRestored = () => {
  assert.equal(readDistance("detector"), 1.5);
  assert.equal(query("#detector-distance").value, "1.5");
  assert.equal(query("[data-testid='optics-plot-root']").dataset.localDistanceDraft, "false");
  assert.match(query(".canvas-panel").textContent, /Calculation ready/);
};

before(async () => {
  temp = await mkdtemp(resolve("node_modules/.dxas-react-test-"));
  const outfile = resolve(temp, "app.mjs");
  await build({ entryPoints: [resolve("src/App.jsx")], outfile, bundle: true, format: "esm", platform: "node",
    packages: "external", jsx: "automatic", plugins: [{ name: "plotly-test-boundary", setup(builder) {
      builder.onResolve({ filter: /PlotlyFigure\.jsx$/ }, () => ({ path: "plotly-test", namespace: "test" }));
      builder.onLoad({ filter: /.*/, namespace: "test" }, () => ({ loader: "jsx", resolveDir: resolve("."), contents: `
        import React from 'react';
        export default function Plot(props) {
          return <div data-testid="plotly-boundary" data-shapes={JSON.stringify(props.layout.shapes || [])}
            data-traces={JSON.stringify(props.data)}
            data-config={JSON.stringify(props.config)} data-revision={props.layout.editrevision}>
            <button data-testid="rejected-shape-edit" onClick={() => props.onRelayout?.({'shapes[0].x0': 999})}>Simulate delayed source drag</button>
          </div>;
        }` }));
    } }] });
  ({ App } = await import(pathToFileURL(outfile).href));
});

async function mount() {
  dom.window.localStorage.clear();
  requests = [];
  nextCalculation = null;
  globalThis.fetch = async (url, options) => {
    if (url === "/api/presets") return response({ presets: [{ id: "bragg-si111-legacy-safe", name: "Bragg · Si(111)", config: DEFAULT_CONFIG }] });
    if (url === "/api/absorption-edges") return response({ elements: [] });
    assert.equal(url, "/api/calculate");
    const config = JSON.parse(options.body);
    requests.push(config);
    if (nextCalculation) { const handler = nextCalculation; nextCalculation = null; return handler(config); }
    if (config.energy_kev < 1) return response({ issues: [{ field: "energy_kev", message: "Energy below the Bragg limit." }] }, 422);
    return success();
  };
  root = createRoot(query("#root"));
  await act(async () => root.render(createElement(App)));
  assert.equal(requests.length, 1);
  assertRestored();
}

afterEach(async () => { if (root) { await act(async () => root.unmount()); root = null; } });
after(async () => { globalThis.fetch = originalFetch; dom.window.close(); if (temp) await rm(temp, { recursive: true }); });

test("failed diagram edit then Revert restores canvas, inspector and result currency", async () => {
  await mount();
  await edit("energy", 1);
  await diagramEnd("detector");
  assert.equal(readDistance("detector"), 50);
  assert.equal(query("[data-testid='optics-plot-root']").dataset.localDistanceDraft, "true");
  await click(button("Revert"));
  assertRestored();
});

test("cancel and Revert ignore a late diagram response", async () => {
  await mount();
  let complete;
  nextCalculation = () => new Promise((resolveResponse) => { complete = resolveResponse; });
  await diagramEnd("detector");
  await click(query("button[aria-label='Cancel calculation']") ?? button("Cancel calculation"));
  await click(button("Revert"));
  await act(async () => complete(success()));
  assertRestored();
});

for (const replacement of ["reset", "load", "recalculate", "manual restoration"]) {
  test(`${replacement} restores a failed canvas draft even when accepted p/q are unchanged`, async () => {
    await mount();
    await edit("energy", 1);
    await diagramEnd("detector");
    if (replacement === "reset") await reset();
    else if (replacement === "load") {
      const input = query("input[type='file']");
      const contents = serializeConfiguration(DEFAULT_CONFIG);
      Object.defineProperty(input, "files", { configurable: true, value: [{ size: contents.length, text: async () => contents }] });
      await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
    } else {
      // Deliberately keep source size different while restoring p/q, so the
      // accepted request identity, not changed distances, resets the canvas.
      if (replacement === "recalculate") await edit("source-size", 2);
      await edit("energy", 8000);
      await edit("detector-distance", 1.5);
      if (replacement === "recalculate") await recalculate();
    }
    assertRestored();
  });
}

test("rapid p/q edits accept the latest combined setup despite reversed responses", async () => {
  await mount();
  let first, second;
  nextCalculation = () => new Promise((resolveResponse) => { first = resolveResponse; });
  await diagramEnd("source");
  nextCalculation = () => new Promise((resolveResponse) => { second = resolveResponse; });
  await diagramEnd("detector");
  assert.equal(requests.at(-1).source_distance_m, 50);
  assert.equal(requests.at(-1).detector_distance_m, 50);
  await act(async () => second(success()));
  await act(async () => first(success()));
  assert.equal(readDistance("source"), 50);
  assert.equal(readDistance("detector"), 50);
  assert.equal(query("[data-testid='optics-plot-root']").dataset.localDistanceDraft, "false");
});

for (const manualThickness of [null, 75]) {
  test(`Revert preserves ${manualThickness === null ? "automatic" : "manually selected"} thickness intent`, async () => {
    await mount();
    if (manualThickness !== null) { await edit("crystal-thickness", manualThickness); await recalculate(); }
    await edit("energy", 8100);
    await click(button("Revert"));
    await click(button("Laue"));
    assert.equal(requests.at(-1).crystal_thickness_um, manualThickness ?? 50);
    assert.equal(query("#crystal-thickness").value, String(manualThickness ?? 50));
  });
}

test("out-of-range plane editing is disabled and a rejected relayout restores the shape", async () => {
  await mount();
  await edit("source-distance", 100);
  await recalculate();
  const plot = query("[data-testid='plotly-boundary']");
  const shapes = JSON.parse(plot.dataset.shapes);
  const config = JSON.parse(plot.dataset.config);
  assert.equal(config.editable, true);
  assert.equal(config.edits.shapePosition, true);
  assert.equal(shapes[0].editable, false);
  assert.equal(shapes[0].visible, false);
  assert.equal(shapes[1].editable, true);
  assert.equal(shapes[1].visible, true);
  const staticPlane = JSON.parse(plot.dataset.traces).find((trace) => trace.meta?.role === "source-static-plane");
  assert.deepEqual(staticPlane.x, [shapes[0].x0, shapes[0].x1]);
  assert.deepEqual(staticPlane.y, [shapes[0].y0, shapes[0].y1]);
  const revision = plot.dataset.revision;
  const count = requests.length;
  await click(query("[data-testid='rejected-shape-edit']"));
  assert.notEqual(plot.dataset.revision, revision);
  assert.equal(readDistance("source"), 100);
  assert.equal(requests.length, count);
});

test("both planes use static lines beyond either drag limit and regain handles inside the range", async () => {
  await mount();
  for (const distance of [0.01, 100, 2]) {
    await edit("source-distance", distance);
    await edit("detector-distance", distance);
    await recalculate();
    const plot = query("[data-testid='plotly-boundary']");
    const shapes = JSON.parse(plot.dataset.shapes);
    const traces = JSON.parse(plot.dataset.traces);
    for (const [index, target] of ["source", "detector"].entries()) {
      assert.equal(shapes[index].visible, distance === 2);
      const plane = traces.find((trace) => trace.meta?.role === `${target}-static-plane`);
      if (distance === 2) assert.equal(plane, undefined);
      else {
        assert.deepEqual(plane.x, [shapes[index].x0, shapes[index].x1]);
        assert.deepEqual(plane.y, [shapes[index].y0, shapes[index].y1]);
      }
    }
  }
});
