import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { IconArrowRight, IconMapPin, IconAlertTriangle } from "@tabler/icons-react";
import { conflicts, planOptions, requestPlan } from "../lib/planning.js";
import { formatValue } from "../lib/formatMetrics.js";
import { kevToEvInput } from "../lib/energyUnits.js";

const Plot = lazy(() => import("./PlotlyFigure.jsx"));
const fmt = (x, digits = 2) => Number.isFinite(x) ? x.toFixed(digits) : "—";
const range = (a, b) => Number.isFinite(a) && Number.isFinite(b) ? `${fmt(a)} – ${fmt(b)} eV` : "Unavailable";

export function usePlan(config, inputs) {
  const [attempt, retry] = useState(0);
  const [state, setState] = useState(null);
  const request = useMemo(() => {
    try { return { config, options: planOptions(inputs), attempt }; }
    catch (error) { return { error: error.message, fields: ["reference_ev", "low", "high"] }; }
  }, [config, inputs, attempt]);

  useEffect(() => {
    if (!request.config) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const plan = await requestPlan(request.config, request.options, controller.signal);
        if (!controller.signal.aborted) setState({ request, plan });
      } catch (error) {
        if (!controller.signal.aborted) setState({ request, error: error.message, fields: error.fields });
      }
    }, 180);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [request]);

  return {
    plan: state?.request === request ? state.plan : null,
    error: request.error ?? (state?.request === request ? state.error : null),
    fields: request.fields ?? (state?.request === request ? state.fields : null),
    options: request.options,
    retry: () => retry(n => n + 1),
  };
}

export function PlanSummary({ analysis, result, onOpen }) {
  const { plan, error } = analysis;
  const issues = conflicts(plan);
  const wide = plan?.span_difference_percent > 1;
  const width = plan?.required_width_mm;
  const cap = plan?.active_width_mm;
  return <div className="plan-summary">
    <div className="plan-row">
      <span>Crystal footprint <b>{formatValue(result.crystal_footprint_mm)} mm</b></span>
      {plan && <span>Beam <b>{formatValue(plan.pixels_across_beam)} px</b></span>}
      {width != null && <span>Centered width needed <b>{formatValue(width)} mm</b>{cap != null && ` / ${formatValue(cap)} mm`}</span>}
      <button className="text-button" type="button" onClick={onOpen}>Plan &amp; find q <IconArrowRight size={14} /></button>
    </div>
    {error ? <p className="plan-caution">Check planning inputs · {error}</p> : null}
    {plan && (issues.length || wide) ? <p className="plan-caution" role="status">
      <IconAlertTriangle size={15} />
      {plan.near_focus && result.geometric_focus_m > 0
        ? `Beam spans less than one pixel. Move q away from the ${formatValue(result.geometric_focus_m)} m focus. Sampling is a geometric ratio only.`
        : [...issues, wide && `Linear and traced spans differ by ${fmt(plan.span_difference_percent)}%`].filter(Boolean).join(" · ")}
    </p> : null}
  </div>;
}

function Input({ name, label, inputs, change, placeholder, unit, invalid }) {
  return <label className="plan-field" htmlFor={`plan-${name}`}>
    <span>{label}{unit && ` (${unit})`}</span>
    <input id={`plan-${name}`} type="number" step="any" value={inputs[name]} placeholder={placeholder ?? "Optional"}
      aria-invalid={invalid || undefined} aria-describedby={invalid ? "plan-error" : undefined}
      onChange={event => change({ [name]: event.target.value })} />
  </label>;
}

