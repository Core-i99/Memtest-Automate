import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from memtest.power import IloPower, PowerError, RESET

from tests.helpers import settings


class PowerTests(unittest.TestCase):
    def run_with(self, replies, action):
        requests = []

        def urlopen(request, **kwargs):
            requests.append(request)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return io.BytesIO(json.dumps(reply).encode())

        with patch('memtest.power.urllib.request.urlopen', side_effect=urlopen):
            return action(IloPower(settings('.'))), requests

    def test_reading_state_only_sends_a_get(self):
        state, requests = self.run_with([{'PowerState': 'Off'}], IloPower.state)
        self.assertEqual(state, 'Off')
        self.assertEqual([r.get_method() for r in requests], ['GET'])

    def test_power_on_when_off(self):
        system = {'PowerState': 'Off', 'Actions': {'#ComputerSystem.Reset': {'target': RESET}}}
        outcome, requests = self.run_with([system, {}], IloPower.power_on)
        self.assertEqual(outcome, 'sent')
        self.assertTrue(requests[1].full_url.endswith(RESET))
        self.assertEqual(json.loads(requests[1].data), {'ResetType': 'On'})

    def test_nothing_is_sent_when_already_on(self):
        outcome, requests = self.run_with([{'PowerState': 'On'}], IloPower.power_on)
        self.assertEqual((outcome, len(requests)), ('already_on', 1))

    def test_power_off_holds_the_button(self):
        outcome, requests = self.run_with([{'PowerState': 'On'}, {}], IloPower.power_off)
        self.assertEqual(outcome, 'sent')
        self.assertTrue(requests[1].full_url.endswith(RESET))
        self.assertEqual(json.loads(requests[1].data), {'ResetType': 'ForceOff'})

    def test_nothing_is_sent_when_already_off(self):
        outcome, requests = self.run_with([{'PowerState': 'Off'}], IloPower.power_off)
        self.assertEqual((outcome, len(requests)), ('already_off', 1))

    def test_missing_privilege_is_explained(self):
        error = HTTPError('url', 400, 'Bad Request', {}, io.BytesIO(b'{"MessageID": "Base.0.10.InsufficientPrivilege"}'))
        with self.assertRaisesRegex(PowerError, 'Virtual Power and Reset'):
            self.run_with([{'PowerState': 'Off'}, error], IloPower.power_on)


if __name__ == '__main__':
    unittest.main()
