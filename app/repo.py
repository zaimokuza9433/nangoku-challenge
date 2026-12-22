"""保存処理（SQLite）。仕様 6。

SQL はこのファイルにだけ書く。本番で PostgreSQL に替えるときは、ここを差し替える。
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (id INTEGER PRIMARY KEY, name TEXT NOT NULL, region_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS facilities (
  id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES organizations(id), name TEXT NOT NULL,
  lat REAL NOT NULL, lon REAL NOT NULL, region_id TEXT NOT NULL, jma_area_code TEXT NOT NULL, owner_note TEXT DEFAULT '',
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fact_snapshots (
  id INTEGER PRIMARY KEY, facility_id INTEGER NOT NULL, raw_json TEXT NOT NULL, data_versions_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY, facility_id INTEGER NOT NULL, language TEXT NOT NULL, mode TEXT NOT NULL,
  fact_snapshot_id INTEGER NOT NULL, facts_json TEXT NOT NULL, facts_hash TEXT NOT NULL, body_json TEXT NOT NULL,
  method TEXT NOT NULL, validation_json TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT NOT NULL,
  glossary_version TEXT NOT NULL, cache_key TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS cards_lookup ON cards(facility_id, language, mode, id);
CREATE INDEX IF NOT EXISTS cards_cache ON cards(cache_key);
CREATE TABLE IF NOT EXISTS glossary_entries (
  id INTEGER PRIMARY KEY, scope TEXT NOT NULL, scope_id TEXT NOT NULL, language TEXT NOT NULL,
  source_text TEXT NOT NULL, preferred_text TEXT NOT NULL, status TEXT NOT NULL, approved_by TEXT, feedback_id INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY, facility_id INTEGER NOT NULL, card_id INTEGER, language TEXT NOT NULL, rating TEXT,
  category TEXT, original_text TEXT, translated_ja TEXT, ai_summary TEXT, ai_json TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fact_flags (
  id INTEGER PRIMARY KEY, fact_key TEXT NOT NULL, scope TEXT NOT NULL, scope_id TEXT NOT NULL, reason TEXT,
  status TEXT NOT NULL, feedback_id INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS generation_logs (
  id INTEGER PRIMARY KEY, card_id INTEGER, facility_id INTEGER, language TEXT, mode TEXT, latency_ms INTEGER, tokens INTEGER,
  result TEXT NOT NULL, fail_reasons TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS card_views (
  id INTEGER PRIMARY KEY, facility_id INTEGER NOT NULL, language TEXT NOT NULL, mode TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS card_views_lookup ON card_views(facility_id, created_at);
CREATE TABLE IF NOT EXISTS alerts (area_code TEXT PRIMARY KEY, status TEXT NOT NULL, source TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(settings.db_path)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)
        # 後から足した列（既存の DB にも足す）
        cols = {r["name"] for r in c.execute("PRAGMA table_info(facilities)")}
        if "name_en" not in cols:
            c.execute("ALTER TABLE facilities ADD COLUMN name_en TEXT DEFAULT ''")


def _row(r) -> dict | None:
    return dict(r) if r else None


# 施設 -----------------------------------------------------------------

def ensure_org(name: str, region_id: str) -> int:
    with conn() as c:
        r = c.execute("SELECT id FROM organizations WHERE name=? AND region_id=?", (name, region_id)).fetchone()
        if r:
            return r["id"]
        return c.execute("INSERT INTO organizations(name, region_id) VALUES (?,?)", (name, region_id)).lastrowid


def create_facility(org_id: int, name: str, lat: float, lon: float, region_id: str, jma_area_code: str, owner_note: str,
                    name_en: str = "") -> int:
    with conn() as c:
        return c.execute(
            "INSERT INTO facilities(org_id, name, name_en, lat, lon, region_id, jma_area_code, owner_note, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (org_id, name, name_en, lat, lon, region_id, jma_area_code, owner_note, now())).lastrowid


def get_facility(fid: int) -> dict | None:
    with conn() as c:
        return _row(c.execute("SELECT * FROM facilities WHERE id=?", (fid,)).fetchone())


def list_facilities() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM facilities ORDER BY id DESC")]


# 根拠とカード -----------------------------------------------------------

def save_snapshot(facility_id: int, raw: dict, data_versions: list) -> int:
    with conn() as c:
        return c.execute("INSERT INTO fact_snapshots(facility_id, raw_json, data_versions_json, created_at) VALUES (?,?,?,?)",
                         (facility_id, json.dumps(raw, ensure_ascii=False), json.dumps(data_versions, ensure_ascii=False), now())).lastrowid


def find_card_by_cache_key(key: str) -> dict | None:
    """使い回せるカード。定型文に差し替えたものは使い回さない（次は AI で作り直す）。"""
    with conn() as c:
        return _row(c.execute("SELECT * FROM cards WHERE cache_key=? AND method='ai' ORDER BY id DESC LIMIT 1", (key,)).fetchone())


def save_card(**kw) -> int:
    kw["created_at"] = now()
    cols = ",".join(kw)
    with conn() as c:
        return c.execute(f"INSERT INTO cards({cols}) VALUES ({','.join('?' * len(kw))})", tuple(kw.values())).lastrowid


def latest_cards(facility_id: int, language: str | None = None) -> list[dict]:
    """施設の、言語・モードごとの最新のカード。"""
    q = """SELECT * FROM cards WHERE id IN (
             SELECT MAX(id) FROM cards WHERE facility_id=? GROUP BY language, mode)"""
    args: list = [facility_id]
    if language:
        q += " AND language=?"
        args.append(language)
    with conn() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY language, mode", args)]


def get_card(card_id: int, facility_id: int) -> dict | None:
    with conn() as c:
        return _row(c.execute("SELECT * FROM cards WHERE id=? AND facility_id=?", (card_id, facility_id)).fetchone())


def snapshot_for_card(card_id: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT raw_json FROM fact_snapshots WHERE id=(SELECT fact_snapshot_id FROM cards WHERE id=?)", (card_id,)).fetchone()
    return json.loads(r["raw_json"]) if r else None


def log_generation(**kw) -> None:
    kw["created_at"] = now()
    with conn() as c:
        c.execute(f"INSERT INTO generation_logs({','.join(kw)}) VALUES ({','.join('?' * len(kw))})", tuple(kw.values()))


# 用語集 -----------------------------------------------------------------

def glossary(facility_id: int, region_id: str, language: str) -> list[dict]:
    """承認済みの用語集。施設の範囲と地域の範囲の両方。"""
    with conn() as c:
        return [dict(r) for r in c.execute(
            """SELECT * FROM glossary_entries WHERE status='approved' AND language=?
               AND ((scope='facility' AND scope_id=?) OR (scope='region' AND scope_id=?)) ORDER BY id""",
            (language, str(facility_id), region_id))]


def glossary_version(facility_id: int, region_id: str, language: str) -> str:
    ids = [g["id"] for g in glossary(facility_id, region_id, language)]
    return f"g{max(ids)}-{len(ids)}" if ids else "g0"


def add_glossary(scope: str, scope_id: str, language: str, source_text: str, preferred_text: str, feedback_id: int | None) -> int:
    with conn() as c:
        return c.execute(
            """INSERT INTO glossary_entries(scope, scope_id, language, source_text, preferred_text, status, approved_by, feedback_id, created_at)
               VALUES (?,?,?,?,?,'approved','facility_owner',?,?)""",
            (scope, scope_id, language, source_text, preferred_text, feedback_id, now())).lastrowid


# フィードバックと「確認中」の印 --------------------------------------------

def add_feedback(**kw) -> int:
    kw.setdefault("status", "new")
    kw["created_at"] = now()
    with conn() as c:
        return c.execute(f"INSERT INTO feedback({','.join(kw)}) VALUES ({','.join('?' * len(kw))})", tuple(kw.values())).lastrowid


def update_feedback(fid: int, **kw) -> None:
    with conn() as c:
        c.execute(f"UPDATE feedback SET {','.join(f'{k}=?' for k in kw)} WHERE id=?", (*kw.values(), fid))


def get_feedback(fid: int) -> dict | None:
    with conn() as c:
        return _row(c.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone())


def list_feedback(facility_id: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM feedback WHERE facility_id=? ORDER BY id DESC", (facility_id,))]


def add_flag(fact_key: str, scope: str, scope_id: str, reason: str, feedback_id: int | None) -> int:
    with conn() as c:
        return c.execute(
            "INSERT INTO fact_flags(fact_key, scope, scope_id, reason, status, feedback_id, created_at) VALUES (?,?,?,?,'open',?,?)",
            (fact_key, scope, scope_id, reason, feedback_id, now())).lastrowid


def open_flags(facility_id: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM fact_flags WHERE status='open' AND ((scope='facility' AND scope_id=?) OR scope='global')", (str(facility_id),))]


# 警報（プロトタイプはモック） ------------------------------------------------

def get_alert(area_code: str) -> dict | None:
    with conn() as c:
        return _row(c.execute("SELECT * FROM alerts WHERE area_code=?", (area_code,)).fetchone())


def set_alert(area_code: str, status: str, source: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO alerts(area_code, status, source, updated_at) VALUES (?,?,?,?) "
                  "ON CONFLICT(area_code) DO UPDATE SET status=excluded.status, source=excluded.source, updated_at=excluded.updated_at",
                  (area_code, status, source, now()))


# 閲覧（本物の閲覧だけを数える。架空の数字は入れない） --------------------------------

def add_view(facility_id: int, language: str, mode: str, source: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO card_views(facility_id, language, mode, source, created_at) VALUES (?,?,?,?,?)",
                  (facility_id, language, mode, source, now()))


def view_counts(since: str | None = None) -> list[dict]:
    """施設・言語・モードごとの閲覧数。since を渡すとそれ以降だけ。"""
    q = "SELECT facility_id, language, mode, COUNT(*) AS n FROM card_views"
    args: list = []
    if since:
        q += " WHERE created_at >= ?"
        args.append(since)
    with conn() as c:
        return [dict(r) for r in c.execute(q + " GROUP BY facility_id, language, mode", args)]


def recent_views(limit: int = 20) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT v.*, f.name AS facility_name FROM card_views v JOIN facilities f ON f.id=v.facility_id ORDER BY v.id DESC LIMIT ?", (limit,))]


def recent_feedback(limit: int = 10) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT b.id, b.facility_id, b.language, b.category, b.translated_ja, b.original_text, b.status, b.created_at, f.name AS facility_name "
            "FROM feedback b JOIN facilities f ON f.id=b.facility_id ORDER BY b.id DESC LIMIT ?", (limit,))]


def feedback_counts() -> dict[int, dict]:
    with conn() as c:
        rows = c.execute("SELECT facility_id, SUM(status='new') AS new, COUNT(*) AS total FROM feedback GROUP BY facility_id").fetchall()
    return {r["facility_id"]: {"new": r["new"] or 0, "total": r["total"]} for r in rows}
