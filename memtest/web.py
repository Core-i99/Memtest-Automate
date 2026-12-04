"""HTTP interface: static pages and a small JSON API."""
import json
from pathlib import Path
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .runner import Busy

STATIC = Path(__file__).resolve().parent / 'static'
ASSETS = {'/static/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/static/style.css': ('style.css', 'text/css; charset=utf-8')}
MAX_LABEL = 100
MAX_DESCRIPTION = 4000
# Room for a full description even if every character is sent JSON-escaped.
MAX_BODY = 64 * 1024
ID = r'([1-9]\d{0,9})'


def details(body):
    """The label and description present in a request, tidied; None if invalid."""
    values = {}
    for key, limit in (('label', MAX_LABEL), ('description', MAX_DESCRIPTION)):
        if key in body:
            if not isinstance(body[key], str):
                return None
            values[key] = body[key].replace('\r\n', '\n').strip()[:limit]
    return values


class App:
    def __init__(self, settings, store, runner, power_status, notifier):
        self.settings = settings
        self.store = store
        self.runner = runner
        self.power_status = power_status
        self.notifier = notifier
        runner.power_changed = power_status.invalidate
        self.token = secrets.token_urlsafe(32)

    def status(self):
        return {'now': time.time(), 'tests': self.store.tests(), 'power': self.power_status.get(),
                'interval': self.settings.interval, 'snapshot_interval': self.settings.snapshot_interval,
                'webhook_configured': self.notifier.configured}

    def detail(self, test_id):
        test = self.store.test(test_id)
        if not test:
            return None
        return {'test': test, 'screenshots': self.store.screenshots(test_id), 'events': self.store.events(test_id),
                'has_latest': self.store.latest_path(test_id).is_file()}


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    @property
    def app(self):
        return self.server.app

    def valid_host(self):
        # When deliberately listening beyond loopback, clients may use any
        # name or address, so only a loopback server checks the Host header.
        if self.server.server_address[0] != '127.0.0.1':
            return True
        port = self.server.server_port
        return self.headers.get('Host', '').lower() in (f'127.0.0.1:{port}', f'localhost:{port}')

    def reply(self, status, content_type, data, cache='no-store'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, value):
        self.reply(status, 'application/json', json.dumps(value).encode())

    def error(self, status, message):
        self.json(status, {'error': message})

    def image(self, path, cache='no-store'):
        try:
            data = path.read_bytes()
        except OSError:
            return self.error(404, 'No screenshot available')
        self.reply(200, 'image/png', data, cache)

    def do_GET(self):
        if not self.valid_host():
            return self.error(403, 'Forbidden')
        path = urlsplit(self.path).path
        if path == '/':
            html = (STATIC / 'index.html').read_text(encoding='utf-8').replace('__CSRF_TOKEN__', self.app.token)
            return self.reply(200, 'text/html; charset=utf-8', html.encode())
        if path in ASSETS:
            name, content_type = ASSETS[path]
            return self.reply(200, content_type, (STATIC / name).read_bytes())
        if path == '/api/status':
            return self.json(200, self.app.status())
        if match := re.fullmatch(f'/api/tests/{ID}', path):
            detail = self.app.detail(int(match[1]))
            return self.json(200, detail) if detail else self.error(404, 'Test not found')
        if match := re.fullmatch(f'/api/tests/{ID}/latest.png', path):
            return self.image(self.app.store.latest_path(int(match[1])))
        if match := re.fullmatch(f'/api/screenshots/{ID}.png', path):
            shot = self.app.store.screenshot(int(match[1]))
            if not shot:
                return self.error(404, 'Screenshot not found')
            return self.image(self.app.store.screenshot_path(shot), 'private, max-age=3600')
        self.error(404, 'Not found')

    def authorised(self):
        token = self.headers.get('X-Monitor-Token', '')
        return self.valid_host() and secrets.compare_digest(token.encode(), self.app.token.encode())

    def body(self):
        try:
            length = int(self.headers.get('Content-Length') or 0)
            if not 0 <= length <= MAX_BODY:
                return None
            value = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def do_POST(self):
        if not self.authorised():
            return self.error(403, 'This page is out of date. Reload it and try again.')
        path = urlsplit(self.path).path
        if path == '/api/tests':
            body = self.body()
            if body is None:
                return self.error(400, 'Invalid request')
            text = details(body)
            switches = {key: body.get(key, False) for key in ('power_on', 'shut_down')}
            # Only a real boolean may switch a server on or off.
            if text is None or not all(isinstance(value, bool) for value in switches.values()):
                return self.error(400, 'Invalid request')
            try:
                test_id = self.app.runner.start(**switches, **text)
            except Busy as exc:
                return self.error(409, str(exc))
            return self.json(201, {'id': test_id})
        if match := re.fullmatch(f'/api/tests/{ID}/stop', path):
            if not self.app.runner.stop(int(match[1])):
                return self.error(409, 'That test is not running')
            return self.json(200, {})
        self.error(404, 'Not found')

    def do_PATCH(self):
        if not self.authorised():
            return self.error(403, 'This page is out of date. Reload it and try again.')
        match = re.fullmatch(f'/api/tests/{ID}', urlsplit(self.path).path)
        if not match:
            return self.error(404, 'Not found')
        body = self.body()
        if not body or not set(body) <= {'label', 'description'} or (text := details(body)) is None:
            return self.error(400, 'Invalid request')
        test_id = int(match[1])
        if not self.app.store.test(test_id):
            return self.error(404, 'Test not found')
        self.app.store.update_test(test_id, **text)
        self.json(200, {})

    def do_DELETE(self):
        if not self.authorised():
            return self.error(403, 'This page is out of date. Reload it and try again.')
        if match := re.fullmatch(f'/api/tests/{ID}', urlsplit(self.path).path):
            test = self.app.store.test(int(match[1]))
            if not test:
                return self.error(404, 'Test not found')
            if test['status'] in ('powering_on', 'running'):
                return self.error(409, 'Stop the test before deleting it')
            self.app.store.delete_test(test['id'])
            return self.json(200, {})
        self.error(404, 'Not found')

    def log_message(self, format, *args):
        pass


def make_server(address, app):
    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    server.app = app
    return server
