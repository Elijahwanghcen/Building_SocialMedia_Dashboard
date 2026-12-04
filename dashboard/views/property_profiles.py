"""Property Profiles: one property's cadence, category mix, followers and best posts vs the comp median."""
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    COUNTING,
    PALETTE,
    card_image,
    conn,
    empty_notice,
    kind,
    local_label,
    metric_name,
    page_header,
    reels,
    settings,
    setup_page,
    sidebar_filters,
    status_bar,
    value_with_quality,
    words,
)

from reeltracker.metrics import fmt_num  # noqa: E402

setup_page()
c = conn()
df_all = reels()
f = sidebar_filters(df_all)
s = settings()
w = words()
page_header("Property Profiles", "Pick a property to see its posting rhythm and how it stacks up against the comps.")
status_bar(c)

if not empty_notice(c):
    props = sorted(df_all["property"].unique())
    counts = df_all.groupby("property").size()
    default = props.index(counts.idxmax()) if len(counts) else 0
    prop = st.selectbox("Property", props, index=default, key="profile_prop")
    me = df_all[df_all["property"] == prop]
    pid = int(me["property_id"].iloc[0])
    now = datetime.now(UTC)
    four = df_all[df_all["posted_dt"] >= now - timedelta(weeks=4)]
    per_prop_rate = four.groupby("property").size().reindex(props, fill_value=0) / 4
    in_range = f.apply(df_all)
    so_far_med = in_range.groupby("property")["so_far"].median()

    my_rate = per_prop_rate.get(prop, 0)
    my_med = so_far_med.get(prop)
    my_24 = me[me["posted_dt"] >= pd.Timestamp(f.start, tz=s.tz)]["metric"].median()
    comp_24 = in_range[in_range["property"] != prop]["metric"].median()
    m1, m2, m3, m4 = st.columns(4)
    def note(col, text):
        col.markdown(f"<div class='rt-kpi-note'>{text}</div>", unsafe_allow_html=True)

    m1.metric("Posts per week (4 weeks)", f"{my_rate:.2f}")
    note(m1, f"comp median {per_prop_rate.median():.2f}")
    m2.metric(f"Median {w['so_far']} (date range)", fmt_num(my_med))
    note(m2, f"comp median {fmt_num(so_far_med.median())}")
    m3.metric(f"Median {metric_name()}", fmt_num(my_24))
    note(m3, f"comp median {fmt_num(comp_24)}" if comp_24 == comp_24 else "comps: not enough 24h data yet")
    fol = pd.read_sql_query("SELECT captured_at, followers_count FROM account_snapshots WHERE property_id=? "
                            "ORDER BY captured_at", c, params=(pid,))
    m4.metric("Followers", fmt_num(fol["followers_count"].iloc[-1]) if len(fol) else "–")

    a, b = st.columns(2)
    with a:
        twelve = me[me["posted_dt"] >= now - timedelta(weeks=12)].copy()
        if twelve.empty:
            st.info(f"No {w['many']} in the last 12 weeks.")
        else:
            twelve["week"] = twelve["posted_local"].dt.tz_localize(None).dt.to_period("W-SUN").dt.start_time
            wk = twelve.groupby("week").size().reindex(
                pd.period_range(end=pd.Timestamp(now).tz_localize(None), periods=12, freq="W-SUN").start_time,
                fill_value=0).reset_index()
            wk.columns = ["Week of", "Posts"]
            fig = px.bar(wk, x="Week of", y="Posts", color_discrete_sequence=[PALETTE[0]])
            fig.add_hline(y=per_prop_rate.median(), line_dash="dot", line_color=PALETTE[5],
                          annotation_text=f"comp median {per_prop_rate.median():.2f}/week",
                          annotation_position="top left", annotation_bgcolor="rgba(255,255,255,0.85)")
            fig.update_layout(height=320, title=f"Posting cadence (posts per week: {COUNTING[kind()]}, last 12 weeks)",
                              margin=dict(l=10, r=10, t=40, b=10), xaxis_title="Week of",
                              yaxis_title="Posts")
            st.plotly_chart(fig, use_container_width=True)
    with b:
        mix = me[me["category"].notna()].groupby("category_label").size().reset_index(name=w["Many"])
        if mix.empty:
            st.info(f"No classified {w['many']} for this property yet.")
        else:
            fig = px.bar(mix.sort_values(w["Many"]), x=w["Many"], y="category_label", orientation="h",
                         color_discrete_sequence=[PALETTE[2]], text=w["Many"])
            fig.update_layout(height=320, title=f"Category mix (classified {w['many']})",
                              margin=dict(l=10, r=10, t=40, b=10), xaxis_title=w["Many"], yaxis_title="Category")
            st.plotly_chart(fig, use_container_width=True)

    if len(fol) >= 2:
        fol["Date"] = pd.to_datetime(fol["captured_at"], utc=True).dt.tz_convert(s.tz)
        fig = px.line(fol, x="Date", y="followers_count", markers=True, color_discrete_sequence=[PALETTE[3]])
        fig.update_layout(height=260, title="Followers over time", margin=dict(l=10, r=10, t=40, b=10),
                          xaxis_title="Date", yaxis_title="Followers")
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.caption(f"Followers trend: {len(fol)} daily snapshot so far; the line appears after the second day.")

    year = df_all[df_all["posted_dt"] >= now - timedelta(days=365)]
    year = year[year["so_far"].notna()].copy()
    if year.empty:
        st.caption(f"Engagement over time: no {w['many']} with numbers in the last 12 months yet.")
    else:
        year["Month"] = year["posted_local"].dt.tz_localize(None).dt.to_period("M").dt.start_time
        mine = year[year["property"] == prop].groupby("Month")["so_far"].median().rename(prop)
        comps = year[year["property"] != prop].groupby("Month")["so_far"].median().rename("Comp median")
        eg = pd.concat([mine, comps], axis=1).reset_index().melt("Month", var_name="Line", value_name="median")
        fig = px.line(eg.dropna(), x="Month", y="median", color="Line", markers=True,
                      color_discrete_sequence=[PALETTE[0], PALETTE[7]])
        fig.update_layout(height=300, title=f"Engagement over time (median {w['so_far']} per {w['one']}, by month "
                          "posted, last 12 months)", margin=dict(l=10, r=10, t=40, b=10), xaxis_title="Month posted",
                          yaxis_title=f"Median {w['measure']}", legend_title="")
        st.plotly_chart(fig, use_container_width=True)

    st.subheader(f"Top 5 {w['many']}")
    top = me.sort_values(["metric", "so_far"], ascending=False, na_position="last").head(5)
    cols = st.columns(5)
    for i, (_, r) in enumerate(top.iterrows()):
        with cols[i], st.container(border=True):
            img = card_image(r["ig_media_id"])
            if img is not None:
                st.image(img, use_container_width=True)
            st.markdown(f"<span class='rt-meta'>{local_label(r['posted_dt'], s.tz)}</span>  \n"
                        f"<span class='rt-chip'>{r['format_label']}</span> "
                        f"<span class='rt-chip'>{r['category_label']}</span>  \n"
                        f"<span class='rt-big'>{fmt_num(r['so_far'])}</span> <span class='rt-meta'>{w['so_far']} · "
                        f"{metric_name()}: {value_with_quality(r['metric'], r['metric_quality'])} · "
                        f"[open ↗]({r['permalink']})</span>", unsafe_allow_html=True)
c.close()
