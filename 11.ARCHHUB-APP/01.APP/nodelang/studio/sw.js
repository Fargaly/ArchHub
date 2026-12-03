/* ArchHub on any device (phone train T2): notifications only. The Studio itself always comes live from a PC of the
   account, so nothing is cached here. */
const worker = globalThis;
worker.addEventListener('push', event => {
  let note = {title: 'ArchHub', body: '', url: '/studio/'};
  try { note = Object.assign(note, event.data ? event.data.json() : {}); } catch (_) { note.body = event.data.text(); }
  event.waitUntil(worker.registration.showNotification(note.title, {body: note.body, icon: '/favicon.svg',
    badge: '/favicon.svg', tag: 'archhub-' + (note.title || ''), data: {url: note.url || '/studio/'}}));
});
worker.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/studio/';
  event.waitUntil(worker.clients.matchAll({type: 'window', includeUncontrolled: true}).then(open => {
    const studio = open.find(client => new URL(client.url).pathname.startsWith('/studio/'));
    return studio ? studio.focus() : worker.clients.openWindow(url);
  }));
});
