"""One PR record per session in the existing harness SQLite database."""
import json
import time


class ReviewStore:
    def __init__(self, db):
        self.db = db
        db.execute('CREATE TABLE IF NOT EXISTS pr_reviews '
                   '(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, started REAL NOT NULL, doc TEXT NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS pr_reviews_session ON pr_reviews(session_id, started DESC)')
        db.commit()

    def put(self, doc):
        with self.db:
            self.db.execute('INSERT INTO pr_reviews VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET doc=excluded.doc',
                            (doc['id'], doc['sessionId'], doc['startedAt'], json.dumps(doc, ensure_ascii=False)))
        return dict(doc)

    def get(self, sid, review_id):
        row = self.db.execute('SELECT doc FROM pr_reviews WHERE session_id=? AND id=?', (sid, review_id)).fetchone()
        return json.loads(row[0]) if row else None

    def latest(self, sid):
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT doc FROM pr_reviews WHERE session_id=? ORDER BY started DESC LIMIT 5', (sid,))]


class PrStore:
    def __init__(self, db):
        self.db = db
        db.execute('CREATE TABLE IF NOT EXISTS pr_records (session_id TEXT PRIMARY KEY, doc TEXT NOT NULL, '
                   'operation TEXT, pushed_sha TEXT)')
        columns = {row[1] for row in db.execute('PRAGMA table_info(pr_records)')}
        for column in ('operation', 'pushed_sha'):
            if column not in columns:
                db.execute(f'ALTER TABLE pr_records ADD COLUMN {column} TEXT')
        db.commit()

    def get(self, sid):
        row = self.db.execute('SELECT doc FROM pr_records WHERE session_id=?', (sid,)).fetchone()
        return json.loads(row[0]) if row else None

    def operation(self, sid):
        row = self.db.execute('SELECT operation FROM pr_records WHERE session_id=?', (sid,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def set_operation(self, sid, operation):
        with self.db:
            self.db.execute('UPDATE pr_records SET operation=? WHERE session_id=?',
                            (json.dumps(operation) if operation else None, sid))

    def pushed_sha(self, sid):
        row = self.db.execute('SELECT pushed_sha FROM pr_records WHERE session_id=?', (sid,)).fetchone()
        return row[0] if row else None

    def mark_pushed(self, sid, head):
        with self.db:
            self.db.execute('UPDATE pr_records SET pushed_sha=? WHERE session_id=?', (head, sid))

    def put(self, record, *, finish_rotation=False):
        record = {**record, 'updatedAt': time.time()}
        with self.db:
            self.db.execute('INSERT INTO pr_records (session_id, doc) VALUES (?,?) ON CONFLICT(session_id) '
                            'DO UPDATE SET doc=excluded.doc',
                            (record['sessionId'], json.dumps(record, ensure_ascii=False)))
            if finish_rotation:
                self.db.execute('UPDATE pr_records SET operation=NULL, pushed_sha=NULL WHERE session_id=?',
                                (record['sessionId'],))
        return record
