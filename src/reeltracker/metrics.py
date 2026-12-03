"""Metrics: views / likes / comments at fixed ages (interpolated from snapshots), posting frequency, comp leaderboard.

Every post gets metrics; reels are measured by views, feed posts (no views from Meta) by likes + comments."""
from __future__ import annotations

import sqlite3
import statistics
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from reeltracker.db import iso, parse_ts, utcnow

AGES = {"1h": 1, "6h": 6, "24h": 24, "72h": 72, "7d": 168}
NEAREST_WINDOW_H = 2.0


def views_at(snaps: list[tuple[datetime, float | None]], posted_at: datetime, hours: float) -> tuple[float | None, str]:
    """Value at `posted_at + hours`.

    Linear interpolation between the snapshots just before and just after the target
    (quality "interpolated"); a single side within ±2h (quality "nearest"); otherwise
    (None, "unavailable"). Never extrapolates.
    """
    target = posted_at + timedelta(hours=hours)
    pts = sorted((t, v) for t, v in snaps if v is not None)
    before = [(t, v) for t, v in pts if t <= target]
    after = [(t, v) for t, v in pts if t >= target]
    if before and after:
        (t0, v0), (t1, v1) = before[-1], after[0]
        if t1 == t0:
            return float(v0), "interpolated"
        frac = (target - t0).total_seconds() / (t1 - t0).total_seconds()
        return float(v0) + frac * (float(v1) - float(v0)), "interpolated"
    side = before[-1] if before else (after[0] if after else None)
    if side and abs((side[0] - target).total_seconds()) <= NEAREST_WINDOW_H * 3600:
        return float(side[1]), "nearest"
    return None, "unavailable"


def value_at_age(snaps, posted_at: datetime, hours: float, first_seen_late: bool) -> tuple[float | None, str]:
    """views_at, except reels found late by backfill never report an age before their first snapshot."""
    if first_seen_late:
        first = min((t for t, _ in snaps), default=None)
        if first is None or first > posted_at + timedelta(hours=hours):
            return None, "first_seen_late"
    return views_at(snaps, posted_at, hours)


def metric_column(settings) -> str:
    """Main metric: 24h views, or 24h engagement (likes + comments) when VIEWS_AVAILABLE=false."""
    return "views_24h" if (settings is None or settings.views_available) else "engagement_24h"


