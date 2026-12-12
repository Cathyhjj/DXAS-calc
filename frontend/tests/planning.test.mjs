import test from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_CONFIG, serializeConfiguration, parseSetup } from "../src/lib/configurationFile.js";
import { readDraft, writeDraft } from "../src/lib/draftStorage.js";
import { EMPTY_PLAN, conflicts, defaultAxis, frontier, planOptions, sweepGrid } from "../src/lib/planning.js";

const ni = { ...EMPTY_PLAN, reference_ev: "8332.8", low: "-30", high: "90", target_ev_per_pixel: "0.5" };
const workspace = { element: "Ni", edge: "K", plan: ni };

test("window stays referenced to the edge when center changes", () => {
  const config = { ...DEFAULT_CONFIG, energy_kev: 8.3628 };
  const file = parseSetup(serializeConfiguration(config, workspace));
  assert.deepEqual(file.config, config);
  assert.deepEqual(file.workspace, workspace);
  assert.deepEqual(planOptions(file.workspace.plan), {
    pixel_direction: 1, window_min_ev: 8302.8, window_max_ev: 8422.8, target_ev_per_pixel: .5,
  });
  assert.equal(parseSetup(serializeConfiguration(DEFAULT_CONFIG)).workspace, undefined);
});

test("draft and setup metadata keep only known fields and no computed results", () => {
  let raw;
  const store = { setItem: (_, value) => { raw = value; }, getItem: () => raw };
  const extras = { ...workspace, results: [1], plan: { ...ni, unknown: "other" } };
  writeDraft(store, { config: DEFAULT_CONFIG, workspace: extras });
  assert.deepEqual(readDraft(store).workspace, workspace);
  assert.deepEqual(parseSetup(serializeConfiguration(DEFAULT_CONFIG, extras)).workspace, workspace);
  assert.equal(raw.includes("unknown"), false);
  assert.equal(raw.includes("results"), false);
});

test("convert optional apertures once, reject incomplete windows", () => {
  assert.deepEqual(planOptions(EMPTY_PLAN), { pixel_direction: 1 });
  assert.deepEqual(planOptions({ ...EMPTY_PLAN, width: "256", widthMode: "px", q_min_m:"0" }),
    { detector_pixels: 256, q_min_m: 0, pixel_direction: 1 });
  assert.equal(planOptions({ ...EMPTY_PLAN, width:"15" }).active_width_mm, 15);
  assert.throws(() => planOptions({ ...ni, high: "" }), /both offsets/);
  assert.throws(() => planOptions({ ...ni, low: "90" }), /window/);
  assert.throws(() => planOptions({ ...ni, reference_ev:"1" }), /above 0/);
});

test("generate bounded one and two variable grids including exact endpoints", () => {
  const q = defaultAxis("detector_distance_m", DEFAULT_CONFIG, 3);
  const r = defaultAxis("bending_radius_m", DEFAULT_CONFIG, 2);
  const rows = sweepGrid([q, r]);
  assert.equal(rows.length, 6);
  assert.deepEqual(rows[0], { detector_distance_m: .9, bending_radius_m: -2.8 });
  assert.deepEqual(rows[5], { detector_distance_m: 2.1, bending_radius_m: -1.2 });
  assert.equal(sweepGrid([q])[1].detector_distance_m, 1.5);
  assert.throws(() => sweepGrid([q,q]), /different/);
  assert.throws(() => sweepGrid([{ ...q, count: "42" }]), /41/);
  assert.throws(() => sweepGrid([q, { ...r, count:"17" }]), /49/);
  assert.throws(() => sweepGrid([{ ...q, count: "1.5" }]), /whole/);
  assert.throws(() => sweepGrid([{ ...q, min: "" }]), /bounds/);
});

test("trade-off frontier excludes failed, clipped, mixed-model and unverified points", () => {
  const model = { reflectivity_model:"XOP", total_resolution_method:"convolution" };
  const row = (span, fwhm, overrides={}, limits={}) => ({ result: {
    ...model, total_resolution_ev_fwhm:fwhm, detector_sampling_ev_per_pixel:.5, ...overrides,
    plan:{ captured_min_ev:8000, captured_max_ev:8000+span, trace_valid:true, monotonic:true, ...limits },
  } });
  const a = row(120,1.1), b = row(100,.95);
  const rows = [
    a,b,row(99,1),row(100,1.2),row(200,.1,{reflectivity_model:"fallback"}),
    row(201,.2,{}, {detector_fits:false}),row(205,.2,{}, {captured_pixels:.5}),
    row(205,.2,{}, {sample_before_detector:true, sample_width_mm:null}),
    row(200,.1,{detector_sampling_ev_per_pixel:null}),row(202,.1,{}, {captured_min_ev:null}),
    row(200,.1,{warnings:[{code:"reflectivity_window_limited"}]}),
    row(210,.1,{detector_sampling_ev_per_pixel:.6}),{error:"Unavailable"},
  ];
  assert.deepEqual([...frontier(rows,model,{target_ev_per_pixel:.5})], [a,b]);
  assert.equal(frontier(rows,model,{window_min_ev:8100}).size, 0);
  assert.equal(frontier(rows,model,{sample_distance_m:1}).size, 0);
  assert.ok(conflicts({ near_focus:true, travel_fits:false }).length >= 2);
});
