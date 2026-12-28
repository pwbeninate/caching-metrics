// Hand-written SVG charts. Colors come from CSS variables (--series-N, --chart-*) so light/dark
// switch in CSS alone. All text goes through textContent (see dom.js).
import { h, svg } from "./dom.js";
import { fitsLabel, formatDateTime, formatShare, formatTick, niceTicks, nearestIndex, rebin } from "./format.js";

const M = { top: 12, right: 16, bottom: 28, left: 60 };   // plot margins
const SURFACE = "var(--chart-surface)";

// ---- tooltip (one shared element) -------------------------------------------
let tipEl;
function tip() {
  if (!tipEl) {
    tipEl = h("div", { class: "tooltip", role: "tooltip", hidden: true });
    document.body.append(tipEl);
  }
  return tipEl;
}

function showTip(clientX, clientY, title, rows) {
  const el = tip();
  el.replaceChildren(
    h("div", { class: "tooltip-title", text: title }),
    ...rows.map((r) =>
      h("div", { class: "tooltip-row" },
        h("span", { class: "key", style: { background: r.color } }),
        h("strong", { text: r.value }),
        h("span", { class: "tooltip-label", text: r.label }))),
  );
  el.hidden = false;
  const pad = 14;
  const w = el.offsetWidth;
  const hgt = el.offsetHeight;
  let x = clientX + pad;
  if (x + w > window.innerWidth - 8) x = clientX - w - pad;       // flip to the left near the edge
  let y = clientY - hgt / 2;
  y = Math.max(8, Math.min(y, window.innerHeight - hgt - 8));
  el.style.left = `${Math.max(8, x)}px`;
  el.style.top = `${y}px`;
}

export function hideTip() {
  if (tipEl) tipEl.hidden = true;
}

// ---- shared pieces -----------------------------------------------------------
export function legend(series, kind = "line") {
  return h("ul", { class: "legend", "aria-label": "Legend" },
    series.map((s) =>
      h("li", {},
        h("span", { class: `legend-key ${kind}`, style: { background: s.color } }),
        h("span", { text: s.label }))));
}

function axes(root, { w, hgt, t, ticks, yScale, yFormat, xScale }) {
  const plotW = w - M.left - M.right;
  for (const v of ticks) {
    const y = yScale(v);
    root.append(
      svg("line", { x1: M.left, x2: M.left + plotW, y1: y, y2: y, class: "grid" }),
      svg("text", { x: M.left - 8, y: y + 4, class: "axis-label", "text-anchor": "end", text: yFormat(v) }));
  }
  const span = t.length > 1 ? t[t.length - 1] - t[0] : 0;
  const count = Math.max(2, Math.min(6, Math.floor(plotW / 110)));
  const seen = new Set();
  for (let i = 0; i < count; i++) {
    const idx = t.length === 1 ? 0 : Math.round((i / (count - 1)) * (t.length - 1));
    if (seen.has(idx)) continue;
    seen.add(idx);
    const anchor = i === 0 ? "start" : i === count - 1 ? "end" : "middle";
    root.append(svg("text", {
      x: xScale(t[idx]), y: hgt - 8, class: "axis-label", "text-anchor": anchor, text: formatTick(t[idx], span),
    }));
  }
}

function polylineSegments(points) {
  // break the line wherever a value is missing
  const segs = [];
  let cur = [];
  for (const p of points) {
    if (p == null) {
      if (cur.length) segs.push(cur);
      cur = [];
    } else cur.push(p);
  }
  if (cur.length) segs.push(cur);
  return segs;
}

function observeWidth(host, draw) {
  let last = 0;
  const run = () => {
    const w = Math.round(host.clientWidth);
    if (w && w !== last) {
      last = w;
      draw(w);
    }
  };
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(run).observe(host);
  run();
  return run;
}

// ---- line / area chart -------------------------------------------------------
/**
 * o: { t: epoch seconds[], series: [{key,label,color,values}], yFormat, area, height, label }
 * One tooltip lists every series at the nearest x; arrow keys move it for keyboard users.
 */
