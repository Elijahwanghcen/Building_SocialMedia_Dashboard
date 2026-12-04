"""SPEC 12 item 10 (pages): every dashboard page renders on a fixture DB and on an empty DB without exceptions."""
from datetime import UTC, datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from reeltracker.ai.classify import classify_pending
from reeltracker.config import load_comp_config
from reeltracker.graph import FixtureSource
from reeltracker.media import mark_no_media
from reeltracker.poller import poll_once
from tests.conftest import FIXTURES

DASH = Path(__file__).resolve().parents[1] / "dashboard"
PAGES = ["this_week", "reel_gallery", "whats_working", "property_profiles", "trends", "digests", "data_export"]


def _fill(conn, settings):
    comp = load_comp_config(settings.properties_path)
    for n, t in [(1, datetime(2026, 11, 30, 12, tzinfo=UTC)), (2, datetime(2026, 12, 1, 10, tzinfo=UTC)),
                 (3, datetime(2026, 12, 1, 14, tzinfo=UTC))]:
        poll_once(conn, FixtureSource(FIXTURES / "graph" / f"poll_{n}"), comp, now=t, mode="fixtures",
                  media_fn=mark_no_media)
    conn.execute("UPDATE poll_runs SET mode='live'")
    conn.commit()
    classify_pending(conn, settings)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    (settings.reports_dir / "digest_2026-12-01.md").write_text("# Reel Tracker digest\n\n## Comp summary\n- test\n")


def _run(page: str) -> AppTest:
    at = AppTest.from_file(str(DASH / "views" / f"{page}.py"), default_timeout=60)
    at.run()
    return at


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_with_fixture_data(page, conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    at = _run(page)
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown) + " ".join(str(t.value) for t in at.title)
    assert "No data yet" not in " ".join(i.value for i in at.info)
    assert text


def test_gallery_detail_panel_and_this_week_tiles(conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    at = AppTest.from_file(str(DASH / "views" / "this_week.py"), default_timeout=60)
    at.session_state["f_dates"] = (datetime(2026, 11, 1).date(), datetime(2026, 12, 31).date())
    at.run()
    assert not at.exception
    assert [m.label for m in at.metric][:4] == ["Posts by comps (7 days)", "Median 24h views (7 days)",
                                                 "Top reel (7 days, views so far)", "Most active property (7 days)"]
    g = AppTest.from_file(str(DASH / "views" / "reel_gallery.py"), default_timeout=60)
    g.session_state["f_dates"] = (datetime(2026, 11, 1).date(), datetime(2026, 12, 31).date())
    g.run()
    first = g.selectbox(key="gallery_pick").options[1]
    g.selectbox(key="gallery_pick").select_index(1).run()
    assert not g.exception and first
    assert any("AI summary" in m.value for m in g.markdown)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_on_empty_db(page, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    at = _run(page)
    assert not at.exception, at.exception
    infos = " ".join(i.value for i in at.info)
    if page not in ("digests", "data_export"):
        assert "No data yet: first poll runs at" in infos
    else:
        assert infos


def test_app_entrypoint_navigation(settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    at = AppTest.from_file(str(DASH / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception


def test_labels_handle_missing_values():
    import sys

    sys.path.insert(0, str(DASH))
    from common import nice_cat, nice_hook

    assert nice_cat(float("nan")) == "Not classified yet" and nice_cat(None) == "Not classified yet"
    assert nice_cat("unit_tour") == "Unit tour" and nice_hook(float("nan")) == "Unknown"


def test_leaderboard_week_slider_flips_weeks(conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    at = AppTest.from_file(str(DASH / "views" / "this_week.py"), default_timeout=60)
    at.run()
    assert not at.exception
    slider = at.select_slider(key="lb_week")
    weeks = slider.options
    assert len(weeks) >= 2 and "this week" in weeks[-1]
    fixture_week = datetime(2026, 11, 30).date()  # Monday of the week holding the fixture reels
    slider.set_value(fixture_week).run()
    assert not at.exception
    lb = at.dataframe[0].value
    assert {"Posts this week", "Week before", "Change", "Posts / week (4-wk avg)"} <= set(lb.columns)
    counts = lb.loc[lb["Posts this week"] != "–", "Posts this week"].astype(int)
    assert counts.sum() > 0
    at.select_slider(key="lb_week").set_value(datetime(2026, 11, 23).date()).run()
    assert not at.exception


@pytest.mark.parametrize("page", PAGES[:5])  # the pages with sidebar filters
@pytest.mark.parametrize("mode", ["Feed posts", "Reels + feed posts"])
def test_pages_render_for_feed_posts(page, mode, conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    at = AppTest.from_file(str(DASH / "views" / f"{page}.py"), default_timeout=60)
    at.session_state["f_kind"] = mode
    at.session_state["f_dates"] = (datetime(2026, 11, 1).date(), datetime(2026, 12, 31).date())
    at.run()
    assert not at.exception, at.exception
    assert at.radio(key="_f_kind").value == mode


def test_switch_changes_leaderboard_measure(conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    at = AppTest.from_file(str(DASH / "views" / "this_week.py"), default_timeout=60)
    at.run()
    assert "Median views so far" in at.dataframe[0].value.columns
    at.radio(key="_f_kind").set_value("Feed posts").run()
    assert not at.exception
    cols = set(at.dataframe[0].value.columns)
    assert {"Posts this week", "Median likes + comments so far", "Median 24h likes + comments"} <= cols
    assert at.metric[0].label == "Posts by comps (7 days)"
    assert any("photos and carousels only" in c.value for c in at.caption)


def test_trends_page_engagement_and_followers(conn, settings, monkeypatch):
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    pid = conn.execute("SELECT id FROM properties ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO account_snapshots(property_id, captured_at, followers_count) VALUES (?,?,?)",
                 (pid, "2026-11-20T12:00:00Z", 1000))
    conn.commit()
    at = AppTest.from_file(str(DASH / "views" / "trends.py"), default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    heads = [h.value for h in at.subheader]
    assert any(h.startswith("Engagement over time") for h in heads) and "Followers" in heads
    tbl = at.dataframe[0].value
    assert {"Property", "Followers", "Change (7 days)", "Growth %"} <= set(tbl.columns)
    for by, per in [("Month", "Per 1K followers"), ("Week", "Per post")]:
        at.radio(key="trend_by").set_value(by)
        at.radio(key="trend_per").set_value(per).run()
        assert not at.exception, at.exception
    at.radio(key="trend_fol_how").set_value("Follower count").run()
    assert not at.exception


def test_data_export_while_a_run_is_in_progress(conn, settings, monkeypatch):
    """A backfill still running has no finish time or totals; the health tiles use the last finished run."""
    monkeypatch.setenv("REELTRACKER_HOME", str(settings.root))
    _fill(conn, settings)
    conn.execute("INSERT INTO poll_runs(started_at, mode) VALUES ('2026-12-01T15:00:00Z', 'backfill')")
    conn.commit()
    at = _run("data_export")
    assert not at.exception, at.exception
