"""The review queue. One SQLite file remembers every proposal and every decision,
which is what makes the daily run safe to repeat."""
import json
import sqlite3
from datetime import datetime, timezone
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    key TEXT PRIMARY KEY,          -- fingerprint of the finding (see matcher._key)
    kind TEXT, title TEXT, summary TEXT, confidence TEXT, recommend TEXT,
    location_slug TEXT,
    payload TEXT,                  -- evidence, website record, CRM records, API actions (JSON)
    status TEXT,                   -- pending | approved | rejected | failed | info | withdrawn
    first_seen TEXT, last_seen TEXT,
    decided_at TEXT, reviewer_note TEXT,
    result TEXT                    -- what the API returned when the change was applied (JSON)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ran_at TEXT, locations INTEGER, accounts INTEGER,
    new_proposals INTEGER, already_decided INTEGER, still_pending INTEGER, withdrawn INTEGER, note TEXT
);
"""
DECIDED = ("approved", "rejected", "failed")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(exist_ok=True)
    db = sqlite3.connect(config.DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d.update(json.loads(d.pop("payload")))
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d


def save_run(db, proposals: list[dict], n_locations: int, n_accounts: int, note: str = "") -> dict:
    """Insert new findings, leave decided ones alone, withdraw pending ones that no longer apply."""
    ts = now()
    counts = {"new": 0, "decided": 0, "pending": 0, "withdrawn": 0}
    seen = set()
    for p in proposals:
        seen.add(p["key"])
        row = db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
        payload = json.dumps({k: p[k] for k in ("evidence", "actions", "website", "crm")})
        status = "info" if p["kind"] == "confident_match" else "pending"
        if row is None:
            db.execute("INSERT INTO proposals (key,kind,title,summary,confidence,recommend,location_slug,payload,status,first_seen,last_seen) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (p["key"], p["kind"], p["title"], p["summary"], p["confidence"], p["recommend"],
                        p["location_slug"], payload, status, ts, ts))
            counts["new"] += status == "pending"
        elif row["status"] in DECIDED:
            counts["decided"] += 1            # already decided: never re-proposed
            db.execute("UPDATE proposals SET last_seen=? WHERE key=?", (ts, p["key"]))
        else:
            counts["pending"] += row["status"] == "pending"
            new_status = status if row["status"] == "withdrawn" else row["status"]
            db.execute("UPDATE proposals SET last_seen=?, payload=?, summary=?, status=? WHERE key=?",
                       (ts, payload, p["summary"], new_status, p["key"]))
    # Anything still open that today's run did not produce is no longer true: take it off the queue.
    for r in db.execute("SELECT key FROM proposals WHERE status IN ('pending','info')").fetchall():
        if r["key"] not in seen:
            db.execute("UPDATE proposals SET status='withdrawn' WHERE key=?", (r["key"],))
            counts["withdrawn"] += 1
    db.execute("INSERT INTO runs (ran_at,locations,accounts,new_proposals,already_decided,still_pending,withdrawn,note) VALUES (?,?,?,?,?,?,?,?)",
               (ts, n_locations, n_accounts, counts["new"], counts["decided"], counts["pending"], counts["withdrawn"], note))
    db.commit()
    return counts


def list_by_status(db, *statuses) -> list[dict]:
    q = ",".join("?" * len(statuses))
    rows = db.execute(f"SELECT * FROM proposals WHERE status IN ({q}) ORDER BY kind, title", statuses).fetchall()
    return [_row(r) for r in rows]


def get(db, key: str) -> dict | None:
    r = db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()
    return _row(r) if r else None


def decide(db, key: str, status: str, note: str = "", result=None):
    db.execute("UPDATE proposals SET status=?, decided_at=?, reviewer_note=?, result=? WHERE key=?",
               (status, now(), note, json.dumps(result) if result is not None else None, key))
    db.commit()


def save_progress(db, key: str, result):
    db.execute("UPDATE proposals SET result=? WHERE key=?", (json.dumps(result), key))
    db.commit()


def last_run(db):
    r = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def previous_location_count(db) -> int:
    r = db.execute("SELECT locations FROM runs WHERE locations > 0 ORDER BY id DESC LIMIT 1").fetchone()
    return r["locations"] if r else 0
