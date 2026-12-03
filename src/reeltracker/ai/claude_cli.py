"""The only way this app calls AI: the local `claude` CLI in print mode (uses the Claude subscription login).

Never the Anthropic SDK, never a direct HTTP call to the Anthropic API, never bare mode.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema

from reeltracker.db import iso, utcnow

# Variables that trip Claude Code's nested-session guard, plus the API key (forces subscription login).
STRIP_ENV = ["CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID",
             "ANTHROPIC_API_KEY"]
USAGE_LIMIT_RE = re.compile(r"usage limit|rate[ -]limit|limit reached|limit will reset|out of (extra )?usage|"
                            r"5-hour limit|weekly limit|too many requests|overloaded", re.I)


class ClaudeCliError(RuntimeError):
    pass


class UsageLimitError(ClaudeCliError):
    """The subscription hit a usage/rate limit: leave the work pending for a later run."""


@dataclass
class CliResult:
    result: str
    structured_output: dict | None
    session_id: str | None
    cost_usd: float | None
    duration_ms: int
    raw: dict = field(default_factory=dict)


def claude_command(settings) -> list[str]:
    bin_ = settings.resolved_claude_bin() if settings else None
    if not bin_:
        raise ClaudeCliError("claude CLI not found: install Claude Code or set CLAUDE_BIN in .env")
    return [bin_] if Path(bin_).exists() else shlex.split(bin_)


def build_args(prompt: str, *, schema: dict | None, model: str, image_dirs: list[Path]) -> list[str]:
    args = ["-p", prompt, "--output-format", "json"]
    if schema is not None:
        args += ["--json-schema", json.dumps(schema)]
    args += ["--model", model, "--max-turns", "4", "--tools", "Read", "--allowedTools", "Read",
             "--permission-mode", "dontAsk", "--no-session-persistence"]
    for d in image_dirs:
        args += ["--add-dir", str(d)]
    return args


def child_env(settings) -> dict[str, str]:
    env = dict(os.environ)
    for k in STRIP_ENV:
        env.pop(k, None)
    token = getattr(settings, "claude_oauth_token", "") if settings else ""
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


def workdir_for(settings) -> Path:
    d = settings.data_dir / "claude_workdir"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log(conn, purpose, model, duration_ms, ok, error, cost, session_id) -> None:
    if conn is None:
        return
    conn.execute("INSERT INTO ai_calls(created_at, purpose, model, duration_ms, ok, error, cost_estimate_usd, session_id) "
                 "VALUES (?,?,?,?,?,?,?,?)", (iso(utcnow()), purpose, model, duration_ms, 1 if ok else 0,
                                              (error or "")[:500] or None, cost, session_id))
    conn.commit()


def _attempt(cmd: list[str], stdin_text: str | None, timeout_s: int, env: dict, cwd: Path,
             schema: dict | None) -> CliResult:
    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, input=stdin_text if stdin_text is not None else "", capture_output=True, text=True,
                              timeout=timeout_s, env=env, cwd=str(cwd), encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        raise ClaudeCliError(f"claude CLI timed out after {timeout_s}s") from e
    ms = int((time.monotonic() - start) * 1000)
    out, err = proc.stdout or "", proc.stderr or ""
    try:
        data = json.loads(out) if out.strip() else {}
    except ValueError:
        data = {}
    text = f"{data.get('result', '') if isinstance(data, dict) else ''} {err} {out if not data else ''}"
    if proc.returncode != 0 or not data or data.get("is_error"):
        msg = (data.get("result") if isinstance(data, dict) else None) or err.strip() or out.strip() or f"exit {proc.returncode}"
        if USAGE_LIMIT_RE.search(text):
            raise UsageLimitError(msg[:500])
        raise ClaudeCliError(msg[:500])
    structured = data.get("structured_output")
    if schema is not None:
        if structured is None:
            raise ClaudeCliError("claude CLI returned no structured_output")
        try:
            jsonschema.validate(structured, schema)
        except jsonschema.ValidationError as e:
            raise ClaudeCliError(f"structured_output failed schema validation: {e.message}") from e
    return CliResult(result=data.get("result") or "", structured_output=structured, session_id=data.get("session_id"),
                     cost_usd=data.get("total_cost_usd"), duration_ms=ms, raw=data)


def run(prompt: str, *, schema: dict | None = None, model: str, image_paths: list[Path] | None = None,
        stdin_text: str | None = None, timeout_s: int = 180, purpose: str, settings=None, conn=None) -> CliResult:
    """Run one `claude -p` call (one at a time; retries once; usage limits are not retried)."""
    if settings is None:
        from reeltracker.config import load_settings

        settings = load_settings()
    image_paths = [Path(p).resolve() for p in (image_paths or [])]
    dirs = list(dict.fromkeys(p.parent for p in image_paths))
    if image_paths:
        prompt = prompt + "\n\nImages (use the Read tool on each one):\n" + "\n".join(f"- {p}" for p in image_paths)
    cmd = claude_command(settings) + build_args(prompt, schema=schema, model=model, image_dirs=dirs)
    env, cwd = child_env(settings), workdir_for(settings)
    last: Exception | None = None
    for attempt in range(2):
        start = time.monotonic()
        try:
            res = _attempt(cmd, stdin_text, timeout_s, env, cwd, schema)
            _log(conn, purpose, model, res.duration_ms, True, None, res.cost_usd, res.session_id)
            return res
        except UsageLimitError as e:
            _log(conn, purpose, model, int((time.monotonic() - start) * 1000), False, f"usage limit: {e}", None, None)
            raise
        except ClaudeCliError as e:
            _log(conn, purpose, model, int((time.monotonic() - start) * 1000), False, str(e), None, None)
            last = e
            if attempt == 0:
                continue
    raise last  # type: ignore[misc]


def check(settings) -> dict:
    """Version and auth method of the CLI (used by doctor)."""
    info = {"ok": False, "version": None, "auth_method": None, "logged_in": None, "error": None}
    try:
        cmd = claude_command(settings)
    except ClaudeCliError as e:
        info["error"] = str(e)
        return info
    env = child_env(settings)
    try:
        v = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=30, env=env)
        info["version"] = (v.stdout or v.stderr).strip()
        a = subprocess.run(cmd + ["auth", "status"], capture_output=True, text=True, timeout=30, env=env)
        data = json.loads(a.stdout) if a.stdout.strip().startswith("{") else {}
        info["auth_method"] = data.get("authMethod")
        info["logged_in"] = data.get("loggedIn")
        info["ok"] = v.returncode == 0 and bool(data.get("loggedIn"))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        info["error"] = str(e)
    return info
