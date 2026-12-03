"""Shared helpers for the Streamlit dashboard: data loading, sidebar filters, formatting, status bar."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from reeltracker.config import load_settings
from reeltracker.db import connect, migrate, parse_ts
from reeltracker.metrics import fmt_num

# Okabe-Ito: colorblind-safe
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
OURS_BG = "#FFF4D6"
QUALITY_MARK = {"interpolated": "", "nearest": "≈", "unavailable": "", "first_seen_late": ""}
CATEGORY_LABELS = {
    "unit_tour": "Unit tour", "amenity_showcase": "Amenity showcase", "resident_event": "Resident event",
    "leasing_special": "Leasing special", "move_in_or_move_out": "Move-in / move-out",
    "roommate_or_student_life": "Roommate / student life", "neighborhood_or_campus": "Neighborhood / campus",
    "trend_or_meme": "Trend / meme", "staff_spotlight": "Staff spotlight", "resident_testimonial": "Resident testimonial",
    "giveaway_or_contest": "Giveaway / contest", "other": "Other",
}
HOOK_LABELS = {"question": "Question", "reveal": "Reveal", "trend_audio": "Trending audio", "pov": "POV",
               "walkthrough": "Walkthrough", "talking_head": "Talking head", "text_overlay": "Text overlay",
               "other": "Other"}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _missing(v) -> bool:
    return v is None or (isinstance(v, float) and v != v) or v == ""


def nice_cat(c) -> str:
    return "Not classified yet" if _missing(c) else CATEGORY_LABELS.get(c, str(c).replace("_", " ").capitalize())


def nice_hook(h) -> str:
    return "Unknown" if _missing(h) else HOOK_LABELS.get(h, str(h).replace("_", " ").capitalize())


def local_label(ts, tz) -> str:
    """'Tue 3:15 PM' style label in the report timezone (adds the date when not this week)."""
    if ts is None or (isinstance(ts, float) and pd.isna(ts)):
        return "–"
    dt = parse_ts(ts) if isinstance(ts, str) else ts
    loc = dt.astimezone(tz)
    if datetime.now(tz) - loc > timedelta(days=6):
        return loc.strftime("%a %b %-d, %-I:%M %p")
    return loc.strftime("%a %-I:%M %p")


def ago(ts) -> str:
    if not ts:
        return "never"
    mins = (datetime.now(UTC) - parse_ts(ts)).total_seconds() / 60
    if mins < 1:
        return "just now"
    if mins < 90:
        return f"{mins:.0f} min ago"
    if mins < 48 * 60:
        return f"{mins / 60:.0f} h ago"
    return f"{mins / 1440:.0f} days ago"


def settings():
    return load_settings()


def conn() -> sqlite3.Connection:
    s = settings()
    if not s.db_path.exists():
        c = connect(s.db_path)
        migrate(c)
        return c
    return connect(s.db_path, readonly=True)


def serve_state() -> dict:
    f = settings().data_dir / "serve_state.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def last_poll(c) -> str | None:
    r = c.execute("SELECT MAX(finished_at) FROM poll_runs WHERE mode='live'").fetchone()
    return r[0] if r else None


def status_bar(c) -> None:
    """'Last updated X min ago · next poll at …' shown on every page."""
    s = settings()
    st_ = serve_state()
    lp = last_poll(c)
    nxt = st_.get("next_poll_at")
    if nxt and parse_ts(nxt) > datetime.now(UTC) - timedelta(minutes=5):
        nxt_txt = f"next poll at {parse_ts(nxt).astimezone(s.tz):%-I:%M %p}"
    else:
        nxt_txt = "next poll: when `reeltracker serve` is running"
    st.caption(f"🔄 Last updated {ago(lp)} · {nxt_txt} · times shown in {s.timezone.replace('_', ' ')} · "
               f"main metric: 24h {s.metric_label.lower()}")


def empty_notice(c) -> bool:
    """True (and shows a friendly notice) when there is nothing to show yet."""
    n = c.execute("SELECT COUNT(*) FROM posts WHERE is_reel=1").fetchone()[0]
    if n:
        return False
    nxt = serve_state().get("next_poll_at")
    when = parse_ts(nxt).astimezone(settings().tz).strftime("%-I:%M %p") if nxt else "as soon as `reeltracker serve` starts"
    st.info(f"No data yet: first poll runs at {when}. This page fills in automatically once reels are collected.")
    return True


@st.cache_data(ttl=60, show_spinner=False)
def load_reels(db_path: str, db_mtime: float) -> pd.DataFrame:  # noqa: ARG001 - cache key
    c = conn()
    df = pd.read_sql_query(
        "SELECT p.id AS post_id, p.ig_media_id, p.permalink, p.caption, p.posted_at, p.first_seen_at, p.media_status, "
        "p.duration_s, p.first_seen_late, pr.id AS property_id, pr.name AS property, pr.handle, COALESCE(pr.grp,'Comps') AS grp, "
        "pr.submarket, c.category, c.secondary_category, c.summary, c.on_screen_text, c.features_json, c.hook_style, "
        "c.has_people, c.promo_offer, c.confidence, c.inputs_used, c.model AS ai_model, m.views_1h, m.views_6h, "
        "m.views_24h, m.views_72h, m.views_7d, m.quality_24h, m.likes_24h, m.comments_24h, m.engagement_24h, "
        "m.quality_engagement_24h, m.views_24h_per_1k_followers AS per_1k, m.latest_views, m.latest_likes, "
        "m.latest_comments FROM posts p JOIN properties pr ON pr.id=p.property_id "
        "LEFT JOIN post_metrics m ON m.post_id=p.id "
        "LEFT JOIN current_classifications c ON c.post_id=p.id AND c.status='done' "
        "WHERE p.is_reel=1 AND pr.active=1", c)
    c.close()
    if df.empty:
        return df
    df["posted_dt"] = pd.to_datetime(df["posted_at"], utc=True)
    df["first_seen_dt"] = pd.to_datetime(df["first_seen_at"], utc=True)
    tz = settings().tz
    df["posted_local"] = df["posted_dt"].dt.tz_convert(tz)
    df["category_label"] = df["category"].map(nice_cat)
    df["hook_label"] = df["hook_style"].map(nice_hook)
    s = settings()
    if s.views_available:
        df["metric"], df["metric_quality"] = df["views_24h"], df["quality_24h"]
    else:
        df["metric"], df["metric_quality"] = df["engagement_24h"], df["quality_engagement_24h"]
    df["so_far"] = df["latest_views"] if s.views_available else df["latest_likes"].fillna(0) + df["latest_comments"].fillna(0)
    return df


def reels() -> pd.DataFrame:
    p = settings().db_path
    return load_reels(str(p), p.stat().st_mtime if p.exists() else 0.0)


@dataclass
class Filters:
    start: date
    end: date
    properties: list[str]
    groups: list[str]
    categories: list[str]

    def apply(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        d = df["posted_local"].dt.date
        out = df[(d >= self.start) & (d <= self.end)]
        if self.properties:
            out = out[out["property"].isin(self.properties)]
        if self.groups:
            out = out[out["grp"].isin(self.groups)]
        if self.categories:
            out = out[out["category_label"].isin(self.categories)]
        return out


def sidebar_filters(df: pd.DataFrame) -> Filters:
    s = settings()
    today = datetime.now(s.tz).date()
    st.sidebar.header("Filters")
    rng = st.sidebar.date_input("Posted between", value=(today - timedelta(days=30), today), key="f_dates",
                                help="Reels posted in this date range (default: last 30 days)")
    start, end = (rng if isinstance(rng, tuple) and len(rng) == 2 else (today - timedelta(days=30), today))
    props = sorted(df["property"].unique()) if not df.empty else []
    groups = sorted(df["grp"].unique()) if not df.empty else []
    cats = sorted(df["category_label"].unique()) if not df.empty else []
    sel_p = st.sidebar.multiselect("Properties", props, key="f_props", placeholder="All properties")
    sel_g = st.sidebar.multiselect("Groups", groups, key="f_groups", placeholder="All groups")
    sel_c = st.sidebar.multiselect("Categories", cats, key="f_cats", placeholder="All categories")
    st.sidebar.caption("Leave a filter empty to include everything.")
    return Filters(start, end, sel_p, sel_g, sel_c)


def metric_name(short: bool = False) -> str:
    return ("24h " if not short else "") + settings().metric_label.lower()


def value_with_quality(v, q) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "–"
    return f"{QUALITY_MARK.get(q, '')}{fmt_num(v)}"


def thumb_path(ig_media_id: str) -> Path | None:
    d = settings().media_dir / str(ig_media_id)
    for name in ("thumb.jpg", "frame_1.jpg"):
        if (d / name).exists() and (d / name).stat().st_size > 0:
            return d / name
    return None


def dash(df):
    """Show missing values as an en dash in tables instead of 'None'."""
    return df.astype(object).where(df.notna(), "–")


@st.cache_data(show_spinner=False, max_entries=2000)
def _cropped(path: str, mtime: float, ratio: float):  # noqa: ARG001 - cache key
    from PIL import Image

    img = Image.open(path).convert("RGB")
    w, h = img.size
    target_h = int(w / ratio)
    if h > target_h:  # portrait reel covers: keep the top part, where hooks and text usually are
        img = img.crop((0, 0, w, target_h))
    img.thumbnail((480, 480))
    return img


def card_image(ig_media_id: str, ratio: float = 0.8):
    """Thumbnail cropped to 4:5 for compact cards (None when we have no image)."""
    p = thumb_path(ig_media_id)
    if not p:
        return None
    try:
        return _cropped(str(p), p.stat().st_mtime, ratio)
    except Exception:  # noqa: BLE001 - a broken image just shows no thumbnail
        return None


def page_header(title: str, subtitle: str) -> None:
    st.title(title)
    st.markdown(f"<span style='color:#555;font-size:1.05rem'>{subtitle}</span>", unsafe_allow_html=True)


CSS = """
<style>
div.block-container {padding-top: 2.2rem; max-width: 1400px;}
.rt-chip {display:inline-block;padding:2px 10px;border-radius:12px;background:#E8F1FA;color:#0B4F8A;
          font-size:0.78rem;font-weight:600;margin:2px 0;}
.rt-meta {color:#555;font-size:0.82rem;line-height:1.35;}
.rt-big {font-size:1.25rem;font-weight:700;}
[data-testid="stMetricValue"] {font-size: 2.1rem;}
[data-testid="stImage"] img, [data-testid="stImageContainer"] img
  {max-height: 240px !important; object-fit: cover; object-position: center top; width: 100%; border-radius: 6px;}
.rt-kpi-note {color:#555;font-size:0.85rem;margin-top:-0.6rem;}
</style>
"""


def setup_page() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
