/*
  Service worker for Irish Rail Finder.
  It keeps the page, the stations and the map tiles so the app still opens
  with a poor connection or none at all.
*/
const VERSION = "v12";
const SHELL = "shell-" + VERSION;
const DATA = "data-" + VERSION;
const TILES = "tiles-" + VERSION;
const MAX_TILES = 500;

// Everything the page needs to start
const SHELL_FILES = [
  "/",
  "/static/css/styles.css",
  "/static/js/app.js",
  "/static/vendor/leaflet/leaflet.js",
  "/static/vendor/leaflet/leaflet.css",
  "/static/vendor/leaflet/images/layers.png",
  "/static/vendor/leaflet/images/marker-icon.png",
  "/static/icons/icon-192.png",
  "/static/vendor/fonts/overpass-latin-400-normal.woff2",
  "/static/vendor/fonts/overpass-latin-600-normal.woff2",
  "/static/vendor/fonts/overpass-latin-700-normal.woff2",
  "/static/vendor/fonts/overpass-latin-800-normal.woff2",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(SHELL_FILES)));
  self.skipWaiting();
});

// Removes caches from older versions of this file
async function removeOldCaches() {
  const names = await caches.keys();
  for (const name of names) {
    if (name !== SHELL && name !== DATA && name !== TILES) {
      await caches.delete(name);
    }
  }
  await self.clients.claim();
}

self.addEventListener("activate", (event) => {
  event.waitUntil(removeOldCaches());
});

// Fetches from the network and keeps a copy of a good answer
async function fetchAndSave(request, cache) {
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

// Keeps the tile cache from growing forever by deleting the oldest tiles
async function trimTiles(cache) {
  const keys = await cache.keys();
  for (let i = 0; i < keys.length - MAX_TILES; i++) {
    await cache.delete(keys[i]);
  }
}

// Map tiles: use the saved copy if there is one, otherwise fetch and save it
async function savedFirst(request) {
  const cache = await caches.open(TILES);
  const saved = await cache.match(request);
  if (saved) return saved;
  const response = await fetchAndSave(request, cache);
  trimTiles(cache);
  return response;
}

// Station list and rail links: show the saved copy straight away and refresh
// it in the background for next time
async function savedThenRefresh(request) {
  const cache = await caches.open(DATA);
  const saved = await cache.match(request);
  if (saved) {
    fetchAndSave(request, cache).catch(() => {});
    return saved;
  }
  return fetchAndSave(request, cache);
}

// Live data, the page and the static files: try the network first so new
// versions show up straight away, and fall back to the saved copy offline
async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    return await fetchAndSave(request, cache);
  } catch (error) {
    const saved = await cache.match(request);
    if (saved) return saved;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);

  if (url.hostname.endsWith("tile.openstreetmap.org")) {
    event.respondWith(savedFirst(request));
    return;
  }
  if (url.origin !== self.location.origin) return;

  if (url.pathname === "/api/stations/" || url.pathname === "/api/connections/") {
    event.respondWith(savedThenRefresh(request));
  } else if (url.pathname.startsWith("/api/")) {
    event.respondWith(networkFirst(request, DATA));
  } else if (request.mode === "navigate" || url.pathname.startsWith("/static/")) {
    event.respondWith(networkFirst(request, SHELL));
  }
});
