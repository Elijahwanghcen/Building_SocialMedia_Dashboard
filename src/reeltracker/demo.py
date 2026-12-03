"""`demo`: the whole pipeline on bundled fixtures with a fake Claude: no credentials, no network."""
from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path

from reeltracker.ai.classify import classify_pending
from reeltracker.ai.claude_cli import CliResult
from reeltracker.config import Settings, load_comp_config
from reeltracker.db import connect, migrate, sync_properties
from reeltracker.graph import FixtureSource
from reeltracker.media import mark_no_media
from reeltracker.metrics import print_leaderboard, recompute
from reeltracker.poller import format_table, poll_once
from reeltracker.report import print_reels, write_reports

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "graph"
POLL_TIMES = [datetime(2026, 11, 30, 12, tzinfo=UTC), datetime(2026, 12, 1, 10, tzinfo=UTC),
              datetime(2026, 12, 1, 14, tzinfo=UTC)]
DEMO_YAML = """properties:
  - {handle: alphaapts, name: Alpha Apartments, group: Comps}
  - {handle: betaliving, name: Beta Living, group: Ours}
  - {handle: personalacct, name: Personal Account}
categories: [unit_tour, amenity_showcase, resident_event, leasing_special, move_in_or_move_out, giveaway_or_contest, other]
"""


def fake_runner(prompt, *, schema=None, stdin_text="", **kw) -> CliResult:
    """Canned classifications keyed off the caption."""
    text = (stdin_text or "").lower()
    if "giveaway" in text:
        out = {"category": "giveaway_or_contest", "summary": "Giveaway asking followers to tag friends to win AirPods.",
               "hook_style": "text_overlay", "has_people": True, "promo_offer": None}
    elif "move-in" in text:
        out = {"category": "move_in_or_move_out", "summary": "POV clip of move-in day carts and boxes in the lobby.",
               "hook_style": "pov", "has_people": True, "promo_offer": "6 weeks free on select 4x4s"}
    else:
        out = {"category": "amenity_showcase", "summary": "Tour of the rooftop pool and study rooms at sunset.",
               "hook_style": "walkthrough", "has_people": False, "promo_offer": None}
    out.update({"secondary_category": None, "on_screen_text": None, "features": ["rooftop pool"], "confidence": 0.85})
    return CliResult("", out, "demo", 0.0, 1)


def run_demo(out_dir: Path | None = None) -> int:
    tmp = Path(tempfile.mkdtemp(prefix="reeltracker-demo-"))
    (tmp / "config").mkdir()
    (tmp / "config" / "properties.yaml").write_text(DEMO_YAML)
    settings = Settings(root=tmp, db_path=tmp / "data" / "demo.db")
    comp = load_comp_config(settings.properties_path)
    conn = connect(settings.db_path)
    migrate(conn)
    sync_properties(conn, comp["properties"])
    print(f"demo database: {settings.db_path}")
    for i, t in enumerate(POLL_TIMES, 1):
        res = poll_once(conn, FixtureSource(FIXTURE_DIR / f"poll_{i}"), comp, now=t, mode="fixtures",
                        media_fn=mark_no_media)
        print(f"\n== fixture poll {i} at {t:%Y-%m-%d %H:%M} UTC ==")
        print(format_table(res))
    recompute(conn, now=POLL_TIMES[-1])
    counts = classify_pending(conn, settings, runner=fake_runner)
    print(f"\nclassified with faked Claude CLI: {counts}")
    paths = write_reports(conn, settings, out_dir or tmp / "reports")
    print("\nLeaderboard:")
    print_leaderboard(conn, settings)
    print_reels(conn, settings)
    for k, p in paths.items():
        print(f"wrote {k}: {p}")
    conn.close()
    return 0
