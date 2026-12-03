# The goal

First paste your App Secret and access token into `.env` (see START_HERE.md). Then start
Claude Code in this folder with permission checks skipped and paste the block below as
one message:

```bash
claude --dangerously-skip-permissions
```

The Meta app already exists, so this goal runs on its own. It only stops with
`ACTION NEEDED:` if your token has expired or is missing a permission.

```text
/goal Build and launch the local Reel Tracker app described in SPEC.md, following CLAUDE.md. Do SPEC section 0 first (0a token check and long-lived exchange, 0b view-count probe, 0c find missing handles). Print ACTION NEEDED and wait only for things only I can do; otherwise do not ask me questions, make reasonable choices and record them in a "Decisions" section of README.md. The goal is met only when ALL of the following appear in this session's output from a final verification turn run after the last code change, using the project .venv:
(1) `python -m reeltracker doctor` exits 0 (WARN lines are fine) and shows the token expiry and data-access expiry dates, with no secret values printed anywhere in the session;
(2) the 0b table (handle, reels found, reels with view_count) and the resulting VIEWS_AVAILABLE decision are printed, and the 0c table shows every property that had no handle as either found (with how it was confirmed) or still missing (with why);
(3) `python -m pytest -q` exits 0, `python -m pytest --collect-only -q` is printed with each of the 11 items in SPEC.md section 12 mapped to covering test names, and `ruff check .` reports no errors;
(4) `python -m reeltracker poll --once` (live) prints the per-handle table, and every property with a handle shows either status ok with reels_seen > 0, or not_business / not_found with the API's reason;
(5) `python -m reeltracker classify --pending --limit 10` classifies reels through the real claude CLI, and `python -m reeltracker report` shows them with category and summary;
(6) `python -m reeltracker digest --days 30` writes a markdown file and prints its path;
(7) `python -m reeltracker serve --no-browser` is started in the background, a Playwright script screenshots all 6 dashboard pages from SPEC section 11 at 1440x900 against the real data into reports/screenshots/, you view each screenshot and state that it shows real data with labeled, readable charts and no errors (re-shooting after any fix), and then serve is stopped cleanly;
(8) README.md explains setup, the `serve` command, every other command, how 24h views (or engagement) are computed, and how to renew the Meta token and data access;
(9) `git status --short` prints nothing, `git ls-files` lists no .env, data/ or reports/ files, and the work is in several logical commits.
Or stop after 120 turns.
```

## While it runs

- `/goal` on its own shows progress, turns used and the checker's latest reason.
- `Ctrl+O` shows why the checker said "not yet".
- `/goal clear` stops it.

## When it's done

```bash
.venv/bin/reeltracker serve          # macOS / Linux
.venv\Scripts\reeltracker serve      # Windows
```

Your browser opens to the dashboard. Leave the terminal open: it polls every hour,
classifies new reels and writes a digest each Monday while it runs.
