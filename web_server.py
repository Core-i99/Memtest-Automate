#!/usr/bin/env python3
"""Local web interface for MemTest86 monitoring."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / 'captures'
INTERVAL = 30
IMAGE_NAME = re.compile(r'\d{8}T\d{6}\.\d{6}Z\.png')
TOKEN = secrets.token_urlsafe(32)


def latest_result():
    try:
        with (OUTPUT / 'results.jsonl').open('rb') as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 131072))
            for line in reversed(log.read().splitlines()):
                try:
                    result = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(result, dict) and isinstance(result.get('screenshot'), str):
                    name = Path(result['screenshot']).name
                    if IMAGE_NAME.fullmatch(name):
                        return {**result, 'image': '/image/' + name}
    except OSError:
        pass
    return None


class MonitorManager:
    def __init__(self, insecure=False):
        self.process = None
        self.insecure = insecure
        self.lock = threading.Lock()

    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        with self.lock:
            if self.running():
                return
            OUTPUT.mkdir(parents=True, exist_ok=True)
            cmd = [sys.executable, '-u', str(ROOT / 'monitor.py'), '--interval', str(INTERVAL), '--output-dir', str(OUTPUT)]
            if self.insecure:
                cmd.append('--insecure')
            with (OUTPUT / 'monitor.log').open('w', encoding='utf-8') as log:
                self.process = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def stop(self):
        with self.lock:
            if not self.running():
                return
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()

    def status(self):
        running = self.running()
        message = None
        try:
            with (OUTPUT / 'monitor.log').open('rb') as log:
                log.seek(0, os.SEEK_END)
                log.seek(max(0, log.tell() - 8192))
                lines = log.read().decode('utf-8', errors='replace').splitlines()
            for line in reversed(lines):
                if line.startswith(('Capture failed:', 'Warning:', 'monitor.py: error:', 'Another monitor')):
                    message = line
                    break
                if line.startswith('{'):
                    break
        except OSError:
            pass
        if self.process is not None and not running and self.process.returncode not in (0, None) and not message:
            message = f'Monitor stopped with exit code {self.process.returncode}. See captures/monitor.log.'
        return {'running': running, 'result': latest_result(), 'interval': INTERVAL, 'message': message,
                'webhook_configured': bool(os.environ.get('HOME_ASSISTANT_WEBHOOK_URL', '').strip())}


class Handler(BaseHTTPRequestHandler):
    def valid_host(self):
        # When deliberately listening beyond loopback, clients may use any
        # name or address, so only a loopback server checks the Host header.
        if self.server.server_address[0] != '127.0.0.1':
            return True
        host = self.headers.get('Host', '').lower()
        port = self.server.server_port
        return host in (f'127.0.0.1:{port}', f'localhost:{port}')

    def _respond(self, status, content_type, data):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.valid_host():
            return self._respond(403, 'text/plain', b'Forbidden')
        path = urlsplit(self.path).path
        if path == '/':
            html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8').replace('__CSRF_TOKEN__', TOKEN)
            return self._respond(200, 'text/html; charset=utf-8', html.encode())
        if path == '/api/status':
            return self._respond(200, 'application/json', json.dumps(self.server.manager.status()).encode())
        if path.startswith('/image/'):
            name = path.removeprefix('/image/')
            target = OUTPUT / name
            if IMAGE_NAME.fullmatch(name) and not target.is_symlink() and target.is_file():
                try:
                    return self._respond(200, 'image/png', target.read_bytes())
                except OSError:
                    pass
        self._respond(404, 'text/plain', b'Not found')

    def do_POST(self):
        if not self.valid_host() or self.headers.get('X-Monitor-Token') != TOKEN:
            return self._respond(403, 'text/plain', b'Forbidden')
        path = urlsplit(self.path).path
        if path == '/api/start':
            try:
                self.server.manager.start()
            except OSError as exc:
                return self._respond(500, 'application/json', json.dumps({'error': str(exc)}).encode())
        elif path == '/api/stop':
            self.server.manager.stop()
        else:
            return self._respond(404, 'text/plain', b'Not found')
        self._respond(200, 'application/json', json.dumps(self.server.manager.status()).encode())

    def log_message(self, format, *args):
        pass


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--bind', default='127.0.0.1', help='address to listen on (default: 127.0.0.1)')
    parser.add_argument('--insecure', action='store_true', help='allow an untrusted iLO certificate')
    parser.add_argument('--start', action='store_true', help='start monitoring immediately')
    args = parser.parse_args()
    insecure = args.insecure or os.environ.get('ILO_INSECURE', '').lower() in ('1', 'true', 'yes')
    manager = MonitorManager(insecure=insecure)
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.manager = manager
    # SIGTERM is used when running the server in the background. Shutdown
    # must run on another thread because serve_forever runs on the main one.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    print(f'Open http://127.0.0.1:{server.server_port}/ (Ctrl+C to stop)', flush=True)
    try:
        if args.start:
            manager.start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        manager.stop()
        server.server_close()


if __name__ == '__main__':
    main()
