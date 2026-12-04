"""Test history in SQLite, with screenshots stored as PNG files next to it."""
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

ACTIVE = ('powering_on', 'running')
FINISHED = ('passed', 'failed', 'stopped', 'error')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    power_on INTEGER NOT NULL DEFAULT 0,
    shut_down INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    ended_at REAL,
    state TEXT,
    pass_percent INTEGER,
    error_count INTEGER,
    had_errors INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    last_capture_at REAL,
    next_snapshot_at REAL
);
CREATE TABLE IF NOT EXISTS screenshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id INTEGER NOT NULL REFERENCES tests(id),
    taken_at REAL NOT NULL,
    kind TEXT NOT NULL,
    state TEXT,
    pass_percent INTEGER,
    error_count INTEGER
);
CREATE INDEX IF NOT EXISTS screenshots_test ON screenshots(test_id, taken_at);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id INTEGER NOT NULL REFERENCES tests(id),
    at REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_test ON events(test_id, id);
CREATE TABLE IF NOT EXISTS webhooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    delivered_at REAL
);
'''

COLUMNS = {'label', 'description', 'status', 'state', 'pass_percent', 'error_count', 'had_errors', 'reason', 'message',
           'last_capture_at', 'next_snapshot_at', 'ended_at'}


def write_atomic(path, data):
    temporary = path.with_name(path.name + '.tmp')
    try:
        with temporary.open('wb') as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.directory / 'memtest.db', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock, self.db:
            self.db.executescript(SCHEMA)
            # Columns that databases from earlier versions do not have yet.
            present = {row['name'] for row in self.db.execute('PRAGMA table_info(tests)')}
            for column, definition in (('description', "TEXT NOT NULL DEFAULT ''"),
                                       ('shut_down', 'INTEGER NOT NULL DEFAULT 0')):
                if column not in present:
                    self.db.execute(f'ALTER TABLE tests ADD COLUMN {column} {definition}')

    def close(self):
        with self.lock:
            self.db.close()

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, args)]

    def _one(self, sql, args=()):
        rows = self._all(sql, args)
        return rows[0] if rows else None

    def _write(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).lastrowid

    # Tests

    def create_test(self, label, power_on, now=None, description='', shut_down=False):
        status = 'powering_on' if power_on else 'running'
        return self._write(
            '''INSERT INTO tests (label, description, status, power_on, shut_down, started_at)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (label, description, status, int(power_on), int(shut_down), time.time() if now is None else now))

    def test(self, test_id):
        return self._one('''SELECT t.*, (SELECT COUNT(*) FROM screenshots s WHERE s.test_id = t.id)
                            AS screenshot_count FROM tests t WHERE t.id = ?''', (test_id,))

    def tests(self):
        return self._all('''SELECT t.*, (SELECT COUNT(*) FROM screenshots s WHERE s.test_id = t.id)
                            AS screenshot_count FROM tests t ORDER BY t.id DESC''')

    def active_test(self):
        row = self._one('SELECT id FROM tests WHERE status IN (?, ?) ORDER BY id DESC LIMIT 1', ACTIVE)
        return self.test(row['id']) if row else None

    def update_test(self, test_id, **values):
        if not values:
            return
        if not set(values) <= COLUMNS:
            raise ValueError('Unknown test column')
        assignments = ', '.join(f'{name} = ?' for name in values)
        self._write(f'UPDATE tests SET {assignments} WHERE id = ?', (*values.values(), test_id))

    def finish_test(self, test_id, status, message='', webhook=None, now=None):
        """Close a test and, in the same transaction, queue its notification."""
        if status not in FINISHED:
            raise ValueError('Not a final status')
        now = time.time() if now is None else now
        with self.lock, self.db:
            self.db.execute('UPDATE tests SET status = ?, message = ?, ended_at = ? WHERE id = ?',
                            (status, message, now, test_id))
            if webhook is not None:
                self.db.execute('INSERT INTO webhooks (payload) VALUES (?)', (json.dumps(webhook),))

    def delete_test(self, test_id):
        with self.lock:
            shots = self.screenshots(test_id)
            with self.db:
                for table, column in (('screenshots', 'test_id'), ('events', 'test_id'), ('tests', 'id')):
                    self.db.execute(f'DELETE FROM {table} WHERE {column} = ?', (test_id,))
        for shot in shots:
            self.screenshot_path(shot).unlink(missing_ok=True)
        self.latest_path(test_id).unlink(missing_ok=True)
        try:
            self.test_directory(test_id).rmdir()
        except OSError:
            pass

    # Events

    def add_event(self, test_id, text, now=None):
        self._write('INSERT INTO events (test_id, at, text) VALUES (?, ?, ?)',
                    (test_id, time.time() if now is None else now, text))

    def events(self, test_id):
        return self._all('SELECT id, at, text FROM events WHERE test_id = ? ORDER BY id', (test_id,))

    # Screenshots

    def test_directory(self, test_id):
        return self.directory / 'tests' / str(int(test_id))

    def latest_path(self, test_id):
        return self.test_directory(test_id) / 'latest.png'

    def screenshot_path(self, shot):
        return self.test_directory(shot['test_id']) / f'{int(shot["id"])}.png'

    def save_latest(self, test_id, png):
        self.test_directory(test_id).mkdir(parents=True, exist_ok=True)
        write_atomic(self.latest_path(test_id), png)

    def add_screenshot(self, test_id, png, kind, taken_at, result):
        with self.lock, self.db:
            shot_id = self.db.execute(
                '''INSERT INTO screenshots (test_id, taken_at, kind, state, pass_percent, error_count)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (test_id, taken_at, kind, result.get('state'), result.get('pass_percent'),
                 result.get('error_count'))).lastrowid
            # Writing inside the transaction means a failed write leaves no row.
            self.test_directory(test_id).mkdir(parents=True, exist_ok=True)
            write_atomic(self.screenshot_path({'id': shot_id, 'test_id': test_id}), png)
        return shot_id

    def screenshot(self, shot_id):
        return self._one('SELECT * FROM screenshots WHERE id = ?', (shot_id,))

    def screenshots(self, test_id):
        return self._all('SELECT * FROM screenshots WHERE test_id = ? ORDER BY taken_at, id', (test_id,))

    # Webhook queue

    def pending_webhooks(self):
        return [(row['id'], json.loads(row['payload'])) for row in
                self._all('SELECT id, payload FROM webhooks WHERE delivered_at IS NULL ORDER BY id')]

    def mark_delivered(self, webhook_id):
        self._write('UPDATE webhooks SET delivered_at = ? WHERE id = ?', (time.time(), webhook_id))
