import re

import responses

from reeltracker.cli import build_parser
from reeltracker.doctor import run_doctor, token_refresh

GRAPH = "https://graph.facebook.com/v25.0"


def test_doctor_skip_live_passes_and_masks(settings, capsys):
    settings.env_file = settings.root / ".env"
    code = run_doctor(settings, skip_live=True)
    out = capsys.readouterr().out
    assert code == 0
    assert settings.access_token not in out and settings.app_secret not in out
    assert "…999" in out and "claude auth" in out


@responses.activate
def test_doctor_live_shows_expiry_dates(settings, capsys):
    settings.env_file = settings.root / ".env"
    responses.get(f"{GRAPH}/debug_token", json={"data": {"is_valid": True, "expires_at": 1798761600,
                                                         "data_access_expires_at": 1803945600,
                                                         "scopes": ["instagram_basic", "pages_show_list",
                                                                    "pages_read_engagement", "business_management",
                                                                    "instagram_manage_insights"]}},
                  headers={"X-App-Usage": '{"call_count":70}'})
    responses.get(f"{GRAPH}/me/accounts", json={"data": [{"instagram_business_account": {
        "id": settings.ig_user_id, "username": "ours"}}]})
    code = run_doctor(settings)
    out = capsys.readouterr().out
    assert code == 0
    assert re.search(r"token expiry\s+…999 expires 2027-01-01", out)
    assert re.search(r"data access expiry\s+2027-03-02", out)
    assert "skipped live lookups" in out  # usage 70% > 50%: no per-handle calls
    assert all("debug_token" in c.request.url or "me/accounts" in c.request.url for c in responses.calls)
    assert settings.access_token not in out


@responses.activate
def test_token_refresh_writes_env_without_printing(settings, capsys):
    env = settings.root / ".env"
    env.write_text("META_APP_ID=123\nMETA_ACCESS_TOKEN=EAAtesttokenSECRET999\n")
    settings.env_file = env
    responses.get(f"{GRAPH}/oauth/access_token", json={"access_token": "EAAnewLONGLIVEDtokenABC", "expires_in": 5e6})
    responses.get(f"{GRAPH}/debug_token", json={"data": {"is_valid": True, "expires_at": 1798761600, "scopes": []}})
    token_refresh(settings)
    out = capsys.readouterr().out
    assert "EAAnewLONGLIVEDtokenABC" not in out and "…ABC" in out
    assert "META_ACCESS_TOKEN=EAAnewLONGLIVEDtokenABC" in env.read_text()
    assert "EAAtesttokenSECRET999" in (settings.root / ".env.bak").read_text()


def test_cli_has_every_command():
    sub = build_parser()._subparsers._group_actions[0].choices
    assert set(sub) == {"init-db", "doctor", "poll", "classify", "metrics", "report", "digest", "token", "demo", "serve", "backfill"}
