# Project rules for Claude

This repo builds the app described in `SPEC.md`. Read it fully before starting. This
session runs with permission checks skipped, so these rules are the guardrails.

## Non-negotiables
- All AI calls in the product go through `src/reeltracker/ai/claude_cli.py`, which shells
  out to the `claude` CLI. Never add the `anthropic` or `claude_agent_sdk` packages, and
  never call api.anthropic.com. Never pass `--bare` (it ignores the subscription login).
- Secrets live only in `.env`. Write them with a script. **Never print, echo, cat or log a
  secret or token value**: show masked forms only (last 3 chars). Never put them in
  fixtures, commits, screenshots or README.
- Never type a Facebook/Instagram password or 2FA code. When the user must act, print a
  line starting with `ACTION NEEDED:` and wait.
- The Meta app (ID 999425259442004) already exists and must stay **unpublished**. Never
  click Publish, submit App Review, or change its use cases or settings.
- Instagram data comes only from the official Graph API. Playwright is only for finding
  missing handles on property websites (SPEC 0c) and for screenshotting our own
  dashboard. Never use it to scrape instagram.com.
- Never commit `.env`, `data/` or `reports/`. Never `git push`. Never delete anything
  outside this folder.

## How to work
- Python venv at `.venv`; install with `pip install -e ".[dev]"`; install Playwright's
  Chromium with `python -m playwright install chromium`.
- Order: SPEC 0a token check → 0b view-count probe → 0c find missing handles → package skeleton + migrations →
  graph client + fixtures → poller → metrics → media → claude_cli + fake_claude →
  classify → digest → report/demo/doctor → dashboard → serve → README. Commit after each.
- Write each module's tests in the same step. After every step, run `python -m pytest -q`
  and `ruff check .` and show the result.
- Fix real-vs-fixture differences in code, then refresh fixtures from real responses with
  tokens and signed-URL query strings stripped.
- Dashboard quality bar: screenshot every page with Playwright at 1440×900 against the
  real database. Look at each screenshot, fix anything cramped, unlabeled, confusing or
  broken, then re-screenshot. Keep the final shots in `reports/screenshots/`.
