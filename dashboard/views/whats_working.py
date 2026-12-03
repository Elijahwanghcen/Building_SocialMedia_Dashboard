"""What's Working: which categories, hooks, formats and posting times earn the most; specials & offers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    DAYS,
    PALETTE,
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
    words,
)

from reeltracker.metrics import fmt_num  # noqa: E402

MIN_24H = 8

setup_page()
c = conn()
df_all = reels()
f = sidebar_filters(df_all)
s = settings()
w = words()
page_header("What's Working", f"Which kinds of {w['many']} earn the most {w['measure']}, and when comps post.")
status_bar(c)

if not empty_notice(c):
    df = f.apply(df_all)
    n24 = int(df["metric"].notna().sum())
    options = [f"{metric_name().capitalize()}", w["so_far"].capitalize()]
    default = 0 if n24 >= MIN_24H else 1
    choice = st.radio(f"Measure {w['many']} by", options, index=default, horizontal=True,
                      help=f"24h = {w['measure']} 24 hours after posting (fair comparison). {options[1]} = latest "
                           f"count, which favours older {w['many']}.")
    col = "metric" if choice == options[0] else "so_far"
    if n24 < MIN_24H:
        have = f"Only {n24} {w['many']} in range have" if n24 else f"No {w['many']} in range have"
        st.caption(f"{have} a 24h value yet (that needs hourly polling around each {w['one']}'s 24-hour mark), "
                   f"so the charts default to {w['so_far']}. Switch above once more 24h values come in.")
    unit = choice.lower()
    classified = df[df["category"].notna() & df[col].notna()]

    def bar(data, by, title, label):
        g = data.groupby(by)[col].agg(["median", "count"]).reset_index().sort_values("median")
        g["text"] = g.apply(lambda r: f"{fmt_num(r['median'])}  (n={int(r['count'])})", axis=1)
        fig = px.bar(g, x="median", y=by, orientation="h", text="text", color_discrete_sequence=[PALETTE[0]])
        fig.update_traces(textposition="outside", cliponaxis=False)
        fig.update_layout(height=max(260, 42 * len(g) + 90), margin=dict(l=10, r=60, t=40, b=10), title=title,
                          xaxis_title=f"Median {unit}", yaxis_title=label)
        return fig

    a, b = st.columns(2)
    with a:
        if classified.empty:
            st.info(f"No classified {w['many']} in this range yet.")
        else:
            st.plotly_chart(bar(classified, "category_label", f"Median {unit} by category", "Category"),
                            use_container_width=True)
    with b:
        hooks = classified[classified["hook_style"].notna()]
        if hooks.empty:
            st.info("No hook styles classified yet.")
        else:
            st.plotly_chart(bar(hooks, "hook_label", f"Median {unit} by hook style", "Hook style"),
                            use_container_width=True)

    if kind() != "Reels":
        fm = df[df[col].notna()]
        if fm.empty:
            st.info(f"No {w['many']} with numbers in this range yet.")
        else:
            st.plotly_chart(bar(fm, "format_label", f"Median {unit} by format", "Format"), use_container_width=True)
            st.caption("Photo = single image · Carousel = several images · Reel = short video · Video = feed video. "
                       "Meta gives no views for feed posts, so every format here is measured by likes + comments.")

    st.subheader("Best time to post")
    st.caption(f"Median {unit} by the day and hour comps posted ({s.timezone.replace('_', ' ')} time). "
               f"Numbers in cells are how many {w['many']} went out in that slot.")
    t = df[df[col].notna()].copy()
    if t.empty:
        st.info(f"No {w['many']} with numbers in this range yet.")
    else:
        t["day"] = t["posted_local"].dt.day_of_week
        t["hour"] = t["posted_local"].dt.hour
        grid = t.groupby(["day", "hour"])[col].median().unstack().reindex(index=range(7), columns=range(24))
        cnt = t.groupby(["day", "hour"]).size().unstack().reindex(index=range(7), columns=range(24))
        hours = [f"{(h % 12) or 12}{'a' if h < 12 else 'p'}" for h in range(24)]
        fig = px.imshow(grid.values, x=hours, y=DAYS, color_continuous_scale="Blues", aspect="auto",
                        labels=dict(x="Hour posted", y="Day posted", color=f"Median {unit}"))
        fig.update_traces(text=cnt.map(lambda v: "" if pd.isna(v) else str(int(v))).values, texttemplate="%{text}",
                          hovertemplate="%{y} %{x}<br>median %{z:,.0f}<extra></extra>")
        fig.update_layout(height=330, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Hour posted",
                          yaxis_title="Day posted")
        st.plotly_chart(fig, use_container_width=True)

    a, b = st.columns([1, 1])
    with a:
        st.subheader("People on screen vs. not")
        ppl = classified[classified["has_people"].notna()].copy()
        if ppl.empty:
            st.info(f"No classified {w['many']} yet.")
        else:
            ppl["People"] = ppl["has_people"].map({1: "People on screen", 0: "No people"})
            g = ppl.groupby("People")[col].agg(["median", "count"]).reset_index()
            g["text"] = g.apply(lambda r: f"{fmt_num(r['median'])}  (n={int(r['count'])})", axis=1)
            fig = px.bar(g, x="People", y="median", text="text", color="People",
                         color_discrete_sequence=[PALETTE[1], PALETTE[2]])
            fig.update_layout(height=320, showlegend=False, margin=dict(l=10, r=10, t=10, b=10),
                              xaxis_title="", yaxis_title=f"Median {unit}")
            st.plotly_chart(fig, use_container_width=True)
    with b:
        st.subheader("Specials & offers")
        offers = df[df["promo_offer"].notna() & (df["promo_offer"].astype(str).str.strip() != "")]
        if offers.empty:
            st.info(f"No specials or concessions advertised in comp {w['many']} in this range.")
        else:
            tbl = pd.DataFrame({
                "Property": offers["property"], "Format": offers["format_label"], "Offer": offers["promo_offer"],
                "Posted": offers["posted_dt"].map(lambda d: local_label(d, s.tz)),
                "Link": offers["permalink"]})
            st.dataframe(tbl, hide_index=True, use_container_width=True,
                         column_config={"Link": st.column_config.LinkColumn("Link", display_text="open ↗")})
c.close()
