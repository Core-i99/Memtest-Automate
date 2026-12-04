import tempfile
import threading
import time
import unittest

from memtest.console import Cancelled
from memtest.notify import Notifier
from memtest.power import PowerError
from memtest.runner import Busy, Runner, next_slot
from memtest.store import Store

from tests.helpers import Clock, Power, analyze_bytes, settings


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError('condition not reached')
        time.sleep(0.005)


class Case(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = settings(directory.name)
        self.store = Store(directory.name)
        self.addCleanup(self.store.close)
        self.clock = Clock()

    def runner(self, frames=(), power=None, webhook='', capture=None):
        frames = list(frames)

        def fake_capture(s, cancelled):
            if not frames:
                while not cancelled():
                    time.sleep(0.005)
                raise Cancelled
            frame = frames.pop(0)
            if isinstance(frame, Exception):
                raise frame
            return frame, 1, 1

        self.power = power or Power()
        runner = Runner(self.settings, self.store, self.power, Notifier(webhook, self.store),
                        capture=capture or fake_capture, analyze=analyze_bytes, clock=self.clock)
        self.addCleanup(runner.shutdown)
        return runner


class SnapshotTests(Case):
    def test_keeps_a_screenshot_every_fifteen_minutes(self):
        runner = self.runner()
        test_id = self.store.create_test('', False, self.clock.now)
        # A capture every 30 s for 46 minutes.
        for step in range(93):
            self.clock.now = 1000 + step * 30
            runner.record(test_id, f'running_no_errors:{step % 100}'.encode())
        shots = self.store.screenshots(test_id)
        self.assertEqual([s['taken_at'] - 1000 for s in shots], [0, 900, 1800, 2700])
        self.assertTrue(all(self.store.screenshot_path(s).is_file() for s in shots))
        self.assertEqual(self.store.latest_path(test_id).read_bytes(), b'running_no_errors:92')

    def test_waits_no_longer_than_until_the_next_screenshot(self):
        self.settings.interval, self.settings.snapshot_interval = 60, 0.05
        calls = []

        def capture(s, cancelled):
            calls.append(1)
            return b'running_no_errors:1', 1, 1

        runner = self.runner(capture=capture)
        self.clock = runner.clock = time.time
        runner.start()
        wait_for(lambda: len(calls) >= 3)

    def test_slots_do_not_drift_or_burst_after_a_gap(self):
        self.assertEqual(next_slot(None, 100, 900), 1000)
        self.assertEqual(next_slot(1000, 1020, 900), 1900)
        self.assertEqual(next_slot(1000, 5000, 900), 5500)

    def test_errors_and_completion_are_kept_and_notified_once(self):
        runner = self.runner(webhook='http://ha.invalid/api/webhook/x')
        test_id = self.store.create_test('', False, self.clock.now)
        for frame in (b'running_no_errors:10', b'running_errors:20', b'running_errors:30', b'unknown'):
            self.clock.now += 30
            self.assertFalse(runner.record(test_id, frame))
        self.assertEqual(self.store.test(test_id)['pass_percent'], 30)
        self.assertTrue(runner.record(test_id, b'finished_failed:100'))
        test = self.store.test(test_id)
        self.assertEqual((test['status'], test['had_errors']), ('failed', 1))
        self.assertEqual([s['kind'] for s in self.store.screenshots(test_id)], ['periodic', 'errors', 'final'])
        [(_, payload)] = self.store.pending_webhooks()
        self.assertEqual((payload['event'], payload['state'], payload['test_id']),
                         ('memtest_finished', 'finished_failed', test_id))


class LifecycleTests(Case):
    def test_runs_until_memtest_finishes(self):
        runner = self.runner([b'running_no_errors:5', OSError('console busy'), b'finished_successfully:100'])
        test_id = runner.start('label')
        wait_for(lambda: self.store.test(test_id)['status'] == 'passed')
        texts = [e['text'] for e in self.store.events(test_id)]
        self.assertIn('Capture failed: console busy', texts)
        self.assertIn('Capture working again', texts)
        self.assertEqual(self.power.calls, 0)

    def test_only_one_test_and_stop(self):
        runner = self.runner([b'running_no_errors:5'])
        test_id = runner.start()
        with self.assertRaises(Busy):
            runner.start()
        wait_for(lambda: self.store.test(test_id)['last_capture_at'])
        self.assertFalse(runner.stop(test_id + 1))
        self.assertTrue(runner.stop(test_id))
        self.assertEqual(self.store.test(test_id)['status'], 'stopped')
        self.assertFalse(runner.stop(test_id))
        self.assertEqual(self.power.calls, 0)

    def test_stop_keeps_the_last_capture(self):
        frames = [b'running_no_errors:1', b'running_no_errors:2']
        taken = threading.Event()

        def capture(s, cancelled):
            if frames:
                self.clock.now += 30
                return frames.pop(0), 1, 1
            taken.set()
            while not cancelled():
                time.sleep(0.005)
            raise Cancelled

        runner = self.runner(capture=capture)
        test_id = runner.start()
        self.assertTrue(taken.wait(5))
        runner.stop(test_id)
        shots = self.store.screenshots(test_id)
        self.assertEqual([(s['kind'], s['pass_percent']) for s in shots], [('periodic', 1), ('final', 2)])

    def test_power_on_only_when_asked(self):
        runner = self.runner([b'finished_successfully:100'])
        test_id = runner.start(power_on=True)
        wait_for(lambda: self.store.test(test_id)['status'] == 'passed')
        self.assertEqual(self.power.calls, 1)

    def test_failed_power_on_ends_the_test_without_capturing(self):
        captured = []
        runner = self.runner(power=Power(error=PowerError('not allowed')),
                             capture=lambda *a: captured.append(1))
        test_id = runner.start(power_on=True)
        wait_for(lambda: self.store.test(test_id)['status'] == 'error')
        self.assertIn('not allowed', self.store.test(test_id)['message'])
        self.assertEqual(captured, [])

    def test_resume_never_repeats_power_on(self):
        test_id = self.store.create_test('', True, self.clock.now)
        runner = self.runner([b'finished_successfully:100'])
        runner.resume()
        wait_for(lambda: self.store.test(test_id)['status'] == 'passed')
        self.assertEqual(self.power.calls, 0)

    def test_shuts_the_server_down_only_after_completion(self):
        for frame, status in ((b'finished_successfully:100', 'passed'), (b'finished_failed:100', 'failed')):
            with self.subTest(status=status):
                runner = self.runner([b'running_errors:50', frame])
                test_id = runner.start(shut_down=True)
                wait_for(lambda: not runner._alive())
                self.assertEqual(self.store.test(test_id)['status'], status)
                self.assertEqual((self.power.off_calls, self.power.calls), (1, 0))
                self.assertIn('Power-off command (press and hold) sent to the iLO',
                              [e['text'] for e in self.store.events(test_id)])

    def test_no_shutdown_unless_asked_or_when_stopped(self):
        runner = self.runner([b'finished_successfully:100'])
        runner.start()
        wait_for(lambda: not runner._alive())
        self.assertEqual(self.power.off_calls, 0)
        runner = self.runner([b'running_no_errors:5'])
        test_id = runner.start(shut_down=True)
        wait_for(lambda: self.store.test(test_id)['last_capture_at'])
        runner.stop(test_id)
        self.assertEqual(self.power.off_calls, 0)

    def test_failed_shutdown_keeps_the_result(self):
        runner = self.runner([b'finished_successfully:100'], power=Power(error=PowerError('not allowed')))
        test_id = runner.start(shut_down=True)
        wait_for(lambda: not runner._alive())
        test = self.store.test(test_id)
        self.assertEqual((test['status'], test['message']), ('passed', 'Shutdown failed: not allowed'))

    def test_shutdown_leaves_the_test_active(self):
        runner = self.runner()
        test_id = runner.start()
        runner.shutdown()
        self.assertEqual(self.store.test(test_id)['status'], 'running')


if __name__ == '__main__':
    unittest.main()
