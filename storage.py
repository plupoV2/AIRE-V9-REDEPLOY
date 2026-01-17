import sqlite3
import json
import time
from typing import Dict, Any, List, Optional

DB_PATH = "aire.db"

def now() -> int:
    return int(time.time())

def db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("""CREATE TABLE IF NOT EXISTS reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at INTEGER NOT NULL,
        address TEXT,
        url TEXT,
        grade TEXT,
        score REAL,
        confidence REAL,
        payload_json TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at INTEGER NOT NULL,
        name TEXT NOT NULL,
        template_json TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS watchlist (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        address TEXT NOT NULL,
        url TEXT,
        target_grade TEXT,
        target_score REAL,
        notes TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS alert_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at INTEGER NOT NULL,
        watchlist_id INTEGER,
        address TEXT,
        url TEXT,
        grade TEXT,
        score REAL,
        confidence REAL,
        hit INTEGER DEFAULT 0,
        payload_json TEXT
    )""")
    conn.commit()
    return conn

# ---- Reports ----
def save_report(address: str, url: str, grade: str, score: float, confidence: float, payload: Dict[str, Any]) -> int:
    conn = db()
    cur = conn.execute(
        "INSERT INTO reports(created_at, address, url, grade, score, confidence, payload_json) VALUES(?,?,?,?,?,?,?)",
        (now(), address, url, grade, score, confidence, json.dumps(payload)),
    )
    conn.commit()
    return int(cur.lastrowid)

def list_reports(limit: int = 50) -> List[Dict[str, Any]]:
    conn = db()
    cur = conn.execute(
        "SELECT id, created_at, address, url, grade, score, confidence FROM reports ORDER BY created_at DESC LIMIT ?",
        (limit,),
    )
    rows = cur.fetchall()
    return [{"id": r[0], "created_at": r[1], "address": r[2], "url": r[3], "grade": r[4], "score": r[5], "confidence": r[6]} for r in rows]

def read_report(report_id: int) -> Dict[str, Any]:
    conn = db()
    cur = conn.execute("SELECT payload_json FROM reports WHERE id=?", (report_id,))
    row = cur.fetchone()
    if not row:
        return {}
    try:
        return json.loads(row[0])
    except Exception:
        return {}

# ---- Templates ----
def upsert_template(name: str, template: Dict[str, Any], template_id: Optional[int] = None) -> int:
    conn = db()
    tjson = json.dumps(template)
    if template_id:
        conn.execute("UPDATE templates SET name=?, template_json=? WHERE id=?", (name, tjson, int(template_id)))
        conn.commit()
        return int(template_id)
    cur = conn.execute("INSERT INTO templates(created_at, name, template_json) VALUES(?,?,?)", (now(), name, tjson))
    conn.commit()
    return int(cur.lastrowid)

def list_templates() -> List[Dict[str, Any]]:
    conn = db()
    cur = conn.execute("SELECT id, created_at, name, template_json FROM templates ORDER BY created_at DESC")
    rows = cur.fetchall()
    out = []
    for r in rows:
        try:
            tj = json.loads(r[3])
        except Exception:
            tj = {}
        out.append({"id": r[0], "created_at": r[1], "name": r[2], "template": tj})
    return out

def delete_template(template_id: int) -> None:
    conn = db()
    conn.execute("DELETE FROM templates WHERE id=?", (int(template_id),))
    conn.commit()

# ---- Watchlist & Alerts ----
def add_watchlist(address: str, url: str = "", target_grade: str = "B", target_score: float = 80.0, notes: str = "") -> int:
    conn = db()
    cur = conn.execute(
        "INSERT INTO watchlist(created_at, updated_at, address, url, target_grade, target_score, notes) VALUES(?,?,?,?,?,?,?)",
        (now(), now(), address, url, target_grade, float(target_score), notes),
    )
    conn.commit()
    return int(cur.lastrowid)

def update_watchlist(item_id: int, **fields) -> None:
    conn = db()
    allowed = {"address","url","target_grade","target_score","notes"}
    sets = []
    vals = []
    for k,v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            vals.append(v)
    sets.append("updated_at=?")
    vals.append(now())
    vals.append(int(item_id))
    conn.execute(f"UPDATE watchlist SET {', '.join(sets)} WHERE id=?", vals)
    conn.commit()

def delete_watchlist(item_id: int) -> None:
    conn = db()
    conn.execute("DELETE FROM watchlist WHERE id=?", (int(item_id),))
    conn.commit()

def list_watchlist() -> List[Dict[str, Any]]:
    conn = db()
    cur = conn.execute("SELECT id, created_at, updated_at, address, url, target_grade, target_score, notes FROM watchlist ORDER BY updated_at DESC")
    rows = cur.fetchall()
    return [{
        "id": r[0], "created_at": r[1], "updated_at": r[2], "address": r[3], "url": r[4],
        "target_grade": r[5], "target_score": r[6], "notes": r[7]
    } for r in rows]

def save_alert_run(watchlist_id: int, address: str, url: str, grade: str, score: float, confidence: float, hit: int, payload: Dict[str, Any]) -> int:
    conn = db()
    cur = conn.execute(
        "INSERT INTO alert_runs(created_at, watchlist_id, address, url, grade, score, confidence, hit, payload_json) VALUES(?,?,?,?,?,?,?,?,?)",
        (now(), int(watchlist_id), address, url, grade, float(score), float(confidence), int(hit), json.dumps(payload)),
    )
    conn.commit()
    return int(cur.lastrowid)

def list_alert_runs(limit: int = 100) -> List[Dict[str, Any]]:
    conn = db()
    cur = conn.execute(
        "SELECT id, created_at, watchlist_id, address, url, grade, score, confidence, hit FROM alert_runs ORDER BY created_at DESC LIMIT ?",
        (int(limit),),
    )
    rows = cur.fetchall()
    return [{
        "id": r[0], "created_at": r[1], "watchlist_id": r[2], "address": r[3], "url": r[4],
        "grade": r[5], "score": r[6], "confidence": r[7], "hit": r[8]
    } for r in rows]

def read_alert_run(run_id: int) -> Dict[str, Any]:
    conn = db()
    cur = conn.execute("SELECT payload_json FROM alert_runs WHERE id=?", (int(run_id),))
    row = cur.fetchone()
    if not row:
        return {}
    try:
        return json.loads(row[0])
    except Exception:
        return {}
