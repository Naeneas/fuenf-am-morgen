// Offline-Cache vorerst abgeschaltet: dieser Worker loescht sich selbst und alle Caches.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((k) => Promise.all(k.map((c) => caches.delete(c))))
      .then(() => self.registration.unregister())
  );
});
