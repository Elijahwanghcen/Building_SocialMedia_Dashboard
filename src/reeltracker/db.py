"""SQLite access: connection, numbered SQL migrations, and syncing properties from YAML."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(s: str | None) -> datetime | None:
    """Parse ISO-8601 including Meta's `+0000` offsets."""
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    if len(s) > 5 and s[-5] in "+-" and s[-3] != ":":
        s = s[:-2] + ":" + s[-2:]
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path)
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _migrations() -> list[tuple[int, str]]:
    folder = resources.files("reeltracker") / "migrations"
    out = []
    for f in folder.iterdir():
        if f.name.endswith(".sql"):
            out.append((int(f.name.split("_", 1)[0]), f.read_text()))
    return sorted(out)


def migrate(conn: sqlite3.Connection) -> list[int]:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for version, sql in _migrations():
        if version in done:
            continue
        conn.executescript(sql)
        conn.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, iso(utcnow())))
        applied.append(version)
    conn.commit()
    return applied


def sync_properties(conn: sqlite3.Connection, props: list[dict]) -> dict:
    """Upsert properties that have a handle; deactivate handles no longer in the YAML."""
    now = iso(utcnow())
    seen = set()
    added = 0
    for p in props:
        h = p.get("handle")
        if not h or p.get("paused"):
            continue
        seen.add(h)
        row = conn.execute("SELECT id FROM properties WHERE handle=?", (h,)).fetchone()
        if row:
            conn.execute("UPDATE properties SET name=?, grp=?, submarket=?, website=?, active=1 WHERE id=?",
                         (p["name"], p.get("group"), p.get("submarket"), p.get("website"), row["id"]))
        else:
            conn.execute("INSERT INTO properties(handle, name, grp, submarket, website, status, added_at) "
                         "VALUES (?,?,?,?,?,NULL,?)", (h, p["name"], p.get("group"), p.get("submarket"),
                                                       p.get("website"), now))
            added += 1
    for r in conn.execute("SELECT id, handle FROM properties WHERE active=1").fetchall():
        if r["handle"] not in seen:
            conn.execute("UPDATE properties SET active=0 WHERE id=?", (r["id"],))
    conn.commit()
    return {"added": added, "active": len(seen)}


def open_db(settings, sync: bool = True) -> sqlite3.Connection:
    """Open + migrate the configured DB and (optionally) sync properties from YAML."""
    from reeltracker.config import load_comp_config

    conn = connect(settings.db_path)
    migrate(conn)
    if sync:
        sync_properties(conn, load_comp_config(settings.properties_path)["properties"])
    return conn
