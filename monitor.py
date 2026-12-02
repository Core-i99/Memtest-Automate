#!/usr/bin/env python3
"""Capture and inspect MemTest86 screenshots at regular intervals."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

from dotenv import load_dotenv
from screenshot import capture, positive
from memtest_state import analyze_png
from webhook import CompletionWebhook, FINISHED


def prune_screenshots(output, keep=10):
    """Keep the newest monitor-generated screenshots, leaving other files alone."""
    names = re.compile(r'\d{8}T\d{6}\.\d{6}Z\.png')
    screenshots = sorted(
        (path for path in output.iterdir()
         if names.fullmatch(path.name) and path.is_file() and not path.is_symlink()),
        key=lambda path: path.name,
        reverse=True,
    )
    for path in screenshots[keep:]:
        path.unlink()


def main():
    load_dotenv(Path(__file__).resolve().with_name('.env'))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default=os.environ.get('ILO_HOST'), help='iLO hostname or IP address (or ILO_HOST in .env)')
    parser.add_argument('--https-port', type=int, default=443)
    parser.add_argument('--output-dir', default='captures', help='directory for PNG files and results.jsonl')
    parser.add_argument('--interval', type=positive, default=30, help='seconds between captures (default: 30)')
    parser.add_argument('--wait', type=positive, default=5, help='seconds to wait for initial video (default: 5)')
    parser.add_argument('--timeout', type=positive, default=30, help='initial connection timeout (default: 30)')
    parser.add_argument('--insecure', action='store_true', help='accept an untrusted iLO HTTPS certificate')
    parser.add_argument('--share', action='store_true', help='request to share an active console session')
    args = parser.parse_args()
    if not args.host or not os.environ.get('ILO_USER') or not os.environ.get('ILO_PASSWORD'):
        parser.error('set ILO_HOST, ILO_USER and ILO_PASSWORD in .env or the environment (or use --host)')
    if not 0 < args.https_port <= 65535 or args.wait >= args.timeout:
        parser.error('port must be 1–65535 and timeout must exceed wait')
    if not shutil.which('tesseract'):
        parser.error('Tesseract OCR is required; install tesseract-ocr and its English language data')
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    lock = (output / '.monitor.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        parser.exit(1, 'Another monitor is already running for this output directory.\n')
    try:
        webhook = CompletionWebhook(os.environ.get('HOME_ASSISTANT_WEBHOOK_URL'), output)
    except (ValueError, RuntimeError) as exc:
        lock.close()
        parser.exit(1, f'{exc}\n')

    def save(png):
        timestamp = datetime.now(timezone.utc)
        path = output / (timestamp.strftime('%Y%m%dT%H%M%S.%fZ') + '.png')
        path.write_bytes(png)
        try:
            result = analyze_png(png).as_dict()
        except (OSError, RuntimeError, ValueError) as exc:
            result = {'state': 'unknown', 'pass_percent': None, 'error_count': None, 'reason': f'OCR failed: {exc}'}
        record = {'timestamp': timestamp.isoformat(), 'screenshot': str(path), **result}
        line = json.dumps(record, ensure_ascii=False)
        with (output / 'results.jsonl').open('a', encoding='utf-8') as log:
            log.write(line + '\n')
        try:
            webhook.observe(record)
        except OSError as exc:
            print(f'Warning: could not save webhook delivery state ({type(exc).__name__}).', file=sys.stderr, flush=True)
        try:
            prune_screenshots(output)
        except OSError as exc:
            print(f'Warning: could not remove old screenshots: {exc}', file=sys.stderr, flush=True)
        print(line, flush=True)
        return record

    print('Monitoring iLO console. Press Ctrl+C to stop.', file=sys.stderr, flush=True)
    try:
        while True:
            started = time.monotonic()
            try:
                try:
                    webhook.deliver()
                except OSError as exc:
                    print(f'Warning: could not save webhook delivery state ({type(exc).__name__}).', file=sys.stderr, flush=True)
                png, _, _ = capture(args)
                result = save(png)
                try:
                    webhook.deliver()
                except OSError as exc:
                    print(f'Warning: could not save webhook delivery state ({type(exc).__name__}).', file=sys.stderr, flush=True)
                if result['state'] in FINISHED:
                    print('Test completed. Stopped monitoring.', file=sys.stderr, flush=True)
                    return 0
            except KeyboardInterrupt:
                print('\nStopped monitoring.', file=sys.stderr)
                return 0
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                print(f'Capture failed: {exc}; retrying at the next interval', file=sys.stderr, flush=True)
            try:
                time.sleep(max(0, args.interval - (time.monotonic() - started)))
            except KeyboardInterrupt:
                print('\nStopped monitoring.', file=sys.stderr)
                return 0
    finally:
        lock.close()


if __name__ == '__main__':
    sys.exit(main())