def recompute(conn: sqlite3.Connection, post_ids: list[int] | None = None, settings=None,
              now: datetime | None = None) -> int:
    now = now or utcnow()
    q = ("SELECT id, property_id, posted_at, first_seen_late, latest_view_count, latest_like_count, "
         "latest_comments_count FROM posts WHERE 1=1")
    args: tuple = ()
    if post_ids is not None:
        if not post_ids:
            return 0
        q += f" AND id IN ({','.join('?' * len(post_ids))})"
        args = tuple(post_ids)
    n = 0
    for p in conn.execute(q, args).fetchall():
        posted = parse_ts(p["posted_at"])
        snaps = conn.execute("SELECT captured_at, view_count, like_count, comments_count FROM snapshots "
                             "WHERE post_id=? ORDER BY captured_at", (p["id"],)).fetchall()
        ts = [parse_ts(s["captured_at"]) for s in snaps]
        views = list(zip(ts, [s["view_count"] for s in snaps], strict=True))
        likes = list(zip(ts, [s["like_count"] for s in snaps], strict=True))
        comments = list(zip(ts, [s["comments_count"] for s in snaps], strict=True))
        eng = list(zip(ts, [None if s["like_count"] is None and s["comments_count"] is None
                            else (s["like_count"] or 0) + (s["comments_count"] or 0) for s in snaps], strict=True))
        late = bool(p["first_seen_late"])
        vals: dict = {}
        for key, h in AGES.items():
            vals[f"views_{key}"], vals[f"quality_{key}"] = value_at_age(views, posted, h, late)
        vals["likes_24h"], _ = value_at_age(likes, posted, 24, late)
        vals["comments_24h"], _ = value_at_age(comments, posted, 24, late)
        vals["engagement_24h"], vals["quality_engagement_24h"] = value_at_age(eng, posted, 24, late)
        fol = conn.execute(
            "SELECT followers_count FROM account_snapshots WHERE property_id=? AND followers_count IS NOT NULL "
            "ORDER BY ABS(julianday(captured_at) - julianday(?)) LIMIT 1", (p["property_id"], p["posted_at"])).fetchone()
        v24, e24 = vals["views_24h"], vals["engagement_24h"]
        vals["views_24h_per_1k_followers"] = (v24 / fol[0] * 1000) if (v24 is not None and fol and fol[0]) else None
        vals["engagement_24h_per_1k_followers"] = (e24 / fol[0] * 1000) if (e24 is not None and fol and fol[0]) else None
        last = snaps[-1] if snaps else None

        def latest(post_col, snap_col, last=last, p=p):
            """Counts from the most recent fetch (stored on the post), else the last snapshot."""
            return p[post_col] if p[post_col] is not None else (last[snap_col] if last else None)

        cols = ["views_1h", "views_6h", "views_24h", "views_72h", "views_7d", "quality_1h", "quality_6h",
                "quality_24h", "quality_72h", "quality_7d", "likes_24h", "comments_24h", "engagement_24h",
                "quality_engagement_24h", "views_24h_per_1k_followers", "engagement_24h_per_1k_followers"]
        conn.execute(
            f"INSERT INTO post_metrics(post_id, {', '.join(cols)}, latest_views, latest_likes, latest_comments, computed_at) "
            f"VALUES (?, {', '.join('?' * len(cols))}, ?, ?, ?, ?) ON CONFLICT(post_id) DO UPDATE SET "
            + ", ".join(f"{c}=excluded.{c}" for c in [*cols, "latest_views", "latest_likes", "latest_comments", "computed_at"]),
            (p["id"], *[vals[c] for c in cols], latest("latest_view_count", "view_count"),
             latest("latest_like_count", "like_count"), latest("latest_comments_count", "comments_count"), iso(now)))
        n += 1
    conn.commit()
    return n


def frequency(conn: sqlite3.Connection, property_id: int, tz: str = "America/Chicago", now: datetime | None = None,
              weeks: int = 4) -> dict:
    """Posting cadence over the trailing `weeks`, with a day-of-week × hour histogram in local time."""
    now = now or utcnow()
    since = now - timedelta(weeks=weeks)
    rows = conn.execute("SELECT posted_at, is_reel FROM posts WHERE property_id=? AND posted_at>=? AND posted_at<=? "
                        "ORDER BY posted_at", (property_id, iso(since), iso(now))).fetchall()
    zone = ZoneInfo(tz)
    reels = [parse_ts(r["posted_at"]) for r in rows if r["is_reel"]]
    gaps = [(b - a).total_seconds() / 86400 for a, b in zip(reels, reels[1:], strict=False)]
    hist: Counter = Counter()
    for t in reels:
        local = t.astimezone(zone)
        hist[(local.weekday(), local.hour)] += 1
    last_reel = conn.execute("SELECT MAX(posted_at) FROM posts WHERE property_id=? AND is_reel=1",
                             (property_id,)).fetchone()[0]
    return {
        "weeks": weeks,
        "reels_per_week": len(reels) / weeks,
        "posts_per_week": len(rows) / weeks,
        "feed_posts_per_week": (len(rows) - len(reels)) / weeks,
        "median_gap_days": statistics.median(gaps) if gaps else None,
        "mean_gap_days": statistics.mean(gaps) if gaps else None,
        "reel_share": (len(reels) / len(rows)) if rows else None,
        "histogram": dict(hist),
        "days_since_last_reel": (now - parse_ts(last_reel)).total_seconds() / 86400 if last_reel else None,
    }


