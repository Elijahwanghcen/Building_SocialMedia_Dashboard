"""Weekly AI digest: compact stats tables → claude CLI → reports/digest_YYYY-MM-DD.md."""
from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from importlib import resources
from pathlib import Path

from reeltracker.ai import claude_cli
from reeltracker.db import iso, open_db, parse_ts, utcnow
from reeltracker.metrics import fmt_num, frequency, leaderboard, metric_column


def build_stats(conn, settings, days: int = 7, now: datetime | None = None) -> str:
    now = now or utcnow()
    since = now - timedelta(days=days)
    col = metric_column(settings)
    label = f"24h {settings.metric_label.lower()}"
    lines = [f"# Comp activity, last {days} days (to {now.astimezone(settings.tz):%Y-%m-%d}); metric: {label}", ""]

    lines += ["## Leaderboard (trailing 4 weeks)", "property | group | reels/week | median " + label +
              " | n | median latest views | per 1k followers | top category", "---|---|---|---|---|---|---|---"]
    for r in leaderboard(conn, settings, now=now):
        if r["status"] in ("not_found", "not_business") or not r["reels_in_window"]:
            continue
        lines.append(f"{r['property']} | {r['group']} | {r['reels_per_week']:.2f} | {fmt_num(r['median_24h'])} | "
                     f"{r['n_24h']} | {fmt_num(r['median_latest_views'])} | {fmt_num(r['median_24h_per_1k'])} | "
                     f"{r['top_category'] or '-'}")

    reels = conn.execute(
        f"SELECT pr.name, p.posted_at, p.permalink, m.{col} AS v, m.latest_views, c.category, c.hook_style, "
        "c.summary, c.promo_offer, c.has_people FROM posts p JOIN properties pr ON pr.id=p.property_id "
        "LEFT JOIN post_metrics m ON m.post_id=p.id LEFT JOIN current_classifications c ON c.post_id=p.id "
        "AND c.status='done' WHERE p.is_reel=1 AND p.posted_at>=? ORDER BY p.posted_at DESC", (iso(since),)).fetchall()
    lines += ["", f"## Reels posted in the period ({len(reels)})",
              f"property | posted (local) | category | hook | {label} | latest views | offer | summary",
              "---|---|---|---|---|---|---|---"]
    for r in reels:
        when = parse_ts(r["posted_at"]).astimezone(settings.tz).strftime("%a %b %d %I:%M %p")
        lines.append(f"{r['name']} | {when} | {r['category'] or 'unclassified'} | {r['hook_style'] or '-'} | "
                     f"{fmt_num(r['v'])} | {fmt_num(r['latest_views'])} | {r['promo_offer'] or '-'} | "
                     f"{(r['summary'] or '')[:120]}")

    feed = conn.execute(
        "SELECT pr.name, p.posted_at, p.media_type, m.latest_likes, m.latest_comments, c.category, c.summary, "
        "c.promo_offer FROM posts p JOIN properties pr ON pr.id=p.property_id LEFT JOIN post_metrics m "
        "ON m.post_id=p.id LEFT JOIN current_classifications c ON c.post_id=p.id AND c.status='done' "
        "WHERE p.is_reel=0 AND p.posted_at>=? ORDER BY p.posted_at DESC", (iso(since),)).fetchall()
    lines += ["", f"## Feed posts (photos, carousels) posted in the period ({len(feed)}); measured by likes + comments "
              "(Meta gives no views for them)",
              "property | posted (local) | format | category | likes + comments so far | offer | summary",
              "---|---|---|---|---|---|---"]
    for r in feed:
        when = parse_ts(r["posted_at"]).astimezone(settings.tz).strftime("%a %b %d %I:%M %p")
        eng = None if r["latest_likes"] is None and r["latest_comments"] is None else \
            (r["latest_likes"] or 0) + (r["latest_comments"] or 0)
        fmt = {"CAROUSEL_ALBUM": "carousel", "VIDEO": "video"}.get(r["media_type"] or "", "photo")
        lines.append(f"{r['name']} | {when} | {fmt} | {r['category'] or 'unclassified'} | {fmt_num(eng)} | "
                     f"{r['promo_offer'] or '-'} | {(r['summary'] or '')[:120]}")

    by_cat, by_hook = defaultdict(list), defaultdict(list)
    for r in reels:
        val = r["v"] if r["v"] is not None else None
        if val is not None and r["category"]:
            by_cat[r["category"]].append(val)
        if val is not None and r["hook_style"]:
            by_hook[r["hook_style"]].append(val)
    for title, groups in (("category", by_cat), ("hook style", by_hook)):
        lines += ["", f"## Median {label} by {title}", f"{title} | median | reels", "---|---|---"]
        for k, v in sorted(groups.items(), key=lambda kv: -statistics.median(kv[1])):
            lines.append(f"{k} | {fmt_num(statistics.median(v))} | {len(v)}")
        if not groups:
            lines.append(f"(no reels with {label} yet) | - | 0")

    movers = sorted((r for r in reels if r["latest_views"] is not None), key=lambda r: -(r["latest_views"] or 0))[:5]
    lines += ["", "## Biggest movers (most views so far)", "property | posted | latest views | category",
              "---|---|---|---"]
    for r in movers:
        lines.append(f"{r['name']} | {r['posted_at'][:10]} | {fmt_num(r['latest_views'])} | {r['category'] or '-'}")

    lines += ["", "## Cadence change (reels/week: last 4 weeks vs previous 4 weeks)", "property | last 4w | prior 4w",
              "---|---|---"]
    for p in conn.execute("SELECT id, name FROM properties WHERE active=1 AND status='ok'").fetchall():
        a = frequency(conn, p["id"], settings.timezone, now, 4)["reels_per_week"]
        b = frequency(conn, p["id"], settings.timezone, now - timedelta(weeks=4), 4)["reels_per_week"]
        if a or b:
            lines.append(f"{p['name']} | {a:.2f} | {b:.2f}")
    return "\n".join(lines) + "\n"


def prompt_text() -> str:
    return (resources.files("reeltracker.ai") / "prompts" / "digest.md").read_text(encoding="utf8")


def generate_digest(conn, settings, days: int = 7, now: datetime | None = None,
                    runner: Callable = claude_cli.run) -> Path:
    now = now or utcnow()
    stats = build_stats(conn, settings, days, now)
    res = runner(prompt_text(), schema=None, model=settings.digest_model, stdin_text=stats, purpose="digest",
                 settings=settings, conn=conn, timeout_s=300)
    out_dir = settings.reports_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    local = now.astimezone(settings.tz)
    path = out_dir / f"digest_{local:%Y-%m-%d}.md"
    header = (f"# Reel Tracker digest: {local:%A %b %d, %Y}\n\n_Last {days} days of comp reels. Generated "
              f"{local:%I:%M %p %Z} by `claude` ({settings.digest_model}) from the stats below._\n\n")
    path.write_text(header + res.result.strip() + "\n\n<details><summary>Stats sent to Claude</summary>\n\n"
                    + stats + "\n</details>\n", encoding="utf8")
    return path


def run_digest_cli(settings, days: int = 7) -> int:
    conn = open_db(settings)
    try:
        print(f"building digest for the last {days} days via claude CLI ({settings.digest_model})…", flush=True)
        path = generate_digest(conn, settings, days)
        print(f"digest written: {path}")
        return 0
    except claude_cli.ClaudeCliError as e:
        print(f"digest failed: {e}")
        return 1
    finally:
        conn.close()
