const CACHE_NAME = 'ada-m-pwa-v16-live-announcements';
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
  const id = Number.isSafeInteger(Number(data.id)) && Number(data.id) > 0 ? String(Number(data.id)) : '';
  event.waitUntil((async () => {
    await self.registration.showNotification(title, {
      body,
      icon: '/static/ada-m-icon.svg?v=13',
      badge: '/static/ada-m-icon.svg?v=13',
      tag: id ? 'ada-m-announcement-' + id : 'ada-m-announcement',
      data: { id },
      renotify: false
    });

    // Se a ADA-M já estiver aberta, avisa a página sem exigir recarga ou clique.
    if (id) {
      const clientsList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const client of clientsList) {
        client.postMessage({ type: 'ADA_ANNOUNCEMENT_PUSH', id });
      }
    }
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const id = event.notification.data && event.notification.data.id;
  const target = new URL('/', self.location.origin);
  if (id && /^\d+$/.test(String(id))) target.searchParams.set('adaAnnouncement', String(id));

  event.waitUntil((async () => {
    const clientsList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of clientsList) {
      if (client.url.startsWith(self.location.origin) && 'focus' in client) {
        await client.navigate(target.href);
        return client.focus();
      }
    }
    if (self.clients.openWindow) return self.clients.openWindow(target.href);
  })());
});