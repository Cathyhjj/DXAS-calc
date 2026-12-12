import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { conflicts, defaultAxis, frontier, METRICS, requestPlan, SWEEP_FIELDS, sweepGrid } from "../lib/planning.js";
import { formatValue } from "../lib/formatMetrics.js";

const Plot = lazy(() => import("./PlotlyFigure.jsx"));
const label = ([title, unit]) => `${title} (${unit})`;
const number = value => Number.isFinite(value) ? Number(value.toPrecision(6)) : "—";

function Axis({ axis, other, onChange, config, disabled }) {
  return <div className="sweep-axis">
    <label className="plan-field">Parameter
      <select value={axis.field} disabled={disabled} onChange={event => onChange(defaultAxis(event.target.value, config, axis.count))}>
        {Object.entries(SWEEP_FIELDS).map(([id, item]) =>
          <option key={id} value={id} disabled={id === other?.field}>{label(item)}</option>)}
      </select>
    </label>
    {["min", "max", "count"].map((key, index) =>
      <label className="plan-field" key={key}>{["Start", "End", "Points"][index]}
        <input type="number" step={key === "count" ? "1" : "any"} value={axis[key]} disabled={disabled}
          onChange={event => onChange({ ...axis, [key]: event.target.value })}/>
      </label>)}
  </div>;
}

function SweepChart({ rows, axes, metric, select, best }) {
  const [x, y] = axes.map(axis => axis.field);
  const xLabel = label(SWEEP_FIELDS[x]);
  const yLabel = label(y ? SWEEP_FIELDS[y] : METRICS[metric]);
  const z = rows.map(row => row.result?.[metric] ?? null);
  const xValues = rows.map(row => row.patch[x]);
  const trace = {
    type: "scatter", x: xValues, y: y ? rows.map(row => row.patch[y]) : z,
    customdata: z, mode: y ? "markers" : "lines+markers",
    marker: {
      color: y ? z.map(v => v ?? "#ddd") : "#7942c4", size: y ? 18 : 9,
      line: { color: rows.map(row => best.has(row) ? "#007451" : "#fff"), width: 2 },
      ...(y ? { colorscale: "Viridis", showscale: true, colorbar: { thickness: 10 } } : {}),
    },
    line: { color: "#7942c4" },
    hovertemplate: `${xLabel} %{x:.5g}<br>${yLabel} %{y:.5g}${y ? "<br>" + label(METRICS[metric]) + " %{customdata:.5g}" : ""}<extra></extra>`,
  };
  return <div className="plan-plot">
    <Suspense fallback={<p>Loading plot…</p>}>
      <Plot data={[trace]} onClick={event => select(rows[event.points[0].pointNumber])}
        layout={{ margin: { t: 15, l: 76, r: y ? 75 : 25, b: 52 }, autosize: true,
          xaxis: { title: { text: xLabel }, gridcolor: "#efeef2" },
          yaxis: { title: { text: yLabel }, gridcolor: "#efeef2" },
          font: { family: "Figtree", color: "#615a71" } }}
        config={{ displaylogo: false, responsive: true, scrollZoom: false }}
        style={{ width: "100%", height: "100%" }} useResizeHandler />
    </Suspense>
  </div>;
}

