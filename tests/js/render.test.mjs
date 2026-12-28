// Smoke tests: run the real view and chart code against a fake DOM and check the output is sane.
import test from "node:test";
import assert from "node:assert/strict";
import { installFakeDom } from "./fake-dom.mjs";

installFakeDom();
const { overviewView, detailView, registryView } = await import("../../app/static/js/views.js");
const { formatBytes } = await import("../../app/static/js/format.js");

const t = Array.from({ length: 60 }, (_, i) => 1794600000 + i * 300);
const wave = (base, amp) => t.map((_, i) => base + Math.round(Math.sin(i / 6) * amp));
const NONE = t.map(() => null);

function seriesFixture({ traffic }) {
  const bytes = traffic ? wave(5e9, 3e9) : NONE;
  return {
    guid: "G", range: "24h", bucket_seconds: 300, t,
    series: {
      cache_used: wave(9e10, 5e9), cache_free: wave(3e11, 5e9), connected_clients: wave(8, 5), peak_clients: wave(11, 5),
      cpu_load: wave(1, 0).map((v, i) => 1 + (i % 7) / 10),
      bytes_from_cache_to_client: bytes, bytes_from_origin_to_client: traffic ? wave(1e9, 5e8) : NONE,
      bytes_from_parent_to_client: NONE, bytes_from_peer_to_client: traffic ? wave(2e8, 1e8) : NONE,
      requests_from_client: traffic ? wave(500, 200) : NONE, requests_from_peer: traffic ? wave(20, 10) : NONE, requests_from_child: NONE,
    },
    available: {},
  };
}
const cache = {
  cache: { id: 7, name: "Studio", status: "active" },
  server_guid: "G", hostname: "Locals-Mac-Studio", hardware: "Mac14,13", build_version: "265.40.2", status: "ok",
  age_seconds: 12, cache_used: 9e10, cache_free: 3e11, cache_limit: 0, registration_state: 1,
  received_at: "2026-11-13T20:00:00+00:00",
  payload: { publicAddress: "203.0.113.5", privateAddresses: "192.168.1.88", port: 49159, allowSharedCaching: true, recentErrors: "" },
  peers: [{ address: "192.168.1.240", port: 49461, healthy: 1, friendly: 1, version: "251", details: '{"cache-size":350000000000}' }],
  parents: [],
  content_types: [
    { type: "Movies", bytes: 2186530223 }, { type: "iCloud", bytes: 1229286956 }, { type: "iOS Software", bytes: 853552611 },
    { type: "Mac Software", bytes: 36652976 }, { type: "Other", bytes: 4134976492 },
  ],
};
const ui = () => ({ tables: {}, rawOpen: false });
const html = (el) => el.toString();

