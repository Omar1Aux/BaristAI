"""Durable ordered readings. SQLite is the authority across threads and restarts."""

import json
import sqlite3
from collections import OrderedDict
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock

from .engine import Analyzer

MAX_ROWS = 5000


class Conflict(Exception):
    """An event would fork an existing session."""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._cache = OrderedDict()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS events(
                    machine TEXT NOT NULL, session TEXT NOT NULL, seq INTEGER NOT NULL,
                    payload TEXT NOT NULL, frame TEXT NOT NULL, final INTEGER NOT NULL,
                    received INTEGER NOT NULL DEFAULT (unixepoch()),
                    PRIMARY KEY(machine, session, seq)
                ) WITHOUT ROWID
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def append(self, machine, session, row, seq, final):
        key = (machine, session)
        payload = json.dumps(row, sort_keys=True, allow_nan=False)
        # Interprocess ordering comes from the write transaction. The local lock
        # only protects the small cache of in-progress analyzers.
        with self._lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM events WHERE machine=? AND session=? AND seq=?",
                (*key, seq),
            ).fetchone()
            if existing:
                if existing["payload"] != payload or existing["final"] != final:
                    raise Conflict("sequence number already used with different data")
                return json.loads(existing["frame"]), False

            last = db.execute(
                "SELECT seq, final FROM events WHERE machine=? AND session=? ORDER BY seq DESC LIMIT 1",
                key,
            ).fetchone()
            if last and last["final"]:
                raise Conflict("session already closed")
            expected = last["seq"] + 1 if last else 1
            if seq != expected:
                raise Conflict(f"expected seq {expected}")

            position, analyzer = self._cache.pop(key, (0, None))
            if analyzer is None or position != seq - 1:
                analyzer = Analyzer(include_segments=False)
                for old in db.execute(
                    "SELECT payload FROM events WHERE machine=? AND session=? ORDER BY seq", key
                ):
                    analyzer.push(json.loads(old["payload"]))
            frame = analyzer.push(row, final=final)
            frame.update(seq=seq, final=final)
            db.execute(
                "INSERT INTO events(machine,session,seq,payload,frame,final) VALUES (?,?,?,?,?,?)",
                (*key, seq, payload, json.dumps(frame, allow_nan=False), final),
            )
            db.commit()
            if not final:
                self._cache[key] = (seq, analyzer)
                if len(self._cache) > 16:
                    self._cache.popitem(last=False)
            return frame, True

    def after(self, machine, session, cursor):
        with self.connect() as db:
            return [
                json.loads(row["frame"])
                for row in db.execute(
                    """SELECT frame FROM events WHERE machine=? AND session=? AND seq>?
                       ORDER BY seq LIMIT 200""",
                    (machine, session, cursor),
                )
            ]

    def status(self, machine, session):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM events WHERE machine=? AND session=? ORDER BY seq DESC LIMIT 1",
                (machine, session),
            ).fetchone()
            return {
                "count": row["seq"] if row else 0,
                "latest": json.loads(row["frame"]) if row else None,
                "final": bool(row and row["final"]),
            }

    def sessions(self):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute("""
                    SELECT machine, session, max(seq) AS count, max(received) AS updated,
                           max(final) AS final
                    FROM events GROUP BY machine, session
                    ORDER BY updated DESC, session DESC LIMIT 50
                """)
            ]
