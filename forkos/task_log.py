"""SQLite checkpoints for bounded performance sessions. Incident records stay separate."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


class TaskLog:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS performance_tasks (id TEXT PRIMARY KEY, state TEXT NOT NULL)")
            db.execute("UPDATE performance_tasks SET state = json_set(state, '$.status', 'interrupted', "
                       "'$.active', json('false'), '$.summary', 'Console restarted. Start a new measurement.') "
                       "WHERE json_extract(state, '$.active') = 1")

    def save(self, state):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("INSERT INTO performance_tasks VALUES (?, ?) "
                       "ON CONFLICT(id) DO UPDATE SET state=excluded.state", (state["id"], json.dumps(state)))

    def get(self, task_id=None):
        with closing(sqlite3.connect(self.path)) as db:
            if task_id:
                row = db.execute("SELECT state FROM performance_tasks WHERE id=?", (task_id,)).fetchone()
            else:
                row = db.execute("SELECT state FROM performance_tasks ORDER BY rowid DESC LIMIT 1").fetchone()
            return json.loads(row[0]) if row else None

    def recent(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id, json_extract(state,'$.started'), json_extract(state,'$.status') "
                              "FROM performance_tasks ORDER BY rowid DESC LIMIT 15").fetchall()
            return [{"id": key, "started": at, "status": status} for key, at, status in rows]

    def recall(self, platform, rate):
        """Recent measurements are hints only. Each new task has to prove its own result."""
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id, json_extract(state,'$.outcomes') FROM performance_tasks "
                              "WHERE json_extract(state,'$.platform')=? ORDER BY rowid DESC LIMIT 12",
                              (platform,)).fetchall()
        results = []
        for task_id, outcomes in rows:
            for outcome in reversed(json.loads(outcomes)):
                if outcome["config"].get("rate") == rate:
                    results.append({"task": task_id, **outcome})
                    if len(results) == 4:
                        return results
        return results
