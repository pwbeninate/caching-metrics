import {
  getCache, getCaches, getMe, getRegistry, getSeries, issueToken, registerCache, renameCache, revokeCache, revokeToken,
} from "./api.js";
import { hideTip } from "./charts.js";
import { h } from "./dom.js";
import { detailView, errorView, loadingView, overviewView, RANGES, registryView } from "./views.js";

const REFRESH_MS = 30000;
const app = document.getElementById("app");
const updated = document.getElementById("updated");
const VALID_RANGES = new Set(RANGES.map(([k]) => k));

// UI state that must survive a refresh (open tables, raw report disclosure, the registry form).
// registry.issued holds a just-issued token; it's dropped as soon as the user leaves the page.
const ui = { tables: {}, rawOpen: false, registry: { draft: { name: "", notes: "" }, issued: null, error: null } };
let token = 0;       // discards responses from a view the user has already left
let timer;
let current = null;  // route being shown, to tell a range change on the same cache from navigation

function parseRoute() {
  const [path, query = ""] = location.hash.replace(/^#/, "").split("?");
  if (path === "/registry") return { name: "registry" };
  const m = path.match(/^\/cache\/(\d+)$/);
  const range = new URLSearchParams(query).get("range");
  return m
    ? { name: "detail", id: m[1], range: VALID_RANGES.has(range) ? range : "24h" }
    : { name: "overview" };
}

function setRange(id, range) {
  location.hash = `#/cache/${encodeURIComponent(id)}?range=${range}`;
}

const TITLES = { registry: "Manage caches" };

async function render({ keepFrame = false } = {}) {
  const mine = ++token;
  const route = parseRoute();
  const sameCache = route.name === "detail" && current?.name === "detail" && current.id === route.id;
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
    } else if (route.name === "registry") {
      view = registryView(await getRegistry(), ui.registry, actions);
    } else {
      const [cache, series] = await Promise.all([getCache(route.id), getSeries(route.id, route.range)]);
      if (mine !== token) return;
      view = detailView(cache, series, route.range, ui, (r) => setRange(route.id, r));
    }
    if (mine !== token) return;
    const y = window.scrollY;
    app.replaceChildren(view);
    if (keepFrame) window.scrollTo(0, y);
    updated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    const title = route.name === "detail" ? view.querySelector("h1")?.textContent ?? "Cache" : TITLES[route.name];
    document.title = title ? `${title} · Content Cache Metrics` : "Content Cache Metrics";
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

// ---- registry actions --------------------------------------------------------------
async function act(fn, { showIssued = false } = {}) {
  ui.registry.error = null;
  try {
    await fn();
  } catch (e) {
    ui.registry.error = e.message;
  }
  await render({ keepFrame: true });
  // A new URL appears at the top of the page: move focus (and the view) there.
  if (showIssued && ui.registry.issued) app.querySelector(".issued")?.focus();
}

const actions = {
  register: () => act(async () => {
    const { name, notes } = ui.registry.draft;
    ui.registry.issued = await registerCache(name.trim(), notes.trim());
    ui.registry.draft = { name: "", notes: "" };
  }, { showIssued: true }),
  newToken: (c) => act(async () => { ui.registry.issued = await issueToken(c.id); }, { showIssued: true }),
  rename: (c) => {
    const name = window.prompt(`New name for ${c.name}`, c.name)?.trim();
    if (name && name !== c.name) act(() => renameCache(c.id, name));
  },
  revokeToken: (c, t) => {
    if (window.confirm(`Revoke token ${t.id} of ${c.name}? Reports sent with it will be refused.`)) {
      act(() => revokeToken(c.id, t.id));
    }
  },
  revokeCache: (c) => {
    if (window.confirm(`Revoke ${c.name}? It can't report again through any of its tokens, and this can't be undone. Its reports are kept.`)) {
      act(() => revokeCache(c.id));
    }
  },
  dismiss: () => { ui.registry.issued = null; render({ keepFrame: true }); },
};

// The registry page isn't refreshed on a timer: it would wipe what's being typed.
const refreshable = () => !document.hidden && parseRoute().name !== "registry";

function schedule() {
  clearInterval(timer);
  timer = setInterval(() => { if (refreshable()) render({ keepFrame: true }); }, REFRESH_MS);
}

window.addEventListener("hashchange", () => {
  if (parseRoute().name !== "registry") ui.registry.issued = null;
  render();
});
document.addEventListener("visibilitychange", () => { if (refreshable()) render({ keepFrame: true }); });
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
