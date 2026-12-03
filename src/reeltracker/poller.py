"""Polling: fetch each tracked account's recent media, record new reels and feed posts, and snapshots."""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from reeltracker.config import load_comp_config
from reeltracker.db import iso, open_db, parse_ts, utcnow
from reeltracker.graph import FixtureSource, GraphClient, GraphError

PAUSE_PCT = 80.0
SLOW_PCT = 50.0
NORMAL_PCT = 25.0
MAX_INTERVAL = 240
BACKFILL_PAGES = 3  # extra pages on an account's first poll when page 1 holds no reels


@dataclass
class HandleRow:
    handle: str
    name: str
    status: str
    reels_seen: int = 0  # reels tracked for this handle so far (this poll, earlier polls, backfill)
    this_poll: int = 0  # reels on the pages fetched in this poll
    new: int = 0  # new reels
    new_feed: int = 0  # new feed posts (photos, carousels, non-reel videos)
    snapshots: int = 0
    detail: str = ""


@dataclass
class PollResult:
    run_id: int
    rows: list[HandleRow]
    api_calls: int
    new_posts: int
    snapshots: int
    errors: list[dict]
    max_usage_pct: float
    paused: bool
    next_interval_minutes: int
    new_reel_ids: list[int] = field(default_factory=list)
    rate_limited: bool = False
    regain_minutes: float | None = None
    remaining: list[str] = field(default_factory=list)


def is_reel(item: dict) -> bool:
    if item.get("media_product_type"):
        return item["media_product_type"] == "REELS"
    return item.get("media_type") == "VIDEO" and "/reel/" in (item.get("permalink") or "")


def shortcode(permalink: str | None) -> str | None:
    if not permalink:
        return None
    parts = [p for p in permalink.rstrip("/").split("/") if p]
    return parts[-1] if parts else None


def _upsert_post(conn: sqlite3.Connection, prop_id: int, item: dict, now: datetime) -> tuple[int, bool]:
    row = conn.execute("SELECT id FROM posts WHERE ig_media_id=?", (item["id"],)).fetchone()
    reel = 1 if is_reel(item) else 0
    if row:
        conn.execute("UPDATE posts SET caption=?, thumbnail_url=COALESCE(?, thumbnail_url), last_seen_at=?, "
                     "permalink=COALESCE(?, permalink), latest_view_count=?, latest_like_count=?, "
                     "latest_comments_count=?, counts_at=? WHERE id=?",
                     (item.get("caption"), item.get("thumbnail_url"), iso(now), item.get("permalink"),
                      item.get("view_count"), item.get("like_count"), item.get("comments_count"), iso(now), row["id"]))
        return row["id"], False
    cur = conn.execute(
        "INSERT INTO posts(ig_media_id, property_id, shortcode, permalink, media_type, media_product_type, is_reel, "
        "caption, posted_at, first_seen_at, thumbnail_url, media_url_available, media_status, last_seen_at, "
        "latest_view_count, latest_like_count, latest_comments_count, counts_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (item["id"], prop_id, shortcode(item.get("permalink")), item.get("permalink"), item.get("media_type"),
         item.get("media_product_type"), reel, item.get("caption"), iso(parse_ts(item["timestamp"])), iso(now),
         item.get("thumbnail_url"), 1 if item.get("media_url") else 0, "pending", iso(now),
         item.get("view_count"), item.get("like_count"), item.get("comments_count"), iso(now)))
    return cur.lastrowid, True


MEDIA_REQUEUE_DAYS = 30  # feed posts saved before feed tracking get a thumbnail + classification if this recent


def needs_media(conn: sqlite3.Connection, post_id: int, item: dict, now: datetime) -> bool:
    """True for a post saved before feed tracking (media_status NULL) that is recent enough to process now."""
    row = conn.execute("SELECT media_status FROM posts WHERE id=?", (post_id,)).fetchone()
    if row is None or row[0] is not None:
        return False
    if now - parse_ts(item["timestamp"]) > timedelta(days=MEDIA_REQUEUE_DAYS):
        return False
    conn.execute("UPDATE posts SET media_status='pending' WHERE id=?", (post_id,))
    return True


