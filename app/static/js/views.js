import { h, svg } from "./dom.js";
import { dataTable, legend, lineChart, meter, segmentedBar, sparkline, stackedBars } from "./charts.js";
import {
  bytesAxis, formatAge, formatBytes, formatCount, formatDateTime, formatNumber, formatPercent, meterSeverity, splitShares,
} from "./format.js";

export const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"], ["7d", "7 days"], ["all", "All"]];

const STATUS = {
  ok: { label: "Healthy", icon: "M5 12l4 4 10-10" },
  stale: { label: "Not reporting", icon: "M12 7v5l3 2M12 3a9 9 0 100 18 9 9 0 000-18z" },
  inactive: { label: "Inactive", icon: "M9 6v12M15 6v12" },
};

function icon(path) {
  return svg("svg", { viewBox: "0 0 24 24", width: 14, height: 14, "aria-hidden": "true", class: "icon" },
    svg("path", { d: path }));
}

/** Icon + label, so status is never carried by color alone. */
export function badge(status) {
  const s = STATUS[status] || STATUS.inactive;
  return h("span", { class: `badge ${status}` }, icon(s.icon), s.label);
}

const link = (guid) => `#/cache/${encodeURIComponent(guid)}`;

function stateBlock(kind, title, body) {
  return h("div", { class: `state ${kind}`, role: kind === "error" ? "alert" : "status" },
    h("strong", { text: title }), body ? h("p", { text: body }) : null);
}
export const loadingView = () => stateBlock("loading", "Loading…");
export const errorView = (msg) => stateBlock("error", "Couldn't load data", msg);

function usedRatio(c) {
  // limit 0 means unlimited: then the meter shows used / (used + free)
  const total = c.cache_limit ? c.cache_limit : (c.cache_used ?? 0) + (c.cache_free ?? 0);
  return total > 0 ? (c.cache_used ?? 0) / total : null;
}

function stat(label, value, extra) {
  return h("div", { class: "tile" },
    h("div", { class: "tile-label", text: label }),
    h("div", { class: "tile-value", text: value }),
    extra || null);
}

// ---- overview ------------------------------------------------------------------
/** Where the last 24 hours of client traffic came from. Peer and parent traffic is one segment, shown only if non-zero. */
function servedSplit(served) {
  const parts = splitShares(served ? [
    { key: "cache", label: "From this cache", value: served.cache, color: "var(--series-1)" },
    { key: "origin", label: "From Apple", value: served.origin, color: "var(--series-2)" },
    { key: "peers", label: "From peers and parents", value: served.peers_parents, color: "var(--series-3)" },
  ] : []);
  if (!parts.length) return null;
  return h("div", { class: "split" },
    segmentedBar(parts, { label: "Served to clients in the last 24 hours, by source", format: formatBytes }),
    legend(parts, "swatch"));
}
export function overviewView(data) {
  const { caches, totals } = data;
  if (!caches.length) {
    return h("section", {}, h("h1", { text: "Content caches" }),
      stateBlock("empty", "No caches have reported yet",
        "Point a cache's ManagementStatusTarget at /metrics, or load demo data with scripts/seed_demo.py."));
  }
  const healthy = totals.caches - totals.stale - totals.inactive;
  const total = totals.cache_used + totals.cache_free;
  const ratio = total > 0 ? totals.cache_used / total : null;
  const hero = h("div", { class: "hero" },
    h("div", { class: "hero-value", text: `${healthy} of ${totals.caches}` }),
    h("div", { class: "hero-label", text: totals.caches === 1 ? "cache healthy" : "caches healthy" }),
    totals.stale || totals.inactive
      ? h("div", { class: "hero-sub", text: [totals.stale && `${totals.stale} not reporting`, totals.inactive && `${totals.inactive} inactive`].filter(Boolean).join(" · ") })
      : null);
  const tiles = h("div", { class: "tiles" },
    stat("Cache used", formatBytes(totals.cache_used),
      h("div", {}, meter(ratio, meterSeverity(ratio), "Fleet cache used"),
        h("div", { class: "tile-note", text: `${formatBytes(totals.cache_free)} free` }))),
    stat("Connected clients", formatCount(totals.connected_clients)),
    stat("Served to clients, 24 h", totals.bytes_served_24h == null ? "No traffic" : formatBytes(totals.bytes_served_24h),
      servedSplit(totals.served_24h)));

  const rows = caches.map((c) => {
    const r = usedRatio(c);
    return h("tr", {},
      h("td", {}, h("a", { href: link(c.server_guid), text: c.hostname }), h("div", { class: "sub", text: c.hardware || "" })),
      h("td", {}, badge(c.status)),
      h("td", { class: "meter-cell" },
        meter(r, meterSeverity(r), `${c.hostname} cache used`),
        h("div", { class: "sub", text: `${formatBytes(c.cache_used)} used${c.cache_limit ? ` of ${formatBytes(c.cache_limit)}` : ` · ${formatBytes(c.cache_free)} free`}` })),
      h("td", { class: "num", text: formatCount(c.connected_clients) }),
      h("td", { text: formatAge(c.age_seconds) }),
      h("td", { text: c.build_version || "—" }),
      h("td", {}, sparkline(c.spark)));
  });
  return h("section", {},
    h("h1", { text: "Content caches" }),
    h("div", { class: "overview-top" }, hero, tiles),
    h("h2", { text: "Caches" }),
    h("div", { class: "table-wrap" },
      h("table", { class: "data wide" },
        h("thead", {}, h("tr", {}, ["Cache", "Status", "Cache used", "Clients", "Last report", "Build", "Trend"].map((c, i) =>
          h("th", { scope: "col", class: i === 3 ? "num" : "", text: c })))),
        h("tbody", {}, rows))));
}

