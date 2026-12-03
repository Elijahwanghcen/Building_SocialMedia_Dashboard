#!/usr/bin/env python3
"""Stand-in for the `claude` CLI in tests (no network, no real model).

Records argv/env/cwd/stdin as one JSON line in $FAKE_CLAUDE_LOG and prints canned JSON.
$FAKE_CLAUDE_MODE: success (default) | is_error | missing_structured | usage_limit | fail_once | bad_schema
"""
import json
import os
import sys
from pathlib import Path

WATCH_ENV = ["CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID",
             "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"]


def sample(schema):
    """Smallest value that satisfies a JSON schema of the kind the app uses."""
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if "enum" in schema:
        return next(v for v in schema["enum"] if v is not None)
    if t == "object":
        props = schema.get("properties", {})
        return {k: sample(props[k]) for k in props}
    if t == "array":
        return ["rooftop pool"]
    if t == "string":
        return "Fake summary of a reel showing an apartment amenity tour."
    if t in ("number", "integer"):
        return 0.9 if t == "number" else 1
    if t == "boolean":
        return True
    return None


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--version"]:
        print("2.1.999 (Claude Code fake)")
        return 0
    if argv[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
        return 0
    stdin = sys.stdin.read() if not sys.stdin.isatty() else ""
    mode = os.environ.get("FAKE_CLAUDE_MODE", "success")
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf8") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "stdin": stdin,
                                 "env": {k: (k in os.environ) for k in WATCH_ENV}}) + "\n")
    if mode == "fail_once" and log:
        marker = Path(log + ".failed")
        if not marker.exists():
            marker.write_text("1")
            print("transient failure", file=sys.stderr)
            return 1
    if mode == "usage_limit":
        print(json.dumps({"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1767225600"}))
        return 1
    if mode == "is_error":
        print(json.dumps({"type": "result", "is_error": True, "result": "Something went wrong"}))
        return 0
    schema = json.loads(argv[argv.index("--json-schema") + 1]) if "--json-schema" in argv else None
    out = {"type": "result", "subtype": "success", "is_error": False, "session_id": "fake-session",
           "total_cost_usd": 0.0012, "duration_ms": 5}
    if schema is not None:
        structured = sample(schema)
        if mode == "bad_schema":
            structured = {"unexpected": True}
        if mode != "missing_structured":
            out["structured_output"] = structured
        out["result"] = json.dumps(structured)
    else:
        out["result"] = ("## Comp summary\nAlpha Apartments led on 24h views this week.\n\n"
                         "## What's working\n- Amenity tours\n\n## Ideas\n1. Rooftop POV\n2. Move-in tips\n3. Giveaway")
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
