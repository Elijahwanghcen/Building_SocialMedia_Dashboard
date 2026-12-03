"""SPEC 12 item 6: exact flags, no --bare, env stripping, empty workdir, schema validation, retry, usage limits."""
import json

import pytest

from reeltracker.ai import claude_cli
from reeltracker.ai.claude_cli import ClaudeCliError, UsageLimitError, run

SCHEMA = {"type": "object", "properties": {"category": {"type": "string", "enum": ["unit_tour", "other"]}},
          "required": ["category"]}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    for k in claude_cli.STRIP_ENV:
        monkeypatch.setenv(k, "1")

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return calls


def test_exact_flags_env_and_workdir(settings, conn, fake, tmp_path):
    img = tmp_path / "imgs" / "frame_1.jpg"
    img.parent.mkdir()
    img.write_bytes(b"x")
    res = run("Classify this reel.", schema=SCHEMA, model="haiku", image_paths=[img], stdin_text="caption text",
              purpose="classify", settings=settings, conn=conn)
    assert res.structured_output == {"category": "unit_tour"}
    call = fake()[0]
    argv = call["argv"]
    assert argv[0] == "-p" and argv[1].startswith("Classify this reel.") and str(img) in argv[1]
    assert argv[2:] == ["--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--model", "haiku",
                        "--max-turns", "4", "--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk",
                        "--no-session-persistence", "--add-dir", str(img.parent)]
    assert "--bare" not in argv
    for k in claude_cli.STRIP_ENV:
        assert call["env"][k] is False, k
    assert call["cwd"] == str((settings.data_dir / "claude_workdir").resolve())
    assert call["stdin"] == "caption text"
    row = conn.execute("SELECT purpose, model, ok, cost_estimate_usd, session_id FROM ai_calls").fetchone()
    assert tuple(row) == ("classify", "haiku", 1, 0.0012, "fake-session")


def test_no_schema_omits_flag_and_passes_oauth_token(settings, fake):
    settings.claude_oauth_token = "sk-oauth-test"
    res = run("Write a digest.", model="sonnet", purpose="digest", settings=settings)
    assert "## Comp summary" in res.result
    argv = fake()[0]["argv"]
    assert "--json-schema" not in argv and "--add-dir" not in argv
    assert fake()[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] is True


def test_missing_structured_output_fails_after_one_retry(settings, conn, fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "missing_structured")
    with pytest.raises(ClaudeCliError, match="structured_output"):
        run("x", schema=SCHEMA, model="haiku", purpose="classify", settings=settings, conn=conn)
    assert len(fake()) == 2
    assert [r[0] for r in conn.execute("SELECT ok FROM ai_calls")] == [0, 0]


def test_schema_validation_rejects_bad_output(settings, fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "bad_schema")
    with pytest.raises(ClaudeCliError, match="schema validation"):
        run("x", schema=SCHEMA, model="haiku", purpose="classify", settings=settings)


def test_is_error_is_failure(settings, fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "is_error")
    with pytest.raises(ClaudeCliError, match="Something went wrong"):
        run("x", model="haiku", purpose="t", settings=settings)


def test_retries_once_then_succeeds(settings, fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail_once")
    assert run("x", schema=SCHEMA, model="haiku", purpose="t", settings=settings).structured_output
    assert len(fake()) == 2


def test_usage_limit_not_retried(settings, conn, fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "usage_limit")
    with pytest.raises(UsageLimitError):
        run("x", schema=SCHEMA, model="haiku", purpose="t", settings=settings, conn=conn)
    assert len(fake()) == 1
    assert "usage limit" in conn.execute("SELECT error FROM ai_calls").fetchone()[0]


def test_check_reports_auth_method(settings):
    info = claude_cli.check(settings)
    assert info["ok"] and info["auth_method"] == "claude.ai" and "fake" in info["version"]
