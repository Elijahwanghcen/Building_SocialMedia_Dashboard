from datetime import UTC, datetime

from reeltracker.backfill import backfill_pass, init_states
from reeltracker.config import load_comp_config
from reeltracker.graph import FixtureSource
from reeltracker.poller import poll_once
from tests.conftest import FIXTURES

G = FIXTURES / "graph"
T1 = datetime(2026, 11, 30, 12, tzinfo=UTC)


def first_poll(conn, settings, folder="poll_1"):
    comp = load_comp_config(settings.properties_path)
    return poll_once(conn, FixtureSource(G / folder), comp, now=T1, mode="fixtures", max_pages=1, pause_pct=95)


def state(conn, handle):
    return conn.execute("SELECT b.* FROM backfill_state b JOIN properties p ON p.id=b.property_id WHERE p.handle=?",
                        (handle,)).fetchone()


def test_recent_then_history_marks_late_and_records_progress(conn, settings):
    first_poll(conn, settings)
    assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 4  # page 1 only
    init_states(conn, page_size=3, now=T1)
    assert state(conn, "alphaapts")["phase"] == "recent"  # full page, oldest item 3 days old
    assert state(conn, "betaliving")["phase"] == "done"  # page 1 held its whole history

    src = FixtureSource(G / "poll_1")
    res = backfill_pass(conn, src, stop_pct=95, now=T1, page_size=3, mode="fixtures")
    assert res.calls == 2 and not res.stopped  # page 1 again (no stored cursor yet), then page 2
    st = state(conn, "alphaapts")
    assert st["phase"] == "done" and st["pages"] == 2 and st["oldest_seen_at"] == "2026-11-10T16:00:00Z"
    late = dict(conn.execute("SELECT ig_media_id, first_seen_late FROM posts").fetchall())
    assert late["900000000000000004"] == 1 and late["900000000000000005"] == 1
    assert late["900000000000000001"] == 0
    recent_late = conn.execute("SELECT id FROM posts WHERE ig_media_id='900000000000000004'").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE post_id=?", (recent_late,)).fetchone()[0] == 1
    m = conn.execute("SELECT views_24h, quality_24h, quality_7d FROM post_metrics WHERE post_id=?",
                     (recent_late,)).fetchone()
    assert m["views_24h"] is None and m["quality_24h"] == "first_seen_late" and m["quality_7d"] == "unavailable"
    assert conn.execute("SELECT mode, api_calls FROM poll_runs ORDER BY id DESC LIMIT 1").fetchone()[:] == ("fixtures", 2)


def test_call_limit_saves_cursor_and_next_pass_continues(conn, settings):
    first_poll(conn, settings)
    init_states(conn, page_size=3, now=T1)
    res = backfill_pass(conn, FixtureSource(G / "poll_1"), max_calls=1, now=T1, page_size=3, mode="fixtures")
    assert res.calls == 1 and "call limit" in res.stopped
    st = state(conn, "alphaapts")
    assert st["phase"] == "recent" and st["cursor"] == "QVFIUkFMUEhBMg" and st["pages"] == 1
    res2 = backfill_pass(conn, FixtureSource(G / "poll_1"), max_calls=1, now=T1, page_size=3, mode="fixtures")
    assert res2.calls == 1 and state(conn, "alphaapts")["phase"] == "done"


def test_stops_at_usage_threshold(conn, settings):
    first_poll(conn, settings)
    init_states(conn, page_size=3, now=T1)
    res = backfill_pass(conn, FixtureSource(G / "rate_limited"), stop_pct=80, now=T1, page_size=3, mode="fixtures")
    assert res.calls == 1 and "85%" in res.stopped
    assert state(conn, "alphaapts")["pages"] == 1


def test_stops_on_rate_limit_error_with_regain_time(conn, settings):
    first_poll(conn, settings)
    init_states(conn, page_size=1, now=T1)
    conn.execute("UPDATE backfill_state SET phase='recent'")
    conn.commit()
    res = backfill_pass(conn, FixtureSource(G / "rate_limit_error"), stop_pct=95, now=T1, page_size=1,
                        mode="fixtures")
    assert "80002" in res.stopped and res.regain_minutes == 12


def test_poll_records_page1_cursor_for_unstarted_backfill(conn, settings):
    first_poll(conn, settings)
    init_states(conn, page_size=3, now=T1)
    first_poll(conn, settings)  # next hourly poll hands its page-1 cursor to the backfill
    assert state(conn, "alphaapts")["cursor"] == "QVFIUkFMUEhBMg"
    res = backfill_pass(conn, FixtureSource(G / "poll_1"), now=T1, page_size=3, mode="fixtures")
    assert res.calls == 1  # starts at page 2 directly


def test_history_reaches_12_months_and_reopens_handles_stopped_at_90_days(conn):
    from importlib.resources import files

    from reeltracker.backfill import HISTORY_DAYS, pending

    assert HISTORY_DAYS == 365
    pid = conn.execute("SELECT id FROM properties LIMIT 1").fetchone()[0]
    pid2 = conn.execute("SELECT id FROM properties WHERE id<>? LIMIT 1", (pid,)).fetchone()[0]
    conn.execute("DELETE FROM backfill_state")
    conn.execute("INSERT INTO backfill_state(property_id, phase, cursor, oldest_seen_at) VALUES "
                 "(?, 'done', 'abc', strftime('%Y-%m-%dT%H:%M:%SZ','now','-95 days'))", (pid,))
    conn.execute("INSERT INTO backfill_state(property_id, phase, cursor, oldest_seen_at) VALUES "
                 "(?, 'done', NULL, strftime('%Y-%m-%dT%H:%M:%SZ','now','-95 days'))", (pid2,))
    conn.executescript((files("reeltracker") / "migrations" / "005_history_12_months.sql").read_text())
    phases = dict(conn.execute("SELECT property_id, phase FROM backfill_state").fetchall())
    assert phases == {pid: "history", pid2: "done"}  # no cursor = the account's whole history was already read
    conn.execute("UPDATE properties SET status='ok', active=1")
    assert pending(conn)


def test_media_runs_per_page_and_rereading_a_page_finishes_stranded_posts(conn, settings):
    """Images and metrics are done page by page, so a stop part-way leaves nothing half done; a post whose
    image step never ran (media_status still 'pending') gets it when its page is read again."""
    first_poll(conn, settings)
    conn.execute("UPDATE posts SET media_status='none'")  # the fixture poll ran no image step
    init_states(conn, page_size=3, now=T1)
    batches = []
    media = lambda c, items: batches.append([i["id"] for _, i in items])  # noqa: E731
    backfill_pass(conn, FixtureSource(G / "poll_1"), max_calls=1, now=T1, page_size=3, mode="fixtures", media_fn=media)
    assert batches == []  # page 1 again: nothing new on it
    backfill_pass(conn, FixtureSource(G / "poll_1"), max_calls=1, now=T1, page_size=3, mode="fixtures", media_fn=media)
    assert len(batches) == 1 and "900000000000000005" in batches[0]  # page 2's new posts, right after that page
    late = conn.execute("SELECT id FROM posts WHERE ig_media_id='900000000000000005'").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM post_metrics WHERE post_id=?", (late,)).fetchone()[0] == 1

    conn.execute("UPDATE posts SET media_status='pending' WHERE id=?", (late,))
    conn.execute("UPDATE backfill_state SET phase='history', cursor=NULL")
    conn.commit()
    batches.clear()
    backfill_pass(conn, FixtureSource(G / "poll_1"), now=T1, page_size=3, mode="fixtures", media_fn=media)
    assert any("900000000000000005" in b for b in batches)
