"""Write a shareable snapshot of the collected data to dataset/ (committed to git; data/ itself is not).

Usage: REELTRACKER_HOME=. python scripts/export_dataset.py [--out dataset]

- dataset/reeltracker.db: a consistent copy of the database (SQLite backup API, safe while serve runs),
  with expiring signed image links and the AI call log (Claude session ids) removed.
- dataset/*.csv: reels, feed posts, snapshots, followers, leaderboard and posting frequency.
- dataset/README.md: what is in it and how to use it. Images are not included.
"""
from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from reeltracker.config import load_settings
from reeltracker.report import write_reports


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dataset")
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    s = load_settings()
    db = out / "reeltracker.db"
    db.unlink(missing_ok=True)
    src = sqlite3.connect(f"file:{s.db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(db)
    src.backup(dst)
    src.close()
    dst.execute("UPDATE posts SET thumbnail_url=NULL")  # signed CDN links that expire within days
    dst.execute("DELETE FROM ai_calls")  # local Claude CLI session ids and timings
    dst.commit()
    dst.execute("VACUUM")
    dst.row_factory = sqlite3.Row

    paths = write_reports(dst, s, out)
    pd.read_sql_query(
        "SELECT pr.name AS property, pr.handle, a.captured_at, a.followers_count, a.media_count "
        "FROM account_snapshots a JOIN properties pr ON pr.id=a.property_id ORDER BY pr.name, a.captured_at",
        dst).to_csv(out / "followers.csv", index=False)
    pd.read_sql_query(
        "SELECT pr.handle, p.ig_media_id, p.is_reel, s.captured_at, s.age_hours, s.view_count, s.like_count, "
        "s.comments_count FROM snapshots s JOIN posts p ON p.id=s.post_id JOIN properties pr ON pr.id=p.property_id "
        "ORDER BY p.ig_media_id, s.captured_at", dst).to_csv(out / "snapshots.csv", index=False)

    n = dict(dst.execute("SELECT COUNT(*) AS posts, SUM(is_reel) AS reels, MIN(posted_at) AS oldest, "
                         "MAX(posted_at) AS newest FROM posts").fetchone())
    acc = dst.execute("SELECT COUNT(*) FROM properties WHERE active=1").fetchone()[0]
    labelled = dst.execute("SELECT COUNT(*) FROM current_classifications WHERE status='done'").fetchone()[0]
    dst.close()
    asof = datetime.now(s.tz).strftime("%b %-d, %Y %-I:%M %p %Z")
    (out / "README.md").write_text(f"""# Collected data (snapshot)

As of **{asof}**. Re-create with `REELTRACKER_HOME=. python scripts/export_dataset.py`.

- **{n['posts']:,} posts** from {acc} Instagram accounts: {n['reels']:,} reels and {n['posts'] - n['reels']:,} feed
  posts (photos, carousels), posted {n['oldest'][:10]} to {n['newest'][:10]}. History goes back up to 12 months
  per account (further for small accounts whose whole history fit in one page).
- **{labelled:,} posts labelled by AI** (category, hook, summary, offers), only posts from the last 90 days.
- Collected through the official Instagram Graph API (Business Discovery), public business accounts only.

| File | What |
|---|---|
| `reeltracker.db` | The whole SQLite database. To use it locally, copy it to `data/reeltracker.db` and run `reeltracker serve`. Signed image links and the AI call log are removed. |
| `reels.csv` | One row per reel: account, posted time, caption, views/likes/comments, 24h numbers, AI labels, link |
| `posts.csv` | Same for feed posts (photos, carousels), measured by likes + comments |
| `snapshots.csv` | Every reading of a post's counts during its first 8 days (how the 24h numbers are built) |
| `followers.csv` | One follower reading per account per day, since tracking began (Dec 2, 2026) |
| `leaderboard.csv`, `frequency.csv` | Per-account summary and posts per week |

Images (thumbnails and frames) are not included; they stay in `data/media/` on the machine that collected them.
""")
    print(f"wrote {out}/: " + ", ".join(sorted(p.name for p in out.iterdir())))
    print(f"{n['posts']} posts, {labelled} labelled; paths {sorted(paths)}")


if __name__ == "__main__":
    main()
