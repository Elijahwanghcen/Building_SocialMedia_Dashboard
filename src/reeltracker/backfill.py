"""Backfill: fetch older pages per handle, a little at a time, with progress kept in `backfill_state`.

Order: (1) handles whose newest page is still all under 8 days old get more pages so every recent reel
gets snapshots; (2) then 12 months of history per handle, handles with the newest posts first.
Usage headers are checked after every call; a rate-limit error or the usage threshold stops the pass.
Reels and feed posts first found by backfill are flagged `first_seen_late` (no true 24h numbers).
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from reeltracker.db import iso, parse_ts, utcnow
from reeltracker.graph import GraphError
from reeltracker.poller import _upsert_post, is_reel

HISTORY_DAYS = 365  # 12 months of history per handle
RECENT_HOURS = 192  # 8 days, same as the snapshot window


@dataclass
class BackfillResult:
    calls: int = 0
    pages: int = 0
    new_posts: int = 0  # older reels found
    new_feed: int = 0  # older feed posts found
    snapshots: int = 0
    stopped: str = ""
    usage_pct: float = 0.0
    regain_minutes: float | None = None
    progress: list[dict] = field(default_factory=list)


def _state(conn, prop_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM backfill_state WHERE property_id=?", (prop_id,)).fetchone()


def init_states(conn: sqlite3.Connection, page_size: int = 25, now: datetime | None = None) -> None:
    """Create a state row for every polled handle that doesn't have one, from what page 1 already gave us."""
    now = now or utcnow()
    for p in conn.execute("SELECT id FROM properties WHERE active=1 AND handle IS NOT NULL AND status='ok'"):
        if _state(conn, p["id"]):
            continue
        n, oldest = conn.execute("SELECT COUNT(*), MIN(posted_at) FROM posts WHERE property_id=?", (p["id"],)).fetchone()
        if not n:
            continue
        age_h = (now - parse_ts(oldest)).total_seconds() / 3600
        if n < page_size:
            phase = "done"  # page 1 held the account's whole history
        elif age_h < RECENT_HOURS:
            phase = "recent"
        elif age_h < HISTORY_DAYS * 24:
            phase = "history"
        else:
            phase = "done"
        conn.execute("INSERT INTO backfill_state(property_id, phase, cursor, oldest_seen_at, pages, calls, updated_at) "
                     "VALUES (?,?,NULL,?,0,0,?)", (p["id"], phase, oldest, iso(now)))
    conn.commit()


def record_page1_cursor(conn, prop_id: int, cursor: str | None) -> None:
    """Called by the poller: give a not-yet-started backfill a cursor so it can skip refetching page 1."""
    conn.execute("UPDATE backfill_state SET cursor=? WHERE property_id=? AND cursor IS NULL AND pages=0 "
                 "AND phase<>'done'", (cursor, prop_id))


def _ordered(conn, phase: str) -> list[sqlite3.Row]:
    """Handles in `phase`, those with the newest posts first."""
    return conn.execute(
        "SELECT b.*, pr.handle FROM backfill_state b JOIN properties pr ON pr.id=b.property_id "
        "WHERE b.phase=? AND pr.active=1 AND pr.status='ok' "
        "ORDER BY (SELECT MAX(posted_at) FROM posts WHERE property_id=pr.id) DESC", (phase,)).fetchall()


