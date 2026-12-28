// Pure formatting and scale helpers (no DOM), so they can be unit tested with `node --test`.

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];

/** Decimal (SI) bytes, 3 significant digits: 431535533056 -> "432 GB". */
export function formatBytes(n) {
  if (n == null || !Number.isFinite(n)) return "—";
  if (n === 0) return "0 B";
  const sign = n < 0 ? "-" : "";
  let v = Math.abs(n);
  let i = 0;
  while (v >= 999.5 && i < BYTE_UNITS.length - 1) {
    v /= 1000;
    i++;
  }
  const digits = i === 0 ? 0 : v < 9.995 ? 2 : v < 99.95 ? 1 : 0;
  return `${sign}${v.toFixed(digits)} ${BYTE_UNITS[i]}`;
}

/** Whole numbers in full under 10,000, compact (12.9K, 3.4M) above. */
export function formatCount(n) {
  if (n == null || !Number.isFinite(n)) return "—";
  const a = Math.abs(n);
  if (a < 10000) return Number.isInteger(n) ? String(n) : n.toFixed(1);
  const units = [[1e9, "B"], [1e6, "M"], [1e3, "K"]];
  for (const [size, s] of units) {
    if (a >= size) return `${(n / size).toFixed(a / size < 100 ? 1 : 0).replace(/\.0$/, "")}${s}`;
  }
  return String(n);
}

export function formatNumber(n, digits = 2) {
  if (n == null || !Number.isFinite(n)) return "—";
  return n.toFixed(digits);
}

export function formatPercent(ratio) {
  if (ratio == null || !Number.isFinite(ratio)) return "—";
  return `${Math.round(ratio * 100)}%`;
}

/** Seconds -> "just now", "42 s ago", "5 min ago", "3 h ago", "2 d ago". */
export function formatAge(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${Math.round(seconds)} s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

const pad = (n) => String(n).padStart(2, "0");
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Axis label for an epoch-seconds timestamp, detail depends on the span being shown. */
export function formatTick(epoch, spanSeconds) {
  const d = new Date(epoch * 1000);
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (spanSeconds <= 36 * 3600) return hm;
  if (spanSeconds <= 8 * 86400) return `${DAYS[d.getDay()]} ${hm}`;
  return `${MONTHS[d.getMonth()]} ${d.getDate()}`;
}

export function formatDateTime(epoch) {
  const d = new Date(epoch * 1000);
  return `${MONTHS[d.getMonth()]} ${d.getDate()}, ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Round-number ticks covering [min, max]; the last tick is >= max. */
export function niceTicks(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (max <= min) max = min + (min === 0 ? 1 : Math.abs(min) * 0.1);
  const raw = (max - min) / Math.max(count - 1, 1);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const frac = raw / mag;
  const step = (frac <= 1 ? 1 : frac <= 2 ? 2 : frac <= 2.5 ? 2.5 : frac <= 5 ? 5 : 10) * mag;
  const start = Math.floor(min / step) * step;
  const ticks = [];
  for (let v = start; v < max + step * 0.999; v += step) ticks.push(Math.round(v / step) * step);
  return ticks;
}

/**
 * Merge neighbouring buckets so a bar chart has at most maxBars columns.
 * `series` maps key -> values (null = no data). Sums within a group; a group with only nulls stays null.
 */
export function rebin(t, series, maxBars) {
  const n = t.length;
  if (n <= maxBars || maxBars < 1) return { t: t.slice(), series: { ...series } };
  const g = Math.ceil(n / maxBars);
  const outT = [];
  const out = Object.fromEntries(Object.keys(series).map((k) => [k, []]));
  for (let i = 0; i < n; i += g) {
    outT.push(t[i]);
    for (const [k, vals] of Object.entries(series)) {
      let sum = 0;
      let any = false;
      for (let j = i; j < Math.min(i + g, n); j++) {
        if (vals[j] != null) {
          sum += vals[j];
          any = true;
        }
      }
      out[k].push(any ? sum : null);
    }
  }
  return { t: outT, series: out };
}

/** Index of the entry in a sorted numeric array nearest to x. */
export function nearestIndex(sorted, x) {
  if (sorted.length === 0) return -1;
  let lo = 0;
  let hi = sorted.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (sorted[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(sorted[lo - 1] - x) <= Math.abs(sorted[lo] - x)) return lo - 1;
  return lo;
}

/** Severity of a fill ratio for meters: "ok" below 80%, "warn" below 90%, else "bad". */
export function meterSeverity(ratio) {
  if (ratio == null || !Number.isFinite(ratio)) return "ok";
  return ratio >= 0.9 ? "bad" : ratio >= 0.8 ? "warn" : "ok";
}

/**
 * Axis formatter for byte values: one unit and one precision for the whole axis, so labels read
 * 0 / 50 GB / 100 GB / 150 GB rather than mixing "50.0 GB" and "100 GB".
 */
export function bytesAxis(ticks) {
  const max = Math.max(0, ...ticks.map(Math.abs));
  let i = 0;
  while (max >= Math.pow(1000, i + 1) && i < BYTE_UNITS.length - 1) i++;
  const scale = Math.pow(1000, i);
  const whole = (x) => Math.abs(x - Math.round(x)) < 1e-6;
  const scaled = ticks.map((v) => v / scale);
  const digits = scaled.every(whole) ? 0 : scaled.every((v) => whole(v * 10)) ? 1 : 2;
  return (v) => (v === 0 ? "0" : `${(v / scale).toFixed(digits)} ${BYTE_UNITS[i]}`);
}

/** Smallest share (of the bar's width) at which a block prints its own label. */
export const LABEL_MIN_SHARE = 0.22;

/**
 * Turn [{key, label, value, color}] into the parts of a segmented bar: drops null and
 * non-positive values and adds `share` (0-1 of the total). Empty when there's nothing to split.
 */
export function splitShares(parts) {
  const live = parts.filter((p) => p.value != null && Number.isFinite(p.value) && p.value > 0);
  const total = live.reduce((a, p) => a + p.value, 0);
  return total > 0 ? live.map((p) => ({ ...p, share: p.value / total })) : [];
}

/** Whole-percent label; a non-zero share that would round to 0 reads "<1%". */
export function formatShare(share) {
  if (share == null || !Number.isFinite(share)) return "—";
  if (share > 0 && share < 0.005) return "<1%";
  return `${Math.round(share * 100)}%`;
}

/** Does a block with this share have room to print its label inside? */
export const fitsLabel = (share) => share >= LABEL_MIN_SHARE;

/** Sum of the non-null values; null when there are none (no data, as opposed to a real zero). */
export function sumValues(values) {
  let sum = null;
  for (const v of values || []) if (v != null && Number.isFinite(v)) sum = (sum ?? 0) + v;
  return sum;
}
