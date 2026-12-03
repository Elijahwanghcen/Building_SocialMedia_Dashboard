"""One-off careful first live poll.

- pause threshold 95% (normal hourly polling keeps 80%), page 1 only (25 posts) per handle
- stops at the first Meta rate-limit error (codes 4, 17, 32, 613, 80002), waits the
  `estimated_time_to_regain_access` from the usage header, then polls only the remaining handles
- if it pauses on the 95% threshold instead, waits for usage to fall below 50% and finishes the rest
"""
from __future__ import annotations

import time

from reeltracker.config import load_settings
from reeltracker.graph import GraphClient
from reeltracker.poller import format_table, run_poll

FALLBACK_WAIT_MIN = 60
OVERRIDES = {"pause_pct": 95.0, "max_pages": 1}


def current_usage(settings) -> float:
    c = GraphClient(settings)
    c.debug_token()
    return c.max_usage_pct


def main() -> None:
    s = load_settings()
    remaining: list[str] | None = None
    for rnd in range(1, 5):
        print(f"\n=== first poll, round {rnd}: {'all handles' if remaining is None else f'{len(remaining)} remaining'} "
              f"(pause at 95%, page 1 only) ===", flush=True)
        res = run_poll(s, only_handles=remaining, **OVERRIDES)
        print(format_table(res), flush=True)
        if not res.remaining:
            print("\nfirst poll complete: every handle polled", flush=True)
            return
        remaining = res.remaining
        if res.rate_limited:
            wait = res.regain_minutes
            src = "estimated_time_to_regain_access"
            if wait is None:
                wait, src = FALLBACK_WAIT_MIN, f"no estimated_time_to_regain_access in header; fallback {FALLBACK_WAIT_MIN}"
            wait = max(float(wait), 1.0)
            print(f"\nrate-limited: waiting {wait:.0f} min ({src}), then finishing {len(remaining)} handles", flush=True)
            time.sleep(wait * 60 + 30)
        else:
            print(f"\npaused at the 95% threshold: waiting for usage < 50% before finishing {len(remaining)} handles",
                  flush=True)
            while (u := current_usage(s)) >= 50:
                print(f"  {time.strftime('%H:%M')} usage {u:.0f}%", flush=True)
                time.sleep(300)
    print(f"\nstill remaining after 4 rounds: {remaining}", flush=True)


if __name__ == "__main__":
    main()
