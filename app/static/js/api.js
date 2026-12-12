// The session ended (or never started): sign in, then come back to the same view.
export function signIn() {
  const here = location.pathname + location.search + location.hash;
  location.assign(`/auth/login?next=${encodeURIComponent(here)}`);
  return new Promise(() => {});   // the page is leaving; don't render an error meanwhile
}

/** The server's reason, for a person: a string detail, or the first validation message. */
function reason(body, status) {
  const d = body?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d[0]?.msg) return d[0].msg;
  return status === 404 ? "Not found" : `Request failed (${status})`;
}

async function request(method, path, body) {
  const init = { method, headers: { accept: "application/json" } };
  if (body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  if (res.status === 401) return signIn();
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = new Error(reason(data, res.status));
    err.status = res.status;
    throw err;
  }
  return data;
}

const getJSON = (path) => request("GET", path);

export const getCaches = () => getJSON("/api/caches");
export const getCache = (id) => getJSON(`/api/caches/${encodeURIComponent(id)}`);
export const getSeries = (id, range) =>
  getJSON(`/api/caches/${encodeURIComponent(id)}/series?range=${encodeURIComponent(range)}`);

// Registry. Changes are same-origin requests: the browser sends Origin, which the server checks.
export const getRegistry = () => getJSON("/api/registry");
export const registerCache = (name, notes) => request("POST", "/api/registry", { name, notes });
export const renameCache = (id, name) => request("PATCH", `/api/registry/${id}`, { name });
export const revokeCache = (id) => request("POST", `/api/registry/${id}/revoke`);
export const issueToken = (id) => request("POST", `/api/registry/${id}/tokens`);
export const revokeToken = (id, tokenId) => request("POST", `/api/registry/${id}/tokens/${tokenId}/revoke`);

// Who is signed in: { name, login, auth }. auth is false when sign-in is off (local development).
export async function getMe() {
  const res = await fetch("/auth/me", { headers: { accept: "application/json" } });
  return res.ok ? res.json() : null;
}
