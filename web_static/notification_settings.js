(() => {
    'use strict';
    const root = document.getElementById('notification-settings');
    if (!root || !root.dataset.publicKey) return;
    const status = document.getElementById('notification-status');
    const enable = document.getElementById('notification-enable');
    const test = document.getElementById('notification-test');
    const disable = document.getElementById('notification-disable');
    let registration, subscription = null, enabled = false, busy = false, available = false;

    function buttons() {
        enable.disabled = busy || !available || enabled || Notification.permission === 'denied';
        test.disabled = busy || !available || !enabled || Notification.permission === 'denied';
        disable.disabled = busy || !available || !subscription;
    }
    function message(text) { status.textContent = text; }
    function applicationKey() {
        const key = root.dataset.publicKey.replace(/-/g, '+').replace(/_/g, '/');
        return Uint8Array.from(atob(key + '='.repeat((4-key.length%4)%4)), c => c.charCodeAt(0));
    }
    async function action(name, device) {
        const res = await fetch('/settings/notifications/' + name, {
            method: 'POST', credentials: 'same-origin',
            body: new URLSearchParams({csrf: root.dataset.csrf, subscription: JSON.stringify(device.toJSON())})
        });
        let data;
        try { data = await res.json(); }
        catch (_) { throw new Error('Session expired or unavailable. Sign in again and retry.'); }
        if (!res.ok) {
            const error = new Error(data.error || 'Notification settings are unavailable.');
            error.status = res.status;
            throw error;
        }
        return data;
    }
    function stateMessage() {
        if (Notification.permission === 'denied') return 'Notifications are blocked. Allow them in your device notification settings.';
        return enabled ? 'Notifications enabled on this device.' : 'Notifications are off on this device.';
    }
    async function initialize() {
        if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
            message('Notifications are unavailable here. On iPhone, open HealthCoach from its Home Screen web app icon.');
            return;
        }
        try {
            await navigator.serviceWorker.register('/notification-worker.js', {scope: '/'});
            // Prepare the worker before the tap so subscription starts directly
            // in the user gesture, not after a network operation.
            registration = await navigator.serviceWorker.ready;
            subscription = await registration.pushManager.getSubscription();
            if (subscription) enabled = (await action('status',subscription)).enabled;
            available = true;
            message(stateMessage());
            buttons();
        } catch (_) {
            message('Could not prepare notifications. Refresh the page or sign in again.');
        }
    }
    enable.addEventListener('click', async () => {
        if (!available || busy) return;
        busy = true; buttons();
        try {
            if (!subscription) {
                subscription = await registration.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:applicationKey()});
            }
            enabled = (await action('enable', subscription)).enabled;
            message(stateMessage());
        } catch (_) {
            enabled = false;
            message(Notification.permission === 'denied' ? stateMessage() :
                'Could not enable notifications. Try again; make sure HealthCoach opens as a Home Screen web app.');
        } finally { busy=false; buttons(); }
    });
    test.addEventListener('click', async () => {
        if (!enabled || busy || !subscription) return;
        busy=true;buttons();
        try {
            await action('test',subscription);
            message('Test accepted by the push service. Check your device for the notification.');
        } catch (error) {
            if (error.status === 404 || error.status === 410) {
                enabled=false;
                if (error.status === 410) {
                    try { await subscription.unsubscribe(); subscription=null; } catch (_) {}
                }
            }
            message(error.message || 'Test could not be sent.');
        } finally { busy=false;buttons(); }
    });
    disable.addEventListener('click', async () => {
        if (!subscription || busy) return;
        busy=true;buttons();
        try {
            await action('disable',subscription);
            enabled=false;
            try {
                await subscription.unsubscribe();
                subscription=null;
                message('Notifications are disabled on this device.');
            } catch (_) {
                message('HealthCoach has disabled notifications. You can also remove permission in your device settings.');
            }
        } catch (error) { message(error.message || 'Could not disable notifications. Try again.'); }
        finally { busy=false;buttons(); }
    });
    initialize();
})();
