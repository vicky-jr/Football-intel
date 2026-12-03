"use strict";

const CACHE_NAME = "football-intel-shell-v1";
const SHELL_ASSETS = [
  "/app",
  "/static/styles.css",
  "/static/app.js",
  "/static/ai-research.js",
  "/static/manifest.webmanifest",
  "/static/icon.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key.startsWith("football-intel-shell-") && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Never cache account data, bookmaker observations, AI requests, or API responses.
  if (url.pathname.startsWith("/api/") ||
      url.pathname.startsWith("/docs") ||
      url.pathname.startsWith("/openapi")) return;

  if (SHELL_ASSETS.includes(url.pathname)) {
    event.respondWith(
      caches.match(request).then((cached) => cached || fetch(request))
    );
    return;
  }

  if (request.mode === "navigate" && url.pathname === "/app") {
    event.respondWith(
      fetch(request).catch(() => caches.match("/app"))
    );
  }
});
