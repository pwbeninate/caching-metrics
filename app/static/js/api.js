async function getJSON(path) {
  const res = await fetch(path, { headers: { accept: "application/json" } });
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