export function lineChart(host, o) {
  const hgt = o.height || 220;
  const draw = (w) => {
    host.replaceChildren();
    const { t, series } = o;
    const plotW = w - M.left - M.right;
    const plotH = hgt - M.top - M.bottom;
    const maxV = Math.max(0, ...series.flatMap((s) => s.values.filter((v) => v != null)));
    const ticks = niceTicks(0, maxV, 5);
    const yMax = ticks[ticks.length - 1] || 1;
    const yScale = (v) => M.top + plotH - (v / yMax) * plotH;
    const t0 = t[0];
    const t1 = t[t.length - 1];
    const xScale = (x) => (t1 === t0 ? M.left + plotW / 2 : M.left + ((x - t0) / (t1 - t0)) * plotW);

    const root = svg("svg", {
      viewBox: `0 0 ${w} ${hgt}`, width: w, height: hgt, role: "img", tabindex: 0,
      "aria-label": `${o.label}. Use the left and right arrow keys to read values.`, class: "chart",
    });
    axes(root, { w, hgt, t, ticks, yScale, yFormat: o.axisFormat ? o.axisFormat(ticks) : o.yFormat, xScale });

    for (const s of series) {
      const pts = s.values.map((v, i) => (v == null ? null : [xScale(t[i]), yScale(v)]));
      for (const seg of polylineSegments(pts)) {
        if (seg.length === 1) {
          root.append(svg("circle", { cx: seg[0][0], cy: seg[0][1], r: 4, style: { fill: s.color, stroke: SURFACE, "stroke-width": 2 } }));
          continue;
        }
        const d = seg.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join("");
        if (o.area && series.length === 1) {
          const base = yScale(0);
          root.append(svg("path", {
            d: `${d}L${seg[seg.length - 1][0].toFixed(1)} ${base}L${seg[0][0].toFixed(1)} ${base}Z`,
            style: { fill: s.color, opacity: 0.1 },
          }));
        }
        root.append(svg("path", { d, class: "line", style: { stroke: s.color } }));
      }
      const last = pts.filter(Boolean).pop();
      if (last) {
        root.append(svg("circle", { cx: last[0], cy: last[1], r: 4, style: { fill: s.color, stroke: SURFACE, "stroke-width": 2 } }));
      }
    }

    const cross = svg("g", { class: "crosshair", visibility: "hidden" },
      svg("line", { y1: M.top, y2: M.top + plotH, class: "cross-line" }),
      ...series.map((s) => svg("circle", { r: 4, class: "cross-dot", style: { fill: s.color, stroke: SURFACE, "stroke-width": 2 } })));
    root.append(cross);
    const hit = svg("rect", { x: M.left, y: M.top, width: plotW, height: plotH, fill: "transparent" });
    root.append(hit);

    const showAt = (i, clientX, clientY) => {
      const x = xScale(t[i]);
      const [line, ...dots] = cross.childNodes;
      line.setAttribute("x1", x);
      line.setAttribute("x2", x);
      dots.forEach((d, k) => {
        const v = series[k].values[i];
        d.setAttribute("visibility", v == null ? "hidden" : "visible");
        if (v != null) {
          d.setAttribute("cx", x);
          d.setAttribute("cy", yScale(v));
        }
      });
      cross.setAttribute("visibility", "visible");
      showTip(clientX, clientY, formatDateTime(t[i]),
        series.map((s) => ({ color: s.color, label: s.label, value: s.values[i] == null ? "no data" : o.yFormat(s.values[i]) })));
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden");
      hideTip();
    };
    const idxFromPointer = (e) => {
      const r = root.getBoundingClientRect();
      const px = ((e.clientX - r.left) / r.width) * w;
      const target = t0 + ((px - M.left) / plotW) * (t1 - t0);
      return nearestIndex(t, t1 === t0 ? t0 : target);
    };
    hit.addEventListener("pointermove", (e) => showAt(idxFromPointer(e), e.clientX, e.clientY));
    hit.addEventListener("pointerleave", hide);

    let kb = t.length - 1;
    const kbShow = () => {
      const r = root.getBoundingClientRect();
      showAt(kb, r.left + (xScale(t[kb]) / w) * r.width, r.top + r.height / 3);
    };
    root.addEventListener("focus", kbShow);
    root.addEventListener("blur", hide);
    root.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") kb = Math.max(0, kb - 1);
      else if (e.key === "ArrowRight") kb = Math.min(t.length - 1, kb + 1);
      else if (e.key === "Escape") return hide();
      else return;
      e.preventDefault();
      kbShow();
    });
    host.append(root);
  };
  return observeWidth(host, draw);
}

