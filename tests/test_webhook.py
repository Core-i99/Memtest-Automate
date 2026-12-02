import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from webhook import CompletionWebhook


class Response:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): pass


class WebhookTests(unittest.TestCase):
    def test_delivers_once_then_rearms_after_running(self):
        with tempfile.TemporaryDirectory() as directory:
            webhook = CompletionWebhook('http://homeassistant.local/api/webhook/secret', directory)
            complete = {'state': 'finished_successfully', 'timestamp': '2026-11-28T00:00:00Z', 'pass_percent': 100, 'error_count': 0}
            webhook.observe(complete)
            with patch('webhook.urllib.request.urlopen', return_value=Response()) as send:
                webhook.deliver()
                webhook.observe(complete)
                webhook.deliver()
                self.assertEqual(send.call_count, 1)
                payload = json.loads(send.call_args.args[0].data)
                self.assertEqual(payload['event'], 'memtest_finished')
                self.assertEqual(payload['state'], 'finished_successfully')
                self.assertEqual(payload['pass_percent'], 100)
                webhook.observe({'state': 'unknown'})
                webhook.observe(complete)
                self.assertEqual(len(webhook.state['pending']), 0)
                webhook.observe({'state': 'running_no_errors'})
                webhook.observe({'state': 'finished_failed'})
                webhook.deliver()
                self.assertEqual(send.call_count, 2)
                self.assertEqual(json.loads(send.call_args.args[0].data)['state'], 'finished_failed')

    def test_failed_delivery_is_retried_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            webhook = CompletionWebhook('http://ha/api/webhook/secret', directory)
            webhook.observe({'state': 'finished_failed'})
            event_id = webhook.state['pending'][0]['event_id']
            with patch('webhook.urllib.request.urlopen', side_effect=URLError('offline')):
                webhook.deliver()
            reloaded = CompletionWebhook('http://ha/api/webhook/secret', directory)
            self.assertEqual(reloaded.state['pending'][0]['event_id'], event_id)
            reloaded.observe({'state': 'finished_failed'})
            self.assertEqual(len(reloaded.state['pending']), 1)
            with patch('webhook.urllib.request.urlopen', return_value=Response()) as send:
                reloaded.deliver()
                self.assertEqual(json.loads(send.call_args.args[0].data)['event_id'], event_id)
            self.assertEqual(CompletionWebhook('http://ha/api/webhook/secret', directory).state['pending'], [])

    def test_disabled_webhook_does_not_create_state(self):
        with tempfile.TemporaryDirectory() as directory:
            webhook = CompletionWebhook('', directory)
            webhook.observe({'state': 'finished_failed'})
            webhook.deliver()
            self.assertFalse((Path(directory) / '.webhook-state.json').exists())

    def test_non_http_url_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                CompletionWebhook('file:///tmp/test', directory)


if __name__ == '__main__':
    unittest.main()
