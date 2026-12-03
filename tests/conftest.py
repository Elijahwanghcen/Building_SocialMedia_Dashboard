from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
FAKE_CLAUDE = ROOT / "tests" / ("fake_claude.cmd" if os.name == "nt" else "fake_claude.py")

# Never let the real .env leak into tests.
for k in list(os.environ):
    if k.startswith(("META_", "IG_USER_ID", "VIEWS_AVAILABLE", "CLAUDE_BIN", "SLACK_")):
        os.environ.pop(k)


@pytest.fixture
def settings(tmp_path):
    from reeltracker.config import Settings

    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    (root / "config" / "properties.yaml").write_text(
        "properties:\n"
        "  - {handle: alphaapts, name: Alpha Apartments, group: Comps}\n"
        "  - {handle: betaliving, name: Beta Living, group: Ours}\n"
        "  - {handle: personalacct, name: Personal Account}\n"
        "  - {handle: null, name: Unknown Building}\n"
        "categories: [unit_tour, amenity_showcase, leasing_special, other]\n"
        "polling: {interval_minutes: 60, snapshot_max_age_hours: 192, max_calls_per_run: 50, page_size: 25}\n"
    )
    return Settings(
        root=root,
        app_id="123",
        app_secret="appsecretXYZ",
        access_token="EAAtesttokenSECRET999",
        ig_user_id="17840000000000000",
        db_path=root / "data" / "reeltracker.db",
        claude_bin=f"{sys.executable} {FAKE_CLAUDE}" if os.name != "nt" else str(FAKE_CLAUDE),
    )


@pytest.fixture
def conn(settings):
    from reeltracker.db import open_db

    c = open_db(settings)
    yield c
    c.close()