def backfill_pass(conn: sqlite3.Connection, source, *, stop_pct: float = 80.0, max_calls: int | None = None,
                  now: datetime | None = None, media_fn: Callable | None = None, metrics_settings=None,
                  page_size: int = 25, mode: str = "backfill") -> BackfillResult:
    now = now or utcnow()
    init_states(conn, page_size, now)
    res = BackfillResult()
    if source.max_usage_pct >= stop_pct:  # nothing to do: no run row, so idle checks don't fill the run log
        res.stopped = f"usage {source.max_usage_pct:.0f}% already at/above {stop_pct:.0f}%"
        res.usage_pct, res.progress = source.max_usage_pct, progress(conn)
        return res
    run_id = conn.execute("INSERT INTO poll_runs(started_at, mode) VALUES (?, ?)", (iso(now), mode)).lastrowid
    conn.commit()
    start_calls = source.calls
    errors: list[dict] = []

    for stage in ("recent", "history"):
        if res.stopped:
            break
        for st in _ordered(conn, stage):
            phase, cursor, oldest = st["phase"], st["cursor"], st["oldest_seen_at"]
            while phase == stage and not res.stopped:
                if max_calls is not None and source.calls - start_calls >= max_calls:
                    res.stopped = f"call limit of {max_calls} for this pass reached"
                    break
                try:
                    page = source.business_discovery(st["handle"], after=cursor)
                except GraphError as e:
                    errors.append({"handle": st["handle"], "reason": e.reason})
                    if e.kind == "rate_limited":
                        res.stopped = f"rate-limit error (code {e.code}): {e.reason}"
                        res.regain_minutes = e.regain_minutes
                    elif e.kind == "app_blocked":
                        res.stopped = f"Meta refused the app (code {e.code}): {e.reason}"
                    else:  # account vanished or changed: the hourly poll reports it
                        conn.execute("UPDATE backfill_state SET phase='done', updated_at=? WHERE property_id=?",
                                     (iso(now), st["property_id"]))
                    break
                res.pages += 1
                page_media: list[tuple[int, dict]] = []
                page_touched: set[int] = set()
                for item in page.media:
                    post_id, new = _upsert_post(conn, st["property_id"], item, now)
                    if not new and conn.execute("SELECT media_status FROM posts WHERE id=?",
                                                (post_id,)).fetchone()[0] == "pending":
                        page_media.append((post_id, item))  # found earlier, but its image step never ran
                    posted = parse_ts(item["timestamp"])
                    if oldest is None or posted < parse_ts(oldest):
                        oldest = iso(posted)
                    if new:
                        page_touched.add(post_id)
                        conn.execute("UPDATE posts SET first_seen_late=1 WHERE id=?", (post_id,))
                        if is_reel(item):
                            res.new_posts += 1
                        else:
                            res.new_feed += 1
                        page_media.append((post_id, item))
                    age_h = (now - posted).total_seconds() / 3600
                    if 0 <= age_h < RECENT_HOURS:
                        conn.execute("INSERT INTO snapshots(post_id, captured_at, age_hours, view_count, like_count, "
                                     "comments_count) VALUES (?,?,?,?,?,?)",
                                     (post_id, iso(now), round(age_h, 3), item.get("view_count"),
                                      item.get("like_count"), item.get("comments_count")))
                        page_touched.add(post_id)
                        res.snapshots += 1
                cursor = page.next_cursor
                age_h = (now - parse_ts(oldest)).total_seconds() / 3600 if oldest else 0
                if not cursor or not page.media or age_h >= HISTORY_DAYS * 24:
                    phase = "done"
                elif phase == "recent" and age_h >= RECENT_HOURS:
                    phase = "history"
                conn.execute("UPDATE backfill_state SET phase=?, cursor=?, oldest_seen_at=?, pages=pages+1, "
                             "calls=calls+1, updated_at=? WHERE property_id=?",
                             (phase, cursor, oldest, iso(now), st["property_id"]))
                conn.commit()
                # images and metrics per page, so a pass that is stopped part-way leaves nothing half done
                if media_fn and page_media:
                    media_fn(conn, page_media)
                if page_touched:
                    from reeltracker.metrics import recompute

                    recompute(conn, post_ids=sorted(page_touched), settings=metrics_settings, now=now)
                usage = max(page.usage_pct, source.max_usage_pct)
                if usage >= stop_pct:
                    res.stopped = f"usage reached {usage:.0f}% (limit {stop_pct:.0f}%)"
            if res.stopped:
                break

    conn.commit()
    res.calls = source.calls - start_calls
    res.usage_pct = source.max_usage_pct
    conn.execute("UPDATE poll_runs SET finished_at=?, api_calls=?, new_posts=?, snapshots=?, errors_json=?, "
                 "max_usage_pct=? WHERE id=?", (iso(now if mode == "fixtures" else utcnow()), res.calls,
                                                res.new_posts + res.new_feed, res.snapshots, json.dumps(errors), res.usage_pct, run_id))
    conn.commit()
    res.progress = progress(conn)
    return res


def pending(conn) -> bool:
    """True while any polled handle still has backfill pages to fetch."""
    return conn.execute(
        "SELECT 1 FROM backfill_state b JOIN properties pr ON pr.id=b.property_id "
        "WHERE b.phase<>'done' AND pr.active=1 AND pr.status='ok' LIMIT 1").fetchone() is not None


def progress(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT pr.handle, b.phase, b.pages, b.oldest_seen_at FROM backfill_state b "
        "JOIN properties pr ON pr.id=b.property_id ORDER BY b.phase, pr.handle")]


def summary(res: BackfillResult, now: datetime | None = None) -> str:
    now = now or utcnow()
    phases: dict[str, int] = {}
    for p in res.progress:
        phases[p["phase"]] = phases.get(p["phase"], 0) + 1
    days = [(now - parse_ts(p["oldest_seen_at"])).days for p in res.progress if p["oldest_seen_at"]]
    cover = f", median history covered {sorted(days)[len(days) // 2]} days" if days else ""
    return (f"backfill: {res.calls} calls, {res.pages} pages, {res.new_posts} older reels + {res.new_feed} older feed posts found, "
            f"{res.snapshots} snapshots"
            f"; usage {res.usage_pct:.0f}%; handles by phase {phases}{cover}"
            + (f"; stopped: {res.stopped}" if res.stopped else "; finished everything this pass allowed"))