export function ParameterSweep({ config, result, options, onApply, onPlan, disabled, visible }) {
  const [axes, setAxes] = useState(() => [defaultAxis("detector_distance_m", config, 9)]);
  const [metric, setMetric] = useState("total_resolution_ev_fwhm");
  const [rows, setRows] = useState([]);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState("");
  const [total, setTotal] = useState(0);
  const [running, setRunning] = useState(false);
  const controller = useRef(null);
  const best = frontier(rows, result, options || {});
  const stop = () => {
    controller.current?.abort();
    controller.current = null;
    setRunning(false);
  };
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => { if (!visible || disabled) stop(); }, [visible, disabled]);

  function changeAxes(next) {
    setAxes(next);
    setRows([]);
    setSelected(null);
    setTotal(0);
    setError("");
  }
  async function run() {
    let points;
    try { points = sweepGrid(axes); } catch (failure) { setError(failure.message); return; }
    const request = new AbortController();
    controller.current?.abort();
    controller.current = request;
    setTotal(points.length);
    setRunning(true);
    setError("");
    setRows([]);
    setSelected(null);
    // Only one solver call at a time. Invalid geometries produce gaps instead
    // of invented zeroes. Preserve completed rows on cancellation.
    for (const patch of points) {
      const row = { patch };
      try {
        row.result = await requestPlan({ ...config, ...patch }, options, request.signal, true);
      } catch (failure) {
        if (request.signal.aborted) return;
        row.error = failure.message;
      }
      if (request.signal.aborted) return;
      setRows(previous => [...previous, row]);
    }
    if (controller.current === request) stop();
  }
  const chosen = selected?.result;
  const ready = !disabled && !!options;
  return <div className="plan-stack">
    <section className="plan-card">
      <div className="plan-row"><h2>Parameter sweep</h2>
        <button className="text-button" onClick={onPlan}>Window &amp; limits →</button>
      </div>
      <p>Vary one or two inputs around the calculated setup. Each point uses the geometry and resolution models. Changing crystal properties can take longer.</p>
      {axes.map((axis, i) => <Axis key={i} {...{ axis, config }} disabled={running} other={axes[1-i]}
        onChange={value => changeAxes(axes.map((a, j) => i === j ? value : a))} />)}
      <div className="plan-row">
        <button className="text-button" disabled={running} onClick={() => changeAxes(axes.length === 2 ? [axes[0]] :
          [{ ...axes[0], count: "5" }, defaultAxis(axes[0].field === "bending_radius_m" ? "detector_distance_m" : "bending_radius_m", config)])}>
          {axes.length === 2 ? "Remove second variable" : "+ Add second variable"}
        </button>
        {total > 0 && <span role="status">{rows.length} / {total} {running ? "calculating" : rows.length === total ? "complete" : "stopped"}</span>}
        {running ? <button className="button button--outline" onClick={stop}>Stop sweep</button>
          : <button className="button button--primary" disabled={!ready} onClick={run}>Run sweep</button>}
      </div>
      {error && <p role="alert" className="plan-caution">{error}</p>}
      {!options && <p>Check the experiment limits in Plan before running a sweep.</p>}
    </section>
    {rows.length > 0 && <section className="plan-card">
      <div className="plan-row"><h2>Compare sampled setups</h2>
        <select aria-label="Sweep metric" value={metric} onChange={e => setMetric(e.target.value)}>
          {Object.entries(METRICS).map(([id, item]) => <option key={id} value={id}>{label(item)}</option>)}
        </select>
      </div>
      {rows.some(r => Number.isFinite(r.result?.[metric]))
        ? <SweepChart {...{ rows, axes, metric, best }} select={setSelected} />
        : <p>No values for this metric yet.</p>}
      <p>Choose a point or row to preview. {best.size
        ? <><b className="frontier-label">Green outlines</b> mark the best trade-offs between captured span and total FWHM among comparable points within your limits.</>
        : "No comparable point meets all checks yet."} Target sampling acts as a maximum.</p>
      {selected && <div className="plan-note">
        <div className="plan-row">
          <b>{axes.map(({ field }) => `${SWEEP_FIELDS[field][0]} ${number(selected.patch[field])} ${SWEEP_FIELDS[field][1]}`).join(" · ")}</b>
          {chosen && <button className="button button--primary" disabled={!ready || running}
            onClick={() => onApply(selected.patch)}>Apply setup</button>}
        </div>
        {chosen ? <>
          <p>Captured span {chosen.plan.captured_min_ev != null ? fmtSpan(chosen.plan) + " eV" : "unavailable"} · Total FWHM {formatValue(chosen.total_resolution_ev_fwhm)} eV · {chosen.reflectivity_model}</p>
          {conflicts(chosen.plan).length > 0 && <p className="plan-caution">{conflicts(chosen.plan).join(" · ")}</p>}
          {chosen.warnings?.map(w => <p key={w.code}>{w.message}</p>)}
          {chosen.plan.warnings?.map(w => <p key={w}>{w}</p>)}
        </> : selected.error}
      </div>}
      <div className="sweep-table" tabIndex={0} role="region" aria-label="Sweep results">
        <table><thead><tr>
          {axes.map(({ field }) => <th key={field}>{label(SWEEP_FIELDS[field])}</th>)}
          {Object.entries(METRICS).map(([id, item]) => <th key={id}>{label(item)}</th>)}
          <th>Captured (eV)</th><th>Checks</th></tr></thead>
          <tbody>{rows.map((row, i) => {
            const r = row.result;
            const notes = r ? conflicts(r.plan) : [];
            if (r && options?.target_ev_per_pixel && r.detector_sampling_ev_per_pixel > options.target_ev_per_pixel * (1 + 1e-10)) notes.push("Above target");
            if (r && (r.reflectivity_model !== result.reflectivity_model || /fallback/i.test(r.reflectivity_model))) notes.push("Check model");
            if (r && r.warnings?.some(w => !["virtual_focus","detector_image_inverted","reversed_energy_span"].includes(w.code))) notes.push("Model notice");
            return <tr key={i} data-selected={selected === row} onClick={() => setSelected(row)}>
              {axes.map(({ field }, j) => <td key={field}>{j ? number(row.patch[field]) :
                <button className="text-button" aria-pressed={selected === row} onClick={() => setSelected(row)}>{number(row.patch[field])}</button>}</td>)}
              {r ? <>
                {Object.keys(METRICS).map(id => <td key={id}>{formatValue(r[id])}</td>)}
                <td>{fmtSpan(r.plan)}</td>
                <td>{best.has(row) && <b className="frontier-label">Trade-off </b>}{notes.join(" · ") || (best.has(row) ? "" : "—")}</td>
              </> : <td colSpan={7}>{row.error}</td>}
            </tr>;
          })}</tbody>
        </table>
      </div>
      <p>Span and width are first-order values. Captured span uses traced rays within the entered apertures. Blank limits are unchecked. Applied points are recalculated.</p>
    </section>}
  </div>;
}

function fmtSpan(plan) {
  return plan.captured_min_ev == null ? "—" : formatValue(plan.captured_max_ev - plan.captured_min_ev);
}
