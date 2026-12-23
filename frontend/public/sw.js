self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(clients.claim());
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: 'LTL TV', body: event.data ? event.data.text() : '' };
  }

  const title = data.title || 'LTL TV';
  const options = {
    body: data.body || '',
    // Android Chrome can't rasterize SVG for notification icons — falls back to
    // a blank circle. Use PNG here; the SVG stays as the favicon source.
    icon: data.icon || '/notification-icon-512.png',
    // Status-bar icon: Android keeps only the alpha channel, so it must be a
    // white shape on transparent — the opaque app icon shows as a white blob.
    badge: '/notification-badge-96.png',
    image: data.image || undefined,
    data: { url: data.url || '/', campaignId: data.campaign_id || null },
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

// The browser renewed or dropped the subscription (keys rotated, expired):
// subscribe again and record the new one, or no push would reach this browser.
self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    const res = await fetch('/api/v1/notifications/vapid-public-key/');
    const { public_key: publicKey } = await res.json();
    if (!publicKey) return;
    const padding = '='.repeat((4 - (publicKey.length % 4)) % 4);
    const raw = atob((publicKey + padding).replace(/-/g, '+').replace(/_/g, '/'));
    const subscription = await self.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: Uint8Array.from([...raw].map((c) => c.charCodeAt(0))),
    });
    const json = subscription.toJSON();
    await fetch('/api/v1/notifications/subscribe/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint: json.endpoint, keys: json.keys, locale: 'fr' }),
    });
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const { url, campaignId } = event.notification.data || {};
  // Absolute, so it compares with open tabs' URLs (relative paths in payloads).
  const targetUrl = new URL(url || '/', self.location.origin).href;

  event.waitUntil((async () => {
    if (campaignId) {
      try {
        await fetch(`/api/v1/notifications/campaigns/${campaignId}/click/`, { method: 'POST' });
      } catch (e) {
        // Best-effort click tracking — ignore network failures.
      }
    }

    const allClients = await clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of allClients) {
      if (client.url === targetUrl && 'focus' in client) {
        return client.focus();
      }
    }
    if (clients.openWindow) {
      return clients.openWindow(targetUrl);
    }
  })());
});
