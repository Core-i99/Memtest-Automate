"""Command line entry point: python -m memtest {serve,screenshot}."""
import argparse
import fcntl
from pathlib import Path
import shutil
import signal
import sys
import threading

from dotenv import load_dotenv

from . import config
from .console import capture
from .notify import Notifier
from .power import IloPower, PowerStatus
from .runner import Runner
from .store import Store
from .web import App, make_server


def serve(settings, args):
    if not shutil.which('tesseract'):
        raise SystemExit('Tesseract OCR is required; install tesseract-ocr and its English language data')
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with (settings.data_dir / '.app.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another copy is already using this data directory') from None
        store = Store(settings.data_dir)
        notifier = Notifier(settings.webhook_url, store)
        power = IloPower(settings)
        runner = Runner(settings, store, power, notifier)
        server = make_server((args.bind, args.port), App(settings, store, runner, PowerStatus(power), notifier))
        # Shutdown must run on another thread; serve_forever holds this one.
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
        notifier.start()
        runner.resume()
        print(f'Open http://127.0.0.1:{server.server_port}/ (Ctrl+C to stop)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            runner.shutdown()
            notifier.close()
            server.server_close()
            store.close()


def screenshot(settings, args):
    try:
        png, width, height = capture(settings)
        Path(args.output).write_bytes(png)
    except Exception as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    print(f'Saved {width}x{height} screenshot to {args.output}')
    return 0


def main(argv=None):
    load_dotenv(config.ROOT / '.env')
    parser = argparse.ArgumentParser(prog='python -m memtest', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    web = commands.add_parser('serve', help='run the web interface')
    web.add_argument('--bind', default='127.0.0.1', help='address to listen on (default: 127.0.0.1)')
    web.add_argument('--port', type=int, default=8765)
    shot = commands.add_parser('screenshot', help='save one console screenshot')
    shot.add_argument('--output', default='screenshot.png')
    args = parser.parse_args(argv)
    try:
        settings = config.from_env()
        if args.command == 'serve':
            return serve(settings, args) or 0
        return screenshot(settings, args)
    except ValueError as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    sys.exit(main())
