"""Media: download thumbnails, pull 4 frames from each reel video with ffmpeg (then delete the video), and save
the image of each photo / carousel post (a carousel's first image) as its thumbnail."""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path

import requests

FRAME_COUNT = 4
MAX_SIDE = 768


def http_fetch(url: str, dest: Path) -> None:
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(1 << 16):
                fh.write(chunk)


def post_dir(media_root: Path, ig_media_id: str) -> Path:
    return media_root / str(ig_media_id)


def media_files(media_root: Path, ig_media_id: str) -> list[Path]:
    """Frames if we have them, else the thumbnail, else nothing."""
    d = post_dir(media_root, ig_media_id)
    frames = sorted(d.glob("frame_*.jpg"))
    if frames:
        return frames
    thumb = d / "thumb.jpg"
    return [thumb] if thumb.exists() else []


def probe_duration(video: Path, ffprobe: str) -> float | None:
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=noprint_wrappers=1:nokey=1", str(video)], capture_output=True, text=True, timeout=60)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return None


def extract_frames(video: Path, out_dir: Path, ffmpeg: str, duration: float) -> list[Path]:
    frames = []
    for i in range(1, FRAME_COUNT + 1):
        t = duration * (2 * i - 1) / (2 * FRAME_COUNT)
        dest = out_dir / f"frame_{i}.jpg"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                        "-vf", f"scale='min({MAX_SIDE},iw)':'min({MAX_SIDE},ih)':force_original_aspect_ratio=decrease",
                        "-q:v", "3", str(dest)], capture_output=True, timeout=120, check=False)
        if dest.exists() and dest.stat().st_size > 0:
            frames.append(dest)
    return frames


def process_reel(conn: sqlite3.Connection, post_id: int, item: dict, media_root: Path,
                 fetch: Callable[[str, Path], None] = http_fetch, warn: Callable[[str], None] = print) -> str:
    """Download what we can for one reel; returns the media_status stored on the post."""
    d = post_dir(media_root, item["id"])
    d.mkdir(parents=True, exist_ok=True)
    status = "none"
    if item.get("thumbnail_url"):
        try:
            fetch(item["thumbnail_url"], d / "thumb.jpg")
            status = "thumb_only"
        except Exception as e:  # noqa: BLE001 - a failed download just means less input for the classifier
            warn(f"thumbnail download failed for {item['id']}: {type(e).__name__}")
    duration = None
    media_url = item.get("media_url")
    if media_url:
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            warn("ffmpeg/ffprobe not found on PATH: classifying from thumbnail only")
        else:
            video = d / "video.mp4"
            try:
                fetch(media_url, video)
                duration = probe_duration(video, ffprobe)
                if duration and extract_frames(video, d, ffmpeg, duration):
                    status = "frames"
            except Exception as e:  # noqa: BLE001
                warn(f"video processing failed for {item['id']}: {type(e).__name__}")
            finally:
                video.unlink(missing_ok=True)
    conn.execute("UPDATE posts SET media_status=?, media_url_available=?, duration_s=? WHERE id=?",
                 (status, 1 if media_url else 0, duration, post_id))
    conn.commit()
    return status


def shrink_image(path: Path, max_side: int = MAX_SIDE) -> None:
    """Resize a downloaded photo in place so the longest side is at most `max_side` (saves disk and AI input)."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            if max(img.size) <= max_side:
                return
            img = img.convert("RGB")
            img.thumbnail((max_side, max_side))
            img.save(path, "JPEG", quality=85)
    except Exception:  # noqa: BLE001 - keep the original file if it can't be read as an image
        return


def is_video(item: dict) -> bool:
    return item.get("media_product_type") == "REELS" or item.get("media_type") == "VIDEO"


def process_image_post(conn: sqlite3.Connection, post_id: int, item: dict, media_root: Path,
                       fetch: Callable[[str, Path], None] = http_fetch, warn: Callable[[str], None] = print) -> str:
    """Photo or carousel post: save its image (a carousel's first image) as thumb.jpg."""
    d = post_dir(media_root, item["id"])
    d.mkdir(parents=True, exist_ok=True)
    status = "none"
    url = item.get("media_url") or item.get("thumbnail_url")
    if url:
        try:
            fetch(url, d / "thumb.jpg")
            shrink_image(d / "thumb.jpg")
            status = "thumb_only"
        except Exception as e:  # noqa: BLE001
            warn(f"image download failed for {item['id']}: {type(e).__name__}")
    conn.execute("UPDATE posts SET media_status=?, media_url_available=? WHERE id=?",
                 (status, 1 if item.get("media_url") else 0, post_id))
    conn.commit()
    return status


VIDEO_MAX_AGE_DAYS = 30  # older reels found on an account's first poll get the thumbnail only


def media_processor(settings, fetch: Callable[[str, Path], None] = http_fetch,
                    video_max_age_days: int = VIDEO_MAX_AGE_DAYS) -> Callable:
    """Poller hook: process every new post right away (signed media URLs expire)."""
    from datetime import timedelta

    from reeltracker.db import parse_ts, utcnow

    def run(conn, items: list[tuple[int, dict]]) -> None:
        cutoff = utcnow() - timedelta(days=video_max_age_days)
        for post_id, item in items:
            if not is_video(item):
                process_image_post(conn, post_id, item, settings.media_dir, fetch=fetch)
                continue
            if item.get("timestamp") and parse_ts(item["timestamp"]) < cutoff:
                item = {k: v for k, v in item.items() if k != "media_url"}
            process_reel(conn, post_id, item, settings.media_dir, fetch=fetch)

    return run


def mark_no_media(conn, items: list[tuple[int, dict]]) -> None:
    """Fixture/demo polls download nothing: mark media as done so classification can use the caption."""
    for post_id, _ in items:
        conn.execute("UPDATE posts SET media_status='none' WHERE id=?", (post_id,))
    conn.commit()
