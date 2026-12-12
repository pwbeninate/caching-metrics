// Smoke tests: run the real view and chart code against a fake DOM and check the output is sane.
import test from "node:test";
import assert from "node:assert/strict";
import { installFakeDom } from "./fake-dom.mjs";

installFakeDom();
const { overviewView, detailView } = await import("../../app/static/js/views.js");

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
  server_guid: "G", hostname: "Locals-Mac-Studio", hardware: "Mac14,13", build_version: "265.40.2", status: "ok",
  age_seconds: 12, cache_used: 9e10, cache_free: 3e11, cache_limit: 0, registration_state: 1,
  received_at: "2026-11-13T20:00:00+00:00",
  payload: { publicAddress: "203.0.113.5", privateAddresses: "192.168.1.88", port: 49159, allowSharedCaching: true, recentErrors: "" },
  peers: [{ address: "192.168.1.240", port: 49461, healthy: 1, friendly: 1, version: "251", details: '{"cache-size":350000000000}' }],
  parents: [],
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
      { server_guid: "A", hostname: "alpha", hardware: "Mac1", status: "ok", age_seconds: 5, cache_used: 1e10, cache_free: 9e10, cache_limit: 0, connected_clients: 3, build_version: "1", spark: [1, 2, 3, 2] },
      { server_guid: "B", hostname: "bravo", hardware: "Mac2", status: "stale", age_seconds: 7200, cache_used: 1.9e11, cache_free: 1e10, cache_limit: 2e11, connected_clients: 0, build_version: "1", spark: [] },
    ],
    totals: { caches: 2, stale: 1, inactive: 0, cache_used: 2e11, cache_free: 1e11, connected_clients: 3, bytes_served_24h: null },
  };
  const out = html(overviewView(data));
  assertClean(out);
  assert.match(out, /1 of 2/);
  assert.match(out, /Not reporting/);
  assert.match(out, /No traffic/);
  assert.match(out, /href="#\/cache\/A"/);
  assert.match(out, /role="meter"/);
});

test("overview empty state", () => {
  const out = html(overviewView({ caches: [], totals: { caches: 0 } }));
  assert.match(out, /No caches have reported yet/);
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
  caches: [{ server_guid: "A", hostname: "alpha", hardware: "Mac1", status: "ok", age_seconds: 5, cache_used: 1e10, cache_free: 9e10,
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
