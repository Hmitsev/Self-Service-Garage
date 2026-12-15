self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) { data = {body: event.data ? event.data.text() : ''}; }
  const title = data.title || 'Self-Service Garage';
  const options = {body: data.body || 'Имате ново известие.', tag: 'garage-' + Date.now(), data: {url: '/'}};
  event.waitUntil(self.registration.showNotification(title, options));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.matchAll({type: 'window', includeUncontrolled: true}).then(async windows => {
    const origin = self.location.origin;
    for (const win of windows) {
      if (new URL(win.url).origin === origin) { await win.focus(); return; }
    }
    return clients.openWindow(origin + '/');
  }));
});
