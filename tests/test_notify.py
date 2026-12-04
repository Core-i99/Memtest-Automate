import io
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

from memtest.notify import Notifier
from memtest.store import Store


class NotifierTests(unittest.TestCase):
    def test_failed_delivery_is_retried_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            test_id = store.create_test('', False)
            store.finish_test(test_id, 'passed', webhook={'event_id': 'abc', 'test_id': test_id})
            with patch('memtest.notify.urllib.request.urlopen', side_effect=URLError('offline')):
                notifier = Notifier('http://ha.invalid/hook', store)
                notifier.deliver()
                notifier.deliver()
            self.assertEqual([e['text'] for e in store.events(test_id)],
                             ['Notification to Home Assistant failed (URLError); retrying'])
            store.close()
            store = Store(directory)
            self.assertEqual([p['event_id'] for _, p in store.pending_webhooks()], ['abc'])
            with patch('memtest.notify.urllib.request.urlopen', return_value=io.BytesIO()) as send:
                notifier = Notifier('http://ha.invalid/hook', store)
                notifier.deliver()
                notifier.deliver()
            self.assertEqual(send.call_count, 1)
            self.assertEqual(store.pending_webhooks(), [])
            self.assertEqual([e['text'] for e in store.events(test_id)][1:], ['Notification sent to Home Assistant'])
            store.close()

    def test_non_http_url_rejected(self):
        with self.assertRaises(ValueError):
            Notifier('file:///tmp/x', None)


if __name__ == '__main__':
    unittest.main()
