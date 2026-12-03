import shutil
import subprocess

import pytest

from reeltracker.media import media_files, process_reel


def _post(conn):
    pid = conn.execute("SELECT id FROM properties LIMIT 1").fetchone()[0]
    return conn.execute("INSERT INTO posts(ig_media_id, property_id, is_reel, posted_at, first_seen_at) "
                        "VALUES ('777', ?, 1, '2026-11-30T00:00:00Z', '2026-11-30T00:00:00Z')", (pid,)).lastrowid


def test_thumbnail_only_when_media_url_missing(conn, tmp_path):
    post_id = _post(conn)

    def fetch(url, dest):
        dest.write_bytes(b"\xff\xd8jpeg")

    status = process_reel(conn, post_id, {"id": "777", "thumbnail_url": "https://x/t.jpg"}, tmp_path, fetch=fetch)
    assert status == "thumb_only"
    row = conn.execute("SELECT media_status, media_url_available FROM posts WHERE id=?", (post_id,)).fetchone()
    assert tuple(row) == ("thumb_only", 0)
    assert [p.name for p in media_files(tmp_path, "777")] == ["thumb.jpg"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg not installed")
def test_frames_extracted_and_video_deleted(conn, tmp_path):
    post_id = _post(conn)
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=10",
                    "-t", "4", "-pix_fmt", "yuv420p", str(src)], check=True)

    def fetch(url, dest):
        dest.write_bytes(src.read_bytes() if url.endswith(".mp4") else b"\xff\xd8jpeg")

    media = tmp_path / "media"
    status = process_reel(conn, post_id, {"id": "777", "thumbnail_url": "https://x/t.jpg",
                                          "media_url": "https://x/v.mp4"}, media, fetch=fetch)
    assert status == "frames"
    files = media_files(media, "777")
    assert [p.name for p in files] == ["frame_1.jpg", "frame_2.jpg", "frame_3.jpg", "frame_4.jpg"]
    assert not (media / "777" / "video.mp4").exists()
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(files[0])], capture_output=True, text=True).stdout.strip()
    w, h = map(int, out.split(","))
    assert max(w, h) <= 768
    assert conn.execute("SELECT duration_s FROM posts WHERE id=?", (post_id,)).fetchone()[0] == pytest.approx(4, abs=0.2)
