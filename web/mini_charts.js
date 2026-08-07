// Small, dependency-free SVG chart builders shared by the sensor, health,
// and RAG panels. Deliberately minimal (no axes, no gridlines, no build
// step) -- these are decorative sparklines, not the analytical prediction
// graph in prediction_board.js, which has its own richer model.
(function attachMiniCharts(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.LabMateMiniCharts = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function miniChartsFactory() {
  "use strict";

  function clamp(value, lower, upper) {
    return Math.min(upper, Math.max(lower, value));
  }

  function scaleLinear(value, domainMin, domainMax, rangeMin, rangeMax) {
    if (domainMax === domainMin) return (rangeMin + rangeMax) / 2;
    const fraction = (value - domainMin) / (domainMax - domainMin);
    return rangeMin + clamp(fraction, 0, 1) * (rangeMax - rangeMin);
  }

  // Catmull-Rom -> cubic Bezier: a cheap, visually smooth curve through
  // every point without the overshoot-prevention machinery the prediction
  // chart needs (these sparklines make no probability/confidence claims).
  function smoothPath(points) {
    if (!points.length) return "";
    if (points.length === 1) return `M${points[0].x.toFixed(2)},${points[0].y.toFixed(2)}`;
    const d = [`M${points[0].x.toFixed(2)},${points[0].y.toFixed(2)}`];
    for (let i = 0; i < points.length - 1; i += 1) {
      const p0 = points[i === 0 ? i : i - 1];
      const p1 = points[i];
      const p2 = points[i + 1];
      const p3 = points[i + 2 < points.length ? i + 2 : i + 1];
      const c1x = p1.x + (p2.x - p0.x) / 6;
      const c1y = p1.y + (p2.y - p0.y) / 6;
      const c2x = p2.x - (p3.x - p1.x) / 6;
      const c2y = p2.y - (p3.y - p1.y) / 6;
      d.push(
        `C${c1x.toFixed(2)},${c1y.toFixed(2)} ${c2x.toFixed(2)},${c2y.toFixed(2)} ${p2.x.toFixed(2)},${p2.y.toFixed(2)}`
      );
    }
    return d.join(" ");
  }

  function areaPath(points, baselineY) {
    if (points.length < 2) return "";
    const line = smoothPath(points);
    const last = points[points.length - 1];
    const first = points[0];
    return `${line} L${last.x.toFixed(2)},${baselineY.toFixed(2)} L${first.x.toFixed(2)},${baselineY.toFixed(2)} Z`;
  }

  // Maps plain {x,y} points onto a plot area, returning both the mapped
  // points and the y-pixel for an arbitrary domain value (used to place
  // threshold bands / clip regions at the same scale as the line itself).
  function buildPlot(values, options) {
    const settings = options || {};
    const width = Number(settings.width) || 300;
    const height = Number(settings.height) || 120;
    const padding = settings.padding || 6;
    const domainMin = settings.domainMin != null ? settings.domainMin : Math.min(...values);
    const domainMax = settings.domainMax != null ? settings.domainMax : Math.max(...values);
    const plotTop = padding;
    const plotBottom = height - padding;
    const yFor = (value) => scaleLinear(value, domainMin, domainMax, plotBottom, plotTop);
    const points = values.map((value, index) => ({
      x: values.length > 1 ? (index / (values.length - 1)) * width : width / 2,
      y: yFor(value),
    }));
    return { width, height, points, yFor, domainMin, domainMax };
  }

  return { clamp, scaleLinear, smoothPath, areaPath, buildPlot };
});
