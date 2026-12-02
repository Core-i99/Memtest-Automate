import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import web_server


class WebTests(unittest.TestCase):
    def test_latest_result_skips_incomplete_and_unrelated_records(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            name = '20261128T123456.123456Z.png'
            (output / 'results.jsonl').write_text(
                json.dumps({'screenshot': 'captures/' + name, 'state': 'running_no_errors'}) + '\n' + '{incomplete', encoding='utf-8')
            with patch('web_server.OUTPUT', output):
                result = web_server.latest_result()
            self.assertEqual(result['image'], '/image/' + name)
            self.assertEqual(result['state'], 'running_no_errors')

    def test_start_is_idempotent_and_stop_signals_child(self):
        with tempfile.TemporaryDirectory() as directory, patch('web_server.OUTPUT', Path(directory)):
            process = MagicMock()
            process.poll.return_value = None
            with patch('web_server.subprocess.Popen', return_value=process) as launch:
                manager = web_server.MonitorManager(insecure=True)
                manager.start()
                manager.start()
                self.assertEqual(launch.call_count, 1)
                self.assertIn('--insecure', launch.call_args.args[0])
                manager.stop()
                process.send_signal.assert_called_once_with(web_server.signal.SIGINT)
                process.wait.assert_called_once()


if __name__ == '__main__':
    unittest.main()
