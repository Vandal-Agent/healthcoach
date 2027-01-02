/* No private caching, background sync, or health data. Phase one displays only a generic test. */
self.addEventListener('push', event => {
    event.waitUntil(self.registration.showNotification('HealthCoach', {
        body: 'Test notification received.',
        icon: '/web_static/icon.png',
        tag: 'healthcoach-test'
    }));
});
self.addEventListener('notificationclick', event => {
    event.notification.close();
    event.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(clients => {
        const existing = clients.find(client => new URL(client.url).origin === self.location.origin);
        return existing ? existing.focus() : self.clients.openWindow('/');
    }));
});
