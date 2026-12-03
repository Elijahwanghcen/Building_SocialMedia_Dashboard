"""Feed posts (photos, carousels) are tracked like reels and measured by likes + comments."""
from datetime import UTC, datetime

from PIL import Image

from reeltracker.ai.classify import build_input, classify_post, format_label, pending_post_ids
from reeltracker.ai.claude_cli import CliResult
from reeltracker.config import load_comp_config
from reeltracker.graph import FixtureSource
from reeltracker.media import media_processor, process_image_post
from reeltracker.poller import poll_once
from reeltracker.report import reels_frame
from tests.conftest import FIXTURES

G = FIXTURES / "graph"
T1 = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
IMAGE_ID = "900000000000000002"  # the photo post in the poll_1 / poll_2 fixtures


def _poll(conn, settings, n=1, now=T1, **kw):
    return poll_once(conn, FixtureSource(G / f"poll_{n}"), load_comp_config(settings.properties_path), now=now,
                     mode="fixtures", **kw)


def test_feed_post_gets_snapshots_metrics_and_latest_counts(conn, settings):
    _poll(conn, settings, 1, T1)
    _poll(conn, settings, 2, T2)
    post = conn.execute("SELECT * FROM posts WHERE ig_media_id=?", (IMAGE_ID,)).fetchone()
    assert post["is_reel"] == 0 and post["media_status"] == "pending"
    assert post["latest_like_count"] is not None and post["counts_at"]
    assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE post_id=?", (post["id"],)).fetchone()[0] == 2
    m = conn.execute("SELECT * FROM post_metrics WHERE post_id=?", (post["id"],)).fetchone()
    assert m["engagement_24h"] is not None and m["views_24h"] is None
    last = conn.execute("SELECT like_count FROM snapshots WHERE post_id=? ORDER BY captured_at DESC LIMIT 1",
                        (post["id"],)).fetchone()[0]
    assert m["latest_likes"] == last  # newest snapshot wins over the counts stored at first collection


def test_old_posts_get_latest_counts_without_snapshots(conn, settings):
    """A post older than the snapshot window still shows its likes/comments so far (from the last fetch)."""
    _poll(conn, settings, 1, T1)
    old = conn.execute("SELECT id FROM posts WHERE ig_media_id='900000000000000005'").fetchone()["id"]
    assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE post_id=?", (old,)).fetchone()[0] == 0
    m = conn.execute("SELECT latest_views, latest_likes FROM post_metrics WHERE post_id=?", (old,)).fetchone()
    assert m["latest_views"] is not None and m["latest_likes"] is not None


def test_already_collected_posts_are_not_reprocessed_or_updated(conn, settings):
    """Posts we already have are not re-downloaded, re-queued for AI, or given fresh counts on later polls."""
    _poll(conn, settings, 1, T1)
    conn.execute("UPDATE posts SET media_status=NULL WHERE ig_media_id=?", (IMAGE_ID,))  # saved before feed tracking
    conn.commit()
    old = conn.execute("SELECT id, latest_like_count, counts_at FROM posts WHERE ig_media_id='900000000000000005'"
                       ).fetchone()
    seen = []
    _poll(conn, settings, 2, T2, media_fn=lambda c, items: seen.extend(i["id"] for _, i in items))
    assert IMAGE_ID not in seen
    assert conn.execute("SELECT media_status FROM posts WHERE ig_media_id=?", (IMAGE_ID,)).fetchone()[0] is None
    after = conn.execute("SELECT latest_like_count, counts_at FROM posts WHERE id=?", (old["id"],)).fetchone()
    assert tuple(after) == (old["latest_like_count"], old["counts_at"])


