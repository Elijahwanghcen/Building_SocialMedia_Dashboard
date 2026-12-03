"""Digests: AI digests (newest first) and a button to generate one now."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st  # noqa: E402
from common import conn, page_header, settings, setup_page, status_bar  # noqa: E402

setup_page()
page_header("Digests", "A short AI-written read on comp activity. `serve` writes one every Monday.")
c = conn()
status_bar(c)
s = settings()

left, right = st.columns([3, 1])
with right:
    days = st.selectbox("Period", [7, 14, 30], index=0, format_func=lambda d: f"Last {d} days")
    if st.button("Generate now", type="primary", use_container_width=True,
                 help="Builds the stats tables and asks Claude (through the claude CLI) to write the digest."):
        from reeltracker.ai.claude_cli import ClaudeCliError
        from reeltracker.ai.digest import generate_digest
        from reeltracker.db import open_db

        with st.spinner("Writing digest with Claude… (about a minute)"):
            try:
                rw = open_db(s)
                path = generate_digest(rw, s, days=days)
                rw.close()
                st.success(f"Saved {path.name}")
            except ClaudeCliError as e:
                st.error(f"Digest failed: {e}")

files = sorted(s.reports_dir.glob("digest_*.md"), reverse=True)
with left:
    if not files:
        st.info("No digests yet. Click **Generate now**, or leave `reeltracker serve` running: it writes one each Monday.")
    for i, fpath in enumerate(files):
        text = fpath.read_text(encoding="utf8")
        main = text.split("<details>")[0]
        with st.expander(fpath.stem.replace("digest_", "Digest · "), expanded=(i == 0)):
            st.markdown(main)
            st.download_button("Download markdown", text, file_name=fpath.name, key=f"dl_{fpath.name}")
c.close()
