"""Trends: engagement and posting over the last 12 months, and follower counts over time."""
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    COUNTING,
    PALETTE,
    conn,
    dash,
    empty_notice,
    kind,
    page_header,
    reels,
    settings,
    setup_page,
    sidebar_filters,
    status_bar,
    words,
)

from reeltracker.metrics import fmt_num  # noqa: E402

ALL = "All comps (median)"

setup_page()
c = conn()
df_all = reels()
f = sidebar_filters(df_all)
s = settings()
w = words()
page_header("Trends", "How comp engagement, posting and followers change over the last 12 months.")
status_bar(c)


def period_start(ts: pd.Series, by: str) -> pd.Series:
    naive = ts.dt.tz_localize(None)
    return (naive.dt.to_period("W-SUN") if by == "Week" else naive.dt.to_period("M")).dt.start_time


def followers_frame(c) -> pd.DataFrame:
    """One follower reading per property per day (the last one that day)."""
    fol = pd.read_sql_query(
        "SELECT a.property_id, pr.name AS property, COALESCE(pr.grp,'Comps') AS grp, a.captured_at, a.followers_count "
        "FROM account_snapshots a JOIN properties pr ON pr.id=a.property_id "
        "WHERE pr.active=1 AND a.followers_count IS NOT NULL ORDER BY a.captured_at", c)
    if fol.empty:
        return fol
    fol["at"] = pd.to_datetime(fol["captured_at"], utc=True).dt.tz_convert(s.tz)
    fol["Date"] = fol["at"].dt.date
    return fol.groupby(["property", "Date"], as_index=False).last()