def test_image_post_saves_shrunk_thumbnail(conn, settings, tmp_path):
    _poll(conn, settings, 1, T1)
    post_id = conn.execute("SELECT id FROM posts WHERE ig_media_id=?", (IMAGE_ID,)).fetchone()[0]

    def fetch(url, dest):
        Image.new("RGB", (1440, 1800), "red").save(dest, "JPEG")

    item = {"id": IMAGE_ID, "media_type": "IMAGE", "media_product_type": "FEED", "media_url": "https://x/p.jpg"}
    assert process_image_post(conn, post_id, item, tmp_path, fetch=fetch) == "thumb_only"
    with Image.open(tmp_path / IMAGE_ID / "thumb.jpg") as img:
        assert max(img.size) == 768
    assert conn.execute("SELECT media_status FROM posts WHERE id=?", (post_id,)).fetchone()[0] == "thumb_only"


def test_media_processor_routes_photos_and_carousels_to_image_step(conn, settings):
    _poll(conn, settings, 1, T1)
    post_id = conn.execute("SELECT id FROM posts WHERE ig_media_id=?", (IMAGE_ID,)).fetchone()[0]
    urls = []
    run = media_processor(settings, fetch=lambda url, dest: (urls.append(url), dest.write_bytes(b"\xff\xd8jpeg")))
    run(conn, [(post_id, {"id": IMAGE_ID, "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED",
                          "media_url": "https://x/first.jpg", "timestamp": "2026-11-29T18:00:00+0000"})])
    assert urls == ["https://x/first.jpg"]


def test_feed_posts_are_classified_with_their_format(conn, settings):
    _poll(conn, settings, 1, T1)
    post_id = conn.execute("SELECT id FROM posts WHERE ig_media_id=?", (IMAGE_ID,)).fetchone()[0]
    conn.execute("UPDATE posts SET media_status='thumb_only' WHERE id=?", (post_id,))
    conn.execute("UPDATE posts SET media_status=NULL WHERE is_reel=0 AND id<>?", (post_id,))  # legacy rows
    conn.commit()
    assert post_id in pending_post_ids(conn)
    d = settings.media_dir / IMAGE_ID
    d.mkdir(parents=True)
    (d / "thumb.jpg").write_bytes(b"\xff\xd8jpeg")
    seen = {}

    def runner(prompt, **kw):
        seen.update(kw, prompt=prompt)
        return CliResult("", {"category": "leasing_special", "summary": "Holiday office hours graphic",
                              "has_people": False, "confidence": 0.7}, "s", 0.0, 1)

    assert classify_post(conn, settings, post_id, runner=runner) == "done"
    assert "Format: Photo post" in seen["stdin_text"] and "Length:" not in seen["stdin_text"]
    assert "carousel" in seen["prompt"].lower()
    c = conn.execute("SELECT inputs_used FROM current_classifications WHERE post_id=?", (post_id,)).fetchone()
    assert c["inputs_used"] == "image+caption"


def test_legacy_feed_posts_are_never_classified(conn, settings):
    _poll(conn, settings, 1, T1)
    conn.execute("UPDATE posts SET media_status=NULL WHERE is_reel=0")
    conn.execute("UPDATE posts SET media_status='none' WHERE is_reel=1")
    conn.commit()
    feed_ids = {r[0] for r in conn.execute("SELECT id FROM posts WHERE is_reel=0")}
    assert feed_ids and not feed_ids & set(pending_post_ids(conn))


def test_format_labels_and_reel_input_keeps_length(conn, settings):
    assert [format_label("IMAGE", 0), format_label("CAROUSEL_ALBUM", 0), format_label("VIDEO", 0),
            format_label("VIDEO", 1)] == ["Photo", "Carousel", "Video", "Reel"]
    _poll(conn, settings, 1, T1)
    row = conn.execute("SELECT p.*, pr.name AS prop_name, pr.handle FROM posts p JOIN properties pr "
                       "ON pr.id=p.property_id WHERE p.is_reel=1 LIMIT 1").fetchone()
    text = build_input(row, settings.tz)
    assert "Format: Reel" in text and "Length:" in text


def test_exports_split_reels_and_feed_posts(conn, settings):
    _poll(conn, settings, 1, T1)
    reels, feed, both = (reels_frame(conn, settings, k) for k in ("reels", "feed", "all"))
    assert set(reels["format"]) == {"Reel"} and set(feed["format"]) == {"Photo"}
    assert len(both) == len(reels) + len(feed)
