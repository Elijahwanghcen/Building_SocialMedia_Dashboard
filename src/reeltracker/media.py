"""Media: download thumbnails, pull 4 frames from each reel video with ffmpeg, then delete the video."""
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


def media_processor(settings, fetch: Callable[[str, Path], None] = http_fetch) -> Callable:
    """Poller hook: process every new reel right away (signed media URLs expire)."""

    def run(conn, items: list[tuple[int, dict]]) -> None:
        for post_id, item in items:
            if item.get("media_product_type", "REELS") == "REELS" or item.get("media_type") == "VIDEO":
                process_reel(conn, post_id, item, settings.media_dir, fetch=fetch)

    return run
