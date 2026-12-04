# Collected data (snapshot)

As of **Dec 4, 2026 12:59 PM CST**. Re-create with `REELTRACKER_HOME=. python scripts/export_dataset.py`.

- **4,010 posts** from 73 Instagram accounts: 1,171 reels and 2,839 feed
  posts (photos, carousels), posted 2019-08-30 to 2026-12-04. History goes back up to 12 months
  per account (further for small accounts whose whole history fit in one page).
- **167 posts labelled by AI** (category, hook, summary, offers), only posts from the last 90 days.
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
