# Reel Tracker — Build Spec

A local Python app that tracks Instagram Reels posted by competitor properties, using
Meta's official Instagram Graph API (Business Discovery). It logs every new reel, snapshots
view counts hourly, computes views at 24 hours (and other ages), measures posting
frequency, classifies what each reel is about, and presents it all in a **local dashboard
built for someone doing comp analysis**. **All AI work goes through the local `claude` CLI
(Claude Code in print mode), never the Anthropic SDK or API.**

The end product: the user runs one command (`reeltracker serve`), and their browser opens
a dashboard that keeps itself up to date while the command runs.

---

## 0. Setup steps Claude does first in the build session (not shipped as product code)

### 0a. Finish the Meta setup (the app already exists)

Already done by the user on Dec 2, 2026: Business app "Reel Tracker" (App ID
`999425259442004`, unpublished/development mode, which must stay that way), "API setup with
Facebook Login", Instagram business account `17841409006071959` linked to a Page, and a
user token with `instagram_basic`, `pages_show_list`, `pages_read_engagement`,
`business_management` and `instagram_manage_insights` (Business Discovery fails with
error #10 without the last one).

The user pastes `META_APP_SECRET` and `META_ACCESS_TOKEN` into `.env` themselves. Then
Claude:
1. Runs `debug_token`, then prints validity, scopes, `expires_at` and
   `data_access_expires_at` (masked token only, never the value).
2. If the token is short-lived, exchanges it from Python for a long-lived token
   (`grant_type=fb_exchange_token`) and writes it back to `.env` with a script.
3. If the token is expired or missing scopes, prints `ACTION NEEDED:` with the exact
   Graph API Explorer steps (select app → add the 5 permissions → Generate Access Token →
   paste into `.env`) and waits. Don't drive the Facebook UI unless the user asks; never
   type a password, never click Publish.

### 0b. Confirm reel view counts (decides the main metric)

`view_count` is a Reels-only field, so a check on a few recent posts that aren't reels
proves nothing. For 21pearlst and at least 5 other handles, request
`media.limit(25){id,timestamp,media_type,media_product_type,permalink,view_count,like_count,comments_count}`
and print a table: handle, # REELS items, # REELS items with view_count.
- If reels return `view_count`: the spec stands as written.
- If reels come back **without** `view_count`: set `VIEWS_AVAILABLE=false` in `.env`. Then the
  app uses **engagement** (likes + comments) everywhere views are used (24h engagement,
  interpolation, leaderboards, What's Working), labels it "Engagement" in the dashboard,
  and keeps storing `view_count` when present so views appear automatically if Meta
  returns them later. Record the finding in README "Decisions".

### 0c. Find the missing handles

For each property in `config/properties.yaml` with `handle: null`: open its website
with Playwright (headed is fine) or search the web for "<name> Austin Instagram", collect
candidate usernames, and confirm each with a Business Discovery call (account name or
bio should match the building). Write confirmed handles back to the YAML with
`handle_source: found_by_claude`. Leave unconfirmed ones `null` with a `notes:` reason.
Print a summary table. Never scrape Instagram pages themselves; use the API to confirm.

---

## 1. Scope

In scope:
1. Poll each tracked property's recent media via Business Discovery.
2. Detect new reels and record them.
3. Record a view/like/comment snapshot for every reel younger than 8 days on every poll.
4. Compute views at 1h, 6h, 24h, 72h and 7d from snapshots (interpolated).
5. Compute posting frequency and timing per property.
6. Download the thumbnail (and video when available), extract frames, and classify each reel
   through the `claude` CLI.
7. Produce a weekly AI digest of comp activity through the `claude` CLI.
8. A local comp-analysis dashboard (section 11) plus CSV/Excel exports.
9. `serve`: runs the hourly poller, classification and the dashboard together.
10. A `doctor` command that checks every dependency and credential.

Out of scope for now: hosting/deployment on a server, OS-level schedulers (cron/launchd/
Task Scheduler; document them in the README only), multi-user access, any login-based or
unofficial scraping of Instagram data.

## 2. Tech stack

- Python 3.11+, packaged with `pyproject.toml` (src layout: `src/reeltracker/`), installed
  editable into a `.venv` with a `dev` extra.
- HTTP: `requests`. Tests: `pytest` + `responses` (HTTP mocking). Lint: `ruff`.
- Storage: SQLite at `data/reeltracker.db` (path configurable). Use the stdlib `sqlite3`
  module with explicit SQL migrations in `src/reeltracker/migrations/` (numbered `.sql`).
- Config: `python-dotenv` for `.env`, `PyYAML` for `config/properties.yaml`.
- Media: `ffmpeg`/`ffprobe` on PATH (called via `subprocess`).
- Dashboard: `streamlit` (+ `pandas`, `plotly`, `openpyxl` for Excel export).
- Validation: `jsonschema`. Browser automation (setup + dashboard screenshots only):
  `playwright` in the `dev` extra.
- Timezone: store all timestamps as UTC ISO-8601; display in `REPORT_TIMEZONE`
  (default `America/Chicago`) using `zoneinfo`.
- Must work on macOS, Windows and Linux. Find binaries with `shutil.which`; never hard-code
  `/usr/bin` paths or shell-only syntax.
- **Forbidden:** importing `anthropic` or `claude_agent_sdk`, or calling api.anthropic.com
  directly. The only AI entry point is `reeltracker.ai.claude_cli`.

## 3. Configuration

`.env` (never committed; see `.env.example`):

| Key | Required | Notes |
|---|---|---|
| `META_APP_ID` | yes | Meta app ID |
| `META_APP_SECRET` | yes | Used only for token debug/exchange |
| `META_ACCESS_TOKEN` | yes | Long-lived user token or System User token |
| `IG_USER_ID` | no | Your IG professional account ID; `doctor --write-ig-id` resolves and saves it |
| `GRAPH_API_VERSION` | no | Default `v25.0` |
| `DB_PATH` | no | Default `data/reeltracker.db` |
| `REPORT_TIMEZONE` | no | Default `America/Chicago` |
| `CLAUDE_BIN` | no | Path to the `claude` executable; default `shutil.which("claude")` |
| `CLAUDE_CLASSIFY_MODEL` | no | Default `haiku` |
| `CLAUDE_DIGEST_MODEL` | no | Default `sonnet` |
| `CLAUDE_CODE_OAUTH_TOKEN` | no | Only for unattended runs later; passed through to the CLI if set |
| `SLACK_WEBHOOK_URL` | no | If set, post a message for each new reel |
| `VIEWS_AVAILABLE` | no | Default `true`; set by step 0b. `false` switches the main metric to engagement |

`config/properties.yaml`: a list of properties (`handle` (may be `null` = not found
yet; skip it when polling), `name`, optional `website`, `group`, `submarket`, `notes`,
`handle_source`), plus the `categories` list used by
the classifier and polling settings.

## 4. Data model (SQLite)

- `properties(id, handle UNIQUE, name, grp, submarket, ig_id, status, status_detail,
  added_at)`. `status` ∈ `ok`, `not_business` (Business Discovery cannot see it),
  `not_found`, `error`.
- `account_snapshots(id, property_id, captured_at, followers_count, media_count)`, captured
  at most once per 24h per property.
- `posts(id, ig_media_id UNIQUE, property_id, shortcode, permalink, media_type,
  media_product_type, is_reel, caption, posted_at, first_seen_at, thumbnail_url,
  media_url_available, last_seen_at)`
- `snapshots(id, post_id, captured_at, age_hours, view_count, like_count,
  comments_count)`. `view_count` may be NULL.
- `post_metrics(post_id PK, views_1h, views_6h, views_24h, views_72h, views_7d,
  quality_1h … quality_7d, likes_24h, comments_24h, views_24h_per_1k_followers,
  computed_at)`
- `classifications(id, post_id, created_at, model, category, secondary_category, summary,
  on_screen_text, features_json, hook_style, has_people, promo_offer, confidence,
  inputs_used, raw_json, status)`. `status` ∈ `done`, `failed`, `pending`. Keep only the
  latest row per post as current.
- `poll_runs(id, started_at, finished_at, mode, api_calls, new_posts, snapshots, errors_json)`
- `ai_calls(id, created_at, purpose, model, duration_ms, ok, error, cost_estimate_usd,
  session_id)`. Log of every CLI call.
- `schema_migrations(version, applied_at)`

## 5. Graph API client (`reeltracker.graph`)

- Base: `https://graph.facebook.com/{GRAPH_API_VERSION}`.
- Business Discovery request per property:
  `GET /{IG_USER_ID}?fields=business_discovery.username({handle}){followers_count,media_count,media.limit(25){id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count,view_count,thumbnail_url,media_url}}`
  Pagination: `media.after({cursor}).limit(25){…}`.
- If the API rejects a field (for example `media_product_type`), retry once without it and
  fall back to `is_reel = media_type == "VIDEO" and "/reel/" in permalink`.
- If an account can't be seen (it's a personal account, doesn't exist or is age-gated), set the
  property status with the API's error message and keep going. One bad handle must never
  stop a poll.
- Rate limiting: read the `X-Business-Use-Case-Usage` / `X-App-Usage` headers. Above 80% of
  any limit, pause polling for the rest of that run. Retry 5xx and network errors with
  exponential backoff (max 3 attempts). Cap calls per run with `max_calls_per_run` from config.
- **Never log or print an access token.** Redact `access_token=…` from every URL and error
  string before logging or raising.
- Token utilities: `debug_token` (expiry, scopes) using `APP_ID|APP_SECRET`, and a
  long-lived token exchange (`grant_type=fb_exchange_token`) for `token refresh`.
- `resolve_ig_user_id()`: `GET /me/accounts?fields=instagram_business_account{id,username}`.

## 6. Polling (`reeltracker.poller`)

`poll_once(source)` where `source` is the live client or a fixtures directory (same
interface; used by tests and `--fixtures`):
1. For each property with a handle and a status other than `not_found`, fetch page 1
   (25 media). With ~50 handles that's ~50 calls an hour. If any usage header goes above
   50%, double the interval for the next run (up to 4h) and log it; return to normal
   below 25%.
2. Upsert posts. A post not seen before is **new**: record `first_seen_at`, queue media
   download + classification, and send a Slack notice if configured.
3. Insert a snapshot for every reel with `age < snapshot_max_age_hours` (default 192).
4. Paginate further only if the oldest item on the page is still younger than
   `snapshot_max_age_hours` and the call budget allows.
5. Insert an account snapshot if the last one is older than 24h.
6. After polling, download media for new reels (step 7) and recompute metrics for touched
   posts.
7. Write a `poll_runs` row and print a per-handle summary table
   (`handle | status | reels_seen | new | snapshots`).

`poll --loop --interval 60` repeats with sleeps (for running in a terminal; real scheduling
is out of scope).

## 7. Metrics (`reeltracker.metrics`)

- `views_at(post, hours)`: take the snapshots immediately before and after
  `posted_at + hours` (both with non-null view_count) and interpolate linearly →
  quality `interpolated`. If only one side exists and it is within ±2h of the target →
  quality `nearest`. Otherwise NULL with quality `unavailable`. Never extrapolate.
- Compute for 1, 6, 24, 72 and 168 hours, plus likes/comments at 24h and
  `views_24h_per_1k_followers` (from the account snapshot nearest to the post time).
- Frequency per property over trailing 4 and 12 weeks: reels/week, all posts/week, median
  and mean gap in days, share of posts that are reels, day-of-week × hour histogram in
  `REPORT_TIMEZONE`, and days since last reel.
- Comp leaderboard: per property, reels/week (4w), median and mean 24h views, median
  24h views per 1k followers, top category.

## 8. Media (`reeltracker.media`)

- For each new reel: download `thumbnail_url` to `data/media/{ig_media_id}/thumb.jpg`.
- If `media_url` is present, download the video promptly (the signed URLs expire), take
  4 frames spread evenly through the video with ffmpeg (`frame_1.jpg`…`frame_4.jpg`, max
  768px on the long side), then **delete the video**.
- If `media_url` is missing (the owner turned off downloads), set
  `media_url_available = 0` and classify from the thumbnail + caption only.
- If ffmpeg is missing, use the thumbnail only and print a warning (doctor flags it).

## 9. AI through the Claude CLI (`reeltracker.ai`)

### 9.1 `claude_cli.run(...)`, the only way to call AI

```
run(prompt: str, *, schema: dict | None, model: str, image_paths: list[Path] = [],
    stdin_text: str | None = None, timeout_s: int = 180, purpose: str) -> CliResult
```

Builds and runs (list form, no shell):

```
<CLAUDE_BIN> -p "<prompt>"
  --output-format json
  [--json-schema '<schema json>']
  --model <model>
  --max-turns 4
  --tools Read
  --allowedTools Read
  --permission-mode dontAsk
  --no-session-persistence
  [--add-dir <dir containing the images>]
```

Rules:
- **Do not use `--bare`.** Bare mode skips the subscription login and needs an API key,
  which is exactly what this project avoids.
- **Working directory:** run in `data/claude_workdir/`, an empty folder the tool creates, so
  the call never loads this repo's `CLAUDE.md`, hooks or settings.
- **Child environment:** copy `os.environ` and remove `CLAUDECODE`,
  `CLAUDE_CODE_ENTRYPOINT`, `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_CODE_SESSION_ID` and
  `ANTHROPIC_API_KEY`. The first four trip Claude Code's nested-session guard when this
  tool is run from inside a Claude Code session. Removing the API key makes the CLI use
  the subscription login. Pass `CLAUDE_CODE_OAUTH_TOKEN` through if it is set.
- Images: put their absolute paths in the prompt and tell Claude to Read each one.
- Variable text (captions, stats tables) goes through `stdin_text`, not argv, to avoid
  Windows command-length limits and quoting bugs.
- Parse stdout as JSON. Success means exit code 0, `is_error` is false, and
  (when a schema is given) `structured_output` is present and validates against the
  schema (use `jsonschema`). Otherwise raise `ClaudeCliError` with stderr/result text.
- Retry once on failure. If the output mentions a usage or rate limit, don't retry: leave
  the work `pending` for the next run.
- Run calls one at a time (no parallel CLI calls).
- Log every call to `ai_calls` (purpose, model, duration, ok, error,
  `total_cost_usd` as an estimate, `session_id`).
- `claude_cli.check()` runs `<CLAUDE_BIN> --version` and `<CLAUDE_BIN> auth status`
  (JSON). It reports the version and whether the auth method is `claude.ai`
  (subscription) or something else, and is used by `doctor`.

### 9.2 Classification (`reeltracker.ai.classify`)

- Input: caption, hashtags, property name, posted time (local), duration if known, and up
  to 4 frames (or the thumbnail).
- Prompt (store as `src/reeltracker/ai/prompts/classify.md`): explains the comp-analysis
  context (apartment/property marketing reels) and asks Claude to look at the frames and
  caption and fill the schema. Categories come from `properties.yaml`.
- JSON schema (required fields marked *):
  - `category`* — enum from config
  - `secondary_category` — enum from config or null
  - `summary`* — ≤ 25 words, what happens in the video
  - `on_screen_text` — notable text overlays, or null
  - `features` — array of short strings (e.g. "rooftop pool", "2BR model unit")
  - `hook_style` — enum: `question`, `reveal`, `trend_audio`, `pov`, `walkthrough`,
    `talking_head`, `text_overlay`, `other`
  - `has_people`* — boolean
  - `promo_offer` — string or null (e.g. "6 weeks free")
  - `confidence`* — number 0–1
- Command: `classify --pending [--limit N] [--model M]`. Classifies new and failed reels
  that have media ready. `classify --post <ig_media_id>` re-runs one reel.

### 9.3 Weekly digest (`reeltracker.ai.digest`)

- `digest --days 7`: builds a compact stats table (leaderboard, new reels with category and
  24h views, biggest movers) and sends it through stdin to `claude_cli.run` with
  `CLAUDE_DIGEST_MODEL` and no schema. Writes the markdown to
  `reports/digest_YYYY-MM-DD.md` and prints the path.
- Prompt in `src/reeltracker/ai/prompts/digest.md`: a short competitive summary, what's
  working (categories/hooks with the highest 24h views), posting-cadence changes, and
  3 suggested content ideas. Use only numbers from the table.

## 10. CLI (`python -m reeltracker …`, also installed as `reeltracker`)

| Command | Does |
|---|---|
| `init-db` | Create/migrate the database; sync properties from YAML |
| `doctor [--write-ig-id] [--skip-live]` | Check Python deps, ffmpeg, DB, `.env` keys, Claude CLI version + auth, token validity/expiry (warn < 10 days), the 5 required scopes, `data_access_expires_at` (warn < 14 days: the user must click Generate Access Token again), IG user ID resolution, and every handle (live Business Discovery lookup). Prints one `PASS`/`WARN`/`FAIL` line each; exit code 1 on any FAIL |
| `poll --once [--fixtures DIR]` | One poll (live or from fixtures) + summary table |
| `poll --loop --interval MIN` | Repeat polling in the foreground |
| `classify --pending [--limit N]` / `--post ID` | AI classification via Claude CLI |
| `metrics` | Recompute all post metrics + print the leaderboard |
| `report [--out reports/]` | Write `leaderboard.csv`, `reels.csv`, `frequency.csv`; print the leaderboard |
| `digest --days N` | AI digest via Claude CLI |
| `token info` / `token refresh` | Show token expiry/scopes; exchange for a new long-lived token and update `.env` in place (keep a `.env.bak`) |
| `demo` | Load fixtures into a temporary DB, run poll → metrics → report with the Claude CLI faked, and print the leaderboard (no credentials needed) |
| `serve [--interval 60] [--port 8501] [--no-browser]` | The everyday command: runs `poll --once` right away and then every interval, classifies new reels after each poll, writes a digest every Monday, and serves the dashboard (opening the browser unless `--no-browser`). Ctrl+C stops everything cleanly. A file lock in `data/` stops two pollers from running at once |

## 11. Dashboard (`dashboard/`, Streamlit multipage, served by `reeltracker serve`)

Audience: a leasing/marketing person doing comp analysis, not a data person. Plain
language, no jargon, no raw IDs. Every number answers "how are the comps doing, and what
should we post?" Global sidebar filters: date range (default last 30 days), properties,
groups/submarkets, categories. Show "last updated X min ago" and the next poll time on
every page. Thumbnails come from the local `data/media/` files. Every reel links to its
Instagram permalink.

1. **This Week** (home): KPI tiles (reels posted by comps, median 24h views, top reel,
   most active property) with week-over-week change; a leaderboard (property, reels/week,
   median 24h views, views per 1k followers, top category, last posted) with "Ours"
   rows highlighted; a "New since you last looked" strip of reel cards.
2. **Reel Gallery**: a grid of cards (thumbnail, property, posted local time, category
   chip, AI summary, 24h views with a quality marker, likes/comments), sortable by 24h views
   or date. Clicking a card shows its view curve and full classification.
3. **What's Working**: median 24h views by category and by hook style (bar charts with
   counts shown); best posting day × hour heatmap; reels with people vs. without; a
   **Specials & Offers** table of every `promo_offer` the comps advertised, with property
   and date.
4. **Property Profiles**: pick a property to see posting cadence over time, category mix,
   followers trend, its top 5 reels and how it compares to the comp median.
5. **Digests**: the AI digests rendered as markdown, newest first, with a "Generate now"
   button (calls `digest` through the CLI).
6. **Data & Export**: download CSV/Excel of reels, snapshots and the leaderboard; a polling
   health panel (last runs, API calls, errors, properties with `not_business` status
   and the API's reason).

Readable defaults: big numbers on tiles, thousands separators (`12.3K`), local time
labels like "Tue 3:15 PM", colorblind-safe palette, no chart without axis labels. Works
read-only against the DB. With an empty DB, each page shows a friendly "No data yet:
first poll runs at …" notice instead of an error.

## 12. Tests (`tests/`)

Must exist and pass with no network and no real `claude` binary:
- **Fixtures:** `tests/fixtures/graph/` holds realistic Business Discovery JSON responses built
  from Meta's documented shape: two business accounts (one with a page-2 cursor), one
  `not_business` error and one rate-limit header case. A sequence of fixture "polls" at
  different times lets 24h interpolation be tested end to end.
- **Fake Claude:** `tests/fake_claude.py`, a small script (plus a `.cmd` shim on Windows)
  that tests point to via `CLAUDE_BIN`. It records its argv/env/cwd to a file and prints
  canned JSON (success, `is_error`, missing `structured_output`, usage-limit text).
- Required test coverage:
  1. Graph client builds the right URL/fields, paginates, falls back when a field is
     rejected, and redacts tokens from errors.
  2. Not-business / not-found handles set status and don't stop the poll.
  3. New-post detection and snapshot insertion (only reels < 8 days old).
  4. `views_at` interpolation, `nearest` within ±2h, `unavailable` otherwise, no extrapolation.
  5. Frequency stats and day×hour histogram in America/Chicago, across a DST boundary.
  6. `claude_cli.run` builds the exact flag set above, never passes `--bare`, strips the
     five env vars, runs in the empty workdir, validates `structured_output`, retries
     once, and marks usage-limit failures `pending`.
  7. Classification stores results and falls back to thumbnail-only.
  8. Digest writes a markdown file from the faked CLI output.
  9. `report` CSV columns, and `demo` running end to end.
  10. Every dashboard page renders with `streamlit.testing.v1.AppTest` on a fixture DB
      and on an empty DB without exceptions, and `serve` starts and stops cleanly
      (poller faked).
  11. A guard test that fails if any file under `src/` imports `anthropic` or
      `claude_agent_sdk`.

## 13. Repo hygiene

- `.gitignore` covers `.env`, `.env.bak`, `data/`, `reports/`, `.venv/`, `__pycache__/`.
- `README.md`: setup (venv, ffmpeg, Claude Code login, Meta setup, `.env`), every command,
  how 24h views are computed, how to schedule `poll --once` hourly later (cron / launchd /
  Task Scheduler examples), and troubleshooting (nested-session guard, token expiry,
  not-business accounts).
- Commit in logical steps with clear messages.
