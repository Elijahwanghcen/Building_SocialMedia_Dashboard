"""`doctor` (one PASS/WARN/FAIL line per check) and the `token info|refresh` commands."""
from __future__ import annotations

import importlib
import shutil
import sys
from datetime import UTC, datetime

from reeltracker.config import REQUIRED_SCOPES, load_comp_config, mask, update_env_value
from reeltracker.graph import GraphClient, GraphError

TOKEN_WARN_DAYS = 10
DATA_ACCESS_WARN_DAYS = 14
HANDLE_CHECK_MAX_USAGE = 50.0


class Report:
    def __init__(self):
        self.fails = 0
        self.warns = 0

    def line(self, level: str, name: str, detail: str = "") -> None:
        if level == "FAIL":
            self.fails += 1
        elif level == "WARN":
            self.warns += 1
        print(f"{level:<5} {name:<26} {detail}", flush=True)


def _date(ts) -> datetime | None:
    return datetime.fromtimestamp(int(ts), UTC) if ts else None


def _days_left(dt: datetime | None) -> float | None:
    return (dt - datetime.now(UTC)).total_seconds() / 86400 if dt else None


def check_token(rep: Report, client: GraphClient, settings) -> dict | None:
    try:
        d = client.debug_token()
    except GraphError as e:
        rep.line("FAIL", "token", f"debug_token failed: {e}")
        return None
    tok = mask(settings.access_token)
    if not d.get("is_valid"):
        rep.line("FAIL", "token", f"{tok} is not valid. ACTION NEEDED: Graph API Explorer → Generate Access Token → "
                 "paste into .env, then run `reeltracker token refresh`")
        return d
    exp = _date(d.get("expires_at"))
    left = _days_left(exp)
    if exp is None:
        rep.line("PASS", "token expiry", f"{tok} never expires")
    else:
        lvl = "WARN" if left < TOKEN_WARN_DAYS else "PASS"
        hint = " (run `reeltracker token refresh`)" if lvl == "WARN" else ""
        rep.line(lvl, "token expiry", f"{tok} expires {exp:%Y-%m-%d %H:%M} UTC ({left:.0f} days){hint}")
    da = _date(d.get("data_access_expires_at"))
    dleft = _days_left(da)
    if da:
        lvl = "WARN" if dleft < DATA_ACCESS_WARN_DAYS else "PASS"
        hint = (" ACTION NEEDED soon: Graph API Explorer → Generate Access Token, paste into .env" if lvl == "WARN" else "")
        rep.line(lvl, "data access expiry", f"{da:%Y-%m-%d %H:%M} UTC ({dleft:.0f} days){hint}")
    else:
        rep.line("WARN", "data access expiry", "not reported by Meta")
    scopes = set(d.get("scopes") or [])
    missing = [s for s in REQUIRED_SCOPES if s not in scopes]
    if missing:
        rep.line("FAIL", "token scopes", f"missing {', '.join(missing)}. ACTION NEEDED: add them in Graph API Explorer "
                 "and generate a new token")
    else:
        rep.line("PASS", "token scopes", ", ".join(REQUIRED_SCOPES))
    return d


