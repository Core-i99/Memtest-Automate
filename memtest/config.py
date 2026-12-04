"""Settings, taken from the environment (and an optional .env file)."""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    host: str
    user: str
    password: str
    https_port: int = 443
    insecure: bool = False
    share: bool = False
    data_dir: Path = ROOT / 'captures'
    interval: float = 30
    snapshot_interval: float = 15 * 60
    wait: float = 5
    timeout: float = 30
    webhook_url: str = ''

    def __repr__(self):
        # Never let the password or webhook secret end up in a log.
        return f'Settings(host={self.host!r}, data_dir={str(self.data_dir)!r})'


def flag(value):
    return (value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def number(env, name, default, low, high):
    text = (env.get(name) or '').strip()
    if not text:
        return default
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f'{name} must be a number') from None
    if not low <= value <= high:
        raise ValueError(f'{name} must be between {low} and {high}')
    return value


def from_env(env=None):
    env = os.environ if env is None else env
    missing = [name for name in ('ILO_HOST', 'ILO_USER', 'ILO_PASSWORD') if not env.get(name)]
    if missing:
        raise ValueError('Set ' + ', '.join(missing) + ' in .env or the environment')
    port = int(number(env, 'ILO_HTTPS_PORT', 443, 1, 65535))
    interval = number(env, 'CAPTURE_INTERVAL_SECONDS', 30, 5, 3600)
    snapshot = number(env, 'SNAPSHOT_INTERVAL_MINUTES', 15, 0.1, 1440) * 60
    return Settings(
        host=env['ILO_HOST'].strip(), user=env['ILO_USER'], password=env['ILO_PASSWORD'],
        https_port=port, insecure=flag(env.get('ILO_INSECURE')), share=flag(env.get('ILO_SHARE_CONSOLE')),
        data_dir=Path(env.get('DATA_DIR') or ROOT / 'captures'),
        interval=interval, snapshot_interval=snapshot,
        webhook_url=(env.get('HOME_ASSISTANT_WEBHOOK_URL') or '').strip())
