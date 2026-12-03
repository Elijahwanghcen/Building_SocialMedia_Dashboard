"""Command line: `python -m reeltracker <command>` (also installed as `reeltracker`)."""
from __future__ import annotations

import argparse
import sys

from reeltracker.config import load_settings


def _settings():
    return load_settings()


def cmd_init_db(args) -> int:
    from reeltracker.config import load_comp_config
    from reeltracker.db import connect, migrate, sync_properties

    s = _settings()
    conn = connect(s.db_path)
    applied = migrate(conn)
    res = sync_properties(conn, load_comp_config(s.properties_path)["properties"])
    print(f"database: {s.db_path}")
    print(f"migrations applied: {applied or 'none (up to date)'}")
    print(f"properties: {res['active']} active with a handle ({res['added']} new)")
    return 0


def cmd_doctor(args) -> int:
    from reeltracker.doctor import run_doctor

    return run_doctor(_settings(), write_ig_id=args.write_ig_id, skip_live=args.skip_live)


def cmd_poll(args) -> int:
    from reeltracker.poller import poll_loop, run_poll_cli

    s = _settings()
    if args.loop:
        return poll_loop(s, interval_minutes=args.interval)
    return run_poll_cli(s, fixtures=args.fixtures)


def cmd_backfill(args) -> int:
    from reeltracker.backfill import summary
    from reeltracker.poller import run_backfill

    s = _settings()
    res = run_backfill(s, stop_pct=args.stop_at, max_calls=args.max_calls)
    print(summary(res))
    return 0


def cmd_classify(args) -> int:
    from reeltracker.ai.classify import run_classify_cli

    return run_classify_cli(_settings(), pending=args.pending, limit=args.limit, model=args.model, post=args.post)


def cmd_metrics(args) -> int:
    from reeltracker.db import open_db
    from reeltracker.metrics import print_leaderboard, recompute

    s = _settings()
    conn = open_db(s)
    n = recompute(conn, settings=s)
    print(f"recomputed metrics for {n} reels")
    print_leaderboard(conn, s)
    return 0


def cmd_report(args) -> int:
    from reeltracker.report import run_report

    return run_report(_settings(), out=args.out)


def cmd_digest(args) -> int:
    from reeltracker.ai.digest import run_digest_cli

    return run_digest_cli(_settings(), days=args.days)


def cmd_token(args) -> int:
    from reeltracker.doctor import token_info, token_refresh

    s = _settings()
    return token_refresh(s) if args.action == "refresh" else token_info(s)


def cmd_demo(args) -> int:
    from reeltracker.demo import run_demo

    return run_demo()


def cmd_serve(args) -> int:
    from reeltracker.serve import run_serve

    return run_serve(_settings(), interval=args.interval, port=args.port, open_browser=not args.no_browser)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reeltracker", description="Track competitor Instagram Reels.")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create/migrate the database and sync properties from YAML").set_defaults(func=cmd_init_db)

    d = sub.add_parser("doctor", help="Check dependencies, credentials and every handle")
    d.add_argument("--write-ig-id", action="store_true", help="Resolve IG_USER_ID and save it to .env")
    d.add_argument("--skip-live", action="store_true", help="Skip network checks")
    d.set_defaults(func=cmd_doctor)

    po = sub.add_parser("poll", help="Poll competitor accounts")
    g = po.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true", help="Run one poll")
    g.add_argument("--loop", action="store_true", help="Poll repeatedly in the foreground")
    po.add_argument("--interval", type=int, default=60, help="Minutes between polls with --loop")
    po.add_argument("--fixtures", help="Read Graph API responses from this fixtures folder instead of the network")
    po.set_defaults(func=cmd_poll)

    b = sub.add_parser("backfill", help="Fetch older pages (recent reels first, then ~90 days of history)")
    b.add_argument("--stop-at", type=float, default=80.0, help="Stop when Meta usage reaches this percent")
    b.add_argument("--max-calls", type=int, default=0, help="Most API calls in this pass (0 = no limit)")
    b.set_defaults(func=cmd_backfill)

    c = sub.add_parser("classify", help="Classify reels through the claude CLI")
    cg = c.add_mutually_exclusive_group(required=True)
    cg.add_argument("--pending", action="store_true", help="Classify new and failed reels")
    cg.add_argument("--post", help="Re-run one reel by ig_media_id")
    c.add_argument("--limit", type=int, default=None)
    c.add_argument("--model", default=None)
    c.set_defaults(func=cmd_classify)

    sub.add_parser("metrics", help="Recompute metrics and print the leaderboard").set_defaults(func=cmd_metrics)

    r = sub.add_parser("report", help="Write CSVs and print the leaderboard and recent reels")
    r.add_argument("--out", default=None, help="Output folder (default reports/)")
    r.set_defaults(func=cmd_report)

    dg = sub.add_parser("digest", help="Write an AI digest of recent comp activity")
    dg.add_argument("--days", type=int, default=7)
    dg.set_defaults(func=cmd_digest)

    t = sub.add_parser("token", help="Show or refresh the Meta access token")
    t.add_argument("action", choices=["info", "refresh"])
    t.set_defaults(func=cmd_token)

    sub.add_parser("demo", help="Run the whole pipeline on fixtures (no credentials needed)").set_defaults(func=cmd_demo)

    sv = sub.add_parser("serve", help="Poll hourly, classify, and serve the dashboard")
    sv.add_argument("--interval", type=int, default=60, help="Minutes between polls")
    sv.add_argument("--port", type=int, default=8501)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("stopped")
        return 130


if __name__ == "__main__":
    sys.exit(main())