if not empty_notice(c):
    today = datetime.now(s.tz).date()
    year = replace(f, start=today - timedelta(days=365), end=today)
    df = year.apply(df_all)
    st.caption(f"This page always covers the last 12 months (the sidebar's date range does not apply here). "
               f"Counting {COUNTING[kind()]}; the other sidebar filters apply.")
    bf = pd.read_sql_query("SELECT b.phase FROM backfill_state b JOIN properties pr ON pr.id=b.property_id "
                           "WHERE pr.active=1 AND pr.status='ok'", c)
    filling = int((bf["phase"] != "done").sum())
    if filling:
        st.warning(f"History is still being collected for {filling} of {len(bf)} accounts (it is fetched between "
                   "polls, as Meta's hourly limit allows). Until it finishes, older weeks show fewer posts than "
                   "were really published.", icon="⏳")

    props = sorted(df_all["property"].unique())
    pick = st.multiselect("Compare properties", props, default=[p for p in f.properties if p in props][:8],
                          key="trend_props", placeholder="Pick properties to draw next to the comp median",
                          max_selections=8)
    a, b = st.columns([1, 1])
    by = a.radio("Group by", ["Week", "Month"], horizontal=True, key="trend_by")
    per = b.radio("Measure", ["Per post", "Per 1K followers"], horizontal=True, key="trend_per",
                  help="Per 1K followers divides each post's count by the account's current follower count, "
                       "so big and small accounts compare fairly. Meta only gives today's follower count.")

    st.subheader(f"Engagement over time: median {w['so_far']} per {w['one']}")
    t = df[df["so_far"].notna()].copy()
    if per == "Per 1K followers":
        fol_now = followers_frame(c).groupby("property")["followers_count"].last()
        t["val"] = t["so_far"] / t["property"].map(fol_now) * 1000
        unit = f"{w['measure']} per 1K followers"
    else:
        t["val"] = t["so_far"]
        unit = w["measure"]
    t = t[t["val"].notna()]
    if t.empty:
        st.info(f"No {w['many']} with numbers in the last 12 months yet.")
    else:
        t["Period"] = period_start(t["posted_local"], by)
        lines = [t.groupby("Period")["val"].agg(["median", "count"]).reset_index().assign(Line=ALL)]
        for p in pick:
            g = t[t["property"] == p].groupby("Period")["val"].agg(["median", "count"]).reset_index()
            lines.append(g.assign(Line=p))
        g = pd.concat(lines, ignore_index=True)
        fig = px.line(g, x="Period", y="median", color="Line", markers=True, custom_data=["count"],
                      color_discrete_sequence=[PALETTE[7]] + PALETTE[:7])
        fig.update_traces(hovertemplate="%{x|%b %-d, %Y}<br>median %{y:,.1f}<br>%{customdata[0]} posts<extra></extra>")
        fig.for_each_trace(lambda tr: tr.update(line_width=3) if tr.name == ALL else None)
        fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), xaxis_title=f"{by} posted",
                          yaxis_title=f"Median {unit}", legend_title="")
        st.plotly_chart(fig, use_container_width=True)
        st.caption(f"Each point is the median for {w['many']} posted that {by.lower()}, using the latest count we "
                   f"have. {w['Many']} from the last couple of weeks are still adding {w['measure']}, so the newest "
                   f"points usually rise. Older {w['many']} come from the history backfill and were counted once, "
                   "when found.")

    st.subheader(f"{w['Many']} per {by.lower()}")
    if df.empty:
        st.info(f"No {w['many']} in the last 12 months yet.")
    else:
        n = df.assign(Period=period_start(df["posted_local"], by)).groupby(["Period", "format_label"]).size()
        n = n.reset_index(name="Posts").rename(columns={"format_label": "Format"})
        fig = px.bar(n, x="Period", y="Posts", color="Format", color_discrete_sequence=PALETTE)
        fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10), xaxis_title=f"{by} posted",
                          yaxis_title=w["Many"], legend_title="")
        st.plotly_chart(fig, use_container_width=True)

    st.subheader("Followers")
    fol = followers_frame(c)
    if f.properties:
        fol = fol[fol["property"].isin(f.properties)]
    if f.groups:
        fol = fol[fol["grp"].isin(f.groups)]
    if fol.empty:
        st.info("No follower counts yet: they are read once a day on the first poll.")
    else:
        first_day = fol["Date"].min()
        st.caption(f"Meta only gives today's follower count, so this history starts on {first_day:%b %-d, %Y}, "
                   "when tracking began. One reading per account per day.")

        def change_since(g: pd.DataFrame, days: int):
            back = g[g["Date"] <= g["Date"].iloc[-1] - timedelta(days=days)]
            return None if back.empty else int(g["followers_count"].iloc[-1] - back["followers_count"].iloc[-1])

        rows = []
        for p, g in fol.groupby("property"):
            first, last = g["followers_count"].iloc[0], g["followers_count"].iloc[-1]
            rows.append({"Property": p, "Followers": int(last), "Change (7 days)": change_since(g, 7),
                         "Change (30 days)": change_since(g, 30), f"Change since {first_day:%b %-d}": int(last - first),
                         "Growth %": round((last - first) / first * 100, 2) if first else None})
        tbl = pd.DataFrame(rows).sort_values("Followers", ascending=False)
        fmt = tbl.copy()
        fmt["Followers"] = fmt["Followers"].map(fmt_num)
        for col in [c_ for c_ in fmt.columns if c_.startswith("Change")]:
            fmt[col] = fmt[col].map(lambda v: "–" if v is None or pd.isna(v) else f"{int(v):+,}" if v else "0")
        fmt["Growth %"] = fmt["Growth %"].map(lambda v: "–" if v is None or pd.isna(v) else f"{v:+.2f}%")
        st.dataframe(dash(fmt), hide_index=True, use_container_width=True, height=min(420, 36 * len(fmt) + 40))

        show = pick or list(tbl["Property"].head(8))
        how = st.radio("Followers chart", ["Change since tracking began", "Follower count"], horizontal=True,
                       key="trend_fol_how")
        lf = fol[fol["property"].isin(show)].copy()
        lf["value"] = (lf["followers_count"] - lf.groupby("property")["followers_count"].transform("first")
                       if how.startswith("Change") else lf["followers_count"])
        if lf["Date"].nunique() < 2:
            st.caption("The follower chart appears after the second day of readings.")
        else:
            fig = px.line(lf, x="Date", y="value", color="property", markers=True, color_discrete_sequence=PALETTE)
            fig.update_layout(height=340, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Date", legend_title="",
                              yaxis_title="Followers gained" if how.startswith("Change") else "Followers")
            fig.update_xaxes(tickformat="%b %-d", dtick=86400000)
            st.plotly_chart(fig, use_container_width=True)
            if not pick:
                st.caption("Showing the 8 largest accounts; pick properties above to choose others.")
c.close()
