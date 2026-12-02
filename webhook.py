"""Persist and deliver MemTest86 completion notifications to Home Assistant."""
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from uuid import uuid4

FINISHED = {'finished_successfully', 'finished_failed'}
RUNNING = {'running_no_errors', 'running_errors'}


class CompletionWebhook:
    def __init__(self, url, directory):
        self.url = url.strip() if url else ''
        self.path = Path(directory) / '.webhook-state.json'
        self.state = {'completed': False, 'pending': []}
        if not self.url:
            return
        parsed = urlsplit(self.url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            raise ValueError('HOME_ASSISTANT_WEBHOOK_URL must be an HTTP or HTTPS URL')
        if self.path.exists():
            try:
                state = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(state.get('completed'), bool) or not isinstance(state.get('pending'), list):
                    raise ValueError('invalid webhook state')
                self.state = state
            except (OSError, ValueError, AttributeError) as exc:
                raise RuntimeError('Cannot read webhook delivery state; check .webhook-state.json') from exc

    def save(self):
        temporary = self.path.with_suffix('.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as file:
                json.dump(self.state, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def observe(self, result):
        if not self.url:
            return
        status = result.get('state')
        if status in RUNNING and self.state['completed']:
            self.state['completed'] = False
            self.save()
        elif status in FINISHED and not self.state['completed']:
            event = {
                'event': 'memtest_finished',
                'event_id': str(uuid4()),
                'timestamp': result.get('timestamp'),
                'state': status,
                'pass_percent': result.get('pass_percent'),
                'error_count': result.get('error_count'),
                'reason': result.get('reason'),
            }
            self.state['pending'].append(event)
            self.state['completed'] = True
            self.save()

    def deliver(self):
        if not self.url:
            return
        while self.state['pending']:
            event = self.state['pending'][0]
            request = urllib.request.Request(
                self.url, data=json.dumps(event).encode('utf-8'),
                headers={'Content-Type': 'application/json'}, method='POST')
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    if not 200 <= response.status < 300:
                        raise RuntimeError(f'HTTP {response.status}')
            except (OSError, urllib.error.URLError, RuntimeError) as exc:
                # Exception strings can contain the secret webhook URL.
                if isinstance(exc, urllib.error.HTTPError):
                    detail = f'HTTP {exc.code}'
                elif isinstance(exc, RuntimeError):
                    detail = str(exc)
                else:
                    detail = type(exc).__name__
                print(f'Warning: Home Assistant webhook delivery failed ({detail}); will retry.', file=sys.stderr, flush=True)
                return
            self.state['pending'].pop(0)
            self.save()
            print(f'Home Assistant webhook delivered: {event["event_id"]}', file=sys.stderr, flush=True)
