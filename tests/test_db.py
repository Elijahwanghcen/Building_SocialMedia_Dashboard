from reeltracker.db import migrate, parse_ts, sync_properties


def test_migrations_create_tables_and_are_idempotent(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ["properties", "account_snapshots", "posts", "snapshots", "post_metrics", "classifications",
              "poll_runs", "ai_calls", "schema_migrations"]:
        assert t in tables
    assert migrate(conn) == []


def test_sync_skips_null_handles_and_deactivates_removed(conn):
    rows = conn.execute("SELECT handle FROM properties WHERE active=1 ORDER BY handle").fetchall()
    assert [r[0] for r in rows] == ["alphaapts", "betaliving", "personalacct"]
    sync_properties(conn, [{"handle": "alphaapts", "name": "Alpha"}])
    active = [r[0] for r in conn.execute("SELECT handle FROM properties WHERE active=1")]
    assert active == ["alphaapts"]


def test_parse_meta_timestamp():
    assert parse_ts("2026-11-30T15:04:05+0000").isoformat() == "2026-11-30T15:04:05+00:00"


def test_paused_properties_are_not_tracked(conn):
    sync_properties(conn, [{"handle": "alphaapts", "name": "Alpha"}, {"handle": "betaliving", "name": "B", "paused": True}])
    assert [r[0] for r in conn.execute("SELECT handle FROM properties WHERE active=1")] == ["alphaapts"]