function Candidate({ candidate, config, result, options, onApply, disabled }) {
  const [state, setState] = useState({});
  const { q_m: q, before_focus: before } = candidate;
  const reasons = conflicts(candidate);
  const blocked = candidate.travel_fits === false || candidate.sample_before_detector === false || candidate.near_focus;
  useEffect(() => () => state.controller?.abort(), [state.controller]);

  async function preview() {
    const controller = new AbortController();
    setState({ controller });
    try {
      const value = await requestPlan({ ...config, detector_distance_m: q }, options, controller.signal, true);
      if (!controller.signal.aborted) setState({ value });
    } catch (error) {
      if (!controller.signal.aborted) setState({ error: error.message });
    }
  }
  const estimate = state.value;
  const sameModel = estimate?.reflectivity_model === result.reflectivity_model &&
    estimate?.total_resolution_method === result.total_resolution_method;
  return <div className="plan-candidate">
    <div className="plan-row">
      <span><strong>q = {formatValue(q)} m</strong> {before != null && (before ? "· before focus" : "· after focus")}</span>
      <span>{formatValue(candidate.beam_width_mm)} mm beam</span>
      {state.controller ? <button className="text-button" onClick={() => { state.controller.abort(); setState({}); }}>Cancel preview</button>
        : !estimate ? <button className="button button--outline" disabled={disabled || blocked} onClick={preview}>Preview</button>
        : <button className={reasons.length ? "button button--outline" : "button button--primary"}
            disabled={disabled || blocked} onClick={() => onApply({ detector_distance_m: q })}>Apply q</button>}
    </div>
      {reasons.length > 0 && <p className="plan-caution">{reasons.join(" · ")}
        {candidate.detector_fits === false && ` · Needs ${formatValue(candidate.required_width_mm)} mm centered`}</p>}
    {state.error && <p role="alert">{state.error}</p>}
    {estimate && <>
      <p>Sampling {formatValue(result.detector_sampling_ev_per_pixel)} → {formatValue(estimate.detector_sampling_ev_per_pixel)} eV/px
        {" · "}Estimated total FWHM {sameModel && `${formatValue(result.total_resolution_ev_fwhm)} → `}{estimate.total_resolution_ev_fwhm == null ? "unavailable" : `${formatValue(estimate.total_resolution_ev_fwhm)} eV`}</p>
      {!sameModel && <p className="plan-caution">Different or unavailable model · {estimate.reflectivity_model}</p>}
      {estimate.warnings?.filter(w => !["virtual_focus", "detector_image_inverted", "reversed_energy_span"].includes(w.code))
        .map(w => <p key={w.code} className="plan-caution">{w.message}</p>)}
    </>}
  </div>;
}

function Mapping({ plan, options, change }) {
  const points = plan.mapping;
  const [axis, setAxis] = useState("pixel");
  const title = axis === "pixel" ? "Pixel offset from center" : "Position from center (mm)";
  const bounds = [options.window_min_ev, options.window_max_ev].filter(Number.isFinite);
  return <section className="plan-card">
    <div className="plan-row">
      <h2>Energy at detector</h2>
      <select aria-label="Detector axis" value={axis} onChange={e => setAxis(e.target.value)}>
        <option value="pixel">Pixel offset</option><option value="position_mm">Position (mm)</option>
      </select>
      <select aria-label="Pixel direction" value={options.pixel_direction} onChange={e => change({ pixel_direction: e.target.value })}>
        <option value="1">Forward readout</option><option value="-1">Reverse readout</option>
      </select>
    </div>
    {points?.length > 1 ? <>
      <div className="plan-plot">
        <Suspense fallback={<p>Loading trace…</p>}>
          <Plot data={[{ x: points.map(p => p[axis]), y: points.map(p => p.energy_ev), type: "scatter", mode: "lines",
            line: { color: "#7338c0", width: 2.5 }, hovertemplate: "%{x:.3f} · %{y:.3f} eV<extra></extra>" }]}
            layout={{ autosize: true, margin: { t: 10, r: 20, l: 72, b: 46 }, font: { family: "Figtree", color: "#615a71" },
              xaxis: { title: { text: title }, gridcolor: "#f0edf3" },
              yaxis: { title: { text: "Energy (eV)" }, gridcolor: "#f0edf3" },
              shapes: bounds.map(y => ({type:"line",xref:"paper",x0:0,x1:1,y0:y,y1:y,line:{dash:"dot",color:"#b65c23"}})) }}
            config={{ displaylogo: false, responsive: true, scrollZoom: false }}
            style={{ width: "100%", height: "100%" }} useResizeHandler />
        </Suspense>
      </div>
      <p>Maximum deviation from the endpoint line {formatValue(plan.nonlinearity_ev)} eV. {bounds.length ? "Dotted lines mark the requested limits." : ""}</p>
    </> : <p>No single-valued pixel map for this geometry. Check beam width, aperture and focus.</p>}
    <p>Ideal rays, relative to the central ray. Positive position follows the outgoing axis rotated 90° counterclockwise. Reverse readout flips pixel numbering only. Use a measured reference for calibration.</p>
  </section>;
}

