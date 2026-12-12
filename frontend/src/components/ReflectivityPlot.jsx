import { lazy, Suspense, useMemo, useState } from "react";
import { IconActivity, IconLoader2 } from "@tabler/icons-react";
import { finiteSeries } from "../lib/reflectivityData.js";
import { hasMetric } from "../lib/formatMetrics.js";
import "./ReflectivityPlot.css";

const PlotlyFigure = lazy(() => import("./PlotlyFigure.jsx"));

const COLORS = Object.freeze({
  selected: "#6d35b5",
  total: "#087966",
  sigma: "#2f80ed",
  pi: "#d16b32",
  grid: "#ece8e2",
  muted: "#667085",
});

function polarizationLabel(polarization) {
  if (polarization === "sigma") return "σ selected";
  if (polarization === "pi") return "π selected";
  return "Unpolarized average";
}

function modelLabel(model) {
  if (!model) return "Model pending";
  return String(model).replaceAll("_", " ");
}

function widthMarker(pair, half, color, name, symbol) {
  const x = finiteSeries(pair, 2);
  if (!x || !(x[1] > x[0]) || !(half > 0)) return [];
  return [{
    type: "scatter", mode: "lines+markers", name, legendgroup: name,
    x, y: [half, half], line: { color, width: 1.5, dash: "dot" },
    marker: { color, size: 8, symbol },
    showlegend: false, hovertemplate: "%{x:.4f} eV<extra>%{fullData.name}</extra>",
  }];
}

export function responseFigure(result, polarization, compare, markers) {
  const curve = result?.reflectivity_curve;
  const x = finiteSeries(curve?.x, curve?.x?.length);
  if (!x) return null;

  const selected = finiteSeries(curve.selected, x.length);
  const sigma = finiteSeries(curve.sigma, x.length);
  const pi = finiteSeries(curve.pi, x.length);
  if (!selected && !sigma && !pi) return null;

  const totalX = finiteSeries(curve.total?.x, curve.total?.x?.length);
  const total = totalX && finiteSeries(curve.total.normalized, totalX.length);
  const peak = selected && Math.max(...selected);
  const canCompare = Boolean(total && peak > 0 && hasMetric(result.total_resolution_ev_fwhm));
  const normalized = compare && canCompare;
  const traces = [];

  if (selected) {
    traces.push({
      type: "scatter",
      mode: "lines",
      name: normalized ? "Crystal" : polarizationLabel(polarization),
      legendgroup: "Crystal FWHM",
      x,
      y: normalized ? selected.map((r) => r / peak) : selected,
      line: { color: COLORS.selected, width: 2.5, simplify: false },
      hovertemplate: normalized
        ? "%{x:.4f} eV<br>%{y:.4f}<extra>Crystal</extra>"
        : "%{x:.4f} eV<br>R = %{y:.4f}<extra>%{fullData.name}</extra>",
    });
  }

  if (!normalized && sigma && polarization !== "sigma") {
    traces.push({
      type: "scatter",
      mode: "lines",
      name: "σ polarization",
      x,
      y: sigma,
      line: { color: COLORS.sigma, width: 1.7, dash: "dot", simplify: false },
      hovertemplate: "%{x:.4f} eV<br>Rσ = %{y:.4f}<extra></extra>",
    });
  }

  if (!normalized && pi && polarization !== "pi") {
    traces.push({
      type: "scatter",
      mode: "lines",
      name: "π polarization",
      x,
      y: pi,
      line: { color: COLORS.pi, width: 1.7, dash: "dash", simplify: false },
      hovertemplate: "%{x:.4f} eV<br>Rπ = %{y:.4f}<extra></extra>",
    });
  }
  if (normalized) {
    traces.push({
      type: "scatter", mode: "lines", name: "Estimated total",
      legendgroup: "Total FWHM",
      x: totalX, y: total,
      line: { color: COLORS.total, width: 2.5, dash: "dash", simplify: false },
      hovertemplate: "%{x:.4f} eV<br>%{y:.4f}<extra>Estimated total</extra>",
    });
  }
  const showlegend = traces.length > 1;
  if (markers && selected) {
    traces.push(...widthMarker(curve.half_height_ev, normalized ? 0.5 : peak / 2,
      COLORS.selected, "Crystal FWHM", "circle"));
    if (normalized) traces.push(...widthMarker(curve.total.half_height_ev, 0.5,
      COLORS.total, "Total FWHM", "diamond-open"));
  }

  // Frame the peak in comparison mode. Keep the entire scan accessible by zooming out.
  const bounds = normalized && finiteSeries(curve.total.half_height_ev, 2);
  const span = bounds && bounds[1] - bounds[0];

  return {
    canCompare, normalized,
    data: traces,
    layout: {
      autosize: true,
      margin: { l: 56, r: 20, t: 16, b: 52 },
      paper_bgcolor: "#ffffff",
      plot_bgcolor: "#fffefd",
      font: { family: "Figtree, sans-serif", color: COLORS.muted, size: 12 },
      hovermode: "x unified",
      showlegend,
      legend: {
        orientation: "h",
        x: 0,
        xanchor: "left",
        y: 1.02,
        yanchor: "bottom",
        font: { size: 10 },
      },
      xaxis: {
        ...(span > 0 ? { range: [bounds[0] - 2 * span, bounds[1] + 2 * span] } : {}),
        title: { text: "Energy offset (eV)", standoff: 10 },
        gridcolor: COLORS.grid,
        zerolinecolor: "#c9c2cf",
        showline: true,
        linecolor: "#d7d3cd",
        mirror: true,
      },
      yaxis: {
        title: { text: normalized ? "Normalized response" : "Reflectivity", standoff: 8 },
        rangemode: "tozero",
        gridcolor: COLORS.grid,
        zeroline: false,
        showline: true,
        linecolor: "#d7d3cd",
        mirror: true,
      },
    },
  };
}

