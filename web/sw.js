// Netz zuerst, Cache nur als Notfall (offline). Alte Caches werden geloescht.
const CACHE = "fuenf-v5";

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  if (/\.(png|webmanifest)(\?|$)/.test(new URL(e.request.url).pathname + new URL(e.request.url).search)) return;
  e.respondWith(
    fetch(e.request, { cache: "no-store" })
      .then((r) => {
        const copy = r.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return r;
      })
      .catch(() => caches.match(e.request))
  );
});
