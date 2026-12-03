"""SPEC 0b: do competitors' reels return view_count through Business Discovery?

Prints: handle | items | REELS items | REELS with view_count, then the decision.
Writes VIEWS_AVAILABLE to .env. Never prints the token.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from token_0a import read_env, set_env  # noqa: E402

HANDLES = sys.argv[1:] or ["21pearlst", "skyloftatx", "livemoontower", "thestandardaustin", "villasonrio", "torreatx", "callawayatx", "21.rio"]
FIELDS = "id,timestamp,media_type,media_product_type,permalink,view_count,like_count,comments_count"


def redact(s: str) -> str:
    return re.sub(r"access_token=[^&\s\"']+", "access_token=REDACTED", s)


def bd(env: dict, handle: str) -> dict:
    ver = env.get("GRAPH_API_VERSION") or "v25.0"
    params = {
        "fields": f"business_discovery.username({handle}){{followers_count,media_count,media.limit(25){{{FIELDS}}}}}",
        "access_token": env["META_ACCESS_TOKEN"],
    }
    url = f"https://graph.facebook.com/{ver}/{env['IG_USER_ID']}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=40) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf8", "ignore"))
        except ValueError:
            return {"error": {"message": f"HTTP {e.code}"}}


def main() -> None:
    env = read_env()
    rows = []
    for h in HANDLES:
        res = bd(env, h)
        if "error" in res:
            rows.append((h, "-", "-", "-", redact(res["error"].get("message", ""))[:90]))
            continue
        media = res["business_discovery"].get("media", {}).get("data", [])
        reels = [m for m in media if m.get("media_product_type") == "REELS"]
        with_vc = [m for m in reels if m.get("view_count") is not None]
        rows.append((h, len(media), len(reels), len(with_vc), ""))
    print(f"{'handle':<22}{'items':>6}{'reels':>7}{'reels w/ view_count':>21}  note")
    for r in rows:
        print(f"{r[0]:<22}{str(r[1]):>6}{str(r[2]):>7}{str(r[3]):>21}  {r[4]}")
    total_reels = sum(r[2] for r in rows if isinstance(r[2], int))
    total_vc = sum(r[3] for r in rows if isinstance(r[3], int))
    avail = total_reels > 0 and total_vc > 0
    print(f"\nTOTAL reels={total_reels} with view_count={total_vc}")
    print(f"DECISION: VIEWS_AVAILABLE={'true' if avail else 'false'}")
    if total_reels:
        set_env("VIEWS_AVAILABLE", "true" if avail else "false")


if __name__ == "__main__":
    main()
