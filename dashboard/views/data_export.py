"""Data & Export: CSV/Excel downloads and a polling health panel."""
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from common import ago, conn, dash, local_label, page_header, settings, setup_page, status_bar  # noqa: E402

from reeltracker.metrics import leaderboard  # noqa: E402
from reeltracker.report import reels_frame  # noqa: E402

setup_page()
page_header("Data & Export", "Download everything, and check that polling is healthy.")
c = conn()
status_bar(c)
s = settings()

reels_df = reels_frame(c, s)
posts_df = reels_frame(c, s, "feed")
snaps_df = pd.read_sql_query(
    "SELECT pr.name AS property, CASE WHEN p.is_reel=1 THEN 'reel' ELSE 'feed' END AS kind, p.permalink, sn.captured_at, sn.age_hours, sn.view_count, sn.like_count, "
    "sn.comments_count FROM snapshots sn JOIN posts p ON p.id=sn.post_id JOIN properties pr ON pr.id=p.property_id "
    "ORDER BY sn.captured_at DESC", c)
lb_df = pd.DataFrame(leaderboard(c, s))

st.subheader("Downloads")
st.caption(f"{len(reels_df):,} reels · {len(posts_df):,} feed posts (photos, carousels) · {len(snaps_df):,} snapshots · "
           f"{len(lb_df):,} properties")
cols = st.columns(4)
sets = [("reels", reels_df), ("posts", posts_df), ("snapshots", snaps_df), ("leaderboard", lb_df)]
for col, (name, df) in zip(cols, sets, strict=True):
    with col, st.container(border=True):
        st.markdown(f"**{name.capitalize()}**")
        st.download_button(f"Download {name}.csv", df.to_csv(index=False), file_name=f"{name}.csv", mime="text/csv",
                           key=f"csv_{name}", use_container_width=True)
        buf = io.BytesIO()
        df.to_excel(buf, index=False, sheet_name=name[:31])
        st.download_button(f"Download {name}.xlsx", buf.getvalue(), file_name=f"{name}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"xlsx_{name}",
                           use_container_width=True)

st.subheader("Polling health")
runs = pd.read_sql_query("SELECT * FROM poll_runs ORDER BY id DESC LIMIT 15", c)
if runs.empty:
    st.info("No polls yet: the first poll runs as soon as `reeltracker serve` starts.")
else:
    done = runs[runs["finished_at"].notna()]
    polls = done[done["mode"] == "live"]  # the tiles describe the last regular poll, not backfill passes
    last = (polls if len(polls) else done if len(done) else runs).iloc[0].where(lambda r: r.notna(), None)
    started = pd.to_datetime(runs["started_at"], utc=True)
    recent = started > pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=2)
    unfinished = runs["finished_at"].isna()
    runs["mode"] = runs["mode"].where(~unfinished, runs["mode"] + recent.map({True: " (running)", False: " (stopped)"}))
    a, b, d, e = st.columns(4)
    a.metric("Last poll", ago(last["finished_at"] or last["started_at"]))
    b.metric("API calls (last poll)", int(last["api_calls"] or 0))
    d.metric("Meta usage (last poll)", f"{(last['max_usage_pct'] or 0):.0f}%",
             help="Highest percentage in Meta's usage headers. Polling slows down above 50% and pauses above 95%.")
    e.metric("Errors (last poll)", len(json.loads(last["errors_json"] or "[]")))
    view = pd.DataFrame({
        "Started": runs["started_at"].map(lambda t: local_label(t, s.tz)),
        "Mode": runs["mode"], "API calls": runs["api_calls"], "New posts": runs["new_posts"],
        "Snapshots": runs["snapshots"], "Errors": runs["errors_json"].map(lambda j: len(json.loads(j)) if isinstance(j, str) else None).astype("Int64"),
        "Usage %": runs["max_usage_pct"].round(0).astype("Int64"),
        "Next poll in (min)": runs["next_interval_minutes"].astype("Int64")})
    st.dataframe(dash(view), hide_index=True, use_container_width=True)

st.subheader("Accounts we can't see")
bad = pd.read_sql_query("SELECT name AS Property, handle AS Handle, status AS Status, status_detail AS Reason "
                        "FROM properties WHERE active=1 AND status IN ('not_business','not_found','error') "
                        "ORDER BY status, name", c)
if bad.empty:
    st.success("Every tracked handle is visible through Business Discovery.")
else:
    bad["Status"] = bad["Status"].map({"not_business": "Not a business account", "not_found": "Not found",
                                       "error": "Error"})
    st.dataframe(dash(bad), hide_index=True, use_container_width=True)

ai = pd.read_sql_query("SELECT purpose, COUNT(*) AS calls, SUM(ok) AS ok, ROUND(AVG(duration_ms)/1000.0,1) AS avg_s "
                       "FROM ai_calls GROUP BY purpose", c)
if not ai.empty:
    st.subheader("AI calls (through the claude CLI)")
    ai.columns = ["Purpose", "Calls", "Succeeded", "Avg seconds"]
    st.dataframe(ai, hide_index=True, use_container_width=True)
c.close()