def _account_snapshot(conn, prop_id: int, account: dict, now: datetime) -> None:
    last = conn.execute("SELECT captured_at FROM account_snapshots WHERE property_id=? ORDER BY captured_at DESC LIMIT 1",
                        (prop_id,)).fetchone()
    if last and now - parse_ts(last["captured_at"]) < timedelta(hours=24):
        return
    conn.execute("INSERT INTO account_snapshots(property_id, captured_at, followers_count, media_count) VALUES (?,?,?,?)",
                 (prop_id, iso(now), account.get("followers_count"), account.get("media_count")))


def _next_interval(conn, base: int, usage: float) -> int:
    prev = conn.execute("SELECT next_interval_minutes FROM poll_runs WHERE next_interval_minutes IS NOT NULL "
                        "ORDER BY id DESC LIMIT 1 OFFSET 1").fetchone()
    current = prev[0] if prev and prev[0] else base
    if usage > SLOW_PCT:
        return min(max(current, base) * 2, MAX_INTERVAL)
    if usage < NORMAL_PCT:
        return base
    return max(current, base)


def poll_once(conn: sqlite3.Connection, source, comp: dict, *, now: datetime | None = None, mode: str = "live",
              media_fn: Callable | None = None, notify_fn: Callable | None = None,
              metrics_settings=None, pause_pct: float = PAUSE_PCT, max_pages: int | None = None,
              only_handles: list[str] | None = None) -> PollResult:
    """One pass over every tracked property. One bad handle never stops the poll.

    Overrides (used for a careful first poll): `pause_pct` (default 80), `max_pages` (None = normal
    pagination rules), `only_handles` (poll just these). A Meta rate-limit error always stops the run.
    """
    now = now or utcnow()
    polling = comp["polling"]
    max_age_h = float(polling["snapshot_max_age_hours"])
    budget = int(polling["max_calls_per_run"])
    base_interval = int(polling["interval_minutes"])
    run_id = conn.execute("INSERT INTO poll_runs(started_at, mode) VALUES (?, ?)", (iso(now), mode)).lastrowid
    conn.commit()

    # Least recently polled first: handles skipped by a pause or budget cap last time go first this time.
    props = conn.execute("SELECT * FROM properties WHERE active=1 AND handle IS NOT NULL "
                         "ORDER BY COALESCE(last_polled_at, '') ASC, name").fetchall()
    if only_handles is not None:
        props = [p for p in props if p["handle"] in set(only_handles)]
    rate_limited, regain = False, None
    rows: list[HandleRow] = []
    errors: list[dict] = []
    new_reels: list[int] = []
    new_media: list[tuple[int, dict]] = []  # new posts of any format (and recent legacy feed posts) for the media step
    touched: set[int] = set()
    total_snaps = 0
    paused = False

    for p in props:
        row = HandleRow(p["handle"], p["name"], p["status"] or "pending")
        rows.append(row)
        if p["status"] == "not_found":
            row.detail = f"skipped (not found earlier): {p['status_detail'] or ''}".strip()
            continue
        if rate_limited:
            row.status, row.detail = "skipped", "stopped: Meta rate-limit error earlier in this run"
            continue
        if paused:
            row.status, row.detail = "skipped", f"rate-limit pause (usage above {pause_pct:.0f}%)"
            continue
        if source.calls >= budget:
            row.status, row.detail = "skipped", f"call budget of {budget} reached"
            continue
        known_reels = conn.execute("SELECT COUNT(*) FROM posts WHERE property_id=? AND is_reel=1", (p["id"],)).fetchone()[0]
        after = None
        pages = 0
        try:
            while True:
                res = source.business_discovery(p["handle"], after=after)
                pages += 1
                if pages == 1:
                    conn.execute("UPDATE properties SET status='ok', status_detail=NULL, ig_id=?, last_polled_at=? "
                                 "WHERE id=?", (res.account.get("id"), iso(now), p["id"]))
                    row.status = "ok"
                    _account_snapshot(conn, p["id"], res.account, now)
                    from reeltracker.backfill import record_page1_cursor

                    record_page1_cursor(conn, p["id"], res.next_cursor)
                oldest = None
                for item in res.media:
                    post_id, new = _upsert_post(conn, p["id"], item, now)
                    posted = parse_ts(item["timestamp"])
                    oldest = posted if oldest is None or posted < oldest else oldest
                    touched.add(post_id)
                    reel = is_reel(item)
                    if new:
                        new_media.append((post_id, item))
                        if reel:
                            row.new += 1
                            new_reels.append(post_id)
                            if notify_fn:
                                notify_fn(p, item)
                        else:
                            row.new_feed += 1
                    elif needs_media(conn, post_id, item, now):
                        new_media.append((post_id, item))
                    if reel:
                        row.this_poll += 1
                    age_h = (now - posted).total_seconds() / 3600
                    if 0 <= age_h < max_age_h:
                        conn.execute("INSERT INTO snapshots(post_id, captured_at, age_hours, view_count, like_count, "
                                     "comments_count) VALUES (?,?,?,?,?,?)",
                                     (post_id, iso(now), round(age_h, 3), item.get("view_count"), item.get("like_count"),
                                      item.get("comments_count")))
                        row.snapshots += 1
                conn.commit()
                if res.usage_pct > pause_pct or source.max_usage_pct > pause_pct:
                    paused = True
                    break
                if not res.next_cursor or source.calls >= budget or (max_pages and pages >= max_pages):
                    break
                recent = oldest is not None and (now - oldest).total_seconds() / 3600 < max_age_h
                backfill = known_reels == 0 and row.this_poll == 0 and pages <= BACKFILL_PAGES
                if not (recent or backfill):
                    break
                after = res.next_cursor
        except GraphError as e:
            kind = e.kind
            if kind == "rate_limited":
                paused = rate_limited = True
                regain = e.regain_minutes
                row.status, row.detail = "skipped", f"rate limited (code {e.code}): {e.reason}"
            elif kind == "app_blocked":  # app-wide: stop now, keep each handle's last real status
                paused = True
                row.status, row.detail = "skipped", (f"Meta refused the app (code {e.code}/{e.subcode}): {e.reason} "
                                                     "ACTION NEEDED: check the app in developers.facebook.com")
            else:
                status = kind if kind in ("not_found", "not_business") else "error"
                conn.execute("UPDATE properties SET status=?, status_detail=?, last_polled_at=? WHERE id=?",
                             (status, e.reason, iso(now), p["id"]))
                row.status, row.detail = status, e.reason
            errors.append({"handle": p["handle"], "status": row.status, "reason": e.reason})
            conn.commit()
        total_snaps += row.snapshots
        row.reels_seen = conn.execute("SELECT COUNT(*) FROM posts WHERE property_id=? AND is_reel=1",
                                      (p["id"],)).fetchone()[0]

    if media_fn and new_media:
        media_fn(conn, new_media)
    if touched:
        from reeltracker.metrics import recompute

        recompute(conn, post_ids=sorted(touched), settings=metrics_settings, now=now)

    usage = source.max_usage_pct
    nxt = _next_interval(conn, base_interval, usage)
    new_total = sum(r.new + r.new_feed for r in rows)
    conn.execute("UPDATE poll_runs SET finished_at=?, api_calls=?, new_posts=?, snapshots=?, errors_json=?, "
                 "max_usage_pct=?, next_interval_minutes=? WHERE id=?",
                 (iso(utcnow() if mode == "live" else now), source.calls, new_total, total_snaps,
                  json.dumps(errors), usage, nxt, run_id))
    conn.commit()
    remaining = [r.handle for r in rows if r.status == "skipped"]
    return PollResult(run_id, rows, source.calls, new_total, total_snaps, errors, usage, paused, nxt,
                      new_reels, rate_limited, regain, remaining)


