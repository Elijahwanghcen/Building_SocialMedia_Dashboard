"""Instagram Graph API client (Business Discovery) plus a fixture-backed stand-in.

Both sources expose the same interface used by the poller:
    business_discovery(handle, after=None) -> GraphResponse
    calls (int), max_usage_pct (float), is_fixture (bool)
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

MEDIA_FIELDS = ["id", "caption", "media_type", "media_product_type", "permalink", "timestamp", "like_count",
                "comments_count", "view_count", "thumbnail_url", "media_url"]
_REDACT = re.compile(r"(access_token|client_secret|fb_exchange_token|input_token)=[^&\s\"']+")


def redact(text: str) -> str:
    """Strip tokens and secrets from URLs/messages before they are logged or raised."""
    return _REDACT.sub(r"\1=REDACTED", str(text))


RATE_LIMIT_CODES = (4, 17, 32, 613, 80002)


class GraphError(Exception):
    def __init__(self, message: str, code: int | None = None, subcode: int | None = None, status: int | None = None,
                 user_msg: str | None = None, regain_minutes: float | None = None):
        self.code, self.subcode, self.status = code, subcode, status
        self.regain_minutes = regain_minutes
        self.user_msg = redact(user_msg) if user_msg else None
        super().__init__(redact(message))

    @property
    def kind(self) -> str:
        """Map an error to a property status: not_found, not_business, rate_limited, app_blocked or error.

        app_blocked = the whole Meta app or token is refused (e.g. code 200 / subcode 5258005 "API access blocked",
        code 190 invalid token): nothing will work until someone fixes it in Meta, so polling stops at once.
        """
        text = f"{self} {self.user_msg or ''}".lower()
        if self.subcode == 5258005 or "api access blocked" in text or self.code == 190:
            return "app_blocked"
        if self.code in RATE_LIMIT_CODES or "rate limit" in text or "request limit" in text:
            return "rate_limited"
        if "business" in text or "professional" in text or "creator" in text:
            return "not_business"
        if self.code == 110 or self.subcode == 2207013 or "cannot be found" in text or "cannot find" in text:
            return "not_found"
        return "error"

    @property
    def reason(self) -> str:
        return self.user_msg or str(self)


def parse_usage(headers) -> float:
    """Highest percentage in X-App-Usage / X-Business-Use-Case-Usage (0-100)."""
    best = 0.0
    for name in ("X-App-Usage", "X-Business-Use-Case-Usage", "X-Ad-Account-Usage"):
        raw = headers.get(name) if headers else None
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        blocks = []
        if isinstance(data, dict) and any(isinstance(v, list) for v in data.values()):
            for v in data.values():
                blocks.extend(v if isinstance(v, list) else [])
        else:
            blocks.append(data)
        for b in blocks:
            if isinstance(b, dict):
                for k in ("call_count", "total_cputime", "total_time", "acc_id_util_pct"):
                    try:
                        best = max(best, float(b.get(k) or 0))
                    except (TypeError, ValueError):
                        pass
    return best


def parse_regain_minutes(headers) -> float | None:
    """Largest `estimated_time_to_regain_access` (minutes) in Meta's usage headers, if any."""
    best = None
    for name in ("X-Business-Use-Case-Usage", "X-App-Usage", "X-Ad-Account-Usage"):
        raw = headers.get(name) if headers else None
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        blocks = [b for v in data.values() if isinstance(v, list) for b in v] if isinstance(data, dict) else []
        if isinstance(data, dict):
            blocks.append(data)
        for b in blocks:
            if isinstance(b, dict) and b.get("estimated_time_to_regain_access") is not None:
                try:
                    v = float(b["estimated_time_to_regain_access"])
                except (TypeError, ValueError):
                    continue
                best = v if best is None else max(best, v)
    return best


@dataclass
class GraphResponse:
    account: dict
    media: list[dict]
    next_cursor: str | None
    usage_pct: float = 0.0
    raw: dict = field(default_factory=dict)


