#!/usr/bin/env python3
"""Capture an HPE iLO 4 remote console as a PNG."""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from ilo4.dvc import DvcController, DvcDecoder, Framebuffer
from ilo4.png import snapshot_png


class CaptureFramebuffer(Framebuffer):
    def __init__(self):
        super().__init__()
        self.first_block = None

    def resize(self, width, height):
        if not (0 < width <= 4096 and 0 < height <= 4096):
            raise ValueError(f"Invalid screen dimensions: {width} x {height}")
        super().resize(width, height)
        self.first_block = None

    def clear(self):
        super().clear()
        self.first_block = None

    def paste_block(self, block, x, y, w, h):
        super().paste_block(block, x, y, w, h)
        if self.first_block is None:
            self.first_block = time.monotonic()


class RC4:
    def __init__(self, key):
        self.s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + self.s[i] + key[i % len(key)]) & 255
            self.s[i], self.s[j] = self.s[j], self.s[i]
        self.i = self.j = 0

    def update(self, data):
        out = bytearray()
        for value in data:
            self.i = (self.i + 1) & 255
            self.j = (self.j + self.s[self.i]) & 255
            self.s[self.i], self.s[self.j] = self.s[self.j], self.s[self.i]
            out.append(value ^ self.s[(self.s[self.i] + self.s[self.j]) & 255])
        return bytes(out)


class Controller(DvcController):
    def __init__(self, fb, sock, key):
        super().__init__(fb)
        self.sock, self.key = sock, key
        self.ciphers = {}
        self.cipher = 0
        self.encrypted = False
        self.dvc = True
        self.escape = 0

    def set_cipher(self, cipher):
        if cipher not in self.ciphers:
            if cipher == 0:
                pair = (None, None)
            elif cipher == 1:
                pair = (RC4(self.key), RC4(self.key))
            elif cipher in (2, 3):
                try:
                    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                except ImportError as exc:
                    raise RuntimeError("AES console encryption requires the Python cryptography package; run pip install -r requirements.txt") from exc
                key = self.key.ljust(32, b'\0') if cipher == 3 else self.key
                pair = tuple(Cipher(algorithms.AES(key), modes.OFB(bytes(16))).encryptor() for _ in range(2))
            else:
                raise ValueError(f"Unsupported console cipher {cipher}")
            self.ciphers[cipher] = pair
        self.cipher, self.encrypted, self.dvc = cipher, cipher != 0, True

    def send_command(self, command):
        data = struct.pack('<H', command)
        if self.encrypted:
            data = self.ciphers[self.cipher][1].update(data)
        self.sock.sendall(data)

    def send_ack(self):
        self.send_command(12)

    def refresh_screen(self):
        self.send_command(5)

    def on_seize(self):
        raise RuntimeError("Remote console session was seized by another user")

    def on_exit(self):
        self.dvc, self.escape = False, 0

    def receive(self, data, decoder):
        for byte in data:
            if self.dvc:
                if self.encrypted:
                    byte = self.ciphers[self.cipher][0].update(bytes([byte]))[0]
                if decoder.feed(byte):
                    self.on_exit()
            elif self.escape == 0 and byte == 27:
                self.escape = 1
            elif self.escape == 1 and byte == 91:
                self.escape = 2
            elif self.escape == 2 and byte in (82, 114):
                self.dvc, self.encrypted, self.escape = True, byte == 82, 0
            else:
                self.escape = 0


def read_byte(sock):
    value = sock.recv(1)
    if not value:
        raise RuntimeError("Remote console closed during handshake")
    return value[0]


@contextmanager
def console_connection(host, port, timeout):
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        yield sock
    finally:
        # A normal close with unread video bytes can send TCP RST. Half-close
        # the send side first and drain until iLO acknowledges the FIN.
        try:
            sock.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                sock.settimeout(max(0.001, deadline - time.monotonic()))
                if not sock.recv(65536):
                    break
        except OSError:
            pass
        finally:
            sock.close()


