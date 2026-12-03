"""SPEC 12 item 1: URL/fields, pagination, field fallback, token redaction (+ usage headers)."""
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from reeltracker.graph import FixtureSource, GraphClient, GraphError, parse_usage, redact
from tests.conftest import FIXTURES

BASE = "https://graph.facebook.com/v25.0/17840000000000000"


def page(fname):
    return json.loads((FIXTURES / "graph" / "poll_1" / fname).read_text())


@responses.activate
def test_business_discovery_builds_url_and_fields(settings):
    responses.get(BASE, json=page("alphaapts.json"), headers={"X-App-Usage": '{"call_count":7}'})
    res = GraphClient(settings, backoff_s=0).business_discovery("alphaapts")
    q = parse_qs(urlsplit(responses.calls[0].request.url).query)
    fields = q["fields"][0]
    assert fields.startswith("business_discovery.username(alphaapts){")
    assert "media.limit(25){" in fields
    for f in ["id", "caption", "media_type", "media_product_type", "permalink", "timestamp", "like_count",
              "comments_count", "view_count", "thumbnail_url", "media_url"]:
        assert f in fields
    assert q["access_token"] == [settings.access_token]
    assert res.account["followers_count"] == 5200
    assert res.next_cursor == "QVFIUkFMUEhBMg"
    assert res.usage_pct == 7


@responses.activate
def test_pagination_uses_after_cursor(settings):
    responses.get(BASE, json=page("alphaapts__QVFIUkFMUEhBMg.json"))
    res = GraphClient(settings, backoff_s=0).business_discovery("alphaapts", after="QVFIUkFMUEhBMg")
    fields = parse_qs(urlsplit(responses.calls[0].request.url).query)["fields"][0]
    assert "media.after(QVFIUkFMUEhBMg).limit(25){" in fields
    assert res.next_cursor is None and len(res.media) == 2


@responses.activate
def test_falls_back_when_media_product_type_rejected(settings):
    responses.get(BASE, status=400, json={"error": {"message": "(#100) Tried accessing nonexisting field (media_product_type)",
                                                    "code": 100}})
    responses.get(BASE, json=page("betaliving.json"))
    client = GraphClient(settings, backoff_s=0)
    res = client.business_discovery("betaliving")
    assert len(responses.calls) == 2
    assert "media_product_type" not in parse_qs(urlsplit(responses.calls[1].request.url).query)["fields"][0]
    assert client.product_type_ok is False and res.media


@responses.activate
def test_errors_are_redacted_and_classified(settings):
    responses.get(BASE, status=400, json={"error": {
        "message": f"bad call https://x?access_token={settings.access_token}&a=1", "code": 110,
        "error_subcode": 2207013, "error_user_msg": "The user with username: nope cannot be found."}})
    with pytest.raises(GraphError) as ei:
        GraphClient(settings, backoff_s=0).business_discovery("nope")
    assert settings.access_token not in str(ei.value)
    assert "access_token=REDACTED" in str(ei.value)
    assert ei.value.kind == "not_found"
    assert redact(f"u?access_token={settings.access_token}") == "u?access_token=REDACTED"


@responses.activate
def test_retries_5xx_then_succeeds(settings):
    responses.get(BASE, status=503)
    responses.get(BASE, json=page("betaliving.json"))
    client = GraphClient(settings, backoff_s=0)
    assert client.business_discovery("betaliving").media
    assert client.calls == 2


def test_usage_headers_parsed():
    assert parse_usage({"X-App-Usage": '{"call_count":68,"total_cputime":0,"total_time":31}'}) == 68
    buc = {"X-Business-Use-Case-Usage": '{"1":[{"type":"instagram","call_count":85,"total_time":3}]}'}
    assert parse_usage(buc) == 85


def test_fixture_source_not_business_error():
    src = FixtureSource(FIXTURES / "graph" / "poll_1")
    with pytest.raises(GraphError) as ei:
        src.business_discovery("personalacct")
    assert ei.value.kind == "not_business"


def test_real_response_fixture_parses():
    """Sanitized real Business Discovery response (tokens and signed-URL query strings stripped)."""
    from reeltracker.graph import to_response
    from reeltracker.poller import is_reel

    data = json.loads((FIXTURES / "graph" / "real" / "livemoontower.json").read_text())
    res = to_response(data)
    assert res.account["username"] == "livemoontower" and res.account["followers_count"]
    assert res.next_cursor
    reels = [m for m in res.media if is_reel(m)]
    assert len(reels) == 14 and all(m.get("view_count") is not None for m in reels)
    assert any(not m.get("media_url") for m in reels)  # downloads off for some reels: thumbnail fallback needed
    text = json.dumps(data)
    assert "access_token" not in text and not re.search(r"https?://[^\s\"]*\?", text)