class GraphClient:
    is_fixture = False

    def __init__(self, settings, session: requests.Session | None = None, backoff_s: float = 1.0,
                 page_size: int = 25):
        self.s = settings
        self.session = session or requests.Session()
        self.backoff_s = backoff_s
        self.page_size = page_size
        self.base = f"https://graph.facebook.com/{settings.graph_version}"
        self.calls = 0
        self.max_usage_pct = 0.0
        self.product_type_ok = True

    # -- low level -------------------------------------------------------------------------------------------
    def _get(self, path: str, params: dict, auth: str | None = None) -> tuple[dict, dict]:
        params = {**params, "access_token": auth or self.s.access_token}
        url = f"{self.base}/{path.lstrip('/')}"
        last: Exception | None = None
        for attempt in range(3):
            try:
                self.calls += 1
                r = self.session.get(url, params=params, timeout=40)
            except requests.RequestException as e:
                last = GraphError(f"network error: {e}")
                time.sleep(self.backoff_s * 2**attempt)
                continue
            self.max_usage_pct = max(self.max_usage_pct, parse_usage(r.headers))
            if r.status_code >= 500:
                last = GraphError(f"HTTP {r.status_code} from Graph API", status=r.status_code)
                time.sleep(self.backoff_s * 2**attempt)
                continue
            try:
                data = r.json()
            except ValueError:
                data = {}
            if r.status_code >= 400 or "error" in data:
                err = data.get("error", {}) if isinstance(data, dict) else {}
                raise GraphError(err.get("message") or f"HTTP {r.status_code}", code=err.get("code"),
                                 subcode=err.get("error_subcode"), status=r.status_code,
                                 user_msg=err.get("error_user_msg"), regain_minutes=parse_regain_minutes(r.headers))
            return data, dict(r.headers)
        raise last or GraphError("request failed")

    # -- business discovery ----------------------------------------------------------------------------------
    def media_fields(self) -> str:
        fields = [f for f in MEDIA_FIELDS if self.product_type_ok or f != "media_product_type"]
        return ",".join(fields)

    def bd_fields(self, handle: str, after: str | None = None) -> str:
        media = f"media.after({after}).limit({self.page_size})" if after else f"media.limit({self.page_size})"
        return f"business_discovery.username({handle}){{username,name,followers_count,media_count,{media}{{{self.media_fields()}}}}}"

    def business_discovery(self, handle: str, after: str | None = None) -> GraphResponse:
        try:
            data, headers = self._get(self.s.ig_user_id, {"fields": self.bd_fields(handle, after)})
        except GraphError as e:
            # Some API versions reject media_product_type: retry once without it.
            if self.product_type_ok and "media_product_type" in str(e):
                self.product_type_ok = False
                data, headers = self._get(self.s.ig_user_id, {"fields": self.bd_fields(handle, after)})
            else:
                raise
        return to_response(data, parse_usage(headers))

    # -- token utilities -------------------------------------------------------------------------------------
    def debug_token(self, token: str | None = None) -> dict:
        data, _ = self._get("debug_token", {"input_token": token or self.s.access_token},
                            auth=f"{self.s.app_id}|{self.s.app_secret}")
        return data.get("data", {})

    def exchange_token(self) -> dict:
        data, _ = self._get("oauth/access_token", {
            "grant_type": "fb_exchange_token", "client_id": self.s.app_id,
            "client_secret": self.s.app_secret, "fb_exchange_token": self.s.access_token}, auth=self.s.access_token)
        return data

    def resolve_ig_user_id(self) -> tuple[str, str] | None:
        data, _ = self._get("me/accounts", {"fields": "instagram_business_account{id,username}"})
        for page in data.get("data", []):
            iba = page.get("instagram_business_account")
            if iba:
                return iba["id"], iba.get("username", "")
        return None


def to_response(data: dict, usage: float = 0.0) -> GraphResponse:
    bd = data.get("business_discovery", {})
    media = bd.get("media", {}) or {}
    items = media.get("data", []) or []
    paging = media.get("paging") or {}
    # Business Discovery returns paging.cursors.after without a `next` link; an empty page means we're done.
    cursor = (paging.get("cursors") or {}).get("after") if items else None
    account = {k: bd.get(k) for k in ("id", "username", "name", "followers_count", "media_count")}
    return GraphResponse(account=account, media=items, next_cursor=cursor, usage_pct=usage, raw=data)


class FixtureSource:
    """Serves Business Discovery responses from a folder of JSON files.

    `{handle}.json`            page 1 (status 200 body)
    `{handle}__{cursor}.json`  later pages
    `{handle}.error.json`      {"status": 400, "body": {"error": {...}}}
    `_headers.json`            optional {"{handle}": {"X-App-Usage": "..."}}
    """

    is_fixture = True

    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        self.calls = 0
        self.max_usage_pct = 0.0
        hdr = self.folder / "_headers.json"
        self.headers = json.loads(hdr.read_text()) if hdr.exists() else {}

    def business_discovery(self, handle: str, after: str | None = None) -> GraphResponse:
        self.calls += 1
        usage = parse_usage(self.headers.get(handle, {}))
        self.max_usage_pct = max(self.max_usage_pct, usage)
        err = self.folder / f"{handle}.error.json"
        if err.exists():
            body = json.loads(err.read_text())
            e = body["body"]["error"]
            raise GraphError(e.get("message", ""), code=e.get("code"), subcode=e.get("error_subcode"),
                             status=400, user_msg=e.get("error_user_msg"),
                             regain_minutes=parse_regain_minutes(body.get("headers") or {}))
        f = self.folder / (f"{handle}__{after}.json" if after else f"{handle}.json")
        if not f.exists():
            raise GraphError(f"Invalid user id ({handle})", code=110, subcode=2207013,
                             user_msg=f"The user with username: {handle} cannot be found.")
        return to_response(json.loads(f.read_text()), usage)