// ---- detail --------------------------------------------------------------------
const FLAGS = [
  ["allowSharedCaching", "Shared content caching"], ["allowPersonalCaching", "Personal (iCloud) caching"],
  ["allowTetheredCaching", "Tethered caching"], ["listenRangesOnly", "Listen ranges only"],
  ["localSubnetsOnly", "Local subnets only"], ["peerLocalSubnetsOnly", "Peer local subnets only"],
  ["restrictedMedia", "Restricted media"],
];
const REGISTRATION = { "-1": "Failed", 0: "Pending", 1: "Succeeded" };

function chartCard(id, title, subtitle, ui, build) {
  const host = h("div", { class: "chart-host" });
  const table = h("div", { class: "chart-table", hidden: !ui.tables[id] });
  const toggle = h("button", {
    type: "button", class: "btn tertiary", "aria-pressed": !!ui.tables[id], text: ui.tables[id] ? "Chart" : "Table",
    onclick: () => {
      ui.tables[id] = !ui.tables[id];
      toggle.setAttribute("aria-pressed", ui.tables[id]);
      toggle.textContent = ui.tables[id] ? "Chart" : "Table";
      host.hidden = ui.tables[id];
      table.hidden = !ui.tables[id];
    },
  });
  host.hidden = !!ui.tables[id];
  const card = h("section", { class: "card", "aria-labelledby": `${id}-title` },
    h("header", { class: "card-head" },
      h("div", {}, h("h3", { id: `${id}-title`, text: title }), subtitle ? h("p", { class: "sub", text: subtitle }) : null),
      toggle));
  build({ card, host, table });
  return card;
}

function seriesChart(id, title, subtitle, ui, cfg) {
  // cfg: { t, defs:[{key,label,color}], values(key), yFormat, kind:'line'|'bars', area, fields:[keys that must be available] }
  const series = cfg.defs.map((d) => ({ ...d, values: cfg.values(d.key) }));
  return chartCard(id, title, subtitle, ui, ({ card, host, table }) => {
    const hasData = series.some((s) => s.values.some((v) => v != null));
    if (!hasData || cfg.t.length === 0) {
      card.querySelector("button")?.remove();   // nothing to switch to a table
      card.append(stateBlock("empty", cfg.emptyTitle || "No data in this range", cfg.emptyBody));
      return;
    }
    if (series.length > 1) card.append(legend(series, cfg.kind === "bars" ? "swatch" : "line"));
    card.append(host, table);
    table.append(dataTable(cfg.t, series, cfg.yFormat));
    const label = `${title}, ${series.map((s) => s.label).join(", ")}`;
    const opts = { t: cfg.t, series, yFormat: cfg.yFormat, axisFormat: cfg.axisFormat, label };
    if (cfg.kind === "bars") stackedBars(host, opts);
    else lineChart(host, { ...opts, area: cfg.area });
  });
}