def format_table(result: PollResult) -> str:
    head = (f"{'handle':<26}{'status':<14}{'reels_seen':>11}{'this_poll':>10}{'new':>6}{'new_feed':>9}"
            f"{'snapshots':>11}  detail")
    lines = [head, "-" * len(head)]
    for r in result.rows:
        lines.append(f"{r.handle:<26}{r.status:<14}{r.reels_seen:>11}{r.this_poll:>10}{r.new:>6}{r.new_feed:>9}"
                     f"{r.snapshots:>11}  "
                     f"{r.detail[:110]}")
    lines.append("reels_seen = reels tracked for the handle so far (polls + backfill); this_poll = reels on this poll's "
                 "pages; new / new_feed = new reels / new feed posts (photos, carousels)")
    lines.append("")
    lines.append(f"api_calls={result.api_calls} new_posts={result.new_posts} snapshots={result.snapshots} "
                 f"errors={len(result.errors)} max_usage={result.max_usage_pct:.0f}% "
                 f"next_poll_in={result.next_interval_minutes}min"
                 + (" (STOPPED: Meta rate-limit error)" if result.rate_limited else " (PAUSED: usage threshold)"
                    if result.paused else ""))
    return "\n".join(lines)


def slack_notifier(settings) -> Callable | None:
    if not settings.slack_webhook_url:
        return None
    import requests

    def notify(prop, item):
        try:
            requests.post(settings.slack_webhook_url, timeout=10,
                          json={"text": f"New reel from {prop['name']} (@{prop['handle']}): {item.get('permalink')}"})
        except requests.RequestException:
            pass

    return notify


