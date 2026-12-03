"""Settings from `.env` and the comp list from `config/properties.yaml`."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import dotenv_values

DEFAULT_CATEGORIES = [
    "unit_tour", "amenity_showcase", "resident_event", "leasing_special", "move_in_or_move_out",
    "roommate_or_student_life", "neighborhood_or_campus", "trend_or_meme", "staff_spotlight",
    "resident_testimonial", "giveaway_or_contest", "other",
]
DEFAULT_POLLING = {"interval_minutes": 60, "snapshot_max_age_hours": 192, "max_calls_per_run": 200, "page_size": 25}
REQUIRED_SCOPES = ["instagram_basic", "pages_show_list", "pages_read_engagement", "business_management",
                   "instagram_manage_insights"]


def project_root() -> Path:
    """The folder holding `.env` and `config/`: REELTRACKER_HOME, else the current directory."""
    return Path(os.environ.get("REELTRACKER_HOME") or Path.cwd()).resolve()


@dataclass
class Settings:
    root: Path
    app_id: str = ""
    app_secret: str = ""
    access_token: str = ""
    ig_user_id: str = ""
    graph_version: str = "v25.0"
    db_path: Path = Path("data/reeltracker.db")
    timezone: str = "America/Chicago"
    claude_bin: str = ""
    classify_model: str = "haiku"
    digest_model: str = "sonnet"
    claude_oauth_token: str = ""
    slack_webhook_url: str = ""
    views_available: bool = True
    env_file: Path | None = None
    extra: dict = field(default_factory=dict)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def data_dir(self) -> Path:
        return self.db_path.parent

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def properties_path(self) -> Path:
        return self.root / "config" / "properties.yaml"

    @property
    def metric_label(self) -> str:
        return "Views" if self.views_available else "Engagement"

    def resolved_claude_bin(self) -> str | None:
        if self.claude_bin:
            return self.claude_bin
        return shutil.which("claude")


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(root: Path | None = None, env_file: Path | None = None) -> Settings:
    """Read `.env` (process environment wins, so tests and shells can override)."""
    root = (root or project_root()).resolve()
    env_file = env_file or root / ".env"
    vals: dict[str, str | None] = dict(dotenv_values(env_file)) if env_file.exists() else {}
    for k in list(os.environ):
        if k.startswith(("META_", "IG_", "GRAPH_", "DB_PATH", "REPORT_", "CLAUDE_BIN", "CLAUDE_CLASSIFY",
                         "CLAUDE_DIGEST", "SLACK_", "VIEWS_AVAILABLE", "CLAUDE_CODE_OAUTH_TOKEN")):
            vals[k] = os.environ[k]

    def g(k: str, d: str = "") -> str:
        v = vals.get(k)
        return v if v not in (None, "") else d

    db = Path(g("DB_PATH", "data/reeltracker.db"))
    return Settings(
        root=root,
        app_id=g("META_APP_ID"),
        app_secret=g("META_APP_SECRET"),
        access_token=g("META_ACCESS_TOKEN"),
        ig_user_id=g("IG_USER_ID"),
        graph_version=g("GRAPH_API_VERSION", "v25.0"),
        db_path=db if db.is_absolute() else root / db,
        timezone=g("REPORT_TIMEZONE", "America/Chicago"),
        claude_bin=g("CLAUDE_BIN"),
        classify_model=g("CLAUDE_CLASSIFY_MODEL", "haiku"),
        digest_model=g("CLAUDE_DIGEST_MODEL", "sonnet"),
        claude_oauth_token=g("CLAUDE_CODE_OAUTH_TOKEN"),
        slack_webhook_url=g("SLACK_WEBHOOK_URL"),
        views_available=_bool(vals.get("VIEWS_AVAILABLE"), True),
        env_file=env_file,
    )


def load_comp_config(path: Path) -> dict:
    """Return {'properties': [...], 'categories': [...], 'polling': {...}} with defaults filled in."""
    raw = yaml.safe_load(path.read_text()) if path.exists() else {}
    raw = raw or {}
    props = []
    for p in raw.get("properties") or []:
        handle = p.get("handle")
        props.append({
            "handle": str(handle).strip().lstrip("@").lower() if handle else None,
            "name": p.get("name") or (handle or "Unnamed"),
            "website": p.get("website"),
            "group": p.get("group") or "Comps",
            "submarket": p.get("submarket"),
            "notes": p.get("notes"),
            "handle_source": p.get("handle_source"),
            "paused": bool(p.get("paused")),
        })
    polling = {**DEFAULT_POLLING, **(raw.get("polling") or {})}
    return {"properties": props, "categories": raw.get("categories") or list(DEFAULT_CATEGORIES), "polling": polling}


def mask(secret: str | None) -> str:
    """Masked form for display: last 3 characters only."""
    return f"…{secret[-3:]}" if secret else "(empty)"


def update_env_value(env_file: Path, key: str, value: str) -> None:
    """Rewrite one key in `.env` in place (adds it if absent). Never prints the value."""
    lines = env_file.read_text().splitlines() if env_file.exists() else []
    pat = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for i, line in enumerate(lines):
        if pat.match(line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    env_file.write_text("\n".join(lines) + "\n")
