# Reel Tracker

A local app that tracks the Instagram Reels **and feed posts** (photos, carousels) your
competitor properties post, using Meta's official Instagram Graph API (Business Discovery). It
logs every new post, snapshots its numbers every hour for its first 8 days, works out **views at
24 hours** for reels (and at 1h, 6h, 72h and 7 days) and **likes + comments at 24 hours** for
feed posts, measures how often each property posts, has Claude classify what each post is about,
and shows it all in a local dashboard built for comp analysis.

All AI work runs through the local `claude` CLI (Claude Code in print mode) on your Claude
subscription. There is no Anthropic API key and no Anthropic SDK in this project.

---

## Setup

You need Python 3.11+, git, ffmpeg and Claude Code.

```bash
# 1. ffmpeg (used to pull 4 frames from each reel)
brew install ffmpeg            # macOS
winget install ffmpeg          # Windows
sudo apt install ffmpeg        # Linux

# 2. Claude Code, logged in with your subscription
claude update
claude auth status             # should show "authMethod": "claude.ai"
unset ANTHROPIC_API_KEY        # so usage goes to your plan, not an API key

# 3. The app
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"                 # Windows: .venv\Scripts\pip install -e ".[dev]"
.venv/bin/python -m playwright install chromium   # only needed for dashboard screenshots
```

### Meta setup and `.env`

The Meta app (**Reel Tracker**, App ID `999425259442004`) already exists in development mode.
Keep it **unpublished**: development mode is all this tool needs.

1. Copy `.env.example` to `.env`.
2. `META_APP_SECRET`: developers.facebook.com/apps/999425259442004 → App settings → Basic →
   App secret → Show → copy into `.env`.
3. `META_ACCESS_TOKEN`: Graph API Explorer → select the Reel Tracker app → add the permissions
   `instagram_basic`, `pages_show_list`, `pages_read_engagement`, `business_management`,
   `instagram_manage_insights` → **Generate Access Token** → copy into `.env`.
4. Run `.venv/bin/reeltracker token refresh` to swap it for a ~60-day token, then
   `.venv/bin/reeltracker doctor` to check everything.

Type secrets into `.env` yourself. The app never prints them (only the last 3 characters).

### The comp list: `config/properties.yaml`

