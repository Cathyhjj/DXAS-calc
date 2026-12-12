import { requestJson } from "./apiClient.js";

export const EMPTY_PLAN = Object.freeze({
  reference_ev: "", low: "", high: "", target_ev_per_pixel: "",
  widthMode: "mm", width: "", crystal_length_mm: "", q_min_m: "",
  q_max_m: "", sample_distance_m: "", pixel_direction: "1",
});

// Workbench metadata lives outside the v1 scientific configuration. Accept
// only known fields and preserve incomplete numeric drafts across reloads.
export function readWorkspace(value) {
  if (!value || typeof value !== "object") return undefined;
  const plan = { ...EMPTY_PLAN };
  for (const key of Object.keys(plan)) {
    const raw = value.plan?.[key];
    if (key === "widthMode") plan[key] = raw === "px" ? "px" : "mm";
    else if (key === "pixel_direction") plan[key] = raw === "-1" ? "-1" : "1";
    else if (typeof raw === "string" && raw.length <= 80 && (raw === "" || Number.isFinite(Number(raw)))) plan[key] = raw;
  }
  return {
    element: typeof value.element === "string" && /^[A-Z][a-z]?$/.test(value.element) ? value.element : "",
    edge: ["K", "L1", "L2", "L3"].includes(value.edge) ? value.edge : "K",
    plan,
  };
}

export function planOptions(input) {
  const options = { pixel_direction: Number(input.pixel_direction) };
  for (const key of ["target_ev_per_pixel", "crystal_length_mm", "q_min_m", "q_max_m", "sample_distance_m"]) {
    if (input[key] !== "") options[key] = Number(input[key]);
  }
  if (input.width !== "") {
    options[input.widthMode === "px" ? "detector_pixels" : "active_width_mm"] = Number(input.width);
  }
  if (input.low !== "" || input.high !== "") {
    if (!input.reference_ev || input.low === "" || input.high === "") {
      throw new Error("Enter a reference energy and both offsets, or clear both offsets.");
    }
    if (!(Number(input.reference_ev) > 0)) throw new Error("Reference energy must be positive.");
    options.window_min_ev = Number(input.reference_ev) + Number(input.low);
    options.window_max_ev = Number(input.reference_ev) + Number(input.high);
    if (!(options.window_min_ev > 0 && options.window_min_ev < options.window_max_ev)) {
      throw new Error("The requested window must start above 0 eV and end above its start.");
    }
  }
  if (!Object.values(options).every(Number.isFinite)) throw new Error("Check the planning values.");
  return options;
}

const PLAN_LABELS = {
  active_width_mm: "Active width", detector_pixels: "Active pixels", crystal_length_mm: "Usable crystal",
  q_min_m: "Minimum q", q_max_m: "Maximum q", sample_distance_m: "Crystal to sample",
  target_ev_per_pixel: "Target sampling", window_min_ev: "Start offset", window_max_ev: "End offset",
};

export async function requestPlan(config, options, signal, evaluate = false) {
  const { ok, payload } = await requestJson(evaluate ? "/api/evaluate" : "/api/plan", {
    method: "POST", signal, headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ config, options }),
  });
  if (!ok || !payload.result) {
    const issues = payload.issues || [];
    const message = issues.map(issue => PLAN_LABELS[issue.field]
      ? `${PLAN_LABELS[issue.field]} · ${issue.message}` : issue.message).join(" ");
    const error = new Error(message || payload.message || "Planning is unavailable.");
    error.fields = issues.map(issue => ["active_width_mm", "detector_pixels"].includes(issue.field) ? "width" : issue.field);
    throw error;
  }
  return payload.result;
}

export function conflicts(plan) {
  if (!plan) return [];
  return [
    plan.near_focus && "Less than one pixel",
    !plan.near_focus && plan.captured_pixels != null && plan.captured_pixels < 1 && "Captured width below one pixel",
    plan.travel_fits === false && "Outside q travel",
    plan.sample_before_detector === false && "Detector before or at sample",
    plan.sample_before_detector && plan.sample_width_mm == null && "Sample width unavailable",
    plan.detector_fits === false && "Detector clips beam",
    plan.crystal_fits === false && "Crystal clips beam",
    plan.trace_valid === false && "Trace unavailable",
    plan.monotonic === false && "Ambiguous energy mapping",
    plan.window_covered === false && "Window incomplete",
  ].filter(Boolean);
}