// ---- stacked bars -------------------------------------------------------------
function roundedTop(x, y, w, hgt, r) {
  r = Math.min(r, w / 2, hgt);
  return `M${x} ${y + hgt}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + w - r}Q${x + w} ${y} ${x + w} ${y + r}V${y + hgt}Z`;
}

/** Stacked columns, one per bucket (re-binned to fit). Each column's hit area lists every series. */
export function stackedBars(host, o) {
  const hgt = o.height || 220;
  const GAP = 2;
  const draw = (w) => {
    host.replaceChildren();
    const plotW = w - M.left - M.right;
    const plotH = hgt - M.top - M.bottom;
    const maxBars = Math.max(8, Math.floor(plotW / 14));
    const keys = o.series.map((s) => s.key);
    const binned = rebin(o.t, Object.fromEntries(o.series.map((s) => [s.key, s.values])), maxBars);
    const t = binned.t;
    const totals = t.map((_, i) => keys.reduce((a, k) => a + (binned.series[k][i] || 0), 0));
    const ticks = niceTicks(0, Math.max(0, ...totals), 5);
    const yMax = ticks[ticks.length - 1] || 1;
    const yScale = (v) => M.top + plotH - (v / yMax) * plotH;
    const band = plotW / t.length;
    const barW = Math.max(2, Math.min(24, band - GAP));
    const xCenter = (i) => M.left + band * i + band / 2;
    const xScale = (x) => (t.length > 1 ? M.left + band / 2 + ((x - t[0]) / (t[t.length - 1] - t[0])) * (plotW - band) : M.left + plotW / 2);

    const root = svg("svg", {
      viewBox: `0 0 ${w} ${hgt}`, width: w, height: hgt, role: "img", class: "chart", "aria-label": o.label,
    });
    axes(root, { w, hgt, t, ticks, yScale, yFormat: o.axisFormat ? o.axisFormat(ticks) : o.yFormat, xScale });

    const bars = svg("g", {});
    t.forEach((_, i) => {
      let acc = 0;
      const live = o.series.filter((s) => (binned.series[s.key][i] || 0) > 0);
      live.forEach((s, n) => {
        const v = binned.series[s.key][i];
        const yTop = yScale(acc + v);
        const yBot = yScale(acc);
        // 2px surface gap above every segment but the last, which gets the rounded end
        const isTop = n === live.length - 1;
        const segH = Math.max(1, yBot - yTop - (isTop ? 0 : GAP));
        const x = xCenter(i) - barW / 2;
        bars.append(isTop && segH > 4
          ? svg("path", { d: roundedTop(x, yTop, barW, segH, 4), style: { fill: s.color } })
          : svg("rect", { x, y: yTop, width: barW, height: segH, style: { fill: s.color } }));
        acc += v;
      });
    });
    root.append(bars);

    const hover = svg("rect", { class: "bar-hover", y: M.top, height: plotH, width: band, visibility: "hidden" });
    root.append(hover);
    t.forEach((tt, i) => {
      const col = svg("rect", { x: M.left + band * i, y: M.top, width: band, height: plotH, fill: "transparent", tabindex: -1 });
      const rows = () => o.series.map((s) => ({
        color: s.color, label: s.label,
        value: binned.series[s.key][i] == null ? "none" : o.yFormat(binned.series[s.key][i]),
      }));
      col.addEventListener("pointermove", (e) => {
        hover.setAttribute("x", M.left + band * i);
        hover.setAttribute("visibility", "visible");
        showTip(e.clientX, e.clientY, formatDateTime(tt), rows());
      });
      col.addEventListener("pointerleave", () => {
        hover.setAttribute("visibility", "hidden");
        hideTip();
      });
      root.append(col);
    });
    host.append(root);
  };
  return observeWidth(host, draw);
}

