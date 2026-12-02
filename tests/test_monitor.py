import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch

import monitor
from memtest_state import State


class MonitorTests(unittest.TestCase):
    def test_monitor_stops_after_finished_result_and_attempts_webhook(self):
        for state in ('finished_successfully', 'finished_failed'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                output = Path(directory)
                deliveries = []
                class Webhook:
                    def __init__(self, *args): pass
                    def observe(self, result): deliveries.append(('observe', result['state']))
                    def deliver(self): deliveries.append(('deliver', None))
                with patch('sys.argv', ['monitor.py', '--host', 'example', '--output-dir', directory]), \
                     patch.dict('os.environ', {'ILO_USER': 'user', 'ILO_PASSWORD': 'password'}), \
                     patch('monitor.shutil.which', return_value='/usr/bin/tesseract'), \
                     patch('monitor.capture', return_value=(b'png', 1, 1)) as capture, \
                     patch('monitor.analyze_png', return_value=State(state)), \
                     patch('monitor.CompletionWebhook', Webhook), \
                     patch('monitor.time.sleep') as sleep:
                    self.assertEqual(monitor.main(), 0)
                self.assertEqual(capture.call_count, 1)
                sleep.assert_not_called()
                self.assertEqual(json.loads((output / 'results.jsonl').read_text())['state'], state)
                self.assertEqual(deliveries, [('deliver', None), ('observe', state), ('deliver', None)])

    def test_prune_keeps_ten_newest_and_preserves_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            names = [f'20261128T1200{i:02}.000000Z.png' for i in range(12)]
            for name in names:
                (output / name).write_bytes(b'image')
            (output / 'results.jsonl').write_text('{"state":"running"}\n')
            (output / 'other.png').write_bytes(b'other')
            monitor.prune_screenshots(output)
            self.assertEqual(sorted(p.name for p in output.glob('2026*.png')), names[-10:])
            self.assertEqual((output / 'results.jsonl').read_text(), '{"state":"running"}\n')
            self.assertEqual((output / 'other.png').read_bytes(), b'other')

    def test_reconnects_after_each_capture(self):
        events = []
        def capture(args):
            events.append('capture')
            if events.count('capture') == 2:
                raise KeyboardInterrupt
            return b'png', 1, 1
        def analyze(png):
            events.append('analyze')
            return State('unknown')
        def sleep(delay):
            events.append('sleep')
            self.assertEqual(delay, 30)
        with tempfile.TemporaryDirectory() as output, \
             patch('sys.argv', ['monitor.py', '--host', 'example', '--output-dir', output]), \
             patch.dict('os.environ', {'ILO_USER': 'user', 'ILO_PASSWORD': 'password'}), \
             patch('monitor.shutil.which', return_value='/usr/bin/tesseract'), \
             patch('monitor.capture', side_effect=capture), \
             patch('monitor.analyze_png', side_effect=analyze), \
             patch('monitor.time.monotonic', return_value=10), \
             patch('monitor.time.sleep', side_effect=sleep):
            self.assertEqual(monitor.main(), 0)
        self.assertEqual(events, ['capture', 'analyze', 'sleep', 'capture'])


if __name__ == '__main__':
    unittest.main()
