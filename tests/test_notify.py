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
            store.finish_test(test_id, 'passed', webhook={'event_id': 'abc'})
            with patch('memtest.notify.urllib.request.urlopen', side_effect=URLError('offline')):
                Notifier('http://ha.invalid/hook', store).deliver()
            store.close()
            store = Store(directory)
            self.assertEqual([p for _, p in store.pending_webhooks()], [{'event_id': 'abc'}])
            with patch('memtest.notify.urllib.request.urlopen', return_value=io.BytesIO()) as send:
                notifier = Notifier('http://ha.invalid/hook', store)
                notifier.deliver()
                notifier.deliver()
            self.assertEqual(send.call_count, 1)
            self.assertEqual(store.pending_webhooks(), [])
            store.close()

    def test_non_http_url_rejected(self):
        with self.assertRaises(ValueError):
            Notifier('file:///tmp/x', None)


if __name__ == '__main__':
    unittest.main()
