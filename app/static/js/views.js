import { h, svg } from "./dom.js";
import { dataTable, legend, lineChart, meter, rankedBars, segmentedBar, sparkline, stackedBars } from "./charts.js";
import {
  bytesAxis, formatAge, formatBytes, formatCount, formatDateTime, formatNumber, formatPercent, formatShare, meterSeverity,
  splitShares, sumValues,
} from "./format.js";

export const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"], ["7d", "7 days"], ["all", "All"]];

const STATUS = {
  ok: { label: "Healthy", icon: "M5 12l4 4 10-10" },
  stale: { label: "Not reporting", icon: "M12 7v5l3 2M12 3a9 9 0 100 18 9 9 0 000-18z" },
  inactive: { label: "Inactive", icon: "M9 6v12M15 6v12" },
  never: { label: "Never reported", icon: "M12 3a9 9 0 100 18 9 9 0 000-18zM8 12h8" },
  // registry states
  active: { label: "Active", icon: "M5 12l4 4 10-10" },
  revoked: { label: "Revoked", icon: "M6 6l12 12M18 6L6 18" },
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

const link = (id) => `#/cache/${encodeURIComponent(id)}`;
const REGISTRY = "#/registry";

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
      stateBlock("empty", "No caches registered yet",
        "Register a cache, then deliver its declaration to that Mac. It shows up here after its first report."),
      h("p", {}, h("a", { href: REGISTRY, class: "btn primary", text: "Register a cache" })));
  }
  const never = totals.never || 0;
  const healthy = totals.caches - totals.stale - totals.inactive - never;
  const total = totals.cache_used + totals.cache_free;
  const ratio = total > 0 ? totals.cache_used / total : null;
  const problems = [totals.stale && `${totals.stale} not reporting`, totals.inactive && `${totals.inactive} inactive`,
    never && `${never} never reported`].filter(Boolean);
  const hero = h("div", { class: "hero" },
    h("div", { class: "hero-value", text: `${healthy} of ${totals.caches}` }),
    h("div", { class: "hero-label", text: totals.caches === 1 ? "cache healthy" : "caches healthy" }),
    problems.length ? h("div", { class: "hero-sub", text: problems.join(" · ") }) : null);
  const tiles = h("div", { class: "tiles" },
    stat("Cache used", formatBytes(totals.cache_used),
      h("div", {}, meter(ratio, meterSeverity(ratio), "Fleet cache used"),
        h("div", { class: "tile-note", text: `${formatBytes(totals.cache_free)} free` }))),
    stat("Connected clients", formatCount(totals.connected_clients)),
    stat("Served to clients, 24 h", totals.bytes_served_24h == null ? "No traffic" : formatBytes(totals.bytes_served_24h),
      servedSplit(totals.served_24h)));

  const rows = caches.map((c) => {
    if (c.status === "never") {
      return h("tr", {},
        h("td", {}, h("span", { text: c.name }), h("div", { class: "sub", text: "Waiting for its first report" })),
        h("td", {}, badge(c.status)),
        h("td", { class: "sub", text: "—" }), h("td", { class: "num sub", text: "—" }),
        h("td", { class: "sub", text: "—" }), h("td", { class: "sub", text: "—" }), h("td", {}));
    }
    const r = usedRatio(c);
    const host = [c.hostname !== c.name && c.hostname, c.hardware].filter(Boolean).join(" · ");
    return h("tr", {},
      h("td", {}, h("a", { href: link(c.id), text: c.name }), h("div", { class: "sub", text: host })),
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

// Bytes served to clients, by source: the per-interval chart and the range total share these.
const SERVED_SOURCES = [
  { key: "bytes_from_cache_to_client", label: "From this cache", color: "var(--series-1)" },
  { key: "bytes_from_origin_to_client", label: "From Apple", color: "var(--series-2)" },
  { key: "bytes_from_parent_to_client", label: "From parent", color: "var(--series-3)" },
  { key: "bytes_from_peer_to_client", label: "From peer", color: "var(--series-4)" },
];
const NO_TRAFFIC = "The cache only reports traffic counters when they change, so an idle cache has none.";

/** What the latest report says the cache holds, by content type. Not affected by the time range. */
function contentTypesCard(cache) {
  const parts = splitShares((cache.content_types || []).map((c) => ({ key: c.type, label: c.type, value: c.bytes })));
  return h("section", { class: "card", "aria-labelledby": "c-contents-title" },
    h("header", { class: "card-head" },
      h("div", {}, h("h3", { id: "c-contents-title", text: "What's in the cache" }),
        h("p", { class: "sub", text: "By content type, as of the latest report" }))),
    parts.length
      ? rankedBars(parts, { label: "Cache contents by content type", format: formatBytes })
      : stateBlock("empty", "No breakdown in the latest report", "The cache didn't say what kinds of content it holds."));
}

/** The range's total served to clients, split by where it came from. */
function servedBreakdownCard(s, range, ui) {
  const parts = splitShares(SERVED_SOURCES.map((d) => ({ ...d, value: sumValues(s.series[d.key]) })));
  const total = parts.reduce((a, p) => a + p.value, 0);
  const label = RANGES.find(([k]) => k === range)?.[1];
  const when = range === "all" || !label ? "in all stored reports" : `in the last ${label.replace(/^1 /, "")}`;
  const subtitle = parts.length ? `${formatBytes(total)} served to clients ${when}` : `Served to clients ${when}`;
  return chartCard("c-served-split", "Where served data came from", subtitle, ui, ({ card, host, table }) => {
    if (!parts.length) {
      card.querySelector("button")?.remove();
      card.append(stateBlock("empty", "No traffic recorded in this range", NO_TRAFFIC));
      return;
    }
    host.append(h("div", { class: "split" },
      segmentedBar(parts, { label: `Served to clients ${when}, by source`, format: formatBytes }),
      legend(parts, "swatch")));
    table.append(h("div", { class: "table-wrap" },
      h("table", { class: "data" },
        h("thead", {}, h("tr", {}, ["Source", "Bytes", "Share"].map((c, i) => h("th", { scope: "col", class: i ? "num" : "", text: c })))),
        h("tbody", {}, parts.map((p) => h("tr", {},
          h("th", { scope: "row", text: p.label }),
          h("td", { class: "num", text: formatBytes(p.value) }),
          h("td", { class: "num", text: formatShare(p.share) })))))));
    card.append(host, table);
  });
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
  const s = series;

  const header = h("header", { class: "detail-head" },
    h("a", { href: "#/", class: "back", text: "← All caches" }),
    h("div", { class: "title-row" }, h("h1", { text: cache.cache?.name || cache.hostname }), badge(cache.status),
      cache.cache?.status === "revoked" ? badge("revoked") : null),
    h("p", { class: "sub" },
      [cache.cache?.name && cache.cache.name !== cache.hostname && cache.hostname, cache.hardware,
        cache.build_version && `build ${cache.build_version}`, `last report ${formatAge(cache.age_seconds)}`]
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
      defs: SERVED_SOURCES,
      emptyTitle: "No traffic recorded in this range", emptyBody: NO_TRAFFIC,
    }),
    seriesChart("c-requests", "Requests received", "Count in each interval, by requester", ui, {
      t: s.t, kind: "bars", yFormat: formatCount, values: (k) => s.series[k],
      defs: [{ key: "requests_from_client", label: "Clients", color: C(1) },
        { key: "requests_from_peer", label: "Peers", color: C(2) },
        { key: "requests_from_child", label: "Child caches", color: C(3) }],
      emptyTitle: "No requests recorded in this range", emptyBody: NO_TRAFFIC,
    }),
    seriesChart("c-cpu", "CPU load", "Load average, average per interval", ui, {
      t: s.t, defs: [{ key: "cpu_load", label: "Load average", color: C(1) }], values: (k) => s.series[k],
      yFormat: (v) => formatNumber(v, 2), area: true,
    }));

  return h("section", {}, header, usage,
    contentTypesCard(cache),
    h("div", { class: "filter-row" }, filters),
    servedBreakdownCard(s, range, ui),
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

// ---- registry ------------------------------------------------------------------
const ageOf = (iso) => (iso ? (Date.now() - Date.parse(iso)) / 1000 : null);
const dateOf = (iso) => (iso ? formatDateTime(Date.parse(iso) / 1000) : "—");

function copyButton(label, value) {
  return h("button", {
    type: "button", class: "btn secondary", text: label,
    onclick: async (e) => {
      const btn = e.currentTarget;
      try {
        await navigator.clipboard.writeText(value);
        btn.textContent = "Copied";
      } catch {
        btn.textContent = "Couldn't copy: select the text instead";
      }
      setTimeout(() => { btn.textContent = label; }, 2500);
    },
  });
}

/** A just-issued token: its ingest URL and declaration. The server can't show them again. */
function issuedPanel(issued, onDone) {
  const json = JSON.stringify(issued.declaration, null, 2);
  const others = issued.cache.tokens.filter((t) => !t.revoked_at && t.id !== issued.token.id).length;
  return h("section", { class: "card issued", tabindex: "-1", "aria-labelledby": "issued-title" },
    h("h2", { id: "issued-title", text: "Copy this now. It won't be shown again." }),
    h("p", { text: `${issued.cache.name} reports to this URL. Deliver the declaration to that Mac with Jamf Pro; its first report links the cache to this entry.` }),
    others ? h("p", { class: "sub", text: "Once the cache has reported through this new token, revoke its older one." }) : null,
    issued.warning ? h("p", { class: "warning", role: "alert", text: issued.warning }) : null,
    h("h3", { text: "Ingest URL" }),
    h("pre", { class: "secret", text: issued.target_url }),
    copyButton("Copy URL", issued.target_url),
    h("h3", { text: "Declaration (com.apple.configuration.content-cache.settings)" }),
    h("pre", { class: "secret", text: json }),
    copyButton("Copy declaration", json),
    h("div", { class: "actions" }, h("button", { type: "button", class: "btn primary", text: "Done", onclick: onDone })));
}

function field(id, label, input) {
  return h("div", { class: "field" }, h("label", { for: id, text: label }), input);
}

function tokenList(c, act) {
  if (!c.tokens.length) return h("span", { class: "sub", text: "No tokens" });
  return h("ul", { class: "tokens" }, c.tokens.map((t) => h("li", {},
    h("span", { text: `Token ${t.id} ` }),
    h("span", { class: "sub", text: t.revoked_at
      ? `revoked ${dateOf(t.revoked_at)}`
      : `issued ${dateOf(t.created_at)} · ${t.last_used_at ? `last used ${formatAge(ageOf(t.last_used_at))}` : "never used"}` }),
    !t.revoked_at && c.status === "active"
      ? h("button", { type: "button", class: "btn tertiary small", text: "Revoke", "aria-label": `Revoke token ${t.id} of ${c.name}`, onclick: () => act.revokeToken(c, t) })
      : null)));
}

export function registryView(caches, ui, act) {
  const draft = ui.draft;
  const form = h("form", { class: "card register", onsubmit: (e) => { e.preventDefault(); act.register(); } },
    h("h2", { text: "Register a cache" }),
    h("div", { class: "fields" },
      field("reg-name", "Name", h("input", { id: "reg-name", required: true, maxlength: 100, autocomplete: "off", value: draft.name,
        oninput: (e) => { draft.name = e.target.value; } })),
      field("reg-notes", "Notes (optional)", h("input", { id: "reg-notes", maxlength: 1000, autocomplete: "off", value: draft.notes,
        oninput: (e) => { draft.notes = e.target.value; } }))),
    h("div", { class: "actions" }, h("button", { type: "submit", class: "btn primary", text: "Register and get its URL" })));

  const rows = caches.map((c) => h("tr", {},
    h("td", {}, c.last_seen_at ? h("a", { href: link(c.id), text: c.name }) : h("strong", { text: c.name }),
      c.notes ? h("div", { class: "sub", text: c.notes }) : null),
    h("td", {}, badge(c.status)),
    h("td", { class: c.server_guid ? "mono" : "sub", text: c.server_guid || "Linked by its first report" }),
    h("td", { text: formatAge(ageOf(c.last_seen_at)) }),
    h("td", {}, tokenList(c, act)),
    h("td", { class: "row-actions" }, c.status === "active" ? [
      h("button", { type: "button", class: "btn secondary small", text: "New token", "aria-label": `New token for ${c.name}`, onclick: () => act.newToken(c) }),
      h("button", { type: "button", class: "btn secondary small", text: "Rename", "aria-label": `Rename ${c.name}`, onclick: () => act.rename(c) }),
      h("button", { type: "button", class: "btn danger small", text: "Revoke", "aria-label": `Revoke ${c.name}`, onclick: () => act.revokeCache(c) }),
    ] : null)));

  return h("section", {},
    h("a", { href: "#/", class: "back", text: "← All caches" }),
    h("h1", { text: "Manage caches" }),
    h("p", { class: "sub lede", text: "Each cache reports to its own secret URL. Register a cache to get its URL and declaration, deliver that with Jamf Pro, and revoke a URL if it leaks." }),
    ui.error ? stateBlock("error", "That didn't work", ui.error) : null,
    ui.issued ? issuedPanel(ui.issued, act.dismiss) : null,
    form,
    h("h2", { text: "Registered caches" }),
    caches.length
      ? h("div", { class: "table-wrap" },
        h("table", { class: "data wide" },
          h("thead", {}, h("tr", {}, ["Cache", "Status", "Server GUID", "Last report", "Tokens", ""].map((t) =>
            h("th", { scope: "col", text: t })))),
          h("tbody", {}, rows)))
      : h("p", { class: "sub", text: "None yet." }));
}
