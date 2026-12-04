"""Commit proposals and complete case results independently for safe resumption."""

import json
import sqlite3
from pathlib import Path
from time import time


class Checkpoint:
    def __init__(self, path: Path, identity: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS run_info (id INTEGER PRIMARY KEY CHECK (id=1), identity TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS proposals (case_id TEXT PRIMARY KEY, payload TEXT NOT NULL, captured REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS case_results (case_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS interruptions (captured REAL NOT NULL, payload TEXT NOT NULL);
        ''')
        key = json.dumps(identity, sort_keys=True)
        saved = self.db.execute('SELECT identity FROM run_info WHERE id=1').fetchone()
        if saved and saved[0] != key:
            self.db.close()
            raise ValueError('Checkpoint identity changed. Use a new run directory for a different benchmark, model, or source revision.')
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO run_info VALUES (1,?)', (key,))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def proposal(self, case_id):
        row = self.db.execute('SELECT payload FROM proposals WHERE case_id=?', (case_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_proposal(self, case_id, payload):
        with self.db:
            self.db.execute('INSERT INTO proposals VALUES (?,?,?)', (case_id, json.dumps(payload), time()))

    def save_case(self, case_id, payload):
        with self.db:
            self.db.execute('INSERT INTO case_results VALUES (?,?)', (case_id, json.dumps(payload)))

    def completed(self):
        return {row[0] for row in self.db.execute('SELECT case_id FROM case_results')}

    def results(self):
        return [json.loads(row[0]) for row in self.db.execute('SELECT payload FROM case_results ORDER BY case_id')]

    def latest_proposal(self):
        return self.db.execute('SELECT MAX(captured) FROM proposals').fetchone()[0]

    def attributed_tokens(self):
        return sum(json.loads(row[0])['budget_tokens'] for row in self.db.execute('SELECT payload FROM proposals'))

    def pause(self, payload):
        with self.db:
            self.db.execute('INSERT INTO interruptions VALUES (?,?)', (time(), json.dumps(payload)))
