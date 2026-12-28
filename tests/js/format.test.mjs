import test from "node:test";
import assert from "node:assert/strict";
import {
  formatBytes, formatCount, formatAge, formatPercent, niceTicks, rebin, nearestIndex, meterSeverity, formatTick, sumValues,
} from "../../app/static/js/format.js";

test("formatBytes uses 3 significant digits and SI units", () => {
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(999), "999 B");
  assert.equal(formatBytes(1000), "1.00 KB");
  assert.equal(formatBytes(431535533056), "432 GB");
  assert.equal(formatBytes(5368709120), "5.37 GB");
  assert.equal(formatBytes(99960), "100 KB");          // rolls over, not "100.0 KB" or "1000 KB"
  assert.equal(formatBytes(999999), "1.00 MB");
  assert.equal(formatBytes(null), "—");
  assert.equal(formatBytes(NaN), "—");
});

test("formatCount is full under 10,000 and compact above", () => {
  assert.equal(formatCount(0), "0");
  assert.equal(formatCount(9999), "9999");
  assert.equal(formatCount(12900), "12.9K");
  assert.equal(formatCount(20000), "20K");
  assert.equal(formatCount(3400000), "3.4M");
  assert.equal(formatCount(undefined), "—");
});

test("formatAge", () => {
  assert.equal(formatAge(1), "just now");
  assert.equal(formatAge(42), "42 s ago");
  assert.equal(formatAge(300), "5 min ago");
  assert.equal(formatAge(7200), "2 h ago");
  assert.equal(formatAge(3 * 86400), "3 d ago");
  assert.equal(formatAge(null), "—");
});

test("formatPercent", () => {
  assert.equal(formatPercent(0.456), "46%");
  assert.equal(formatPercent(null), "—");
});

test("niceTicks returns round numbers covering the range", () => {
  assert.deepEqual(niceTicks(0, 100, 5), [0, 25, 50, 75, 100]);
  const t = niceTicks(0, 87, 5);
  assert.equal(t[0], 0);
  assert.ok(t[t.length - 1] >= 87);
  assert.deepEqual(niceTicks(0, 0, 5).slice(0, 2), [0, 0.25]);   // flat zero data still gets an axis
  assert.deepEqual(niceTicks(0, 1), [0, 0.25, 0.5, 0.75, 1]);
  assert.deepEqual(niceTicks(NaN, 1), [0, 1]);
});

test("rebin sums groups and keeps all-null groups null", () => {
  const t = [0, 1, 2, 3, 4, 5];
  const r = rebin(t, { a: [1, 2, 3, 4, 5, 6], b: [null, null, null, null, 7, null] }, 3);
  assert.deepEqual(r.t, [0, 2, 4]);
  assert.deepEqual(r.series.a, [3, 7, 11]);
  assert.deepEqual(r.series.b, [null, null, 7]);
});

test("rebin leaves short series alone and never exceeds maxBars", () => {
  const r = rebin([0, 1], { a: [1, 2] }, 10);
  assert.deepEqual(r.series.a, [1, 2]);
  const big = Array.from({ length: 288 }, (_, i) => i);
  assert.ok(rebin(big, { a: big }, 70).t.length <= 70);
});

test("nearestIndex", () => {
  const t = [10, 20, 30];
  assert.equal(nearestIndex(t, 9), 0);
  assert.equal(nearestIndex(t, 14), 0);
  assert.equal(nearestIndex(t, 16), 1);
  assert.equal(nearestIndex(t, 100), 2);
  assert.equal(nearestIndex([], 5), -1);
});

test("meterSeverity", () => {
  assert.equal(meterSeverity(0.5), "ok");
  assert.equal(meterSeverity(0.8), "warn");
  assert.equal(meterSeverity(0.95), "bad");
  assert.equal(meterSeverity(null), "ok");
});

test("formatTick detail depends on span", () => {
  const e = Date.UTC(2026, 10, 13, 15, 5) / 1000;
  assert.match(formatTick(e, 3600), /^\d\d:\d\d$/);
  assert.match(formatTick(e, 3 * 86400), /^[A-Z][a-z]{2} \d\d:\d\d$/);
  assert.match(formatTick(e, 30 * 86400), /^[A-Z][a-z]{2} \d+$/);
});

import { bytesAxis } from "../../app/static/js/format.js";

test("bytesAxis uses one unit and one precision per axis", () => {
  const f = bytesAxis([0, 50e9, 100e9, 150e9]);
  assert.deepEqual([0, 50e9, 100e9, 150e9].map(f), ["0", "50 GB", "100 GB", "150 GB"]);
  const g = bytesAxis([0, 2.5e9, 5e9, 7.5e9, 10e9]);
  assert.deepEqual([0, 2.5e9, 5e9, 7.5e9, 10e9].map(g), ["0", "2.5 GB", "5.0 GB", "7.5 GB", "10.0 GB"]);
  const h = bytesAxis([0, 500e3, 1e6]);
  assert.deepEqual([0, 500e3, 1e6].map(h), ["0", "0.5 MB", "1.0 MB"]);
  assert.equal(bytesAxis([0])(0), "0");
});

import { splitShares, formatShare, fitsLabel, LABEL_MIN_SHARE } from "../../app/static/js/format.js";

test("splitShares drops null and zero parts and shares sum to 1", () => {
  const r = splitShares([
    { key: "a", value: 800 }, { key: "b", value: 100 }, { key: "c", value: null }, { key: "d", value: 0 }, { key: "e", value: 100 },
  ]);
  assert.deepEqual(r.map((p) => p.key), ["a", "b", "e"]);
  assert.equal(r[0].share, 0.8);
  assert.ok(Math.abs(r.reduce((a, p) => a + p.share, 0) - 1) < 1e-12);
});

test("splitShares keeps order and extra fields, and handles a single part", () => {
  const r = splitShares([{ key: "a", label: "A", color: "red", value: 5 }]);
  assert.deepEqual(r, [{ key: "a", label: "A", color: "red", value: 5, share: 1 }]);
});

test("splitShares is empty when there is nothing to split", () => {
  assert.deepEqual(splitShares([]), []);
  assert.deepEqual(splitShares([{ key: "a", value: null }, { key: "b", value: 0 }]), []);
  assert.deepEqual(splitShares([{ key: "a", value: -5 }, { key: "b", value: NaN }]), []);
});

test("formatShare", () => {
  assert.equal(formatShare(0.86), "86%");
  assert.equal(formatShare(1), "100%");
  assert.equal(formatShare(0.004), "<1%");      // not "0%"
  assert.equal(formatShare(0.005), "1%");
  assert.equal(formatShare(0), "0%");
  assert.equal(formatShare(null), "—");
});

test("fitsLabel uses the share threshold", () => {
  assert.equal(fitsLabel(LABEL_MIN_SHARE), true);
  assert.equal(fitsLabel(0.21), false);
  assert.equal(fitsLabel(0.9), true);
});

test("sumValues adds what's there and keeps no data apart from zero", () => {
  assert.equal(sumValues([1, null, 2, 3]), 6);
  assert.equal(sumValues([0, null]), 0);
  assert.equal(sumValues([null, null]), null);
  assert.equal(sumValues([]), null);
  assert.equal(sumValues(undefined), null);
  assert.equal(sumValues([NaN, 4]), 4);
});
