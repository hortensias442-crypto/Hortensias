// Danané Go — service worker : reçoit les notifications push, même application fermée.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data.json(); } catch { d = { title: 'Danané Go', body: e.data ? e.data.text() : '' }; }
  e.waitUntil((async () => {
    // Si la page est ouverte, elle joue le son et se met à jour tout de suite.
    const pages = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    pages.forEach(c => c.postMessage({ type: 'push', key: d.key, st: d.st, title: d.title, body: d.body, urgent: !!d.urgent }));
    // Une notification doit toujours s'afficher (obligatoire sur iPhone, sinon l'abonnement est coupé).
    await self.registration.showNotification(d.title || 'Danané Go', {
      body: d.body || '',
      icon: '/icon-192.png',
      badge: '/icon-192.png',
      tag: d.key || 'danane-go',
      renotify: true,
      vibrate: d.urgent ? [400, 200, 400, 200, 600] : [300, 150, 300],
      requireInteraction: !!d.urgent,
      data: { url: d.url || '/' }
    });
  })());
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || '/', self.location.origin);
  e.waitUntil((async () => {
    const pages = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of pages) {
      if (new URL(c.url).pathname === url.pathname && 'focus' in c) return c.focus();
    }
    return self.clients.openWindow(url.href);
  })());
});
