# Start here

| File | Purpose |
|---|---|
| `SPEC.md` | Everything the app must do |
| `CLAUDE.md` | Guardrails Claude follows in this folder (it runs with permission checks skipped) |
| `GOALS.md` | The single `/goal` to paste |
| `.env.example` | App ID and IG user ID already filled in; you add 2 secrets |
| `config/properties.yaml` | Your comp list: 51 handles ready, 17 buildings without one yet (Claude finds them) |
| `.gitignore` | Keeps secrets and data out of git |

## 1. Paste your two secrets into `.env` (2 minutes, do this soon)

Your current access token is short-lived and **expires today at 8:00 PM Central**. If
you paste it into `.env` before then, the build swaps it for a ~60-day token on its own.
If you miss that window, just click **Generate Access Token** in the Graph API Explorer
again (same app, same 5 permissions) and paste the new one. Nothing is lost.

1. Copy `.env.example` to `.env` in the project folder.
2. `META_ACCESS_TOKEN`: Graph API Explorer → right panel → Access Token → copy icon.
3. `META_APP_SECRET`: developers.facebook.com/apps/999425259442004 → App settings →
   Basic → App secret → Show (Meta asks for your password) → copy.
4. Save `.env`. Type these into the file yourself; don't paste them into any chat.

Keep the app **unpublished**. Development mode is all this tool needs.

## 2. Before you start the build

- Python 3.11+, git and ffmpeg installed (Mac: `brew install ffmpeg`; Windows:
  `winget install ffmpeg`).
- Claude Code up to date (`claude update`; `/goal` needs v2.1.139+). `claude auth status`
  should show `"authMethod": "claude.ai"`. Unset any `ANTHROPIC_API_KEY` environment variable
  so usage goes to your plan.
- Optional: add your own building to the top of `config/properties.yaml` with
  `group: Ours` to see it benchmarked against the comps.

## 3. Run it

1. Unzip this kit into a folder (e.g. `~/reel-tracker`), put your `.env` in it, and run
   `git init` there.
2. Follow `GOALS.md`: start `claude --dangerously-skip-permissions` and paste the goal.

The first things it does: check your token and swap it for a 60-day one; test whether
competitors' reels return view counts (the setup test only looked at 3 recent posts,
which probably weren't reels); and look up the 17 missing handles. If reels really don't
return views, the app switches to likes + comments as its main metric and tells you.

## Good to know

- The token lasts about 60 days (`reeltracker token refresh` renews it). Separately,
  Meta's **data access expires Mar 2, 2027**. Before then you need to click Generate
  Access Token again. `doctor` and the dashboard warn you ahead of both.
- About 50 accounts checked hourly is roughly 50 API calls an hour. The poller slows itself
  down if Meta's usage headers get high.
- Every AI step runs `claude -p` with your subscription and counts toward your plan's
  usage. Classification uses Haiku to keep that light.