def run_poll(settings, fixtures: str | None = None, now: datetime | None = None, **overrides) -> PollResult:
    comp = load_comp_config(settings.properties_path)
    conn = open_db(settings)
    try:
        if fixtures:
            from reeltracker.media import mark_no_media

            source = FixtureSource(fixtures)
            return poll_once(conn, source, comp, now=now, mode="fixtures", media_fn=mark_no_media,
                             metrics_settings=settings, **overrides)
        from reeltracker.media import media_processor

        source = GraphClient(settings, page_size=int(comp["polling"]["page_size"]))
        return poll_once(conn, source, comp, now=now, mode="live", media_fn=media_processor(settings),
                         notify_fn=slack_notifier(settings), metrics_settings=settings, **overrides)
    finally:
        conn.close()


BACKFILL_STOP_PCT = 80.0


def run_backfill(settings, stop_pct: float = BACKFILL_STOP_PCT, max_calls: int | None = None):
    """A backfill pass over the live API (progress is saved, so later runs continue where this one stopped)."""
    from reeltracker.backfill import backfill_pass
    from reeltracker.media import media_processor

    comp = load_comp_config(settings.properties_path)
    if max_calls is None:
        max_calls = int(comp["polling"].get("backfill_calls_per_run", 10))
    conn = open_db(settings)
    try:
        source = GraphClient(settings, page_size=int(comp["polling"]["page_size"]))
        source.debug_token()  # one cheap call to read the current usage headers first
        return backfill_pass(conn, source, stop_pct=stop_pct, max_calls=max_calls or None,
                             media_fn=media_processor(settings), metrics_settings=settings,
                             page_size=int(comp["polling"]["page_size"]))
    finally:
        conn.close()


def poll_and_backfill(settings) -> PollResult:
    """The hourly unit of work: poll every handle, then continue the backfill a few calls at a time under 80%."""
    from reeltracker.backfill import summary

    result = run_poll(settings)
    print(format_table(result), flush=True)
    if not result.paused and result.max_usage_pct < BACKFILL_STOP_PCT:
        try:
            print(summary(run_backfill(settings)), flush=True)
        except GraphError as e:
            print(f"backfill: skipped this run ({e.reason})", flush=True)
    else:
        print("backfill: skipped this run (poll was paused or usage is high)", flush=True)
    return result


def run_poll_cli(settings, fixtures: str | None = None) -> int:
    if not fixtures and not settings.access_token:
        print("ACTION NEEDED: META_ACCESS_TOKEN is missing from .env")
        return 1
    if fixtures:
        print(format_table(run_poll(settings, fixtures=fixtures)))
        return 0
    poll_and_backfill(settings)
    return 0


def poll_loop(settings, interval_minutes: int = 60) -> int:
    interval = interval_minutes
    while True:
        result = poll_and_backfill(settings)
        interval = max(interval_minutes, result.next_interval_minutes)
        print(f"sleeping {interval} min (Ctrl+C to stop)", flush=True)
        time.sleep(interval * 60)
