"""SPEC 0a: check the Meta token and swap a short-lived one for a long-lived one.

Never prints a secret: tokens are shown masked (last 3 chars only).
Stdlib only so it can run before the venv exists.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENV = Path(__file__).resolve().parents[2] / ".env"
REQUIRED = {
    "instagram_basic",
    "pages_show_list",
    "pages_read_engagement",
    "business_management",
    "instagram_manage_insights",
}


def read_env() -> dict[str, str]:
    out = {}
    for line in ENV.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def set_env(key: str, value: str) -> None:
    lines = ENV.read_text().splitlines()
    done = False
    for i, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[i] = f"{key}={value}"
            done = True
    if not done:
        lines.append(f"{key}={value}")
    ENV.write_text("\n".join(lines) + "\n")


def mask(s: str) -> str:
    return "…" + s[-3:] if s else "(empty)"


def get(url: str, params: dict) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(full, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf8", "ignore")
        try:
            return json.loads(body)
        except ValueError:
            return {"error": {"message": f"HTTP {e.code}"}}


def ts(v) -> str:
    if not v:
        return "never"
    return datetime.fromtimestamp(int(v), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def debug(env: dict, token: str) -> dict:
    ver = env.get("GRAPH_API_VERSION") or "v25.0"
    app = f"{env['META_APP_ID']}|{env['META_APP_SECRET']}"
    res = get(f"https://graph.facebook.com/{ver}/debug_token", {"input_token": token, "access_token": app})
    if "error" in res:
        print("debug_token error:", res["error"].get("message"))
        sys.exit(2)
    return res["data"]


def main() -> None:
    env = read_env()
    token = env.get("META_ACCESS_TOKEN", "")
    if not token or not env.get("META_APP_SECRET"):
        print("ACTION NEEDED: put META_ACCESS_TOKEN and META_APP_SECRET in .env")
        sys.exit(2)
    d = debug(env, token)
    scopes = set(d.get("scopes", []))
    print(f"token {mask(token)} valid={d.get('is_valid')} type={d.get('type')} app_id={d.get('app_id')}")
    print(f"  scopes: {', '.join(sorted(scopes))}")
    print(f"  expires_at: {ts(d.get('expires_at'))}")
    print(f"  data_access_expires_at: {ts(d.get('data_access_expires_at'))}")
    missing = REQUIRED - scopes
    if not d.get("is_valid") or missing:
        print(
            "ACTION NEEDED: token invalid or missing scopes "
            f"({', '.join(sorted(missing)) or 'expired'}). Graph API Explorer → select app Reel Tracker → "
            "add the 5 permissions → Generate Access Token → paste into .env as META_ACCESS_TOKEN."
        )
        sys.exit(2)
    exp = int(d.get("expires_at") or 0)
    hours_left = (exp - datetime.now(timezone.utc).timestamp()) / 3600 if exp else 1e9
    if exp and hours_left < 24 * 7:
        print(f"  short-lived ({hours_left:.1f}h left) → exchanging for long-lived token")
        ver = env.get("GRAPH_API_VERSION") or "v25.0"
        res = get(
            f"https://graph.facebook.com/{ver}/oauth/access_token",
            {
                "grant_type": "fb_exchange_token",
                "client_id": env["META_APP_ID"],
                "client_secret": env["META_APP_SECRET"],
                "fb_exchange_token": token,
            },
        )
        if "access_token" not in res:
            print("exchange failed:", res.get("error", {}).get("message"))
            sys.exit(2)
        new = res["access_token"]
        if ENV.with_suffix(".bak").exists() is False:
            ENV.with_name(".env.bak").write_text(ENV.read_text())
        set_env("META_ACCESS_TOKEN", new)
        d2 = debug(env, new)
        print(f"new token {mask(new)} valid={d2.get('is_valid')}")
        print(f"  expires_at: {ts(d2.get('expires_at'))}")
        print(f"  data_access_expires_at: {ts(d2.get('data_access_expires_at'))}")
    else:
        print("  token is already long-lived; no exchange needed")


if __name__ == "__main__":
    main()
