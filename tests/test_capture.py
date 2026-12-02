import struct
import unittest
import zlib

from screenshot import CaptureFramebuffer, RC4
from ilo4.png import snapshot_png


class CaptureTests(unittest.TestCase):
    def test_rc4_known_vector_and_streaming(self):
        cipher = RC4(b'Key')
        self.assertEqual(cipher.update(b'Plain') + cipher.update(b'text'), bytes.fromhex('bbf316e8d940af0ad3'))

    def test_block_to_png(self):
        fb = CaptureFramebuffer()
        fb.resize(2, 1)
        fb.paste_block([0xff0000, 0x00ff00] + [0] * 14, 0, 0, 2, 1)
        self.assertIsNotNone(fb.first_block)
        png = snapshot_png(fb)
        self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
        length = struct.unpack('>I', png[33:37])[0]
        self.assertEqual(zlib.decompress(png[41:41 + length]), b'\0\xff\0\0\0\xff\0')
        fb.clear()
        self.assertIsNone(fb.first_block)


if __name__ == '__main__':
    unittest.main()

class LogoutTests(unittest.TestCase):
    def test_logout_after_console_info_failure(self):
        import io
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from screenshot import capture

        requests = []
        class Response(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
        def urlopen(request, **kwargs):
            requests.append(request)
            if request.full_url.endswith('/json/rc_info'):
                raise OSError('connection failure')
            if len(requests) == 1:
                return Response(json.dumps({'session_key': 'ab' * 16}).encode())
            return Response(b'{}')
        args = SimpleNamespace(timeout=30, insecure=True, host='example', https_port=443)
        with patch.dict('os.environ', {'ILO_USER': 'user', 'ILO_PASSWORD': 'password'}), \
             patch('urllib.request.urlopen', side_effect=urlopen):
            with self.assertRaisesRegex(OSError, 'connection failure'):
                capture(args)
        self.assertEqual(json.loads(requests[-1].data), {'method': 'logout', 'session_key': 'ab' * 16})
        self.assertEqual(requests[-1].get_header('Cookie'), 'sessionKey=' + 'ab' * 16)

class ConsoleConnectionTests(unittest.TestCase):
    def test_half_closes_and_drains_before_close(self):
        import socket
        from unittest.mock import MagicMock, patch
        from screenshot import console_connection
        sock = MagicMock()
        sock.recv.side_effect = [b'pending video', b'']
        with patch('screenshot.socket.create_connection', return_value=sock):
            with console_connection('ilo', 17990, 10) as actual:
                self.assertIs(actual, sock)
        sock.shutdown.assert_called_once_with(socket.SHUT_WR)
        self.assertEqual(sock.recv.call_count, 2)
        sock.close.assert_called_once_with()

    def test_closes_when_body_raises(self):
        from unittest.mock import MagicMock, patch
        from screenshot import console_connection
        sock = MagicMock()
        sock.recv.return_value = b''
        with patch('screenshot.socket.create_connection', return_value=sock):
            with self.assertRaisesRegex(RuntimeError, 'failed'):
                with console_connection('ilo', 17990, 10):
                    raise RuntimeError('failed')
        sock.shutdown.assert_called_once()
        sock.close.assert_called_once()