def leaderboard(conn: sqlite3.Connection, settings=None, now: datetime | None = None, days: int = 28) -> list[dict]:
    """One row per active property: cadence (4 weeks) and 24h performance of its recent reels."""
    now = now or utcnow()
    col = metric_column(settings)
    tz = settings.timezone if settings else "America/Chicago"
    since = iso(now - timedelta(days=days))
    out = []
    for p in conn.execute("SELECT * FROM properties WHERE active=1 AND handle IS NOT NULL").fetchall():
        f4 = frequency(conn, p["id"], tz, now, weeks=4)
        recs = conn.execute(
            f"SELECT m.{col} AS v, m.views_24h_per_1k_followers AS per1k, m.latest_views AS latest FROM posts po "
            "JOIN post_metrics m ON m.post_id=po.id WHERE po.property_id=? AND po.is_reel=1 AND po.posted_at>=?",
            (p["id"], since)).fetchall()
        v = [r["v"] for r in recs if r["v"] is not None]
        per1k = [r["per1k"] for r in recs if r["per1k"] is not None]
        latest = [r["latest"] for r in recs if r["latest"] is not None]
        cats = conn.execute(
            "SELECT c.category FROM current_classifications c JOIN posts po ON po.id=c.post_id "
            "WHERE po.property_id=? AND po.is_reel=1 AND c.status='done' AND po.posted_at>=?", (p["id"], since)).fetchall()
        top = Counter(r[0] for r in cats).most_common(1)
        fol = conn.execute("SELECT followers_count FROM account_snapshots WHERE property_id=? ORDER BY captured_at DESC "
                           "LIMIT 1", (p["id"],)).fetchone()
        last = conn.execute("SELECT MAX(posted_at) FROM posts WHERE property_id=? AND is_reel=1", (p["id"],)).fetchone()[0]
        feed = [r[0] for r in conn.execute(
            "SELECT COALESCE(m.latest_likes, 0) + COALESCE(m.latest_comments, 0) FROM posts po JOIN post_metrics m "
            "ON m.post_id=po.id WHERE po.property_id=? AND po.is_reel=0 AND po.posted_at>=? AND "
            "(m.latest_likes IS NOT NULL OR m.latest_comments IS NOT NULL)", (p["id"], since))]
        out.append({
            "property": p["name"], "handle": p["handle"], "group": p["grp"] or "Comps", "status": p["status"],
            "followers": fol[0] if fol else None,
            "reels_per_week": round(f4["reels_per_week"], 2),
            "reels_in_window": len(recs),
            "median_24h": statistics.median(v) if v else None,
            "mean_24h": statistics.mean(v) if v else None,
            "n_24h": len(v),
            "median_latest_views": statistics.median(latest) if latest else None,
            "median_24h_per_1k": statistics.median(per1k) if per1k else None,
            "top_category": top[0][0] if top else None,
            "last_posted": last,
            "feed_posts_per_week": round(f4["feed_posts_per_week"], 2),
            "median_feed_likes_comments": statistics.median(feed) if feed else None,
        })
    out.sort(key=lambda r: (r["median_24h"] is None, -(r["median_24h"] or 0), -(r["median_latest_views"] or 0)))
    return out


def fmt_num(v) -> str:
    if v is None:
        return "–"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "–"
    if v != v:  # NaN
        return "–"
    for div, suf in ((1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"{v / div:.1f}{suf}"
    return f"{v:,.0f}" if v >= 10 or v == int(v) else f"{v:.1f}"


def print_leaderboard(conn, settings, limit: int | None = None) -> None:
    rows = leaderboard(conn, settings)
    label = "24h " + (settings.metric_label.lower() if settings else "views")
    print(f"{'property':<34}{'reels/wk':>9}{'med ' + label:>16}{'n':>4}{'med latest views':>18}{'per 1k fol':>11}  top category")
    for r in rows[:limit] if limit else rows:
        if r["status"] in ("not_found", "not_business"):
            continue
        print(f"{r['property'][:33]:<34}{r['reels_per_week']:>9.2f}{fmt_num(r['median_24h']):>16}{r['n_24h']:>4}"
              f"{fmt_num(r['median_latest_views']):>18}{fmt_num(r['median_24h_per_1k']):>11}  {r['top_category'] or '–'}")
