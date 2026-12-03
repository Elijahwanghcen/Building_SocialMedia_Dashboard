"""SPEC 12 items 8-9: digest markdown from faked CLI output; report CSV columns; demo end to end."""
import csv
from datetime import UTC, datetime

from reeltracker.ai.classify import classify_pending
from reeltracker.ai.digest import build_stats, generate_digest
from reeltracker.config import load_comp_config
from reeltracker.demo import run_demo
from reeltracker.graph import FixtureSource
from reeltracker.media import mark_no_media
from reeltracker.poller import poll_once
from reeltracker.report import FREQ_COLUMNS, REEL_COLUMNS, write_reports
from tests.conftest import FIXTURES

NOW = datetime(2026, 12, 1, 14, tzinfo=UTC)


def _load(conn, settings):
    comp = load_comp_config(settings.properties_path)
    for n, t in [(1, datetime(2026, 11, 30, 12, tzinfo=UTC)), (2, datetime(2026, 12, 1, 10, tzinfo=UTC)), (3, NOW)]:
        poll_once(conn, FixtureSource(FIXTURES / "graph" / f"poll_{n}"), comp, now=t, mode="fixtures",
                  media_fn=mark_no_media)
    classify_pending(conn, settings)


def test_digest_writes_markdown_from_fake_cli(conn, settings, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "log.jsonl"))
    _load(conn, settings)
    stats = build_stats(conn, settings, days=7, now=NOW)
    assert "Alpha Apartments" in stats and "## Median 24h views by category" in stats
    path = generate_digest(conn, settings, days=7, now=NOW)
    assert path.name == "digest_2026-12-01.md" and path.parent == settings.reports_dir
    text = path.read_text()
    assert text.startswith("# Reel Tracker digest") and "## Comp summary" in text and "Stats sent to Claude" in text
    assert conn.execute("SELECT purpose, ok FROM ai_calls ORDER BY id DESC LIMIT 1").fetchone()[:] == ("digest", 1)


def test_report_csv_columns(conn, settings, tmp_path):
    _load(conn, settings)
    paths = write_reports(conn, settings, tmp_path / "out")
    header = lambda p: next(csv.reader(open(p)))  # noqa: E731
    assert header(paths["reels"]) == REEL_COLUMNS
    assert header(paths["frequency"]) == FREQ_COLUMNS
    lb = header(paths["leaderboard"])
    for col in ["property", "reels_per_week", "median_24h", "mean_24h", "median_24h_per_1k", "top_category"]:
        assert col in lb
    rows = list(csv.DictReader(open(paths["reels"])))
    assert len(rows) == 5 and all(r["category"] for r in rows)


def test_demo_runs_end_to_end(tmp_path, capsys):
    assert run_demo(out_dir=tmp_path / "demo") == 0
    out = capsys.readouterr().out
    assert "fixture poll 3" in out and "classified with faked Claude CLI" in out and "Alpha Apartments" in out
    assert (tmp_path / "demo" / "reels.csv").exists()