def run_doctor(settings, write_ig_id: bool = False, skip_live: bool = False) -> int:
    rep = Report()
    v = sys.version_info
    rep.line("PASS" if v >= (3, 11) else "FAIL", "python", f"{v.major}.{v.minor}.{v.micro}")
    missing = []
    for mod in ["requests", "dotenv", "yaml", "jsonschema", "streamlit", "pandas", "plotly", "openpyxl"]:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    rep.line("FAIL" if missing else "PASS", "python packages",
             f"missing: {', '.join(missing)} (pip install -e .)" if missing else "all installed")
    ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
    rep.line("PASS" if ff and fp else "WARN", "ffmpeg",
             ff if ff and fp else "not found: reels will be classified from thumbnails only")

    try:
        from reeltracker.db import open_db

        conn = open_db(settings)
        n_reels, n_feed = conn.execute("SELECT SUM(is_reel=1), SUM(is_reel=0) FROM posts").fetchone()
        rep.line("PASS", "database", f"{settings.db_path} ({n_reels or 0} reels, {n_feed or 0} feed posts tracked)")
    except Exception as e:  # noqa: BLE001
        conn = None
        rep.line("FAIL", "database", str(e))

    comp = load_comp_config(settings.properties_path)
    paused = [p for p in comp["properties"] if p["handle"] and p.get("paused")]
    with_handle = [p for p in comp["properties"] if p["handle"] and not p.get("paused")]
    rep.line("PASS" if with_handle else "FAIL", "properties.yaml",
             f"{len(with_handle)} tracked, {len(paused)} paused (no reels), "
             f"{len(comp['properties']) - len(with_handle) - len(paused)} without a handle")

    for key, val in [("META_APP_ID", settings.app_id), ("META_APP_SECRET", settings.app_secret),
                     ("META_ACCESS_TOKEN", settings.access_token), ("IG_USER_ID", settings.ig_user_id)]:
        if val:
            shown = val if key in ("META_APP_ID", "IG_USER_ID") else mask(val)
            rep.line("PASS", f".env {key}", shown)
        else:
            rep.line("WARN" if key == "IG_USER_ID" else "FAIL", f".env {key}", "missing")
    rep.line("PASS", ".env VIEWS_AVAILABLE", f"{str(settings.views_available).lower()} (main metric: 24h "
             f"{settings.metric_label.lower()})")

    from reeltracker.ai import claude_cli

    info = claude_cli.check(settings)
    if not info["version"]:
        rep.line("FAIL", "claude CLI", info.get("error") or "not found")
    else:
        rep.line("PASS", "claude CLI", info["version"])
        if info["auth_method"] == "claude.ai" and info["logged_in"]:
            rep.line("PASS", "claude auth", "claude.ai subscription login")
        elif info["logged_in"]:
            rep.line("WARN", "claude auth", f"auth method is {info['auth_method']} (expected claude.ai subscription)")
        else:
            rep.line("FAIL", "claude auth", "not logged in. ACTION NEEDED: run `claude auth login`")

    if skip_live:
        rep.line("WARN", "live checks", "skipped (--skip-live)")
    elif settings.access_token and settings.app_secret:
        client = GraphClient(settings, backoff_s=0.5)
        check_token(rep, client, settings)
        try:
            found = client.resolve_ig_user_id()
        except GraphError as e:
            found = None
            rep.line("WARN", "IG user ID", f"could not resolve via /me/accounts: {e}")
        if found:
            ig_id, username = found
            if write_ig_id and ig_id != settings.ig_user_id:
                update_env_value(settings.env_file, "IG_USER_ID", ig_id)
                settings.ig_user_id = ig_id
                rep.line("PASS", "IG user ID", f"{ig_id} (@{username}) written to .env")
            elif ig_id == settings.ig_user_id:
                rep.line("PASS", "IG user ID", f"{ig_id} (@{username}) matches .env")
            else:
                rep.line("WARN", "IG user ID", f"/me/accounts gives {ig_id} (@{username}) but .env has "
                         f"{settings.ig_user_id or 'nothing'}; run `doctor --write-ig-id`")
        _check_handles(rep, client, settings, with_handle, conn)
    if conn is not None:
        conn.close()
    print(f"\ndoctor: {rep.fails} FAIL, {rep.warns} WARN")
    return 1 if rep.fails else 0


def _check_handles(rep: Report, client: GraphClient, settings, props: list[dict], conn) -> None:
    usage = client.max_usage_pct
    if usage > HANDLE_CHECK_MAX_USAGE:
        rep.line("WARN", "handles (live)", f"skipped live lookups: Meta app usage is {usage:.0f}%; showing each "
                 "handle's status from the last poll instead")
        for p in props:
            row = conn.execute("SELECT status, status_detail FROM properties WHERE handle=?", (p["handle"],)).fetchone() \
                if conn else None
            status = row["status"] if row and row["status"] else "not polled yet"
            lvl = "PASS" if status == "ok" else "WARN"
            rep.line(lvl, f"@{p['handle']}"[:26], f"{status}{': ' + row['status_detail'] if row and row['status_detail'] else ''}")
        return
    for p in props:
        if client.max_usage_pct > 80:
            rep.line("WARN", f"@{p['handle']}"[:26], "skipped: Meta app usage above 80%")
            continue
        try:
            res = client.business_discovery(p["handle"])
            reels = sum(1 for m in res.media if m.get("media_product_type") == "REELS")
            rep.line("PASS", f"@{p['handle']}"[:26], f"{res.account.get('followers_count') or 0:,} followers, "
                     f"{reels} reels in last {len(res.media)} posts")
        except GraphError as e:
            rep.line("WARN", f"@{p['handle']}"[:26], f"{e.kind}: {e.reason}")


def token_info(settings) -> int:
    rep = Report()
    if not settings.access_token:
        print("ACTION NEEDED: META_ACCESS_TOKEN is missing from .env")
        return 1
    d = check_token(rep, GraphClient(settings), settings)
    if d:
        print(f"type={d.get('type')} app_id={d.get('app_id')} valid={d.get('is_valid')}")
    return 1 if rep.fails else 0


def token_refresh(settings) -> int:
    """Exchange the current token for a fresh long-lived one and write it to .env (keeps .env.bak)."""
    if not settings.access_token or not settings.app_secret:
        print("ACTION NEEDED: META_ACCESS_TOKEN and META_APP_SECRET must be in .env")
        return 1
    client = GraphClient(settings)
    try:
        res = client.exchange_token()
    except GraphError as e:
        print(f"token exchange failed: {e}\nACTION NEEDED: Graph API Explorer → Generate Access Token → paste into .env")
        return 1
    new = res.get("access_token")
    if not new:
        print("token exchange returned no token")
        return 1
    env = settings.env_file
    env.with_name(".env.bak").write_text(env.read_text())
    update_env_value(env, "META_ACCESS_TOKEN", new)
    settings.access_token = new
    print(f"new long-lived token {mask(new)} written to .env (previous file saved as .env.bak)")
    return token_info(settings)
