// ReRouter service worker: the app opens even with a bad connection.
// Pages, scripts and map data: network first, the last good copy when offline.
// Map tiles: cached as they load (up to 400), so areas you've looked at still draw offline.
const VERSION = "rr-v6";
// Only files whose names never change are kept up front; the app's own scripts and styles are
// always fetched fresh while online and kept only as an offline fallback.
const SHELL = ["/static/vendor/leaflet.css", "/static/vendor/leaflet.js", "/static/vendor/chart.umd.min.js",
  "/static/icons/icon-192.png", "/manifest.webmanifest"];
const CACHEABLE_API = ["/api/v2/info", "/api/v2/network/main", "/api/v2/network/basemap", "/api/v2/external/providers"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => !k.startsWith(VERSION)).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function networkFirst(req) {
  const cache = await caches.open(VERSION);
  try {
    const res = await fetch(req, { cache: "no-cache" }); // always ask the server, never a stale browser copy
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch (err) {
    const hit = await cache.match(req, { ignoreSearch: req.mode === "navigate" });
    if (hit) return hit;
    throw err;
  }
}

async function tile(req) {
  const cache = await caches.open(`${VERSION}-tiles`);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok || res.type === "opaque") {
    cache.put(req, res.clone());
    cache.keys().then((keys) => { if (keys.length > 400) keys.slice(0, keys.length - 400).forEach((k) => cache.delete(k)); });
  }
  return res;
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return; // plans, reports and trips always go to the server
  const url = new URL(req.url);
  if (url.hostname.endsWith("tile.openstreetmap.org")) { e.respondWith(tile(req)); return; }
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api/") && !CACHEABLE_API.includes(url.pathname)) return;
  if (["/metrics", "/healthz", "/ops", "/api/v2/ops"].includes(url.pathname)) return;
  e.respondWith(networkFirst(req));
});