One entry per property: `handle` (Instagram username, or `null` if unknown), `name`, and
optional `website`, `group`, `submarket`, `notes`, and `paused: true` to keep an account
in the list without polling it. Put your own building(s) in with
`group: Ours` to see them highlighted and benchmarked against the comps. The same file holds
the reel `categories` used by the classifier and the `polling` settings. (The file is
git-ignored because it's your private comp set.)

---

## The everyday command: `serve`

```bash
.venv/bin/reeltracker serve          # macOS / Linux
.venv\Scripts\reeltracker serve      # Windows
```

`serve` polls right away and then every hour, downloads frames for new reels and the image of
new photo/carousel posts, classifies up to 20 new posts after each poll through the `claude` CLI, fetches older history
between polls (every 15 minutes while any is left, up to 95% Meta usage, stopping an hour before the next poll), writes a digest every Monday, and serves
the dashboard at http://localhost:8501 (your browser opens to it). Leave the terminal open;
**Ctrl+C** stops everything cleanly. A lock file in `data/` stops two pollers running at once.

Options: `--interval 60` (minutes between polls), `--port 8501`, `--no-browser`.

Restarting `serve` soon after a poll does **not** poll again early: it waits for the poll that was
already scheduled (the log says "restarting does not poll again early"), so restarts don't spend
Meta calls on posts that were just collected.

### Dashboard pages

| Page | What it answers |
|---|---|
| **This Week** | KPI tiles (comp posts, median 24h views or likes + comments, top post, most active property, each vs last week), the comp leaderboard with your own rows highlighted (a **Week** slider flips the "Posts this week / Week before / Change / 4-wk avg" columns to any of the last 52 weeks; "–" means that account's history isn't collected back that far yet), and posts that are new since your last visit |
| **Gallery** | Every post as a card (thumbnail, format, property, time, category, AI summary, 24h number, likes/comments), sortable; open one for its curve and full classification |
| **What's Working** | Median 24h number by category and by hook style (and by format — photo vs carousel vs reel — when feed posts are shown), a best day × hour heatmap, people vs no people, and a **Specials & Offers** table of every promo comps advertised |
| **Trends** | The last 12 months: median engagement per post by week or month (per post or per 1K followers), comp median plus up to 8 properties you pick; posts per week by format; and **followers** — a table of current followers with 7-day, 30-day and since-tracking-began changes, and a chart of follower growth |
| **Property Profiles** | One property's posting cadence, category mix, followers trend, engagement by month vs the comp median (12 months), top 5 posts and how it compares with the comp median |
| **Digests** | The AI digests, newest first, with a **Generate now** button |
| **Data & Export** | CSV/Excel downloads (reels, feed posts, snapshots, leaderboard) and polling health: recent runs, API calls, Meta usage, accounts the API can't see and why |

Sidebar on every page: **Show** = Reels / Feed posts / Reels + feed posts (stays set as you move
between pages), then date range (default last 30 days), properties, groups, categories. Counts
are always labelled "Posts"; the caption says what is counted (e.g. "reels only"). Reels are
measured by **views**; feed posts and the combined view by **likes + comments**, because Meta
returns no view count for photos and carousels.

---

## All commands

Run as `python -m reeltracker <command>` or `.venv/bin/reeltracker <command>`.

| Command | What it does |
|---|---|
| `init-db` | Create/migrate the SQLite database (`data/reeltracker.db`) and sync properties from the YAML |
| `doctor [--write-ig-id] [--skip-live]` | One PASS/WARN/FAIL line per check: Python packages, ffmpeg, database, `.env` keys (masked), Claude CLI version and login type, token validity and **expiry date**, the 5 required scopes, **data-access expiry date**, IG user ID, and every handle (live Business Discovery lookup; if Meta usage is above 50% it shows each handle's status from the last poll instead, to save API calls). Exits 1 on any FAIL |
| `poll --once [--fixtures DIR]` | One poll (live, or from a fixtures folder) and a per-handle table: `handle | status | reels_seen | new | snapshots`; a live poll then continues the backfill (below) with up to 10 calls while Meta usage stays under 95% |
| `backfill [--stop-at 95] [--max-calls N]` | Fetch older pages per handle: first more pages for handles whose newest 25 posts are all under 8 days old (so every recent reel gets snapshots), then 12 months of history per handle, handles with the newest posts first. Checks the usage headers after every call and stops at the threshold or on any rate-limit error. Progress is saved per handle in the database, so the next run continues where this one stopped |
| `poll --loop --interval 60` | Poll repeatedly in the foreground |
| `classify --pending [--limit N] [--model M]` | Classify new/failed reels that have media ready, newest first, through the `claude` CLI |
| `classify --post <ig_media_id>` | Re-run classification for one reel |
| `metrics` | Recompute every reel's metrics and print the leaderboard |
| `report [--out reports/]` | Write `leaderboard.csv`, `reels.csv`, `posts.csv` (feed posts), `frequency.csv`; print the leaderboard and the latest classified reels with category and summary |
| `digest --days N` | Build stats tables for the last N days, have Claude write a digest, save `reports/digest_YYYY-MM-DD.md` and print its path |
| `token info` / `token refresh` | Show token expiry and scopes / exchange for a fresh long-lived token and update `.env` in place (old file kept as `.env.bak`) |
| `demo` | Run the whole pipeline on bundled fixtures with a fake Claude: no credentials or network needed |
| `serve [--interval 60] [--port 8501] [--no-browser]` | See above |

---

## How the numbers are computed

**Snapshots.** Every poll records views, likes and comments for every post (reel or feed post)
younger than 8 days (`snapshot_max_age_hours: 192`). Posts older than that when first seen are
logged with the counts they had at that moment, but not snapshotted. Once a post is collected
its numbers are never refreshed outside those first 8 days, its image is not downloaded again,
and it is classified at most once (feed posts saved before feed tracking began, Dec 3 2026, are
not classified at all).

**Feed posts.** Photos and carousels come back in the same Business Discovery call as reels, so
tracking them costs no extra Meta calls. Meta gives no `view_count` for them, so their main
number is **likes + comments at 24 hours** (same interpolation as below) and "likes + comments so
far". A carousel is classified from its first image only. Accounts that hide like counts show
comments only.

**Views at 24 hours.** For each reel we look for the snapshot just before and the snapshot just
after `posted_at + 24h` and interpolate linearly between them (quality `interpolated`). If only
one side exists and it is within ±2 hours of the 24h mark, we use it (quality `nearest`, shown
with ≈ in the dashboard). Otherwise the value is blank (`unavailable`). **We never
extrapolate.** The same rule gives views at 1h, 6h, 72h and 7d, likes/comments at 24h, and
**views per 1,000 followers** (24h views ÷ followers from the account snapshot nearest the post
time × 1000). Because it needs snapshots on both sides of the 24-hour mark, a reel only gets a
24h value if `serve` was polling around its first day.

**Engagement mode.** If Meta stops returning `view_count` for reels, set
`VIEWS_AVAILABLE=false` in `.env`: every place that uses views switches to **engagement**
(likes + comments) at 24h with the same interpolation, and the dashboard labels it
"Engagement". `view_count` is still stored when present.

**Views so far.** The latest snapshot's count. Shown next to the 24h numbers because it is
available immediately, but it favours older reels, so the leaderboard and What's Working use
24h views whenever enough reels have them.

**Reels found late.** Reels first collected by the backfill are marked `first_seen_late`. They have
no snapshots from their first hours, so their 1h/6h/24h values stay blank (quality
`first_seen_late`) instead of being treated as 24h numbers. They still count for posting
frequency, category mix and classification.

**Posting frequency** (trailing 4 and 12 weeks): reels/week, all posts/week, median and mean gap
between reels in days, share of posts that are reels, a day-of-week × hour histogram in
`REPORT_TIMEZONE` (default America/Chicago, daylight saving handled), and days since the last
reel.

---

## Renewing Meta access

There are two separate clocks. `doctor` and the dashboard warn you ahead of both.

1. **Access token: about 60 days.** Run `reeltracker token refresh` any time before it
   expires; it swaps the current token for a new long-lived one and rewrites `.env` (backup in
   `.env.bak`). `doctor` warns when fewer than 10 days are left.
2. **Data access: expires about 90 days after you last generated a token in the Graph API
   Explorer** (currently **2027-03-03**). Refreshing the token does not extend this. Before it
   runs out, open Graph API Explorer → Reel Tracker app → confirm the 5 permissions →
   **Generate Access Token** → paste into `.env` → `reeltracker token refresh`. `doctor` warns
   when fewer than 14 days are left.

If a token expires or loses a permission, commands print a line starting with
`ACTION NEEDED:` with these steps.

---

## Scheduling without `serve` (optional)

`serve` is the intended way to run this. If you'd rather have the OS run polls:

```bash
# cron (macOS/Linux): every hour at :05
5 * * * * cd /path/to/reel-tracker && .venv/bin/reeltracker poll --once >> data/poll.log 2>&1
15 * * * * cd /path/to/reel-tracker && .venv/bin/reeltracker classify --pending --limit 20 >> data/poll.log 2>&1
```

macOS launchd: create `~/Library/LaunchAgents/com.reeltracker.poll.plist` with
`ProgramArguments` = `/path/to/reel-tracker/.venv/bin/reeltracker`, `poll`, `--once`,
`WorkingDirectory` = the project folder, and `StartInterval` = `3600`; load it with
`launchctl load ~/Library/LaunchAgents/com.reeltracker.poll.plist`.

Windows Task Scheduler:

```powershell
schtasks /Create /SC HOURLY /TN "ReelTracker poll" /TR "cmd /c cd /d C:\path\to\reel-tracker && .venv\Scripts\reeltracker poll --once"
```

For unattended AI calls from a scheduler, create a token with `claude setup-token` and put it in
`.env` as `CLAUDE_CODE_OAUTH_TOKEN`.

---

## Troubleshooting

- **"Claude Code cannot be launched inside another Claude Code session"** (nested-session
  guard). The app already removes `CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT`,
  `CLAUDE_CODE_CHILD_SESSION` and `CLAUDE_CODE_SESSION_ID` from the environment of every
  `claude` call. If you still see it, run the command from a normal terminal.
- **AI calls billed to an API key.** `doctor` shows the auth method; it should be `claude.ai`.
  Unset `ANTHROPIC_API_KEY` (the app also strips it from the child environment).
- **Usage limit reached.** Classification stops for that run and leaves the remaining reels
  `pending`; the next run picks them up.
- **Token expired / `ACTION NEEDED`.** See "Renewing Meta access" above.
- **`not_business` / `not_found` handles.** Business Discovery can only see Business or Creator
  accounts. Personal accounts, misspelled handles and renamed accounts all show here with the
  API's reason (Data & Export page, `doctor`, and the poll table). Fix the handle in
  `config/properties.yaml`; `not_found` handles are skipped on later polls until then.
- **"API access blocked." (code 200, subcode 5258005).** Meta has blocked the whole app (even the
  token check fails). Polling stops after the first refused call and leaves every handle's status
  alone. ACTION NEEDED: check the app's alerts at developers.facebook.com; once it is lifted,
  `doctor` passes again and the next poll resumes normally.
- **Polls slowing down.** Meta's usage headers above 50% double the poll interval (up to 4h);
  above 95% the rest of that poll is skipped. The interval returns to normal below 25%.

---

## Development

```bash
.venv/bin/python -m pytest -q     # no network, no real claude binary (tests/fake_claude.py)
.venv/bin/ruff check .
.venv/bin/reeltracker demo
```

Layout: `src/reeltracker/` (graph client, poller, metrics, media, `ai/claude_cli.py` + classify
+ digest + prompts, report, doctor, serve, SQL migrations), `dashboard/` (Streamlit pages),
`tests/` (fixtures in `tests/fixtures/graph/`), `scripts/setup/` (one-off setup scripts used
in the build: token check, view-count probe, handle discovery).

---

## Decisions

Choices made during the build, recorded so you can revisit them.

- **Token (0a).** The pasted token was already a long-lived user token (valid to 2027-02-01;
  data access to 2027-03-03) with all 5 scopes, so no exchange was needed during setup.
  `token refresh` does the exchange when you want a new 60-day window.
- **Views are available (0b).** A probe of 8 accounts (21pearlst, skyloftatx, livemoontower,
  thestandardaustin, villasonrio, torreatx, callawayatx, 21.rio) found 56 reels in their
  latest 25 posts, and all 56 came back with `view_count`. So `VIEWS_AVAILABLE=true` and 24h
  views are the main metric. Engagement mode stays in the code in case Meta changes this.
- **Handle discovery (0c).** Each property with no handle had its website opened with
  Playwright; any `instagram.com/<user>` links plus a few guesses built from the domain were
  checked with Business Discovery. A handle was accepted only if the account's profile website
  pointed at the property's domain, or its name/bio named the building (one-word names also
  had to mention Austin/ATX/Texas, after `kingston` and `eastwood` matched unrelated
  accounts). Found: Union on 24th, Union on San Antonio, The Quarters, 1883, Villas on 26th,
  Volume, Avana, North 40, Sentral (brand-wide account) and The Hive Red River. Still missing:
  Lone Star Lofts, The G, Rio House, The Kingston, Lantana, The Eastwood, Sandpiper.
- **Comp list additions.** Added 16 handles found linked from property websites in the Rate My
  Rent UT catalog (Elan East, Troubadour, The Waller, The Sondery, Icon, Twenty Two15, etc.,
  `handle_source: rmr_catalog`) and the 4 Yugo building accounts you found
  (`handle_source: user_provided`). Accounts that only link a management company's shared page
  were left out.
- **API budget.** The Meta app allows roughly 200 Business Discovery calls an hour. About 80
  handles hourly is ~40% of that. To protect it: `max_calls_per_run: 200`; `doctor` skips
  per-handle live lookups when usage is above 50%; pagination only continues while page items
  are younger than 8 days, except a one-time backfill of up to 3 extra pages for an account
  whose first page has no reels.
- **Careful first poll.** The first live poll ran once with a 95% pause threshold, page 1 only
  (25 posts) per handle, and a hard stop on any Meta rate-limit error (codes 4, 17, 32, 613,
  80002), waiting `estimated_time_to_regain_access` from the usage header before finishing the
  remaining handles (`scripts/setup/first_poll.py`). Normal polling now also pauses at 95%.
- **Backfill.** Right after that page-1 pass, a backfill used the remaining headroom up to 95%
  (`reeltracker backfill --stop-at 95`). From then on every hourly run continues it with at most
  10 calls (`polling.backfill_calls_per_run`) and only while usage is under 95%; `serve` also runs
  catch-up passes between polls (every 15 minutes, until usage reaches 95%, never in the hour before
  a poll so the poll starts with usage low). Images and metrics are saved after every page, so a
  pass stopped part-way leaves nothing half done; a post whose image step never ran gets it when
  its page is read again. Progress lives in
  the `backfill_state` table (phase recent → history → done, cursor, oldest post reached).
  "Newest handles first" is read as: handles whose latest post is most recent go first. History
  stops at 12 months (it was 90 days until Dec 4, 2026; migration 005 reopened handles that had
  stopped at 90 days, from their saved cursor) or when an account runs out of posts. Posts found
  by the backfill are counted once (their final likes, comments and views), with no 24h number.
- **Paused accounts.** Eight handles post no reels (their latest 25 posts, or every post they
  have, contain none): skyloftatx (back to 2021), villasonnueces, avanaaustin, north40apts,
  duvalvilla, promontorypoint, villasatsangabriel and ellewestave (back to Oct 2026). They are kept in the YAML with
  `paused: true` and the reason in `notes`, so they cost no hourly API calls. Remove `paused` to
  track one again. Skyloft's website also links `skylofttexas`, which may be its active account.
- **Renamed accounts.** `rioweststudentliving` (Sparq on Rio) and `thesonderyapthomes` (The
  Sondery) now return "cannot be found", so they show as `not_found` with Meta's message until
  the YAML gets their new handles.
- **Real API budget.** The first live polls showed this app gets roughly 110 Business Discovery
  calls an hour before Meta's usage header reaches 100% (52 calls moved it from under 35% to 81%).
  A full poll of ~73 handles is about 65%, so after a full poll the interval doubles to 2 hours
  (the >50% rule) and returns to hourly once usage falls below 25%. Handles are polled least
  recently polled first, so any handle skipped by the 95% pause goes first on the next run.
- **Media.** Frames are taken only for reels posted in the last 30 days (older reels found on an
  account's first poll get the thumbnail only), to avoid downloading hundreds of old videos.
  Videos are deleted right after the 4 frames are extracted.
- **Classification volume.** `serve` classifies at most 20 reels per cycle, newest first, and
  only posts from the last 90 days, so the 12-month history doesn't burn through your Claude
  plan; older posts show "Not classified (over 90 days old)". `classify --pending` without `--limit` does everything.
- **Followers.** Meta's Business Discovery returns only today's follower count, so follower
  history starts when tracking began (Dec 2, 2026) with one reading per account per day
  (`account_snapshots`). "Per 1K followers" on Trends divides by the current count.
- **Views so far.** Since a reel only gets a 24h value when polling covered its first day, the
  dashboard also shows "views so far" (clearly labeled) and What's Working switches to it until
  at least 8 reels in range have a 24h value.
- **Not-business vs not-found.** Meta answers personal accounts and missing usernames with the
  same error (code 110, "cannot be found"), so both are reported as `not_found` with Meta's
  message unless the message mentions a business/creator account.
- **Claude CLI flags.** Exactly as specified (`-p`, `--output-format json`, `--json-schema`,
  `--model`, `--max-turns 4`, `--tools Read`, `--allowedTools Read`, `--permission-mode dontAsk`,
  `--no-session-persistence`, `--add-dir`), run in the empty `data/claude_workdir/`. Variable text
  goes over stdin. Models: `haiku` for classification, `sonnet` for digests.
- **Dashboard.** Streamlit with `st.navigation` (6 pages), Okabe-Ito colorblind-safe colors,
  "Ours" rows highlighted, numbers like `12.3K`, local times like "Tue 3:15 PM".
- **Feed posts (added Dec 3 2026).** Tracked alongside reels at no extra Meta cost (same call).
  Measured by likes + comments, since Meta returns no views for them. Already-collected posts are
  never re-processed: no count refresh after the 8-day snapshot window, no second image download,
  no second AI call, and the ~1,560 feed posts saved before this change are not classified. The
  dashboard's **Show** switch defaults to Reels so the views-based numbers stay the headline.

## Shared data snapshot

`dataset/` holds a committed snapshot of the collected data (database + CSVs, no images), written by
`REELTRACKER_HOME=. python scripts/export_dataset.py`; see `dataset/README.md`. The live data stays in
`data/` (not committed). The repo is public, so the snapshot is visible to anyone with the link.