export function ExperimentPlan({ analysis, config, result, inputs, setInputs, edge, onApply, disabled, onCrystal }) {
  const { plan, options, error, retry } = analysis;
  const change = patch => setInputs(old => {
    // Once offsets are entered, keep the reference fixed as the center moves.
    const reference = !old.reference_ev && ("low" in patch || "high" in patch)
      ? { reference_ev: kevToEvInput(config.energy_kev) } : {};
    return { ...old, ...reference, ...patch };
  });
  const field = (name, label, unit, placeholder) => <Input invalid={analysis.fields?.includes(name)}
    {...{ name, label, unit, placeholder, inputs, change }} />;
  const center = options?.window_min_ev && (options.window_min_ev + options.window_max_ev) / 2;
  const active = plan?.active_width_mm;
  const required = plan?.required_width_mm;
  const minSampling = plan?.min_sampling_ev_per_pixel;
  const target = options?.target_ev_per_pixel;
  const checks = conflicts(plan);
  const suggested = plan?.suggested_sampling_ev_per_pixel;
  const shortLow = plan?.captured_min_ev - options?.window_min_ev;
  const shortHigh = options?.window_max_ev - plan?.captured_max_ev;
  return <div className="plan-stack experiment">
    {error && <div role="alert" id="plan-error" className="plan-caution">{error}
      {!analysis.fields?.length && <> <button className="text-button" onClick={retry}>Retry check</button></>}
    </div>}
    <section className="plan-card energy-target">
      <div className="plan-row">
        <h2>Target energy window</h2>
        <button className="text-button" onClick={onCrystal}>{edge || "Select an edge"} · Crystal <IconArrowRight size={14}/></button>
      </div>
      <p>Current center {kevToEvInput(config.energy_kev)} eV · Enter offsets from the reference.</p>
      <div className="plan-fields">
        {field("reference_ev", "Reference", "eV", kevToEvInput(config.energy_kev))}
        {field("low", "Start offset", "eV", "e.g. −30")}
        {field("high", "End offset", "eV", "e.g. +90")}
      </div>
      <div className="plan-row">
        {center ? <><span>Requested <b>{range(options.window_min_ev, options.window_max_ev)}</b></span>
          <button className="button button--outline" disabled={disabled || Math.abs(center - config.energy_kev * 1000) < 1e-8}
            onClick={() => onApply({ energy_kev: center / 1000 })}>Center at {fmt(center)} eV</button></>
          : <button className="text-button" onClick={() => change({ reference_ev: kevToEvInput(config.energy_kev) })}>Use center as reference</button>}
        {(inputs.low || inputs.high) && <button className="text-button" onClick={() => change({low:"",high:""})}>Clear offsets</button>}
      </div>
      {plan && <div className="plan-values">
        <span>Full ray trace<b>{range(plan.full_min_ev, plan.full_max_ev)}</b></span>
        <span>After entered limits<b>{range(plan.captured_min_ev, plan.captured_max_ev)}</b></span>
        <span>{center ? "Requested window" : "Linear span difference"}<b>{center ? (plan.window_covered == null ? "Unknown" : plan.window_covered ? "Covered geometrically" : "Incomplete") : plan.span_difference_percent != null ? `${formatValue(plan.span_difference_percent)}%` : "Unavailable"}</b></span>
      </div>}
      {plan?.window_covered === false && <p className="plan-caution">
        {shortLow > 0 && `Low end short by ${fmt(shortLow)} eV. `}
        {shortHigh > 0 && `High end short by ${fmt(shortHigh)} eV.`}
      </p>}
    </section>

    <section className="plan-card find-q">
      <div className="plan-row"><h2><IconMapPin size={17}/> Find q</h2><span>Current q = {formatValue(config.detector_distance_m)} m</span></div>
      <div className="plan-fields">
        {field("target_ev_per_pixel", "Target sampling", "eV/px", "e.g. 0.50")}
        <p className="plan-hint">Solve for the interval per pixel. Preview each candidate to check the convolved FWHM.</p>
      </div>
      {minSampling > 0 && <p>Linear estimate for the full beam ≥ {formatValue(minSampling)} eV/px. The trace checks both ends.</p>}
      {plan && target && !plan.candidates.length ? <p>No positive q solves this sampling target.</p> : null}
      {plan?.candidates.map(c => <Candidate key={JSON.stringify([config, options, c.q_m])}
        candidate={c} {...{ config, result, options, onApply, disabled }} />)}
      {suggested > 0 && <button className="button button--primary"
        onClick={() => change({ target_ev_per_pixel: String(suggested) })}>
        Try {Number(suggested.toPrecision(6))} eV/px · fits entered limits
      </button>}
    </section>

    <section className="plan-card">
      <div className="plan-row"><h2>Detector &amp; crystal limits</h2>
        <span>At q = {formatValue(config.detector_distance_m)} m · {formatValue(config.pixel_size_um)} µm pixels · {formatValue(plan?.pixels_across_beam)} px across beam</span></div>
      <div className="plan-fields">
        <label className="plan-field">Detector size unit
          <select value={inputs.widthMode} onChange={e => change({ widthMode: e.target.value, width: "" })}>
            <option value="mm">Active width (mm)</option><option value="px">Pixel count</option>
          </select>
        </label>
        {field("width", inputs.widthMode === "px" ? "Active pixels" : "Active width", inputs.widthMode)}
        {field("crystal_length_mm", "Usable crystal", "mm")}
        {field("q_min_m", "Minimum q", "m")}
        {field("q_max_m", "Maximum q", "m")}
        {field("sample_distance_m", "Crystal to sample", "m")}
      </div>
      {plan && <>
        <div className="plan-values">
          <span>Centered detector needs<b>{formatValue(required)} mm</b></span>
          <span>Centered crystal needs<b>{formatValue(plan.required_length_mm)} mm</b></span>
          <span>At sample<b>{plan.sample_width_mm == null ? (options.sample_distance_m ? "Unavailable" : "Position unset") : `${formatValue(plan.sample_width_mm)} mm`}</b></span>
        </div>
        {active > 0 && required != null && <>
          <div className="plan-gauge" aria-hidden="true"><span style={{width:`${100 * Math.min(1,required / active)}%`, background: plan.detector_fits ? "var(--violet)" : "var(--amber)"}} /></div>
          <p>{formatValue(active)} mm active · {formatValue(Math.abs(active - required))} mm {active >= required ? "spare" : "short"} across the centered detector.</p>
        </>}
        <div role="status" className={checks.length ? "plan-caution" : "plan-note"}>
          {checks.length ? checks.join(" · ") + "." : "Current setup fits the entered limits."} Blank limits are unchecked.
        </div>
        {plan.warnings?.map(w => <p className="plan-caution" key={w}>{w}</p>)}
      </>}
    </section>

    {!error && (!plan ? <p role="status">Tracing rays…</p> : <Mapping {...{ plan, options, change }} />)}
    <p>Geometry assumes a centered detector and crystal. Coverage excludes source spectrum, strain, measured detector response and alignment tolerances.</p>
  </div>;
}
