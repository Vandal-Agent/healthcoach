/* Fixed reminder codes, no private caching or background health reads. */
const messages = {
    'checkin-both': ['Weight and sleep have not been recorded today.', '/inputs'],
    'checkin-weight': ['Weight has not been recorded today.', '/inputs#weight-entry'],
    'checkin-sleep': ['Sleep has not been recorded today.', '/inputs#sleep-entry'],
    'meals-both': ['Breakfast and lunch have not been logged yet.', '/log-food'],
    'meals-breakfast': ['Breakfast has not been logged yet.', '/log-food'],
    'meals-lunch': ['Lunch has not been logged yet.', '/log-food'],
    'steps-low': ['Time for a step check-in. You are below halfway to your goal.', '/health'],
    'goals-both': ['Your personal goals and workout still need attention today.', '/inputs'],
    'goals-personal': ['You have unfinished personal goals today.', '/inputs#personal-goals'],
    'goals-workout': ['Your workout has not been recorded today.', '/exercise#workout']
};
const allowed = new Set(['/', ...Object.values(messages).map(message => message[1])]);
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
    let kind;
    try { kind = event.data?.json()?.kind; } catch (_) {}
    const known = typeof kind === 'string' && Object.prototype.hasOwnProperty.call(messages, kind);
    const [body, url] = known ? messages[kind] : ['Test notification received.', '/'];
    event.waitUntil(self.registration.showNotification('HealthCoach', {
        body,
        icon: '/web_static/icon.png',
        tag: known ? 'healthcoach-' + kind.split('-')[0] : 'healthcoach-test',
        data: {url}
    }));
});
self.addEventListener('notificationclick', event => {
    event.notification.close();
    const requested = event.notification.data?.url;
    const url = allowed.has(requested) ? requested : '/';
    event.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(async clients => {
        const existing = clients.find(client => new URL(client.url).origin === self.location.origin);
        if (existing) {
            try {
                const moved = await existing.navigate(url);
                return (moved || existing).focus();
            } catch (_) { return self.clients.openWindow(url); }
        }
        return self.clients.openWindow(url);
    }));
});