export function ReflectivityPlot({ result, config }) {
  const [compare, setCompare] = useState(false);
  const [markers, setMarkers] = useState(true);
  const figure = useMemo(
    () => responseFigure(result, config?.polarization, compare, markers),
    [config?.polarization, result, compare, markers],
  );
  const limited = result?.warnings?.some((issue) => issue.code === "reflectivity_window_limited");
  const scanWarnings = result?.warnings?.filter((issue) => [
    "reflectivity_window_limited", "total_resolution_window_sensitive", "flat_crystal_reflectivity_fallback",
  ].includes(issue.code)) ?? [];

  const reflection = `${config?.h ?? 1}${config?.k ?? 1}${config?.l ?? 1}`;
  const displayedPoints = Number(result?.reflectivity_curve?.display_points);
  const sourcePoints = Number(result?.reflectivity_curve?.source_points);
  const plotSamplingNote = Number.isFinite(displayedPoints)
    && Number.isFinite(sourcePoints)
    && sourcePoints > displayedPoints
    ? `Crystal profile shows ${displayedPoints.toLocaleString()} of ${sourcePoints.toLocaleString()} points, including the peak and half-height brackets.`
    : null;
  const plotConfig = useMemo(
    () => ({
      responsive: true,
      scrollZoom: false,
      doubleClick: "reset",
      displaylogo: false,
      displayModeBar: true,
      modeBarButtonsToRemove: ["select2d", "lasso2d"],
      toImageButtonOptions: {
        format: "png",
        filename: `dxas-reflectivity-${config?.material || "Si"}${reflection}`,
        scale: 2,
      },
    }),
    [config?.material, reflection],
  );

  return (
    <section className="reflectivity-panel" aria-labelledby="reflectivity-heading">
      <div className="reflectivity-panel__header">
        <div>
          <p className="eyebrow">Crystal response</p>
          <h2 id="reflectivity-heading">{figure?.normalized ? "Crystal and instrument response" : "Intrinsic reflectivity"}</h2>
          <p>
            Pan, zoom, or hover to inspect the {config?.material || "crystal"}({reflection}) profile.
          </p>
        </div>
        <div className="reflectivity-panel__stats" aria-label="Reflectivity summary">
          <span>
            Crystal FWHM
            <strong>{hasMetric(result?.crystal_intrinsic_resolution_ev_fwhm)
              ? `${Number(result.crystal_intrinsic_resolution_ev_fwhm).toPrecision(4)} eV`
              : "—"}</strong>
          </span>
          <span>
            Angular FWHM
            <strong>{hasMetric(result?.crystal_intrinsic_width_urad_fwhm)
              ? `${Number(result.crystal_intrinsic_width_urad_fwhm).toPrecision(4)} µrad`
              : "—"}</strong>
          </span>
          <span>
            Peak R
            <strong>{hasMetric(result?.reflectivity_peak)
              ? Number(result.reflectivity_peak).toFixed(3)
              : "—"}</strong>
          </span>
          <span>
            {limited ? "Window integral" : "Integrated R"}
            <strong>{hasMetric(result?.reflectivity_integrated)
              ? `${Number(result.reflectivity_integrated).toPrecision(4)} eV`
              : "—"}</strong>
          </span>
        </div>
      </div>

      {figure && (
        <div className="response-options">
          <div role="group" aria-label="Response view">
            <button type="button" aria-pressed={!figure.normalized} onClick={() => setCompare(false)}>Reflectivity</button>
            <button type="button" aria-pressed={figure.normalized} disabled={!figure.canCompare}
              onClick={() => setCompare(true)}>Compare widths</button>
          </div>
          <label><input type="checkbox" checked={markers} disabled={!result.reflectivity_curve.half_height_ev}
            onChange={(event) => setMarkers(event.target.checked)} /> FWHM markers</label>
          <span>Est. total FWHM <strong>{hasMetric(result.total_resolution_ev_fwhm)
            ? `${Number(result.total_resolution_ev_fwhm).toPrecision(4)} eV` : "Unavailable"}</strong></span>
        </div>
      )}
      <div className="reflectivity-panel__plot">
        {figure ? (
          <Suspense
            fallback={
              <div className="reflectivity-panel__placeholder" role="status">
                <IconLoader2 className="icon-spin" aria-hidden="true" size={22} />
                Loading reflectivity profile…
              </div>
            }
          >
            <PlotlyFigure
              data={figure.data}
              layout={figure.layout}
              config={plotConfig}
              className="reflectivity-plotly-figure"
              style={{ width: "100%", height: "100%" }}
              useResizeHandler
            />
          </Suspense>
        ) : (
          <div className="reflectivity-panel__placeholder">
            <IconActivity aria-hidden="true" size={23} stroke={1.7} />
            <div>
              <strong>Reflectivity profile unavailable</strong>
              <p>Recalculate after reviewing the crystal inputs.</p>
            </div>
          </div>
        )}
      </div>

      {figure?.normalized && <p className="reflectivity-panel__sampling-note">
        Each curve is scaled to its own peak. The estimate convolves the selected crystal response
        with a Gaussian source and a one-pixel top-hat.
      </p>}
      {scanWarnings.map((issue) => <p className="response-warning" key={issue.code}>{issue.message}</p>)}
      {plotSamplingNote ? <p className="reflectivity-panel__sampling-note">{plotSamplingNote}</p> : null}

      <p className="reflectivity-panel__model-note">
        <strong>Model</strong> {modelLabel(result?.reflectivity_model)}. The estimate excludes a measured detector PSF and fabrication errors.
        {config?.geometry === "laue" && " Laue also excludes spatial broadening from the Borrmann fan."}
      </p>
    </section>
  );
}
