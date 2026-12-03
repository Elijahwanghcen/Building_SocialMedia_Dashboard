"""Classify reels and feed posts (category, summary, hook, offers...) through the claude CLI."""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from importlib import resources

from reeltracker.ai import claude_cli
from reeltracker.ai.claude_cli import ClaudeCliError, UsageLimitError
from reeltracker.config import load_comp_config
from reeltracker.db import iso, open_db, parse_ts, utcnow
from reeltracker.media import media_files

HOOK_STYLES = ["question", "reveal", "trend_audio", "pov", "walkthrough", "talking_head", "text_overlay", "other"]


def classify_schema(categories: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": list(categories)},
            "secondary_category": {"type": ["string", "null"], "enum": [*categories, None]},
            "summary": {"type": "string", "maxLength": 220},
            "on_screen_text": {"type": ["string", "null"]},
            "features": {"type": "array", "items": {"type": "string"}},
            "hook_style": {"type": "string", "enum": HOOK_STYLES},
            "has_people": {"type": "boolean"},
            "promo_offer": {"type": ["string", "null"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["category", "summary", "has_people", "confidence"],
        "additionalProperties": False,
    }


def prompt_text() -> str:
    return (resources.files("reeltracker.ai") / "prompts" / "classify.md").read_text(encoding="utf8")


FORMAT_NOTES = {
    "Reel": "Reel (short video)",
    "Photo": "Photo post (single image)",
    "Carousel": "Carousel post (several images; only the first image is attached)",
    "Video": "Feed video (not a reel)",
}


def format_label(media_type: str | None, is_reel) -> str:
    """Reel / Photo / Carousel / Video."""
    if is_reel:
        return "Reel"
    return {"CAROUSEL_ALBUM": "Carousel", "VIDEO": "Video"}.get(media_type or "", "Photo")


def build_input(post: sqlite3.Row, tz) -> str:
    caption = post["caption"] or ""
    tags = " ".join(re.findall(r"#\w+", caption)) or "(none)"
    posted = parse_ts(post["posted_at"]).astimezone(tz).strftime("%a %b %d %Y, %I:%M %p %Z")
    fmt = format_label(post["media_type"], post["is_reel"])
    if post["is_reel"] or post["media_type"] == "VIDEO":
        dur = f"{post['duration_s']:.0f} seconds" if post["duration_s"] else "unknown"
        length = f"Length: {dur}\n"
    else:
        length = ""
    return (f"Property: {post['prop_name']} (@{post['handle']})\nFormat: {FORMAT_NOTES[fmt]}\nPosted: {posted}\n"
            f"{length}Hashtags: {tags}\nCaption:\n{caption or '(no caption)'}\n")


def _store(conn, post_id: int, model: str, status: str, out: dict | None, inputs: str, raw: dict | None) -> None:
    out = out or {}
    conn.execute(
        "INSERT INTO classifications(post_id, created_at, model, category, secondary_category, summary, on_screen_text, "
        "features_json, hook_style, has_people, promo_offer, confidence, inputs_used, raw_json, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (post_id, iso(utcnow()), model, out.get("category"), out.get("secondary_category"), out.get("summary"),
         out.get("on_screen_text"), json.dumps(out.get("features") or []), out.get("hook_style"),
         None if out.get("has_people") is None else int(bool(out["has_people"])), out.get("promo_offer"),
         out.get("confidence"), inputs, json.dumps(raw)[:20000] if raw else None, status))
    conn.commit()


POST_SQL = ("SELECT p.*, pr.name AS prop_name, pr.handle FROM posts p JOIN properties pr ON pr.id=p.property_id "
            "WHERE p.id=?")


def classify_post(conn: sqlite3.Connection, settings, post_id: int, model: str | None = None,
                  runner: Callable = claude_cli.run) -> str:
    """Classify one post (reel or feed); returns the stored status (done / failed). Raises UsageLimitError (row left pending)."""
    model = model or settings.classify_model
    post = conn.execute(POST_SQL, (post_id,)).fetchone()
    cats = load_comp_config(settings.properties_path)["categories"]
    images = media_files(settings.media_dir, post["ig_media_id"])
    if images and images[0].name.startswith("frame_"):
        inputs = "frames"
    elif images:
        inputs = "thumbnail" if (post["is_reel"] or post["media_type"] == "VIDEO") else "image"
    else:
        inputs = "no_images"
    inputs += "+caption"
    try:
        res = runner(prompt_text(), schema=classify_schema(cats), model=model, image_paths=images,
                     stdin_text=build_input(post, settings.tz), purpose="classify", settings=settings, conn=conn)
    except UsageLimitError:
        _store(conn, post_id, model, "pending", None, inputs, None)
        raise
    except ClaudeCliError as e:
        _store(conn, post_id, model, "failed", None, inputs, {"error": str(e)})
        return "failed"
    _store(conn, post_id, model, "done", res.structured_output, inputs, res.raw)
    return "done"


def pending_post_ids(conn: sqlite3.Connection, limit: int | None = None, max_age_days: int | None = None) -> list[int]:
    """Posts (reels and feed posts) whose media step has run and that have no current 'done' classification,
    newest first. Feed posts saved before feed tracking have media_status NULL and are skipped."""
    q = ("SELECT p.id FROM posts p LEFT JOIN current_classifications c ON c.post_id=p.id "
         "WHERE p.media_status IS NOT NULL AND p.media_status<>'pending' AND (c.id IS NULL OR c.status<>'done')")
    args: list = []
    if max_age_days:
        q += " AND p.posted_at >= ?"
        from datetime import timedelta

        args.append(iso(utcnow() - timedelta(days=max_age_days)))
    q += " ORDER BY p.posted_at DESC"
    if limit:
        q += f" LIMIT {int(limit)}"
    return [r[0] for r in conn.execute(q, args)]


def classify_pending(conn, settings, limit: int | None = None, model: str | None = None,
                     runner: Callable = claude_cli.run, max_age_days: int | None = None) -> dict:
    counts = {"done": 0, "failed": 0, "pending": 0, "stopped_on_usage_limit": False}
    for pid in pending_post_ids(conn, limit, max_age_days):
        try:
            counts[classify_post(conn, settings, pid, model, runner)] += 1
        except UsageLimitError:
            counts["pending"] += 1
            counts["stopped_on_usage_limit"] = True
            break
    return counts


def run_classify_cli(settings, pending: bool, limit: int | None, model: str | None, post: str | None) -> int:
    conn = open_db(settings)
    try:
        if post:
            row = conn.execute("SELECT id FROM posts WHERE ig_media_id=?", (post,)).fetchone()
            if not row:
                print(f"no post with ig_media_id {post}")
                return 1
            ids = [row[0]]
            try:
                status = classify_post(conn, settings, ids[0], model)
            except UsageLimitError as e:
                print(f"usage limit reached, left pending: {e}")
                return 1
            counts = {status: 1}
        else:
            ids = pending_post_ids(conn, limit)
            print(f"classifying {len(ids)} post(s) (reels and feed posts) with model {model or settings.classify_model} via claude CLI…",
                  flush=True)
            counts = classify_pending(conn, settings, limit=limit, model=model)
        print(f"{'property':<28}{'posted':<12}{'format':<10}{'status':<8}{'category':<26}{'inputs':<18}summary")
        for pid in ids:
            r = conn.execute("SELECT pr.name, p.posted_at, c.status, c.category, c.inputs_used, c.summary, "
                             "p.media_type, p.is_reel FROM posts p "
                             "JOIN properties pr ON pr.id=p.property_id LEFT JOIN current_classifications c "
                             "ON c.post_id=p.id WHERE p.id=?", (pid,)).fetchone()
            print(f"{r[0][:27]:<28}{(r[1] or '')[:10]:<12}{format_label(r[6], r[7]):<10}{r[2] or '-':<8}{r[3] or '-':<26}{r[4] or '-':<18}"
                  f"{(r[5] or '')[:90]}")
        print(f"result: {counts}")
        return 0
    finally:
        conn.close()