def capture(args):
    started = time.monotonic()
    deadline = started + args.timeout
    def remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("Capture timed out")
        return left

    context = ssl._create_unverified_context() if args.insecure else ssl.create_default_context()
    host = args.host.strip('[]')
    urlhost = f'[{host}]' if ':' in host else host
    base = f'https://{urlhost}:{args.https_port}'
    def api(path, data=None, session=None):
        headers = {'Content-Type': 'application/json'}
        if session:
            headers['Cookie'] = f'sessionKey={session}'
        request = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        with urllib.request.urlopen(request, context=context, timeout=remaining()) as response:
            return json.load(response)

    login = api('/json/login_session', {'method': 'login', 'user_login': os.environ['ILO_USER'], 'password': os.environ['ILO_PASSWORD']})
    session = login['session_key']
    if len(session) != 32:
        raise ValueError('Invalid iLO session key')
    bytes.fromhex(session)
    try:
        info = api('/json/rc_info', session=session)
        key = bytes.fromhex(info['enc_key'])
        if len(key) != 16:
            raise ValueError('Invalid iLO console encryption key')
        features = set(info['optional_features'].split(';'))
        with ExitStack() as extra_connections, console_connection(host, info['rc_port'], remaining()) as sock:
            sock.settimeout(remaining())
            if read_byte(sock) != 80:
                raise RuntimeError('Unexpected remote console greeting')
            cmd, session_bytes = 0x2001, session.encode('ascii')
            if 'ENCRYPT_KEY' in features:
                encoded_key = info['enc_key'].encode('ascii')
                session_bytes = bytes(c ^ encoded_key[i % len(encoded_key)] for i, c in enumerate(session_bytes))
                cmd |= 0x4000 if 'ENCRYPT_VMKEY' in features else 0x8000
            sock.sendall(struct.pack('<H', cmd) + session_bytes)
            status = read_byte(sock)
            if status in (83, 89) and args.share:
                sock.sendall(struct.pack('<H', 86))
            elif status != 82:
                reasons = {81: 'access denied', 83: 'console busy', 87: 'no console license', 88: 'no free console sessions', 89: 'console busy'}
                raise RuntimeError(f"Remote console rejected connection: {reasons.get(status, f'status {status}')}")
            # The iLO console protocol also uses a separate command channel.
            cmd_sock = extra_connections.enter_context(console_connection(host, info['rc_port'], remaining()))
            cmd_sock.settimeout(remaining())
            if read_byte(cmd_sock) != 80:
                raise RuntimeError('Unexpected command-channel greeting')
            cmd_sock.sendall(struct.pack('<H', (cmd & ~0xff) | 2) + session_bytes)
            cmd_status = read_byte(cmd_sock)
            if cmd_status != 82:
                raise RuntimeError(f'Command channel rejected connection: status {cmd_status}')
            fb = CaptureFramebuffer()
            controller = Controller(fb, sock, key)
            decoder = DvcDecoder(fb, controller)
            next_capture = None
            while True:
                now = time.monotonic()
                if fb.first_block is not None and next_capture is None:
                    next_capture = fb.first_block + args.wait
                if fb.first_block is None:
                    next_capture = None
                if next_capture is not None and now >= next_capture:
                    png = snapshot_png(fb)
                    if png is None:
                        raise RuntimeError('No complete framebuffer available')
                    return png, fb.width, fb.height
                delay = min(remaining(), 60.0)
                if next_capture is not None:
                    delay = min(delay, max(0.001, next_capture - time.monotonic()))
                sock.settimeout(delay)
                try:
                    data = sock.recv(65536)
                except socket.timeout:
                    continue
                if not data:
                    raise RuntimeError('Remote console closed before capture completed')
                controller.receive(data, decoder)
    finally:
        # The iLO web interface uses this request to release its login session.
        request = urllib.request.Request(
            base + '/json/login_session', data=json.dumps({'method': 'logout', 'session_key': session}).encode(),
            headers={'Content-Type': 'application/json', 'Cookie': f'sessionKey={session}'})
        try:
            with urllib.request.urlopen(request, context=context, timeout=5) as response:
                response.read()
        except (OSError, urllib.error.URLError) as exc:
            print(f'Warning: could not close iLO login session: {exc}', file=sys.stderr)


def positive(value):
    number = float(value)
    if not 0 < number <= 3600:
        raise argparse.ArgumentTypeError('must be greater than 0 and at most 3600')
    return number


def main():
    load_dotenv(Path(__file__).resolve().with_name('.env'))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default=os.environ.get('ILO_HOST'), help='iLO hostname or IP address (or ILO_HOST in .env)')
    parser.add_argument('--output', default='screenshot.png', help='PNG output path')
    parser.add_argument('--https-port', type=int, default=443, help='iLO HTTPS port (default: 443)')
    parser.add_argument('--wait', type=positive, default=5, help='seconds after first video block (default: 5)')
    parser.add_argument('--timeout', type=positive, default=30, help='maximum capture time in seconds (default: 30)')
    parser.add_argument('--insecure', action='store_true', help='accept an untrusted iLO HTTPS certificate')
    parser.add_argument('--share', action='store_true', help='request to share an active console session')
    args = parser.parse_args()
    if not args.host or not os.environ.get('ILO_USER') or not os.environ.get('ILO_PASSWORD'):
        parser.error('set ILO_HOST, ILO_USER and ILO_PASSWORD in .env or the environment (or use --host)')
    if not 0 < args.https_port <= 65535 or args.wait >= args.timeout:
        parser.error('port must be 1–65535 and timeout must exceed wait')
    try:
        png, width, height = capture(args)
        Path(args.output).write_bytes(png)
        print(f'Saved {width}x{height} screenshot to {args.output}')
    except (OSError, ValueError, KeyError, RuntimeError, urllib.error.URLError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
