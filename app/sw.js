// Homebase service worker: offline copy of the phone app + notifications from the Pi.
const CACHE = 'homebase-v4';
const SHELL = ['/m', '/checkin.js', '/training.js', '/body.json', '/manifest.webmanifest', '/icon-192.png', '/apple-touch-icon.png',
  '/fonts.css', '/fonts/inter-latin.woff2', '/fonts/space-grotesk-latin.woff2'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// Network first, cached copy when the Pi can't be reached. Only the page and the
// read-only data the tabs show are kept; anything you log always goes live.
const KEEP = /^\/(m|api\/hub|api\/trends\/[a-z]+|api\/money(\/[a-z]+)?|api\/music\/stats|api\/recap|api\/forecast|api\/truck|api\/training)$/;
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const path = u.pathname.replace(/\/$/, '') || '/';
  if (path.startsWith('/fonts/')) {  // fonts don't change: use the saved copy, fetch only once
    e.respondWith(caches.open(CACHE).then(async (c) => {
      const hit = await c.match(path);
      if (hit) return hit;
      const res = await fetch(e.request);
      if (res.ok) c.put(path, res.clone());
      return res;
    }));
    return;
  }
  if (!KEEP.test(path) && !SHELL.includes(path)) return;
  const key = path;  // ignore query strings so ?do= links still open offline
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const res = await fetch(e.request, { cache: 'no-store' });
      if (res.ok) {
        const copy = res.clone();
        const h = new Headers(copy.headers); h.set('X-Homebase-Saved', String(Date.now()));
        cache.put(key, new Response(await copy.blob(), { status: 200, headers: h }));
      }
      return res;
    } catch (err) {
      const hit = await cache.match(key);
      if (hit) {
        const h = new Headers(hit.headers); h.set('X-Homebase-Offline', '1');
        return new Response(await hit.blob(), { status: 200, headers: h });
      }
      throw err;
    }
  })());
});

self.addEventListener('push', (e) => {
  let d = {};
  try { d = e.data.json(); } catch (_) { d = { title: 'Homebase', body: e.data ? e.data.text() : '' }; }
  const opts = { body: d.body || '', icon: '/icon-192.png', badge: '/icon-192.png',
    data: { url: d.url || '/m', actions: d.actions || [] }, tag: d.tag || undefined };
  if ((d.actions || []).length) opts.actions = d.actions.map((a) => ({ action: a.action, title: a.title }));
  e.waitUntil(self.registration.showNotification(d.title || 'Homebase', opts));
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const data = e.notification.data || {};
  const act = (data.actions || []).find((a) => a.action === e.action);
  if (act) {  // button tapped (Android / desktop): do it without opening the app
    e.waitUntil(fetch(act.path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: act.body || '{}' }));
    return;
  }
  const url = new URL(data.url || '/m', location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((wins) => {
    for (const w of wins) if (w.url.includes('/m')) { w.focus(); return w.navigate(url); }
    return self.clients.openWindow(url);
  }));
});