function assertClean(markup) {
  assert.ok(!/NaN|undefined|Infinity|\[object/.test(markup), "no NaN/undefined/[object] in output: " +
    (markup.match(/.{40}(NaN|undefined|Infinity|\[object).{20}/) || [""])[0]);
}

test("overview renders the caches, statuses and totals", () => {
  const data = {
    caches: [
      { id: 1, name: "alpha", server_guid: "A", hostname: "alpha", hardware: "Mac1", status: "ok", age_seconds: 5, cache_used: 1e10, cache_free: 9e10, cache_limit: 0, connected_clients: 3, build_version: "1", spark: [1, 2, 3, 2] },
      { id: 2, name: "bravo", server_guid: "B", hostname: "bravo", hardware: "Mac2", status: "stale", age_seconds: 7200, cache_used: 1.9e11, cache_free: 1e10, cache_limit: 2e11, connected_clients: 0, build_version: "1", spark: [] },
    ],
    totals: { caches: 2, stale: 1, inactive: 0, cache_used: 2e11, cache_free: 1e11, connected_clients: 3, bytes_served_24h: null },
  };
  const out = html(overviewView(data));
  assertClean(out);
  assert.match(out, /1 of 2/);
  assert.match(out, /Not reporting/);
  assert.match(out, /No traffic/);
  assert.match(out, /href="#\/cache\/1"/);
  assert.match(out, /role="meter"/);
});

test("overview empty state points to the registry", () => {
  const out = html(overviewView({ caches: [], totals: { caches: 0 } }));
  assert.match(out, /No caches registered yet/);
  assert.match(out, /href="#\/registry"/);
});

test("a registered cache that never reported is listed, not linked, and not counted healthy", () => {
  const data = {
    caches: [
      { id: 1, name: "alpha", server_guid: "A", hostname: "alpha.local", hardware: "Mac1", status: "ok", age_seconds: 5, cache_used: 1e10, cache_free: 9e10, cache_limit: 0, connected_clients: 3, build_version: "1", spark: [1, 2] },
      { id: 2, name: "new one", server_guid: null, status: "never", age_seconds: null, cache_used: null, cache_free: null, cache_limit: null, connected_clients: null, spark: [] },
    ],
    totals: { caches: 2, stale: 0, inactive: 0, never: 1, cache_used: 1e10, cache_free: 9e10, connected_clients: 3, bytes_served_24h: null },
  };
  const out = html(overviewView(data));
  assertClean(out);
  assert.match(out, /1 of 2/);
  assert.match(out, /1 never reported/);
  assert.match(out, /Never reported/);
  assert.match(out, /Waiting for its first report/);
  assert.ok(!out.includes('href="#/cache/2"'));
  assert.match(out, /alpha\.local · Mac1/);          // the host, when it differs from the registry name
});

test("detail renders every chart with legends, paths and a table", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
  assertClean(out);
  for (const title of ["Cache used", "Clients", "Served to clients", "Requests received", "CPU load"]) assert.ok(out.includes(title), title);
  assert.ok((out.match(/<svg/g) || []).length >= 5, "at least one svg per chart");
  assert.match(out, /<path[^>]+class="line"/);
  assert.match(out, /From this cache/);
  assert.match(out, /<table/);
  assert.match(out, /192\.168\.1\.240/);
  assert.match(out, /aria-pressed="true"[^>]*>24 hours/);
  assert.match(out, /aria-pressed="false"[^>]*>1 hour/);
});

test("idle cache shows empty states for traffic charts, not zero-height charts", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: false }), "24h", ui(), () => {}));
  assertClean(out);
  assert.match(out, /No traffic recorded in this range/);
  assert.match(out, /No requests recorded in this range/);
  // only the three charts that have data keep a Table toggle
  assert.equal((out.match(/>Table<\/button>/g) || []).length, 3);
});

test("with traffic, the served breakdown and every chart keep a Table toggle", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
  assert.equal((out.match(/>Table<\/button>/g) || []).length, 6);
});

