from memtest.analysis import State
from memtest.config import Settings


def settings(directory, **overrides):
    values = dict(host='ilo.invalid', user='user', password='password', data_dir=directory,
                  interval=0.01, snapshot_interval=900)
    return Settings(**{**values, **overrides})


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class Power:
    def __init__(self, outcome='sent', error=None):
        self.calls = self.off_calls = 0
        self.outcome, self.error = outcome, error

    def power_on(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.outcome

    def power_off(self):
        self.off_calls += 1
        if self.error:
            raise self.error
        return 'sent'

    def state(self):
        return 'Off'


def analyze_bytes(png):
    """Fake analysis: the "image" is the name of the state, optionally ":percent"."""
    state, _, percent = png.decode().partition(':')
    return State(state, int(percent) if percent else None, 0 if state == 'running_no_errors' else None, 'test')
