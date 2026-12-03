"""SPEC 0c: find Instagram handles for properties with `handle: null`.

1. Open the property's website with Playwright and collect instagram.com/<user> links.
2. Add a few guesses derived from the website domain and building name.
3. Confirm each candidate with a Business Discovery call: the account's website must
   point at the property's domain, or its name/bio must mention the building.
4. Write confirmed handles back into config/properties.yaml (handle_source:
   found_by_claude); leave the rest null with a notes: reason.

Never visits instagram.com. Never prints the token.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from token_0a import read_env  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
YAML_PATH = ROOT / "config" / "properties.yaml"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
NOT_USERS = {"p", "reel", "reels", "explore", "accounts", "share", "sharer", "developer", "stories", "tv", "about", "legal"}
GENERIC = {"yugo.global", "yugo.unitedstates", "westsidegrouptx", "uptownrealtyaustin", "missionrockres"}
STOP = {"the", "at", "on", "apartments", "apartment", "austin", "atx", "condos", "house", "houses", "&", "and", "of", "west", "campus"}


def redact(s: str) -> str:
    return re.sub(r"access_token=[^&\s\"']+", "access_token=REDACTED", s)


def lookup(env: dict, handle: str) -> dict:
    ver = env.get("GRAPH_API_VERSION") or "v25.0"
    params = {
        "fields": f"business_discovery.username({handle}){{username,name,biography,website,followers_count,media_count}}",
        "access_token": env["META_ACCESS_TOKEN"],
    }
    url = f"https://graph.facebook.com/{ver}/{env['IG_USER_ID']}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=40) as r:
            return json.load(r).get("business_discovery", {})
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf8", "ignore")).get("error", {}).get("message", "")
        except ValueError:
            msg = f"HTTP {e.code}"
        return {"_error": redact(msg)}


def domain_stem(site: str) -> str:
    host = urllib.parse.urlsplit(site if "//" in site else "https://" + site).hostname or ""
    host = re.sub(r"^(www|entrata)\.", "", host)
    return host.split(".")[0]


def site_candidates(page, site: str) -> tuple[list[str], str]:
    url = site if "//" in site else "https://" + site
    found: list[str] = []
    note = ""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(4000)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1500)
        html = page.content()
        for m in re.finditer(r"instagram\.com/([A-Za-z0-9_.]+)", html, re.I):
            u = m.group(1).rstrip(".").lower()
            if u not in NOT_USERS and len(u) > 1 and u not in found:
                found.append(u)
    except Exception as e:  # noqa: BLE001 - any site failure is just "no candidates"
        note = f"site error: {str(e).splitlines()[0][:60]}"
    return found, note


def guesses(name: str, site: str) -> list[str]:
    stem = domain_stem(site)
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in STOP]
    base = "".join(words)
    out = [stem, stem + "atx", stem + "austin", "live" + stem, base, base + "atx", base + "austin"]
    return [g for i, g in enumerate(out) if g and g not in out[:i]]


def matches(acct: dict, name: str, site: str) -> str | None:
    stem = domain_stem(site)
    web = (acct.get("website") or "").lower()
    if stem and stem in web.replace("www.", ""):
        return f"IG profile website = {acct.get('website')}"
    text = f"{acct.get('name', '')} {acct.get('biography', '')}".lower()
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in STOP and len(w) > 1]
    squashed = re.sub(r"[^a-z0-9]", "", text)
    if words and all(w in squashed for w in words):
        # One distinctive word ("Kingston", "Eastwood") matches unrelated accounts, so a
        # single-word name also needs a local signal in the profile.
        if len(words) > 1 or re.search(r"\b(austin|atx|texas|ut)\b", text):
            return f"IG name/bio mentions '{name}' (name: {acct.get('name')})"
    return None


def write_back(results: dict[str, dict]) -> None:
    lines = YAML_PATH.read_text().splitlines()
    for i, line in enumerate(lines):
        m = re.match(r'(\s*- \{)handle: null, name: "([^"]+)"(.*)\}\s*$', line)
        if not m or m.group(2) not in results:
            continue
        r = results[m.group(2)]
        rest = re.sub(r', notes: "[^"]*"', "", m.group(3))
        if r["handle"]:
            lines[i] = f'{m.group(1)}handle: "{r["handle"]}", name: "{m.group(2)}"{rest}, handle_source: found_by_claude, notes: "{r["how"]}"}}'
        else:
            lines[i] = f'{m.group(1)}handle: null, name: "{m.group(2)}"{rest}, notes: "{r["why"]}"}}'
    YAML_PATH.write_text("\n".join(lines) + "\n")


def main() -> None:
    env = read_env()
    props = yaml.safe_load(YAML_PATH.read_text())["properties"]
    todo = [p for p in props if not p.get("handle")]
    results: dict[str, dict] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1366, "height": 900})
        for p in todo:
            name, site = p["name"], p.get("website") or ""
            page = ctx.new_page()
            from_site, note = site_candidates(page, site) if site else ([], "no website")
            page.close()
            tried = []
            hit = None
            for cand in [c for c in from_site if c not in GENERIC] + guesses(name, site):
                if cand in tried:
                    continue
                tried.append(cand)
                acct = lookup(env, cand)
                if "_error" in acct:
                    continue
                how = matches(acct, name, site)
                if how:
                    src = "linked from property website" if cand in from_site else "guessed from domain"
                    hit = (acct.get("username", cand).lower(), f"{src}; confirmed via Business Discovery: {how}")
                    break
            if hit:
                results[name] = {"handle": hit[0], "how": hit[1].replace('"', "'")}
            else:
                why = note or ("site links only to company accounts" if any(c in GENERIC for c in from_site) else "no Instagram link on site")
                why += f"; {len(tried)} candidate(s) failed Business Discovery match"
                results[name] = {"handle": None, "why": why.replace('"', "'")}
        browser.close()
    write_back(results)
    print(f"{'property':<60} {'result':<9} {'handle':<24} how / why")
    for name, r in results.items():
        print(f"{name[:60]:<60} {'FOUND' if r['handle'] else 'MISSING':<9} {r['handle'] or '-':<24} {r.get('how') or r.get('why')}")


if __name__ == "__main__":
    main()
