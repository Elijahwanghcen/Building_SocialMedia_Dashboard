"""CSV exports (leaderboard, reels, feed posts, frequency) and the terminal report."""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from reeltracker.ai.classify import format_label
from reeltracker.db import open_db, parse_ts, utcnow
from reeltracker.metrics import fmt_num, frequency, leaderboard, print_leaderboard

REEL_COLUMNS = ["property", "handle", "format", "posted_at_local", "permalink", "category", "secondary_category", "summary",
                "hook_style", "has_people", "promo_offer", "features", "confidence", "views_1h", "views_6h",
                "views_24h", "quality_24h", "views_72h", "views_7d", "likes_24h", "comments_24h", "engagement_24h",
                "views_24h_per_1k_followers", "latest_views", "latest_likes", "latest_comments", "media"]
FREQ_COLUMNS = ["property", "handle", "weeks", "reels_per_week", "posts_per_week", "median_gap_days", "mean_gap_days",
                "reel_share", "days_since_last_reel", "feed_posts_per_week"]


def reels_frame(conn, settings, kind: str = "reels") -> pd.DataFrame:
    """One row per post. kind: "reels", "feed" (photos, carousels, feed videos) or "all"."""
    where = {"reels": "p.is_reel=1", "feed": "p.is_reel=0", "all": "1=1"}[kind]
    rows = conn.execute(
        "SELECT pr.name AS property, pr.handle, p.media_type, p.is_reel, p.posted_at, p.permalink, c.category, "
        "c.secondary_category, c.summary, "
        "c.hook_style, c.has_people, c.promo_offer, c.features_json, c.confidence, m.*, p.media_status AS media "
        "FROM posts p JOIN properties pr ON pr.id=p.property_id LEFT JOIN post_metrics m ON m.post_id=p.id "
        "LEFT JOIN current_classifications c ON c.post_id=p.id AND c.status='done' "
        f"WHERE {where} ORDER BY p.posted_at DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["posted_at_local"] = parse_ts(d.pop("posted_at")).astimezone(settings.tz).strftime("%Y-%m-%d %H:%M")
        d["features"] = ", ".join(json.loads(d.pop("features_json") or "[]"))
        d["format"] = format_label(d.pop("media_type"), d.pop("is_reel"))
        out.append({k: d.get(k) for k in REEL_COLUMNS})
    return pd.DataFrame(out, columns=REEL_COLUMNS)


def frequency_frame(conn, settings, now: datetime | None = None) -> pd.DataFrame:
    now = now or utcnow()
    out = []
    for p in conn.execute("SELECT id, name, handle FROM properties WHERE active=1 AND status='ok'").fetchall():
        for weeks in (4, 12):
            f = frequency(conn, p["id"], settings.timezone, now, weeks)
            out.append({"property": p["name"], "handle": p["handle"], **{k: f[k] for k in FREQ_COLUMNS[2:]}})
    return pd.DataFrame(out, columns=FREQ_COLUMNS)


def write_reports(conn, settings, out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    lb = pd.DataFrame(leaderboard(conn, settings))
    paths["leaderboard"] = out / "leaderboard.csv"
    lb.to_csv(paths["leaderboard"], index=False, quoting=csv.QUOTE_MINIMAL)
    paths["reels"] = out / "reels.csv"
    reels_frame(conn, settings).to_csv(paths["reels"], index=False)
    paths["posts"] = out / "posts.csv"
    reels_frame(conn, settings, "feed").to_csv(paths["posts"], index=False)
    paths["frequency"] = out / "frequency.csv"
    frequency_frame(conn, settings).to_csv(paths["frequency"], index=False)
    return paths


def print_reels(conn, settings, limit: int = 25) -> None:
    df = reels_frame(conn, settings)
    classified = df[df["category"].notna()]
    print(f"\nClassified reels ({len(classified)} of {len(df)} tracked), newest first:")
    print(f"{'property':<26}{'posted':<18}{'category':<26}{'24h views':>10}{'latest':>9}  summary")
    for _, r in classified.head(limit).iterrows():
        print(f"{str(r['property'])[:25]:<26}{r['posted_at_local']:<18}{str(r['category']):<26}"
              f"{fmt_num(r['views_24h']):>10}{fmt_num(r['latest_views']):>9}  {str(r['summary'])[:90]}")


def run_report(settings, out: str | None = None) -> int:
    conn = open_db(settings)
    try:
        paths = write_reports(conn, settings, Path(out) if out else settings.reports_dir)
        print_leaderboard(conn, settings)
        print_reels(conn, settings)
        print()
        for k, p in paths.items():
            print(f"wrote {k}: {p}")
        return 0
    finally:
        conn.close()
