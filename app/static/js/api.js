// The session ended (or never started): sign in, then come back to the same view.
export function signIn() {
  const here = location.pathname + location.search + location.hash;
  location.assign(`/auth/login?next=${encodeURIComponent(here)}`);
  return new Promise(() => {});   // the page is leaving; don't render an error meanwhile
}

async function getJSON(path) {
  const res = await fetch(path, { headers: { accept: "application/json" } });
  if (res.status === 401) return signIn();
  if (!res.ok) {
    const err = new Error(res.status === 404 ? "Not found" : `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const getCaches = () => getJSON("/api/caches");
export const getCache = (guid) => getJSON(`/api/caches/${encodeURIComponent(guid)}`);
export const getSeries = (guid, range) =>
  getJSON(`/api/caches/${encodeURIComponent(guid)}/series?range=${encodeURIComponent(range)}`);

// Who is signed in: { name, login, auth }. auth is false when sign-in is off (local development).
export async function getMe() {
  const res = await fetch("/auth/me", { headers: { accept: "application/json" } });
  return res.ok ? res.json() : null;
}