test("device-supplied text is escaped, not interpreted as markup", () => {
  const evil = { ...cache, hostname: '<img src=x onerror=alert(1)>', peers: [] };
  const out = html(detailView(evil, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
  assert.ok(!out.includes("<img"), "raw tag must not appear");
  assert.ok(out.includes("&lt;img src=x onerror=alert(1)&gt;"));
});

test("a single data point and an empty series do not produce NaN", () => {
  const one = { ...seriesFixture({ traffic: true }), t: [t[0]] };
  for (const k of Object.keys(one.series)) one.series[k] = [one.series[k][0]];
  assertClean(html(detailView(cache, one, "1h", ui(), () => {})));
  const none = { ...seriesFixture({ traffic: true }), t: [] };
  for (const k of Object.keys(none.series)) none.series[k] = [];
  const out = html(detailView(cache, none, "1h", ui(), () => {}));
  assertClean(out);
  assert.match(out, /No data in this range/);
});

test("a flat-zero series still gets an axis", () => {
  const s = seriesFixture({ traffic: true });
  s.series.cpu_load = t.map(() => 0);
  assertClean(html(detailView(cache, s, "24h", ui(), () => {})));
});

// ---- served-from split bar on the overview tile -------------------------------------
const overviewData = (served, total) => ({
  caches: [{ id: 1, name: "alpha", server_guid: "A", hostname: "alpha", hardware: "Mac1", status: "ok", age_seconds: 5, cache_used: 1e10, cache_free: 9e10,
    cache_limit: 0, connected_clients: 3, build_version: "1", spark: [1, 2, 3] }],
  totals: { caches: 1, stale: 0, inactive: 0, cache_used: 1e10, cache_free: 9e10, connected_clients: 3,
    bytes_served_24h: total, served_24h: served },
});
const segs = (out) => [...out.matchAll(/<div class="seg"[^>]*aria-label="([^"]*)"[^>]*>(.*?)<\/div>/g)]
  .map((m) => ({ name: m[1], text: m[2].replace(/<[^>]+>/g, "") }));

test("split bar shows cache, origin and peers/parents with shares that match the total", () => {
  const out = html(overviewView(overviewData({ cache: 8.6e9, origin: 1.0e9, peers_parents: 4e8 }, 1e10)));
  assertClean(out);
  const s = segs(out);
  assert.equal(s.length, 3);
  assert.deepEqual(s.map((x) => x.name.split(":")[0]), ["From this cache", "From Apple", "From peers and parents"]);
  assert.match(s[0].name, /8\.60 GB, 86%/);
  assert.match(s[1].name, /1\.00 GB, 10%/);
  assert.match(s[2].name, /400 MB, 4%/);
  assert.match(out, /role="group"[^>]*aria-label="Served to clients in the last 24 hours, by source\./);
});

test("only blocks wide enough print a label; narrow ones keep it in the aria-label", () => {
  const s = segs(html(overviewView(overviewData({ cache: 8.6e9, origin: 1.0e9, peers_parents: 4e8 }, 1e10))));
  assert.equal(s[0].text, "86%");
  assert.equal(s[1].text, "");
  assert.equal(s[2].text, "");
  assert.match(s[1].name, /10%/);
});

test("peers and parents segment appears only when non-zero", () => {
  for (const pp of [null, 0]) {
    const out = html(overviewView(overviewData({ cache: 7e9, origin: 3e9, peers_parents: pp }, 1e10)));
    assert.equal(segs(out).length, 2, `peers_parents=${pp}`);
    assert.ok(!out.includes("From peers and parents"));
  }
});

test("blocks are sized by bytes, keyboard focusable, and the legend repeats no numbers", () => {
  const out = html(overviewView(overviewData({ cache: 3e9, origin: 1e9, peers_parents: null }, 4e9)));
  assert.match(out, /flex-grow:3000000000/);
  assert.match(out, /flex-grow:1000000000/);
  assert.equal((out.match(/class="seg" tabindex="0"/g) || []).length, 2);
  const legend = out.match(/<ul class="legend"[^>]*>.*?<\/ul>/)[0];
  assert.match(legend, /From this cache/);
  assert.match(legend, /From Apple/);
  assert.ok(!/\d/.test(legend.replace(/<[^>]+>/g, "")), "legend text has no digits");
});

test("a single source fills the whole bar at 100%", () => {
  const s = segs(html(overviewView(overviewData({ cache: 5e9, origin: null, peers_parents: null }, 5e9))));
  assert.equal(s.length, 1);
  assert.equal(s[0].text, "100%");
});

test("no traffic: tile says so and draws no bar", () => {
  for (const d of [overviewData({ cache: null, origin: null, peers_parents: null }, null), overviewData(undefined, null)]) {
    const out = html(overviewView(d));
    assert.match(out, /No traffic/);
    assert.ok(!out.includes('class="segbar"'));
    assertClean(out);
  }
});

test("all-zero traffic draws no bar and no NaN", () => {
  const out = html(overviewView(overviewData({ cache: 0, origin: 0, peers_parents: 0 }, 0)));
  assert.ok(!out.includes('class="segbar"'));
  assertClean(out);
});

// ---- registry ------------------------------------------------------------------------
const registered = [
  { id: 1, name: "Studio", notes: "office", server_guid: "G-1", status: "active", declaration_id: "D1", created_at: "2026-12-01T12:00:00+00:00",
    last_seen_at: "2026-12-12T12:00:00+00:00",
    tokens: [
      { id: 1, created_at: "2026-12-01T12:00:00+00:00", last_used_at: "2026-12-10T12:00:00+00:00", revoked_at: "2026-12-11T12:00:00+00:00" },
      { id: 2, created_at: "2026-12-10T12:00:00+00:00", last_used_at: "2026-12-12T12:00:00+00:00", revoked_at: null },
    ] },
  { id: 2, name: "<b>Garage</b>", notes: "", server_guid: null, status: "active", declaration_id: "D2", created_at: "2026-12-12T12:00:00+00:00",
    last_seen_at: null, tokens: [{ id: 3, created_at: "2026-12-12T12:00:00+00:00", last_used_at: null, revoked_at: null }] },
  { id: 3, name: "Old", notes: "", server_guid: "G-3", status: "revoked", declaration_id: "D3", created_at: "2026-01-01T12:00:00+00:00",
    last_seen_at: "2026-06-01T12:00:00+00:00", tokens: [] },
];
const regUi = () => ({ draft: { name: "", notes: "" }, issued: null, error: null });
const noop = { register() {}, newToken() {}, rename() {}, revokeToken() {}, revokeCache() {}, dismiss() {} };

test("registry lists caches, tokens and actions, escaping names", () => {
  const out = html(registryView(registered, regUi(), noop));
  assertClean(out);
  assert.ok(!out.includes("<b>Garage"), "names are text, not markup");
  assert.match(out, /&lt;b&gt;Garage&lt;\/b&gt;/);
  assert.match(out, /Linked by its first report/);
  assert.match(out, /never used/);
  assert.match(out, /revoked [A-Z][a-z]{2} \d{1,2}, \d\d:\d\d/);   // a date and time, in local time
  assert.match(out, /href="#\/cache\/1"/);                      // reported: links to its page
  assert.ok(!out.includes('href="#/cache/2"'));                 // not yet
  // live tokens of active caches can be revoked; the revoked cache has no actions
  assert.equal((out.match(/aria-label="Revoke token/g) || []).length, 2);
  assert.equal((out.match(/>New token</g) || []).length, 2);
  assert.match(out, /class="badge revoked"/);
});

test("a just-issued token shows its URL and declaration once, with copy buttons", () => {
  const ui = regUi();
  const url = "https://metrics.example.com/ingest/" + "a".repeat(64);
  ui.issued = {
    cache: registered[0], token: registered[0].tokens[1], target_url: url,
    declaration: { Type: "com.apple.configuration.content-cache.settings", Identifier: "D1", ServerToken: "S",
      Payload: { ManagementStatusTarget: url, ManagementReportingInterval: 300 } },
  };
  const out = html(registryView(registered, ui, noop));
  assertClean(out);
  assert.match(out, /won&#39;t be shown again|won't be shown again/);
  assert.equal((out.match(new RegExp(url, "g")) || []).length, 2);   // the URL, and inside the declaration
  assert.match(out, /&quot;ManagementReportingInterval&quot;: 300|"ManagementReportingInterval": 300/);
  assert.match(out, />Copy URL</);
  assert.match(out, />Copy declaration</);
  assert.ok(!out.includes("revoke its older one"), "the older token is already revoked");
  assert.ok(!out.includes('class="warning"'), "no warning unless the server sends one");
});

test("a just-issued token shows the server's warning when caches can't reach its URL", () => {
  const ui = regUi();
  const url = "https://caching-metrics-git-x-team.vercel.app/ingest/" + "a".repeat(64);
  ui.issued = {
    cache: registered[0], token: registered[0].tokens[1], target_url: url,
    warning: "This preview URL is behind Vercel Authentication, so caches will get 401.",
    declaration: { Type: "com.apple.configuration.content-cache.settings", Identifier: "D1", ServerToken: "S",
      Payload: { ManagementStatusTarget: url, ManagementReportingInterval: 300 } },
  };
  const out = html(registryView(registered, ui, noop));
  assertClean(out);
  assert.match(out, /class="warning" role="alert"[^>]*>This preview URL is behind Vercel Authentication/);
});

test("registry shows an error and keeps the draft", () => {
  const ui = regUi();
  ui.error = "String should have at most 100 characters";
  ui.draft.name = "half typed";
  const out = html(registryView([], ui, noop));
  assert.match(out, /role="alert"/);
  assert.match(out, /at most 100 characters/);
  assert.match(out, /value="half typed"/);
  assert.match(out, /None yet/);
});

// ---- detail: what's in the cache --------------------------------------------------
const ranked = (out) => [...out.matchAll(/<li><span class="ranked-name">(.*?)<\/span>.*?style="width:([^"]*)".*?<span class="ranked-value">(.*?)<\/span><\/li>/g)]
  .map((m) => ({ name: m[1], width: m[2], value: m[3] }));

test("content types are listed in the server's order with size and share", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
  assertClean(out);
  assert.match(out, /What's in the cache/);
  const rows = ranked(out);
  assert.deepEqual(rows.map((r) => r.name), ["Movies", "iCloud", "iOS Software", "Mac Software", "Other"]);
  assert.equal(rows[0].value, "2.19 GB · 26%");
  assert.equal(rows[4].value, "4.13 GB · 49%");
  assert.equal(rows[4].width, "100%");                 // bars are scaled to the largest part
  assert.match(rows[0].width, /^52\.\d+%$/);
  assert.match(out, /<ul class="ranked" aria-label="Cache contents by content type">/);
  assert.match(out, /class="ranked-track" aria-hidden="true"/);
});

test("no content breakdown shows an empty state, not an empty list", () => {
  for (const content_types of [null, undefined, []]) {
    const out = html(detailView({ ...cache, content_types }, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
    assertClean(out);
    assert.match(out, /No breakdown in the latest report/);
    assert.ok(!out.includes('class="ranked"'));
  }
});

test("content type names are text, not markup", () => {
  const out = html(detailView({ ...cache, content_types: [{ type: "<b>x</b>", bytes: 5 }] }, seriesFixture({ traffic: true }), "24h", ui(), () => {}));
  assert.ok(!out.includes("<b>x"));
  assert.match(out, /&lt;b&gt;x&lt;\/b&gt;/);
});

// ---- detail: where served data came from -----------------------------------------
const servedCard = (out) => out.match(/<section class="card" aria-labelledby="c-served-split-title">.*?<\/section>/)[0];
const sum = (a) => a.reduce((x, v) => x + (v ?? 0), 0);

test("served breakdown totals the range by source and its shares match", () => {
  const s = seriesFixture({ traffic: true });
  const out = html(detailView(cache, s, "24h", ui(), () => {}));
  assertClean(out);
  const card = servedCard(out);
  const parts = segs(card);
  assert.deepEqual(parts.map((p) => p.name.split(":")[0]), ["From this cache", "From Apple", "From peer"]);   // no parent traffic
  const fromCache = sum(s.series.bytes_from_cache_to_client);
  const total = fromCache + sum(s.series.bytes_from_origin_to_client) + sum(s.series.bytes_from_peer_to_client);
  assert.match(card, new RegExp(`flex-grow:${fromCache}[;"]`));
  assert.match(card, new RegExp(`${formatBytes(total)} served to clients in the last 24 hours`));
  assert.match(parts[0].name, new RegExp(`${Math.round((fromCache / total) * 100)}%`));
  assert.ok(!card.includes("From parent"));
  // the table view lists the same parts
  assert.match(card, /<th scope="row">From this cache<\/th><td class="num">/);
});

test("served breakdown follows the selected range", () => {
  const s = seriesFixture({ traffic: true });
  assert.match(html(detailView(cache, s, "7d", ui(), () => {})), /served to clients in the last 7 days/);
  assert.match(html(detailView(cache, s, "1h", ui(), () => {})), /served to clients in the last hour/);
  assert.match(html(detailView(cache, s, "all", ui(), () => {})), /served to clients in all stored reports/);
});

test("idle cache: served breakdown says so and draws no bar", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: false }), "24h", ui(), () => {}));
  const card = servedCard(out);
  assert.match(card, /No traffic recorded in this range/);
  assert.ok(!card.includes('class="segbar"'));
  assert.ok(!card.includes(">Table</button>"));
  assertClean(out);
});

test("served breakdown remembers the table view", () => {
  const out = html(detailView(cache, seriesFixture({ traffic: true }), "24h", { tables: { "c-served-split": true }, rawOpen: false }, () => {}));
  const card = servedCard(out);
  assert.match(card, /aria-pressed="true"[^>]*>Chart<\/button>/);
  assert.match(card, /<div class="chart-host" hidden="">/);
});
