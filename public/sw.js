const CACHE_NAME = 'clocksimulator-v1.5.9';
const ASSETS = [
  '/',
  '/digital/',
  '/privacy',
  '/TOS',
  '/manifest.json',
  '/apple-touch-icon.png',
  '/android-chrome-192x192.png',
  '/android-chrome-512x512.png'
];
const LEGACY_PAGE_ALIASES = {
  '/privacy.html': '/privacy',
  '/privacy/': '/privacy',
  '/TOS.html': '/TOS',
  '/TOS/': '/TOS'
};
const PRECACHE_PATHS = new Set(ASSETS);
const MAX_RUNTIME_ENTRIES = 64;

function trimRuntimeCache(cache) {
  return cache.keys().then(function (requests) {
    const runtimeRequests = requests.filter(function (request) {
      const url = new URL(request.url);
      return !PRECACHE_PATHS.has(url.pathname + url.search);
    });
    if (runtimeRequests.length <= MAX_RUNTIME_ENTRIES) {
      return;
    }
    const excess = runtimeRequests.length - MAX_RUNTIME_ENTRIES;
    return Promise.all(
      runtimeRequests.slice(0, excess).map(function (request) {
        return cache.delete(request);
      })
    );
  });
}

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(ASSETS);
    })
  );
  self.skipWaiting();
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys
          .filter(function (key) {
            return key !== CACHE_NAME && key.indexOf('clocksimulator-v') === 0;
          })
          .map(function (key) { return caches.delete(key); })
      );
    })
  );
  self.clients.claim();
});

self.addEventListener('fetch', function (event) {
  if (event.request.method !== 'GET') {
    return;
  }

  const requestUrl = new URL(event.request.url);
  if (requestUrl.origin !== self.location.origin) {
    return;
  }

  if (event.request.mode === 'navigate') {
    event.respondWith(
      fetch(event.request).catch(function () {
        const cacheKey = LEGACY_PAGE_ALIASES[requestUrl.pathname] || event.request;
        return caches.open(CACHE_NAME).then(function (cache) {
          return cache.match(cacheKey, { ignoreSearch: true }).then(function (cached) {
            if (cached) {
              return cached;
            }
            if (requestUrl.pathname === '/digital' || requestUrl.pathname.indexOf('/digital/') === 0) {
              return cache.match('/digital/');
            }
            return cache.match('/');
          });
        });
      })
    );
    return;
  }

  event.respondWith(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.match(event.request).then(function (cached) {
        return cached || fetch(event.request).then(function (response) {
          if (!response.ok) {
            return response;
          }
          return Promise.resolve().then(function () {
            return cache.put(event.request, response.clone()).then(function () {
              return trimRuntimeCache(cache);
            });
          }).catch(function () { }).then(function () {
            return response;
          });
        });
      });
    }, function () {
      return fetch(event.request);
    })
  );
});
