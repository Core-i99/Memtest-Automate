"""Read and switch server power through the iLO 4 Redfish API.

Only three things are ever requested: reading the system resource, and the
ComputerSystem.Reset action with ResetType "On" or "ForceOff". ForceOff is the
iLO's equivalent of holding the power button: MemTest86 runs without an operating
system that could shut down by itself. There is deliberately no reset code.
"""
import base64
import json
import threading
import time
import urllib.error
import urllib.request

from .ilo_http import base_url, ssl_context

SYSTEM = '/redfish/v1/Systems/1/'
RESET = '/redfish/v1/Systems/1/Actions/ComputerSystem.Reset/'


class PowerError(RuntimeError):
    pass


class IloPower:
    def __init__(self, settings, timeout=15):
        self.settings = settings
        self.timeout = timeout

    def _request(self, path, data=None):
        s = self.settings
        token = base64.b64encode(f'{s.user}:{s.password}'.encode()).decode('ascii')
        headers = {'Authorization': 'Basic ' + token, 'Accept': 'application/json', 'OData-Version': '4.0'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(data).encode()
        request = urllib.request.Request(base_url(s.host, s.https_port) + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, context=ssl_context(s.insecure), timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode('utf-8', errors='replace')
            if exc.code == 403 or 'InsufficientPrivilege' in detail:
                raise PowerError(f'The iLO user "{s.user}" is not allowed to do this. '
                                 'It needs the "Virtual Power and Reset" privilege.') from None
            if exc.code == 401:
                raise PowerError('The iLO rejected the user name or password') from None
            raise PowerError(f'The iLO answered with HTTP {exc.code}') from None
        except (OSError, urllib.error.URLError) as exc:
            raise PowerError(f'Could not reach the iLO: {getattr(exc, "reason", exc)}') from None
        if data is not None:
            return None
        try:
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError
        except ValueError:
            raise PowerError('The iLO sent an unreadable answer') from None
        return result

    def _system(self):
        system = self._request(SYSTEM)
        state = system.get('PowerState') or system.get('Power')
        if not isinstance(state, str):
            raise PowerError('The iLO did not report a power state')
        return system, state

    def state(self):
        """Return the power state as reported by iLO, normally "On" or "Off"."""
        return self._system()[1]

    def power_on(self):
        """Switch the server on if it is off. Returns "already_on" or "sent"."""
        return self._switch('On', wanted='On', required='Off', action='power on')

    def power_off(self):
        """Cut the power if the server is on. Returns "already_off" or "sent"."""
        return self._switch('ForceOff', wanted='Off', required='On', action='power off')

    def _switch(self, reset_type, wanted, required, action):
        system, state = self._system()
        if state == wanted:
            return f'already_{wanted.lower()}'
        if state != required:
            raise PowerError(f'Not sending {action} while the power state is "{state}"')
        target = RESET
        try:
            advertised = system['Actions']['#ComputerSystem.Reset']['target']
            if isinstance(advertised, str) and advertised.startswith('/redfish/'):
                target = advertised
        except (KeyError, TypeError):
            pass
        self._request(target, {'ResetType': reset_type})
        return 'sent'


class PowerStatus:
    """Cached power state, refreshed in the background so requests never block."""

    def __init__(self, power, ttl=30):
        self.power = power
        self.ttl = ttl
        self.lock = threading.Lock()
        self.value = {'state': None, 'error': None, 'checked_at': None}
        self.checked = None
        self.refreshing = False

    def get(self):
        with self.lock:
            stale = self.checked is None or time.monotonic() - self.checked >= self.ttl
            if stale and not self.refreshing:
                self.refreshing = True
                threading.Thread(target=self.refresh, daemon=True).start()
            return dict(self.value)

    def refresh(self):
        try:
            value = {'state': self.power.state(), 'error': None}
        except Exception as exc:
            value = {'state': None, 'error': str(exc)}
        with self.lock:
            self.value = {**value, 'checked_at': time.time()}
            self.checked = time.monotonic()
            self.refreshing = False

    def invalidate(self):
        with self.lock:
            self.checked = None
