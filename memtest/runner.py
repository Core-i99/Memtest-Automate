"""Run one MemTest86 test at a time and record what the console shows."""
from datetime import datetime, timezone
import sys
import threading
import time
from uuid import uuid4

from .analysis import analyze_png
from .console import Cancelled, capture
from .power import PowerError

RESULTS = {'finished_successfully': 'passed', 'finished_failed': 'failed'}
ERROR_STATES = ('running_errors', 'finished_failed')


class Busy(RuntimeError):
    pass


def next_slot(due, now, interval):
    """The first 15-minute (by default) slot after now, without drifting."""
    if due is None:
        return now + interval
    return due + (int((now - due) // interval) + 1) * interval


class Runner:
    def __init__(self, settings, store, power, notifier, capture=capture, analyze=analyze_png, clock=time.time):
        self.settings = settings
        self.store = store
        self.power = power
        self.notifier = notifier
        self.capture = capture
        self.analyze = analyze
        self.clock = clock
        self.lock = threading.Lock()
        self.thread = None
        self.test_id = None
        self.cancel = threading.Event()
        self.user_stopped = False
        self.power_changed = lambda: None

    def _alive(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, label='', power_on=False, description='', shut_down=False):
        with self.lock:
            if self._alive() or self.store.active_test():
                raise Busy('A test is already running')
            test_id = self.store.create_test(label, power_on, self.clock(), description, shut_down)
            requested = [name for name, wanted in (('power on', power_on), ('shutdown', shut_down)) if wanted]
            self.store.add_event(test_id, 'Test started' + (f' with {" and ".join(requested)} requested'
                                                            if requested else ''), self.clock())
            self._launch(test_id, power_on)
            return test_id

    def resume(self):
        """Continue a test that was active when the application last stopped."""
        with self.lock:
            test = self.store.active_test()
            if not test or self._alive():
                return
            text = 'Monitoring resumed after a restart'
            if test['status'] == 'powering_on':
                # Never switch a server on without someone asking for it now.
                text += '; the power-on request is not repeated, check the server power'
                self.store.update_test(test['id'], status='running')
            self.store.add_event(test['id'], text, self.clock())
            self._launch(test['id'], False)

    def _launch(self, test_id, power_on):
        self.test_id = test_id
        self.cancel = threading.Event()
        self.user_stopped = False
        self.thread = threading.Thread(target=self._run, args=(test_id, power_on, self.cancel), daemon=True)
        self.thread.start()

    def stop(self, test_id, wait=15):
        """Stop the given test. Returns False if it is not the active one."""
        with self.lock:
            if not self._alive() or self.test_id != test_id:
                test = self.store.active_test()
                if not test or test['id'] != test_id or self._alive():
                    return False
                self._stopped(test_id)
                return True
            self.user_stopped = True
            self.cancel.set()
            thread = self.thread
        thread.join(wait)
        return True

    def shutdown(self):
        """Stop the thread but leave the test active so that it resumes later."""
        with self.lock:
            thread = self.thread
            self.cancel.set()
        if thread:
            thread.join(10)

    def _run(self, test_id, power_on, cancel):
        try:
            if power_on and not self._power_on(test_id, cancel):
                return
            self._monitor(test_id, cancel)
        except Exception as exc:
            print(f'Test {test_id} aborted: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
            self.store.add_event(test_id, f'Monitoring aborted: {exc}', self.clock())
            self.store.finish_test(test_id, 'error', f'Monitoring aborted: {exc}', now=self.clock())
        finally:
            if self.user_stopped and self.store.test(test_id)['status'] in ('powering_on', 'running'):
                self._stopped(test_id)

    def _power_on(self, test_id, cancel):
        if cancel.is_set():
            return False
        try:
            outcome = self.power.power_on()
        except PowerError as exc:
            message = f'Power on failed: {exc}'
            self.store.add_event(test_id, message, self.clock())
            self.store.finish_test(test_id, 'error', message, now=self.clock())
            return False
        self.store.add_event(test_id, 'Server was already on; nothing sent' if outcome == 'already_on'
                             else 'Power-on command sent to the iLO', self.clock())
        self.store.update_test(test_id, status='running')
        self.power_changed()
        return not cancel.is_set()

    def _monitor(self, test_id, cancel):
        failing = False
        while not cancel.is_set():
            started = time.monotonic()
            try:
                png = self.capture(self.settings, cancel.is_set)[0]
            except Cancelled:
                return
            except Exception as exc:
                if cancel.is_set():
                    return
                message = f'Capture failed: {str(exc) or type(exc).__name__}'
                self.store.update_test(test_id, message=message)
                if not failing:
                    self.store.add_event(test_id, message, self.clock())
                    failing = True
            else:
                if cancel.is_set():
                    return
                if failing:
                    self.store.add_event(test_id, 'Capture working again', self.clock())
                    failing = False
                if self.record(test_id, png):
                    return
            delay = self.settings.interval - (time.monotonic() - started)
            due = self.store.test(test_id)['next_snapshot_at']
            if due is not None and 0 < due - self.clock() < delay:
                delay = due - self.clock()
            cancel.wait(max(0, delay))

    def record(self, test_id, png):
        """Store one capture. Returns True when MemTest86 has finished."""
        try:
            result = self.analyze(png).as_dict()
        except Exception as exc:
            result = {'state': 'unknown', 'pass_percent': None, 'error_count': None, 'reason': f'Screen could not be read: {exc}'}
        now = self.clock()
        test = self.store.test(test_id)
        state = result['state']
        final = RESULTS.get(state)
        first_errors = state in ERROR_STATES and not test['had_errors']
        due = test['next_snapshot_at'] is None or now >= test['next_snapshot_at']

        self.store.save_latest(test_id, png)
        kind = 'final' if final else 'errors' if first_errors else 'periodic' if due else None
        if kind:
            self.store.add_screenshot(test_id, png, kind, now, result)

        values = {'state': state, 'reason': result.get('reason') or '', 'message': '', 'last_capture_at': now}
        # An unreadable frame must not erase the values read earlier.
        for key in ('pass_percent', 'error_count'):
            if result.get(key) is not None:
                values[key] = result[key]
        if due:
            values['next_snapshot_at'] = next_slot(test['next_snapshot_at'], now, self.settings.snapshot_interval)
        if first_errors:
            values['had_errors'] = 1
            self.store.add_event(test_id, 'MemTest86 reports errors', now)
        self.store.update_test(test_id, **values)

        if not final:
            return False
        test = self.store.test(test_id)
        payload = None
        if self.notifier.configured:
            payload = {
                'event': 'memtest_finished', 'event_id': str(uuid4()), 'test_id': test_id,
                'timestamp': datetime.fromtimestamp(now, timezone.utc).isoformat(), 'state': state,
                'pass_percent': test['pass_percent'], 'error_count': test['error_count'],
                'reason': test['reason'],
            }
        self.store.add_event(test_id, f'MemTest86 finished: {final}', now)
        self.store.finish_test(test_id, final, webhook=payload, now=now)
        self.notifier.poke()
        if test['shut_down']:
            self._shut_down(test_id)
        return True

    def _shut_down(self, test_id):
        # Sent once, after the result is safely stored, and never after a restart.
        try:
            outcome = self.power.power_off()
        except Exception as exc:
            message = f'Shutdown failed: {exc}'
            self.store.update_test(test_id, message=message)
        else:
            message = ('Server was already off; nothing sent' if outcome == 'already_off'
                       else 'Power-off command (press and hold) sent to the iLO')
            self.power_changed()
        self.store.add_event(test_id, message, self.clock())

    def _stopped(self, test_id):
        now = self.clock()
        test = self.store.test(test_id)
        # Keep the last thing seen, if it is newer than the last stored screenshot.
        shots = self.store.screenshots(test_id)
        latest = self.store.latest_path(test_id)
        if test['last_capture_at'] and latest.is_file() and (not shots or shots[-1]['taken_at'] < test['last_capture_at']):
            self.store.add_screenshot(test_id, latest.read_bytes(), 'final', test['last_capture_at'], test)
        self.store.add_event(test_id, 'Stopped by user', now)
        self.store.finish_test(test_id, 'stopped', now=now)