// ---- small figures -------------------------------------------------------------
/** 8px-tall meter. `severity` colors the fill; the track is a lighter step of the same color. */
export function meter(ratio, severity, label) {
  const pct = Math.max(0, Math.min(1, ratio ?? 0)) * 100;
  return h("div", {
    class: `meter ${severity}`, role: "meter", "aria-valuemin": 0, "aria-valuemax": 100,
    "aria-valuenow": Math.round(pct), "aria-label": label,
  }, h("div", { class: "meter-fill", style: { width: `${pct}%` } }));
}

export function sparkline(values, { width = 96, height = 24 } = {}) {
  const v = values.filter((x) => x != null);
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, width, height, class: "spark", "aria-hidden": "true" });
  if (v.length < 2) return root;
  const lo = Math.min(...v);
  const hi = Math.max(...v);
  const pts = v.map((x, i) => [
    4 + (i / (v.length - 1)) * (width - 8),
    height - 4 - (hi === lo ? 0.5 : (x - lo) / (hi - lo)) * (height - 8),
  ]);
  root.append(
    svg("path", { d: pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(""), class: "spark-line" }),
    svg("circle", { cx: pts[pts.length - 1][0], cy: pts[pts.length - 1][1], r: 3, class: "spark-dot" }));
  return root;
}

/** The numbers behind a chart, newest first and capped, for readers who can't use hover. */
export function dataTable(t, series, yFormat, maxRows = 100) {
  const rows = [];
  for (let i = t.length - 1; i >= 0 && rows.length < maxRows; i--) {
    rows.push(h("tr", {},
      h("th", { scope: "row", text: formatDateTime(t[i]) }),
      series.map((s) => h("td", { class: "num", text: s.values[i] == null ? "—" : yFormat(s.values[i]) }))));
  }
  return h("div", { class: "table-wrap" },
    h("table", { class: "data" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col", text: "Time" }), series.map((s) => h("th", { scope: "col", class: "num", text: s.label })))),
      h("tbody", {}, rows)),
    t.length > maxRows ? h("p", { class: "note", text: `Showing the latest ${maxRows} of ${t.length} points.` }) : null);
}

/**
 * Tall segmented bar: one whole split into parts (as returned by splitShares). Widths are proportional,
 * each block prints its share when there is room, and every block is focusable with a tooltip.
 * `format` renders an amount; the group's accessible name lists every part, so no value is only visual.
 */
export function segmentedBar(parts, { label, format }) {
  const describe = (p) => `${p.label}: ${format(p.value)}, ${formatShare(p.share)}`;
  return h("div", { class: "segbar", role: "group", "aria-label": `${label}. ${parts.map(describe).join("; ")}` },
    parts.map((p) => {
      const el = h("div", {
        class: "seg", tabindex: 0, role: "img", "aria-label": describe(p),
        style: { "flex-grow": String(p.value), background: p.color },
      }, fitsLabel(p.share) ? h("span", { text: formatShare(p.share) }) : null);
      const show = (x, y) => showTip(x, y, p.label, [{ color: p.color, label: `${formatShare(p.share)} of total`, value: format(p.value) }]);
      el.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
      el.addEventListener("pointerleave", hideTip);
      el.addEventListener("focus", () => {
        const r = el.getBoundingClientRect();
        show(r.left + r.width / 2, r.top);
      });
      el.addEventListener("blur", hideTip);
      return el;
    }));
}

/**
 * Ranked horizontal bars, one hue: a row per part (as returned by splitShares) with its name, a bar
 * scaled to the largest part, and its amount and share as text. Every figure is printed, so the
 * bars are decoration for the eye and hidden from assistive tech.
 */
export function rankedBars(parts, { label, format }) {
  const max = Math.max(0, ...parts.map((p) => p.value));
  return h("ul", { class: "ranked", "aria-label": label },
    parts.map((p) => h("li", {},
      h("span", { class: "ranked-name", text: p.label }),
      h("span", { class: "ranked-track", "aria-hidden": "true" },
        h("span", { class: "ranked-bar", style: { width: `${max > 0 ? (p.value / max) * 100 : 0}%` } })),
      h("span", { class: "ranked-value", text: `${format(p.value)} · ${formatShare(p.share)}` }))));
}
