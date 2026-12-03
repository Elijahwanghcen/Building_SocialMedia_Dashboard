"""SPEC 12 item 7: classification stores results and falls back to thumbnail-only."""
import json

import pytest

from reeltracker.ai.classify import classify_pending, classify_post, classify_schema, pending_post_ids
from reeltracker.ai.claude_cli import CliResult, UsageLimitError


def _reel(conn, mid="555", media_status="thumb_only"):
    pid = conn.execute("SELECT id FROM properties WHERE handle='alphaapts'").fetchone()[0]
    return conn.execute(
        "INSERT INTO posts(ig_media_id, property_id, is_reel, caption, posted_at, first_seen_at, media_status) "
        "VALUES (?, ?, 1, 'Rooftop pool tour #westcampus 6 weeks free!', '2026-11-30T17:00:00Z', "
        "'2026-11-30T17:00:00Z', ?)", (mid, pid, media_status)).lastrowid


def test_thumbnail_fallback_and_result_stored(conn, settings, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "log.jsonl"))
    post_id = _reel(conn)
    d = settings.media_dir / "555"
    d.mkdir(parents=True)
    (d / "thumb.jpg").write_bytes(b"jpeg")
    assert classify_post(conn, settings, post_id) == "done"
    c = conn.execute("SELECT * FROM current_classifications WHERE post_id=?", (post_id,)).fetchone()
    assert c["status"] == "done" and c["category"] == "unit_tour" and c["inputs_used"] == "thumbnail+caption"
    assert c["summary"] and c["has_people"] == 1 and json.loads(c["features_json"]) == ["rooftop pool"]
    call = json.loads((tmp_path / "log.jsonl").read_text().splitlines()[0])
    assert str((d / "thumb.jpg").resolve()) in call["argv"][1]
    assert "Alpha Apartments" in call["stdin"] and "#westcampus" in call["stdin"]


def test_frames_preferred_over_thumbnail(conn, settings):
    seen = {}

    def runner(prompt, **kw):
        seen.update(kw)
        return CliResult("", {"category": "amenity_showcase", "summary": "Pool", "has_people": False,
                              "confidence": 0.8}, "s", 0.0, 1)

    post_id = _reel(conn, media_status="frames")
    d = settings.media_dir / "555"
    d.mkdir(parents=True)
    for n in ("thumb.jpg", "frame_1.jpg", "frame_2.jpg"):
        (d / n).write_bytes(b"x")
    classify_post(conn, settings, post_id, runner=runner)
    assert [p.name for p in seen["image_paths"]] == ["frame_1.jpg", "frame_2.jpg"]
    assert conn.execute("SELECT inputs_used FROM classifications").fetchone()[0] == "frames+caption"


def test_failure_then_rerun_keeps_latest_as_current(conn, settings, monkeypatch):
    post_id = _reel(conn)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "is_error")
    assert classify_post(conn, settings, post_id) == "failed"
    assert pending_post_ids(conn) == [post_id]
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "success")
    assert classify_pending(conn, settings)["done"] == 1
    assert pending_post_ids(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM classifications").fetchone()[0] == 2
    assert conn.execute("SELECT status FROM current_classifications").fetchone()[0] == "done"


def test_usage_limit_leaves_pending_and_stops(conn, settings, monkeypatch):
    _reel(conn, "1")
    _reel(conn, "2")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "usage_limit")
    counts = classify_pending(conn, settings)
    assert counts["stopped_on_usage_limit"] and counts["pending"] == 1
    assert len(pending_post_ids(conn)) == 2


def test_media_not_ready_is_skipped(conn):
    _reel(conn, media_status="pending")
    assert pending_post_ids(conn) == []


def test_schema_uses_config_categories():
    s = classify_schema(["a", "b"])
    assert s["properties"]["category"]["enum"] == ["a", "b"]
    assert set(s["required"]) == {"category", "summary", "has_people", "confidence"}


def test_usage_limit_error_propagates_from_classify_post(conn, settings):
    def runner(*a, **k):
        raise UsageLimitError("limit")

    with pytest.raises(UsageLimitError):
        classify_post(conn, settings, _reel(conn), runner=runner)
    assert conn.execute("SELECT status FROM classifications").fetchone()[0] == "pending"
