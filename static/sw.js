const CACHE_NAME = 'ada-m-pwa-v14-push';
const APP_SHELL = [
  '/',
  '/static/manifest.webmanifest',
  '/static/ada-m-icon.svg?v=12'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key.startsWith('ada-m-pwa-') && key !== CACHE_NAME).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then(response => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then(cache => cache.put('/', copy));
          }
          return response;
        })
        .catch(async () => (await caches.match('/')) || Response.error())
    );
    return;
  }

  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(request).then(cached => cached || fetch(request).then(response => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
        }
        return response;
      }))
    );
  }
});

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) {}
  const title = String(data.title || 'Aviso da ADA-M').slice(0, 100);
  const body = String(data.body || 'Você recebeu um novo comunicado.').slice(0, 500);
  const target = typeof data.url === 'string' && data.url.startsWith('/') && !data.url.startsWith('//') && !data.url.includes(String.fromCharCode(92)) ? data.url : '/';
  event.waitUntil(self.registration.showNotification(title, {
    body,
    icon: '/static/ada-m-icon.svg?v=13',
    badge: '/static/ada-m-icon.svg?v=13',
    tag: data.id ? 'ada-m-announcement-' + data.id : 'ada-m-announcement',
    data: { url: target, id: data.id || null },
    renotify: false
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = event.notification.data && event.notification.data.url;
  const url = new URL(typeof target === 'string' && target.startsWith('/') && !target.startsWith('//') && !target.includes(String.fromCharCode(92)) ? target : '/', self.location.origin).href;
  event.waitUntil((async () => {
    const clientsList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of clientsList) {
      if (client.url.startsWith(self.location.origin) && 'focus' in client) {
        await client.navigate(url);
        return client.focus();
      }
    }
    if (self.clients.openWindow) return self.clients.openWindow(url);
  })());
});
