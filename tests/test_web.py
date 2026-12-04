import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from memtest.console import Cancelled
from memtest.notify import Notifier
from memtest.power import PowerStatus
from memtest.runner import Runner
from memtest.store import Store
from memtest.web import App, make_server

from tests.helpers import Power, analyze_bytes, settings


class WebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = settings(directory.name)
        self.store = Store(directory.name)
        notifier = Notifier('', self.store)
        self.power = Power()

        def capture(s, cancelled):
            while not cancelled():
                threading.Event().wait(0.005)
            raise Cancelled

        self.runner = Runner(config, self.store, self.power, notifier, capture=capture, analyze=analyze_bytes)
        self.app = App(config, self.store, self.runner, PowerStatus(self.power), notifier)
        self.server = make_server(('127.0.0.1', 0), self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.store.close)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.runner.shutdown)

    def request(self, path, method='GET', body=None, token=True, headers=None):
        headers = dict(headers or {})
        if token:
            headers['X-Monitor-Token'] = self.app.token
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = urllib.request.Request(f'http://127.0.0.1:{self.server.server_port}{path}',
                                         data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                content = response.read()
                status, kind = response.status, response.headers['Content-Type']
        except urllib.error.HTTPError as exc:
            content, status, kind = exc.read(), exc.code, exc.headers['Content-Type']
        return status, json.loads(content) if kind == 'application/json' else content

    def test_pages_are_served_without_secrets(self):
        status, page = self.request('/')
        self.assertEqual(status, 200)
        self.assertIn(self.app.token.encode(), page)
        for path in ('/static/app.js', '/static/style.css'):
            self.assertEqual(self.request(path)[0], 200)
        self.assertNotIn('password', json.dumps(self.request('/api/status')[1]))

    def test_shutdown_option_must_be_a_boolean(self):
        self.assertEqual(self.request('/api/tests', 'POST', {'shut_down': 'yes'})[0], 400)
        status, body = self.request('/api/tests', 'POST', {'shut_down': True})
        self.assertEqual(status, 201)
        self.assertEqual(self.request(f'/api/tests/{body["id"]}')[1]['test']['shut_down'], 1)

    def test_start_list_stop_and_delete(self):
        status, body = self.request('/api/tests', 'POST', {'label': ' dimms ', 'power_on': False})
        self.assertEqual(status, 201)
        test_id = body['id']
        self.assertEqual(self.request('/api/tests', 'POST', {})[0], 409)
        self.assertEqual(self.request(f'/api/tests/{test_id}', 'DELETE')[0], 409)
        self.assertEqual(self.request(f'/api/tests/{test_id}/stop', 'POST', {})[0], 200)
        [listed] = self.request('/api/status')[1]['tests']
        self.assertEqual((listed['label'], listed['status']), ('dimms', 'stopped'))
        shot = self.store.add_screenshot(test_id, b'png', 'periodic', 1.0, {})
        self.assertEqual(self.request(f'/api/screenshots/{shot}.png'), (200, b'png'))
        self.assertEqual(len(self.request(f'/api/tests/{test_id}')[1]['screenshots']), 1)
        self.assertEqual(self.request(f'/api/tests/{test_id}', 'DELETE')[0], 200)
        self.assertEqual(self.request(f'/api/tests/{test_id}')[0], 404)
        self.assertEqual(self.request(f'/api/screenshots/{shot}.png')[0], 404)
        self.assertEqual(self.power.calls, 0)

    def test_label_and_description_can_be_edited_at_any_time(self):
        test_id = self.request('/api/tests', 'POST', {'description': 'First note. '})[1]['id']
        path = f'/api/tests/{test_id}'

        def current():
            test = self.request(path)[1]['test']
            return test['label'], test['description'], test['status']

        self.assertEqual(current(), ('', 'First note.', 'running'))
        self.assertEqual(self.request(path, 'PATCH', {'label': ' new DIMMs '})[0], 200)
        self.assertEqual(current(), ('new DIMMs', 'First note.', 'running'))
        self.request(path + '/stop', 'POST', {})
        text = 'Replaced slot A1.\r\nErrors are gone. 👍 ' * 20
        self.assertEqual(self.request(path, 'PATCH', {'label': 'old one', 'description': text})[0], 200)
        self.assertEqual(current(), ('old one', text.replace('\r\n', '\n').strip(), 'stopped'))
        self.request(path, 'PATCH', {'label': '', 'description': ''})
        self.assertEqual(current(), ('', '', 'stopped'))
        for body in ({}, {'status': 'passed'}, {'label': 'x', 'status': 'passed'}, {'description': None}):
            with self.subTest(body=body):
                self.assertEqual(self.request(path, 'PATCH', body)[0], 400)
        self.assertEqual(self.request(path, 'PATCH', {'label': 'x'}, token=False)[0], 403)
        self.assertEqual(self.request('/api/tests/999', 'PATCH', {'label': 'x'})[0], 404)
        self.assertEqual(current(), ('', '', 'stopped'))

    def test_rejects_forged_and_malformed_requests(self):
        self.assertEqual(self.request('/api/tests', 'POST', {'power_on': True}, token=False)[0], 403)
        self.assertEqual(self.request('/api/status', headers={'Host': 'evil.example'})[0], 403)
        for body in ({'power_on': 'false'}, {'power_on': 1}, {'label': 5}, {'description': []}, b'[]', b'nonsense', b'x' * 70000):
            with self.subTest(body=body):
                try:
                    status = self.request('/api/tests', 'POST', body)[0]
                except (ConnectionError, urllib.error.URLError):
                    continue  # An oversized body is refused before it is read.
                self.assertEqual(status, 400)
        self.assertEqual(self.store.tests(), [])
        self.assertEqual(self.power.calls, 0)
        self.assertEqual(self.request('/static/../__main__.py')[0], 404)


if __name__ == '__main__':
    unittest.main()
