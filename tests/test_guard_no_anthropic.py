"""SPEC 12 item 11: nothing under src/ may import the Anthropic SDK or Agent SDK."""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
DASH = Path(__file__).resolve().parents[1] / "dashboard"
PATTERN = re.compile(r"^\s*(import|from)\s+(anthropic|claude_agent_sdk)\b", re.M)


def test_no_anthropic_or_agent_sdk_imports():
    offenders = []
    for folder in (SRC, DASH):
        for f in folder.rglob("*.py"):
            if PATTERN.search(f.read_text(encoding="utf8")):
                offenders.append(str(f))
    assert offenders == []


def test_no_direct_api_calls_or_bare_flag():
    for f in SRC.rglob("*.py"):
        text = f.read_text(encoding="utf8")
        assert "api.anthropic.com" not in text, f
        assert '"--bare"' not in text and "'--bare'" not in text, f