export const SWEEP_FIELDS = {
  detector_distance_m: ["Detector q", "m"],
  bending_radius_m: ["Bend radius R", "m"],
  divergence_mrad: ["Divergence", "mrad"],
  crystal_thickness_um: ["Thickness", "µm"],
  source_distance_m: ["Source p", "m"],
  asymmetry_angle_deg: ["Asymmetry", "°"],
  source_size_um: ["Source size", "µm"],
  pixel_size_um: ["Pixel size", "µm"],
};

export const METRICS = {
  total_resolution_ev_fwhm: ["Total FWHM", "eV"],
  bent_energy_span_ev: ["Span", "eV"],
  detector_beam_width_mm: ["Width", "mm"],
  detector_sampling_ev_per_pixel: ["Sampling", "eV/px"],
  reflectivity_integrated: ["Integrated R", "eV"],
};

export function defaultAxis(field, config, count = 5) {
  const value = Number(config[field]);
  const half = Math.abs(value) * 0.4 || 1;
  const min = field === "source_size_um" ? Math.max(0, value - half) : value - half;
  return { field, min: String(Number(min.toPrecision(7))), max: String(Number((value + half).toPrecision(7))), count: String(count) };
}

export function sweepGrid(axes) {
  const limit = axes.length === 1 ? 41 : 49;
  if (![1, 2].includes(axes.length) || new Set(axes.map(a => a.field)).size !== axes.length) {
    throw new Error("Choose different parameters for each axis.");
  }
  let grid = [{}];
  for (const axis of axes) {
    const min = Number(axis.min), max = Number(axis.max), count = Number(axis.count);
    if (!Object.hasOwn(SWEEP_FIELDS, axis.field) || !String(axis.min).trim() || !String(axis.max).trim()
        || !Number.isFinite(max - min) || max <= min || !Number.isInteger(count) || count < 2) {
      throw new Error("Each axis needs increasing bounds and at least two whole steps.");
    }
    if (grid.length * count > limit) throw new Error(`Use at most ${limit} points per study.`);
    grid = Array.from({ length: count }, (_, index) => {
      const value = index === count - 1 ? max : min + (max - min) * (index / (count - 1));
      return grid.map(row => ({ ...row, [axis.field]: value }));
    }).flat();
  }
  return grid;
}

// Exclude fallback models and candidates with unresolved limits from the
// trade-off frontier. Do not rank results against a different response model.
export function frontier(rows, reference, options) {
  const eligible = rows.filter(({ result: r }) =>
    Number.isFinite(r?.total_resolution_ev_fwhm) && r?.plan?.trace_valid &&
    Number.isFinite(r.plan.captured_min_ev) && Number.isFinite(r.plan.captured_max_ev) &&
    r.plan.monotonic && !conflicts(r.plan).length &&
    (!options.sample_distance_m || r.plan.sample_width_mm != null) &&
    (!options.window_min_ev || r.plan.window_covered === true) &&
    (!options.target_ev_per_pixel || (Number.isFinite(r.detector_sampling_ev_per_pixel) &&
      r.detector_sampling_ev_per_pixel <= options.target_ev_per_pixel * (1 + 1e-10))) &&
    r.reflectivity_model && r.reflectivity_model === reference.reflectivity_model &&
    r.total_resolution_method && r.total_resolution_method === reference.total_resolution_method &&
    !/fallback/i.test(r.reflectivity_model) &&
    !(r.warnings || []).some(w => /fallback|capped|unconverged|not_converged|above_unity|window_sensitive|window_limited|truncated/.test(w.code))
  );
  const span = r => r.plan.captured_max_ev - r.plan.captured_min_ev;
  return new Set(eligible.filter(({ result: a }) => !eligible.some(({ result: b }) =>
    span(b) >= span(a) && b.total_resolution_ev_fwhm <= a.total_resolution_ev_fwhm &&
    (span(b) > span(a) || b.total_resolution_ev_fwhm < a.total_resolution_ev_fwhm)
  )));
}