export function detailView(cache, series, range, ui, onRange) {
  const p = cache.payload || {};
  const ratio = usedRatio(cache);
  const noTraffic = "The cache only reports traffic counters when they change, so an idle cache has none.";
  const s = series;

  const header = h("header", { class: "detail-head" },
    h("a", { href: "#/", class: "back", text: "← All caches" }),
    h("div", { class: "title-row" }, h("h1", { text: cache.hostname }), badge(cache.status)),
    h("p", { class: "sub" },
      [cache.hardware, cache.build_version && `build ${cache.build_version}`, `last report ${formatAge(cache.age_seconds)}`]
        .filter(Boolean).join(" · ")),
    h("dl", { class: "facts" },
      fact("Server GUID", cache.server_guid, true),
      fact("Public address", p.publicAddress),
      fact("Private addresses", p.privateAddresses),
      fact("Port", p.port),
      fact("Registration", REGISTRATION[cache.registration_state] ?? "—")));

  const usage = h("div", { class: "usage" },
    h("div", { class: "usage-line" },
      h("strong", { text: `${formatBytes(cache.cache_used)} used` }),
      h("span", { class: "sub", text: cache.cache_limit ? `of ${formatBytes(cache.cache_limit)} limit` : `· ${formatBytes(cache.cache_free)} free, no limit` })),
    meter(ratio, meterSeverity(ratio), "Cache used"));

  const filters = h("div", { class: "filters", role: "group", "aria-label": "Time range" },
    RANGES.map(([key, label]) =>
      h("button", { type: "button", class: `chip${key === range ? " selected" : ""}`, "aria-pressed": key === range, text: label, onclick: () => onRange(key) })));

  const C = (n) => `var(--series-${n})`;
  const bytes = formatBytes;
  const charts = h("div", { class: "charts" },
    seriesChart("c-used", "Cache used", "Average per interval", ui, {
      t: s.t, defs: [{ key: "cache_used", label: "Cache used", color: C(1) }], values: (k) => s.series[k], yFormat: bytes, axisFormat: bytesAxis, area: true,
    }),
    seriesChart("c-clients", "Clients", "Connected now, and the peak in each interval", ui, {
      t: s.t, defs: [{ key: "connected_clients", label: "Connected", color: C(1) }, { key: "peak_clients", label: "Peak", color: C(2) }],
      values: (k) => s.series[k], yFormat: (v) => formatNumber(v, v < 10 && !Number.isInteger(v) ? 1 : 0),
    }),
    seriesChart("c-served", "Served to clients", "Bytes delivered in each interval, by where they came from", ui, {
      t: s.t, kind: "bars", yFormat: bytes, axisFormat: bytesAxis, values: (k) => s.series[k],
      defs: [{ key: "bytes_from_cache_to_client", label: "From this cache", color: C(1) },
        { key: "bytes_from_origin_to_client", label: "From Apple", color: C(2) },
        { key: "bytes_from_parent_to_client", label: "From parent", color: C(3) },
        { key: "bytes_from_peer_to_client", label: "From peer", color: C(4) }],
      emptyTitle: "No traffic recorded in this range", emptyBody: noTraffic,
    }),
    seriesChart("c-requests", "Requests received", "Count in each interval, by requester", ui, {
      t: s.t, kind: "bars", yFormat: formatCount, values: (k) => s.series[k],
      defs: [{ key: "requests_from_client", label: "Clients", color: C(1) },
        { key: "requests_from_peer", label: "Peers", color: C(2) },
        { key: "requests_from_child", label: "Child caches", color: C(3) }],
      emptyTitle: "No requests recorded in this range", emptyBody: noTraffic,
    }),
    seriesChart("c-cpu", "CPU load", "Load average, average per interval", ui, {
      t: s.t, defs: [{ key: "cpu_load", label: "Load average", color: C(1) }], values: (k) => s.series[k],
      yFormat: (v) => formatNumber(v, 2), area: true,
    }));

  return h("section", {}, header, usage,
    h("div", { class: "filter-row" }, filters),
    charts,
    cacheTable("Peers", cache.peers, true),
    cacheTable("Parents", cache.parents, false),
    h("section", { class: "card" }, h("h3", { text: "Configuration" }),
      h("dl", { class: "facts grid" },
        FLAGS.map(([k, label]) => fact(label, p[k] == null ? "—" : p[k] ? "On" : "Off")),
        fact("Parent selection", p.parentSelectionPolicy), fact("Tethered caching status", p.tetheratorStatus),
        fact("Personal cache limit", p.personalCacheLimit == null ? null : p.personalCacheLimit ? formatBytes(p.personalCacheLimit) : "Unlimited"))),
    h("section", { class: "card" }, h("h3", { text: "Recent errors" }),
      h("p", { class: p.recentErrors ? "" : "sub", text: p.recentErrors || "None reported" })),
    h("details", { class: "card raw", open: ui.rawOpen || null, ontoggle: (e) => { ui.rawOpen = e.target.open; } },
      h("summary", { text: `Latest raw report · ${formatDateTime(Date.parse(cache.received_at) / 1000)}` }),
      h("pre", { text: JSON.stringify(p, null, 2) })));
}

function fact(label, value, mono) {
  return h("div", { class: "fact" },
    h("dt", { text: label }), h("dd", { class: mono ? "mono" : "", text: value == null || value === "" ? "—" : String(value) }));
}

function cacheTable(title, rows, withFriendly) {
  if (!rows.length) {
    return h("section", { class: "card" }, h("h3", { text: title }),
      h("p", { class: "sub", text: title === "Peers" ? "No peer caches seen." : "No parent caches configured." }));
  }
  const cols = ["Address", "Port", "Healthy", ...(withFriendly ? ["Friendly"] : []), "Version", "Details"];
  const yn = (v) => (v == null ? "—" : v ? "Yes" : "No");
  return h("section", { class: "card" }, h("h3", { text: `${title} (${rows.length})` }),
    h("div", { class: "table-wrap" },
      h("table", { class: "data" },
        h("thead", {}, h("tr", {}, cols.map((c) => h("th", { scope: "col", text: c })))),
        h("tbody", {}, rows.map((r) => h("tr", {},
          h("td", { class: "mono", text: r.address }), h("td", { class: "num", text: r.port ?? "—" }),
          h("td", { text: yn(r.healthy) }), withFriendly ? h("td", { text: yn(r.friendly) }) : null,
          h("td", { text: r.version || "—" }),
          h("td", {}, r.details ? h("details", {}, h("summary", { text: "View" }), h("pre", { text: prettyDetails(r.details) })) : "—")))))));
}

function prettyDetails(d) {
  try { return JSON.stringify(JSON.parse(d), null, 2); } catch { return String(d); }
}
