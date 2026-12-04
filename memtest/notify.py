"""Deliver queued completion notifications to a Home Assistant webhook."""
import json
import sys
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class Notifier:
    def __init__(self, url, store, retry=60):
        self.url = (url or '').strip()
        if self.url:
            parsed = urlsplit(self.url)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname:
                raise ValueError('HOME_ASSISTANT_WEBHOOK_URL must be an HTTP or HTTPS URL')
        self.store = store
        self.retry = retry
        self.wake = threading.Event()
        self.closed = False
        self.thread = None
        self.reported = set()

    @property
    def configured(self):
        return bool(self.url)

    def deliver(self):
        """Send pending notifications in order; stop at the first failure."""
        if not self.url:
            return
        for webhook_id, payload in self.store.pending_webhooks():
            request = urllib.request.Request(
                self.url, data=json.dumps(payload).encode(),
                headers={'Content-Type': 'application/json'}, method='POST')
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    response.read()
            except Exception as exc:
                # Exception strings can contain the secret webhook URL.
                detail = f'HTTP {exc.code}' if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
                print(f'Warning: Home Assistant webhook delivery failed ({detail}); will retry.',
                      file=sys.stderr, flush=True)
                # Once per notification, not once per retry.
                if webhook_id not in self.reported:
                    self.reported.add(webhook_id)
                    self._record(payload, f'Notification to Home Assistant failed ({detail}); retrying')
                return
            self.store.mark_delivered(webhook_id)
            self._record(payload, 'Notification sent to Home Assistant')
            print(f'Home Assistant webhook delivered: {payload["event_id"]}', file=sys.stderr, flush=True)

    def _record(self, payload, text):
        test_id = payload.get('test_id')
        if test_id is not None and self.store.test(test_id):
            self.store.add_event(test_id, text)

    def _loop(self):
        while not self.closed:
            self.wake.clear()
            try:
                self.deliver()
            except Exception as exc:
                print(f'Warning: webhook queue error ({type(exc).__name__})', file=sys.stderr, flush=True)
            self.wake.wait(self.retry)

    def start(self):
        if self.url:
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def poke(self):
        self.wake.set()

    def close(self):
        self.closed = True
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=12)
