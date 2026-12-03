"""Gallery: every comp reel / feed post as a card; pick one to see its curve and full AI classification."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    PALETTE,
    card_image,
    conn,
    empty_notice,
    local_label,
    metric_name,
    nice_hook,
    page_header,
    reels,
    settings,
    setup_page,
    sidebar_filters,
    status_bar,
    thumb_path,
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
page_header("Gallery", f"Every comp {w['one']} in the selected range. Open one to see how its {w['measure']} grew.")
status_bar(c)

if not empty_notice(c):
    df = f.apply(df_all)
    most = f"Most {w['so_far']}"
    sort = st.radio("Sort by", ["Newest first", f"Highest {metric_name()}", most], horizontal=True)
    if sort.startswith("Highest"):
        df = df.sort_values(["metric", "so_far"], ascending=False, na_position="last")
    elif sort == most:
        df = df.sort_values("so_far", ascending=False, na_position="last")
    else:
        df = df.sort_values("posted_dt", ascending=False)
    st.caption(f"{len(df)} {w['many']} · ≈ = 24h value from the nearest snapshot (within 2h) · – = no snapshot near 24h yet")

    labels = {r.post_id: f"{r.property} · {r.format_label} · {local_label(r.posted_dt, s.tz)} · {r.category_label}"
              for r in df.itertuples()}
    pick = st.selectbox(f"Open a {w['one']}", options=[None, *labels],
                        format_func=lambda k: f"Choose a {w['one']}…" if k is None
                        else labels[k], key="gallery_pick")
    if pick is not None and pick in set(df["post_id"]):
        r = df[df["post_id"] == pick].iloc[0]
        with st.container(border=True):
            a, b = st.columns([1, 2])
            with a:
                tp = thumb_path(r["ig_media_id"])
                if tp:
                    st.image(str(tp), use_container_width=True)
                st.markdown(f"[Open on Instagram ↗]({r['permalink']})")
            with b:
                st.markdown(f"### {r['property']}  \n{local_label(r['posted_dt'], s.tz)} · "
                            f"<span class='rt-chip'>{r['format_label']}</span> "
                            f"<span class='rt-chip'>{r['category_label']}</span>", unsafe_allow_html=True)
                snaps = pd.read_sql_query("SELECT age_hours, view_count, like_count, comments_count FROM snapshots "
                                          "WHERE post_id=? ORDER BY captured_at", c, params=(int(pick),))
                use_views = bool(r["is_reel"]) and s.views_available
                snaps["engagement"] = snaps["like_count"].fillna(0) + snaps["comments_count"].fillna(0)
                snaps.loc[snaps["like_count"].isna() & snaps["comments_count"].isna(), "engagement"] = None
                ycol, yname = ("view_count", "Views") if use_views else ("engagement", "Likes + comments")
                if len(snaps) and snaps[ycol].notna().any():
                    fig = px.line(snaps, x="age_hours", y=ycol, markers=True, color_discrete_sequence=PALETTE)
                    fig.add_vline(x=24, line_dash="dot", line_color="#999", annotation_text="24h")
                    fig.update_layout(height=280, margin=dict(l=10, r=10, t=30, b=10),
                                      title=f"{yname} curve (hourly snapshots)",
                                      xaxis_title="Hours since posted", yaxis_title=yname)
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info(f"No snapshots yet: this {r['format_label'].lower()} was older than 8 days when first "
                            "collected.")
                m1, m2, m3, m4 = st.columns(4)
                m1.metric(f"{metric_name().capitalize()}", value_with_quality(r["metric"], r["metric_quality"]))
                m2.metric(w["so_far"].capitalize(), fmt_num(r["so_far"]))
                m3.metric("Likes", fmt_num(r["latest_likes"]))
                m4.metric("Comments", fmt_num(r["latest_comments"]))
                if pd.notna(r["summary"]):
                    feats = ", ".join(json.loads(r["features_json"] or "[]")) or "–"
                    st.markdown(
                        f"**AI summary:** {r['summary']}  \n**Hook:** {nice_hook(r['hook_style'])} · "
                        f"**People on screen:** {'yes' if r['has_people'] else 'no'} · "
                        f"**Confidence:** {r['confidence']:.0%}  \n**Features:** {feats}  \n"
                        f"**On-screen text:** {r['on_screen_text'] or '–'}  \n**Offer:** {r['promo_offer'] or '–'}  \n"
                        f"<span class='rt-meta'>Classified from {r['inputs_used']} by {r['ai_model']}</span>",
                        unsafe_allow_html=True)
                else:
                    st.caption("Not classified yet: `serve` classifies new posts after each poll (feed posts saved "
                               "before feed tracking started are not classified).")
                with st.expander("Caption"):
                    st.write(r["caption"] or "(no caption)")

    per_page = 24
    pages = max(1, (len(df) + per_page - 1) // per_page)
    page = st.number_input("Page", 1, pages, 1, key="gallery_page") if pages > 1 else 1
    chunk = df.iloc[(page - 1) * per_page: page * per_page]
    cols = st.columns(4)
    for i, (_, r) in enumerate(chunk.iterrows()):
        with cols[i % 4], st.container(border=True):
            img = card_image(r["ig_media_id"])
            if img is not None:
                st.image(img, use_container_width=True)
            else:
                st.markdown("<div style='height:120px;background:#eee;border-radius:6px;display:flex;"
                            "align-items:center;justify-content:center;color:#777'>no thumbnail</div>",
                            unsafe_allow_html=True)
            summary = r["summary"] if pd.notna(r["summary"]) else "Not classified yet"
            st.markdown(
                f"**{r['property']}**  \n<span class='rt-meta'>{local_label(r['posted_dt'], s.tz)}</span>  \n"
                f"<span class='rt-chip'>{r['format_label']}</span> "
                f"<span class='rt-chip'>{r['category_label']}</span>  \n<span class='rt-meta'>{summary}</span>  \n"
                f"<span class='rt-big'>{value_with_quality(r['metric'], r['metric_quality'])}</span> "
                f"<span class='rt-meta'>{metric_name()} · {fmt_num(r['so_far'])} so far · "
                f"♥ {fmt_num(r['latest_likes'])} · 💬 {fmt_num(r['latest_comments'])} · "
                f"[open ↗]({r['permalink']})</span>", unsafe_allow_html=True)
c.close()
