// Nexvra HRMS service worker.
//
// Caching strategy (privacy-first):
//  - HTML navigations: network-first and NEVER stored, so no signed-in page is ever served
//    from the cache to another person on a shared device. Offline -> the static /offline page.
//  - Build assets under /_next/static/: cache-first. Those filenames are content-hashed, so a
//    cached entry can never go stale in a way that breaks a newer build.
//  - Brand, icons and the manifest: stale-while-revalidate (small, stable, non-private).
//  - /api/*, anything non-GET and any other origin: not intercepted, never cached. This keeps
//    private HR data out of the Cache Storage entirely.
//
// Updates: a new worker installs and WAITS (no automatic skipWaiting). The page offers a
// "Reload" action, then the new worker takes over and the page reloads, so old and new chunk
// files are never mixed. Clients that never reload keep working on the cache they already have.
//
// Web Push: `push` shows a desktop notification built only from the server payload
// (title/body/tag/url); `notificationclick` focuses or opens the app at the deep link.

const VERSION = "nexvra-hrms-v2";
const SHELL_CACHE = `${VERSION}-shell`;
const ASSET_CACHE = `${VERSION}-assets`;
const OFFLINE_URL = "/offline";
const ICON = "/icons/icon-192.png";

const PRECACHE = [
  OFFLINE_URL,
  "/manifest.json",
  ICON,
  "/icons/icon-512.png",
  "/icons/maskable-192.png",
  "/icons/maskable-512.png",
  "/icons/apple-touch-icon.png",
  "/brand/nexvra-logo.svg",
];

// Paths whose responses are content-hashed and therefore safe to serve cache-first.
const IMMUTABLE_PREFIXES = ["/_next/static/"];
// Small, stable, non-private assets: serve from cache and refresh in the background.
const REVALIDATE_PREFIXES = ["/icons/", "/brand/", "/manifest.json"];

const startsWithAny = (pathname, prefixes) => prefixes.some((prefix) => pathname.startsWith(prefix));

self.addEventListener("install", (event) => {
  // Each entry is cached on its own: one missing file must not fail the whole installation.
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      await Promise.all(
        PRECACHE.map((url) => cache.add(new Request(url, { cache: "reload" })).catch(() => undefined)),
      );
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([SHELL_CACHE, ASSET_CACHE]);
      const keys = await caches.keys();
      await Promise.all(keys.filter((key) => !keep.has(key)).map((key) => caches.delete(key)));
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

async function networkFirstNavigation(request) {
  try {
    return await fetch(request);
  } catch {
    const cached = await caches.match(OFFLINE_URL, { cacheName: SHELL_CACHE });
    if (cached) return cached;
    return new Response("<h1>You are offline</h1>", {
      status: 503,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    });
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(ASSET_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  // Only store complete, successful, same-origin responses.
  if (response.ok && response.status === 200 && response.type === "basic") {
    cache.put(request, response.clone()).catch(() => undefined);
  }
  return response;
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(SHELL_CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok && response.status === 200) cache.put(request, response.clone()).catch(() => undefined);
      return response;
    })
    .catch(() => undefined);
  return cached || (await network) || Response.error();
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Private API traffic (HR data, auth, files) is never intercepted or cached.
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirstNavigation(request));
    return;
  }
  if (startsWithAny(url.pathname, IMMUTABLE_PREFIXES)) {
    event.respondWith(cacheFirst(request));
    return;
  }
  if (startsWithAny(url.pathname, REVALIDATE_PREFIXES)) {
    event.respondWith(staleWhileRevalidate(request));
  }
});

// --- Web Push ------------------------------------------------------------------

function safePushPayload(event) {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const text = (value, fallback = "") => (typeof value === "string" && value.trim() ? value : fallback);
  // The payload comes from our backend, but never trust it blindly: only relative deep links.
  const url = text(data.url, "/notifications");
  return {
    title: text(data.title, "Nexvra HRMS").slice(0, 120),
    body: text(data.body).slice(0, 300),
    tag: text(data.tag, "nexvra-hrms").slice(0, 64),
    url: url.startsWith("/") && !url.startsWith("//") ? url : "/notifications",
  };
}

self.addEventListener("push", (event) => {
  const { title, body, tag, url } = safePushPayload(event);
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      tag,
      data: { url },
      icon: ICON,
      badge: ICON,
      renotify: false,
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const raw = event.notification.data && event.notification.data.url;
  const target = new URL(typeof raw === "string" && raw.startsWith("/") ? raw : "/notifications", self.location.origin).href;

  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of windows) {
        if (client.url.startsWith(self.location.origin)) {
          await client.focus();
          if (typeof client.navigate === "function") {
            try {
              await client.navigate(target);
            } catch {
              // A client that cannot be navigated stays focused; the user can click through.
            }
          }
          return;
        }
      }
      await self.clients.openWindow(target);
    })(),
  );
});
