"""SPEC 12 items 2-3: bad handles don't stop the poll; new-post detection; snapshots only for reels < 8 days."""
from datetime import UTC, datetime

from reeltracker.config import load_comp_config
from reeltracker.graph import FixtureSource
from reeltracker.poller import format_table, poll_once
from tests.conftest import FIXTURES

G = FIXTURES / "graph"
T1 = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
T3 = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)


def comp(settings):
    return load_comp_config(settings.properties_path)


def test_not_business_handle_sets_status_and_poll_continues(conn, settings):
    res = poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures")
    by = {r.handle: r for r in res.rows}
    assert by["personalacct"].status == "not_business"
    assert "not a business" in by["personalacct"].detail
    assert by["alphaapts"].status == "ok" and by["betaliving"].status == "ok"
    st = conn.execute("SELECT status, status_detail FROM properties WHERE handle='personalacct'").fetchone()
    assert st["status"] == "not_business" and st["status_detail"]
    assert "personalacct" in format_table(res)


def test_not_found_handle_is_recorded_and_skipped_next_time(conn, settings, tmp_path):
    conn.execute("INSERT INTO properties(handle, name, added_at) VALUES ('ghosthandle', 'Ghost', '2026-01-01T00:00:00Z')")
    conn.commit()
    res = poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures")
    ghost = {r.handle: r for r in res.rows}["ghosthandle"]
    assert ghost.status == "not_found" and "cannot be found" in ghost.detail
    src = FixtureSource(G / "poll_2")
    res2 = poll_once(conn, src, comp(settings), now=T2, mode="fixtures")
    assert {r.handle: r for r in res2.rows}["ghosthandle"].status == "not_found"
    assert src.calls == 4  # alpha p1+p2, beta, personal; ghost not called again


def test_new_posts_and_snapshots_only_for_recent_posts(conn, settings):
    res = poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures")
    alpha = {r.handle: r for r in res.rows}["alphaapts"]
    # page 1: 2 reels + 1 image, page 2 fetched because page 1's oldest item is < 8 days: 2 reels
    assert alpha.reels_seen == 4 and alpha.this_poll == 4 and alpha.new == 4 and alpha.new_feed == 1
    # 3 recent reels + the recent image get a snapshot; the 20-day-old reel gets none
    assert alpha.snapshots == 4
    assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM posts WHERE is_reel=1").fetchone()[0] == 5
    old = conn.execute("SELECT id FROM posts WHERE ig_media_id='900000000000000005'").fetchone()["id"]
    assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE post_id=?", (old,)).fetchone()[0] == 0

    res2 = poll_once(conn, FixtureSource(G / "poll_2"), comp(settings), now=T2, mode="fixtures")
    assert res2.new_posts == 0
    a2 = {r.handle: r for r in res2.rows}["alphaapts"]
    assert a2.snapshots == 4 and a2.this_poll == 4 and a2.reels_seen == 4
    assert conn.execute("SELECT COUNT(*) FROM account_snapshots").fetchone()[0] == 2  # < 24h apart: not repeated


def test_rate_limit_header_pauses_rest_of_run(conn, settings):
    from reeltracker.poller import PAUSE_PCT

    assert PAUSE_PCT == 95  # the fixture reports 85%, so these tests pause at 80% explicitly
    res = poll_once(conn, FixtureSource(G / "rate_limited"), comp(settings), now=T1, mode="fixtures", pause_pct=80)
    assert res.paused
    by = {r.handle: r for r in res.rows}
    assert by["alphaapts"].status == "ok"
    assert by["betaliving"].status == "skipped" and "rate-limit" in by["betaliving"].detail
    assert res.next_interval_minutes == 120


def test_new_reel_triggers_media_and_notify(conn, settings):
    seen, notes = [], []
    poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures",
              media_fn=lambda c, items: seen.extend(items), notify_fn=lambda p, i: notes.append(i["id"]))
    assert len(seen) == 6 and len(notes) == 5  # media step for every new post; notifications for reels only


def test_rate_limit_error_stops_run_and_reports_regain_time(conn, settings):
    src = FixtureSource(G / "rate_limit_error")
    res = poll_once(conn, src, comp(settings), now=T1, mode="fixtures")
    by = {r.handle: r for r in res.rows}
    assert res.rate_limited and res.regain_minutes == 12
    assert by["alphaapts"].status == "ok"
    assert by["betaliving"].status == "skipped" and "80002" in by["betaliving"].detail
    assert by["personalacct"].status == "skipped" and "rate-limit error" in by["personalacct"].detail
    assert res.remaining == ["betaliving", "personalacct"]
    assert src.calls == 3  # alpha p1 + p2, beta (error); personal never called
    # finishing only the remaining handles later
    res2 = poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures",
                     only_handles=res.remaining)
    assert [r.handle for r in res2.rows] == ["betaliving", "personalacct"]
    assert {r.status for r in res2.rows} == {"ok", "not_business"}


def test_first_poll_overrides_page_limit_and_threshold(conn, settings):
    src = FixtureSource(G / "rate_limited")  # alphaapts reports 85% usage
    res = poll_once(conn, src, comp(settings), now=T1, mode="fixtures", pause_pct=95, max_pages=1)
    assert not res.paused and src.calls == 3  # no page 2, and 85% < 95% so nothing paused
    assert {r.handle: r for r in res.rows}["alphaapts"].reels_seen == 2
    assert poll_once(conn, FixtureSource(G / "rate_limited"), comp(settings), now=T2, mode="fixtures",
                     pause_pct=80).paused


def test_skipped_handles_go_first_next_run(conn, settings):
    res = poll_once(conn, FixtureSource(G / "rate_limited"), comp(settings), now=T1, mode="fixtures", pause_pct=80)
    assert [r.handle for r in res.rows if r.status == "skipped"] == ["betaliving", "personalacct"]
    res2 = poll_once(conn, FixtureSource(G / "poll_2"), comp(settings), now=T2, mode="fixtures")
    assert [r.handle for r in res2.rows][:2] == ["betaliving", "personalacct"]


def test_app_wide_block_stops_the_run_after_one_call(conn, settings):
    """Code 200 / subcode 5258005 ("API access blocked") refuses the whole app: stop, keep handle statuses."""
    poll_once(conn, FixtureSource(G / "poll_1"), comp(settings), now=T1, mode="fixtures")
    src = FixtureSource(G / "app_blocked")
    res = poll_once(conn, src, comp(settings), now=T2, mode="fixtures")
    assert src.calls == 1 and res.paused
    assert all(r.status == "skipped" for r in res.rows if r.handle != "personalacct")
    assert "ACTION NEEDED" in res.rows[0].detail
    assert conn.execute("SELECT status FROM properties WHERE handle='alphaapts'").fetchone()[0] == "ok"
