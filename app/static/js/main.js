import { getCache, getCaches, getMe, getSeries } from "./api.js";
import { hideTip } from "./charts.js";
import { h } from "./dom.js";
import { detailView, errorView, loadingView, overviewView, RANGES } from "./views.js";

const REFRESH_MS = 30000;
const app = document.getElementById("app");
const updated = document.getElementById("updated");
const VALID_RANGES = new Set(RANGES.map(([k]) => k));

// UI state that must survive a refresh (open tables, raw report disclosure)
const ui = { tables: {}, rawOpen: false };
let token = 0;       // discards responses from a view the user has already left
let timer;
let current = null;  // route being shown, to tell a range change on the same cache from navigation

function parseRoute() {
  const [path, query = ""] = location.hash.replace(/^#/, "").split("?");
  const m = path.match(/^\/cache\/([^/]+)$/);
  const range = new URLSearchParams(query).get("range");
  return m
    ? { name: "detail", guid: decodeURIComponent(m[1]), range: VALID_RANGES.has(range) ? range : "24h" }
    : { name: "overview" };
}

function setRange(guid, range) {
  location.hash = `#/cache/${encodeURIComponent(guid)}?range=${range}`;
}

async function render({ keepFrame = false } = {}) {
  const mine = ++token;
  const route = parseRoute();
  const sameCache = route.name === "detail" && current?.name === "detail" && current.guid === route.guid;
  keepFrame = keepFrame || sameCache;
  current = route;
  hideTip();
  // Refetch keeps the frame: dim the previous render instead of replacing it with a skeleton.
  if (keepFrame) app.classList.add("is-loading");
  else app.replaceChildren(loadingView());
  try {
    let view;
    if (route.name === "overview") {
      view = overviewView(await getCaches());
    } else {
      const [cache, series] = await Promise.all([getCache(route.guid), getSeries(route.guid, route.range)]);
      if (mine !== token) return;
      view = detailView(cache, series, route.range, ui, (r) => setRange(route.guid, r));
    }
    if (mine !== token) return;
    const y = window.scrollY;
    app.replaceChildren(view);
    if (keepFrame) window.scrollTo(0, y);
    updated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    document.title = route.name === "detail" ? `${view.querySelector("h1")?.textContent ?? "Cache"} · Content Cache Metrics` : "Content Cache Metrics";
  } catch (e) {
    if (mine !== token) return;
    const msg = route.name === "detail" && e.status === 404 ? "This cache hasn't reported to this server." : e.message;
    app.replaceChildren(
      errorView(msg),
      route.name === "detail" ? h("p", {}, h("a", { href: "#/", text: "Back to all caches" })) : null);
  } finally {
    if (mine === token) app.classList.remove("is-loading");
  }
}

function schedule() {
  clearInterval(timer);
  timer = setInterval(() => { if (!document.hidden) render({ keepFrame: true }); }, REFRESH_MS);
}

window.addEventListener("hashchange", () => render());
document.addEventListener("visibilitychange", () => { if (!document.hidden) render({ keepFrame: true }); });
document.getElementById("refresh").addEventListener("click", () => render({ keepFrame: true }));
render();
schedule();

getMe().then((me) => {
  if (!me?.auth) return;   // sign-in is off: nothing to show
  const user = document.getElementById("user");
  user.textContent = me.name;
  user.title = me.login;
  user.hidden = false;
  document.getElementById("signout").hidden = false;
});
