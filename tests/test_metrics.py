"""SPEC 12 items 4-5: views_at interpolation/nearest/unavailable; frequency + DST-aware histogram."""
from datetime import UTC, datetime, timedelta

import pytest

from reeltracker.config import load_comp_config
from reeltracker.graph import FixtureSource
from reeltracker.metrics import frequency, leaderboard, views_at
from reeltracker.poller import poll_once
from tests.conftest import FIXTURES

P = datetime(2026, 11, 30, 11, 0, tzinfo=UTC)


def h(x):
    return P + timedelta(hours=x)


def test_interpolates_between_neighbours():
    v, q = views_at([(h(1), 100), (h(23), 2000), (h(27), 2800)], P, 24)
    assert q == "interpolated" and v == pytest.approx(2200)


def test_exact_snapshot_counts_as_interpolated():
    assert views_at([(h(24), 500)], P, 24) == (500.0, "interpolated")


def test_nearest_within_two_hours_only_one_side():
    assert views_at([(h(22.5), 900)], P, 24) == (900.0, "nearest")
    assert views_at([(h(25.9), 1000)], P, 24) == (1000.0, "nearest")


def test_unavailable_and_never_extrapolates():
    assert views_at([(h(1), 10), (h(5), 50)], P, 24) == (None, "unavailable")
    assert views_at([(h(30), 10)], P, 24) == (None, "unavailable")
    assert views_at([], P, 24) == (None, "unavailable")
    assert views_at([(h(23), None), (h(25), None)], P, 24) == (None, "unavailable")


def test_end_to_end_24h_from_fixture_polls(conn, settings):
    comp = load_comp_config(settings.properties_path)
    for n, t in [(1, datetime(2026, 11, 30, 12, tzinfo=UTC)), (2, datetime(2026, 12, 1, 10, tzinfo=UTC)),
                 (3, datetime(2026, 12, 1, 14, tzinfo=UTC))]:
        poll_once(conn, FixtureSource(FIXTURES / "graph" / f"poll_{n}"), comp, now=t, mode="fixtures")
    m = conn.execute("SELECT m.* FROM post_metrics m JOIN posts p ON p.id=m.post_id "
                     "WHERE p.ig_media_id='900000000000000001'").fetchone()
    assert m["quality_24h"] == "interpolated" and m["views_24h"] == pytest.approx(2200)
    assert m["likes_24h"] == pytest.approx(180 + 50 / 4)
    assert m["views_24h_per_1k_followers"] == pytest.approx(2200 / 5200 * 1000)
    assert m["quality_7d"] == "unavailable"
    rows = {r["handle"]: r for r in leaderboard(conn, settings, now=datetime(2026, 12, 1, 14, tzinfo=UTC))}
    assert rows["alphaapts"]["median_24h"] is not None


def _insert(conn, prop, ts):
    conn.execute("INSERT INTO posts(ig_media_id, property_id, is_reel, posted_at, first_seen_at) VALUES (?,?,1,?,?)",
                 (f"m{ts}", prop, ts, ts))


def test_frequency_and_histogram_across_dst(conn):
    pid = conn.execute("SELECT id FROM properties WHERE handle='alphaapts'").fetchone()[0]
    # US DST ended 2026-11-01. 15:00 UTC is 10 AM CDT before, 9 AM CST after.
    for ts in ["2026-10-25T15:00:00Z", "2026-10-31T15:00:00Z", "2026-11-02T15:00:00Z", "2026-11-08T15:00:00Z"]:
        _insert(conn, pid, ts)
    conn.execute("INSERT INTO posts(ig_media_id, property_id, is_reel, posted_at, first_seen_at) "
                 "VALUES ('img1', ?, 0, '2026-11-05T15:00:00Z', '2026-11-05T15:00:00Z')", (pid,))
    conn.commit()
    f = frequency(conn, pid, "America/Chicago", now=datetime(2026, 11, 15, tzinfo=UTC), weeks=4)
    assert f["reels_per_week"] == 1.0 and f["posts_per_week"] == 1.25
    assert f["reel_share"] == pytest.approx(0.8)
    assert f["median_gap_days"] == pytest.approx(6) and f["mean_gap_days"] == pytest.approx(14 / 3)
    # Sun 10/25 10 AM CDT, Sat 10/31 10 AM CDT, Mon 11/2 9 AM CST, Sun 11/8 9 AM CST
    assert f["histogram"] == {(6, 10): 1, (5, 10): 1, (0, 9): 1, (6, 9): 1}
    assert f["days_since_last_reel"] == pytest.approx(6.375)
