"""This Week: KPI tiles, comp leaderboard, and new reels since the last visit."""
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    OURS_BG,
    card_image,
    conn,
    empty_notice,
    local_label,
    metric_name,
    page_header,
    reels,
    settings,
    setup_page,
    sidebar_filters,
    status_bar,
    value_with_quality,
)

from reeltracker.metrics import fmt_num  # noqa: E402

setup_page()
page_header("This Week", "How the comps' reels are doing, and who is posting the most.")
c = conn()
status_bar(c)
df_all = reels()
f = sidebar_filters(df_all)

if not empty_notice(c):
    s = settings()
    now = datetime.now(UTC)
    scoped = df_all.copy()
    if f.properties:
        scoped = scoped[scoped["property"].isin(f.properties)]
    if f.groups:
        scoped = scoped[scoped["grp"].isin(f.groups)]
    if f.categories:
        scoped = scoped[scoped["category_label"].isin(f.categories)]
    comps = scoped[scoped["grp"] != "Ours"]
    this_wk = comps[comps["posted_dt"] >= now - timedelta(days=7)]
    last_wk = comps[(comps["posted_dt"] < now - timedelta(days=7)) & (comps["posted_dt"] >= now - timedelta(days=14))]

    def med(d, col):
        v = d[col].dropna()
        return float(v.median()) if len(v) else None

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Reels posted by comps (7 days)", f"{len(this_wk):,}", delta=f"{len(this_wk) - len(last_wk):+d} vs prior week")
    m_now, m_prev = med(this_wk, "metric"), med(last_wk, "metric")
    if m_now is not None:
        delta = f"{(m_now - m_prev) / m_prev:+.0%} vs prior week" if m_prev else None
        k2.metric(f"Median {metric_name()} (7 days)", fmt_num(m_now), delta=delta,
                  help="Views each reel had 24 hours after posting, from hourly snapshots (interpolated).")
    else:
        so_far = med(this_wk, "so_far")
        k2.metric(f"Median {metric_name()} (7 days)", "–",
                  help="Needs a snapshot near each reel's 24-hour mark; fills in as `serve` keeps polling.")
        k2.caption(f"Not enough hourly snapshots yet · median views so far: **{fmt_num(so_far)}**")
    top = this_wk.sort_values("so_far", ascending=False).head(1)
    if len(top):
        t = top.iloc[0]
        k3.metric("Top reel (7 days, views so far)", fmt_num(t["so_far"]))
        k3.markdown(f"<div class='rt-kpi-note'>{t['property']} · <a href='{t['permalink']}' target='_blank'>"
                    "open on Instagram ↗</a></div>", unsafe_allow_html=True)
    else:
        k3.metric("Top reel (7 days)", "–")
    if len(this_wk):
        counts = this_wk.groupby("property").size().sort_values(ascending=False)
        prev_counts = last_wk.groupby("property").size()
        name = counts.index[0]
        k4.metric("Most active property (7 days)", name)
        k4.markdown(f"<div class='rt-kpi-note'>{counts.iloc[0]} reels this week "
                    f"({counts.iloc[0] - int(prev_counts.get(name, 0)):+d} vs prior week)</div>",
                    unsafe_allow_html=True)
    else:
        k4.metric("Most active property (7 days)", "–")

    st.subheader("Comp leaderboard")
    st.caption(f"Reels per week over the last 4 weeks; {metric_name()} medians for reels posted in the selected date "
               f"range ({f.start:%b %-d} – {f.end:%b %-d}). ≈ marks reels whose 24h value came from a single nearby "
               "snapshot. Your own properties (group “Ours”) are highlighted.")
    in_range = f.apply(df_all)
    four = scoped[scoped["posted_dt"] >= now - timedelta(weeks=4)]
    rows = []
    for (prop, grp), g in scoped.groupby(["property", "grp"]):
        r = in_range[in_range["property"] == prop]
        cats = r["category_label"][r["category"].notna()]
        rows.append({
            "Property": prop, "Group": grp,
            "Reels / week": round(len(four[four["property"] == prop]) / 4, 2),
            f"Median {metric_name()}": med(r, "metric"),
            "Median views so far": med(r, "so_far"),
            "Views per 1K followers (24h)": med(r, "per_1k"),
            "Top category": cats.mode().iloc[0] if len(cats) else "–",
            "Last posted": local_label(g["posted_dt"].max(), s.tz),
            "Reels in range": len(r),
        })
    lb = pd.DataFrame(rows).sort_values(["Reels / week", "Median views so far"], ascending=False)

    def hl(row):
        return [f"background-color: {OURS_BG}" if row["Group"] == "Ours" else "" for _ in row]

    for col in (f"Median {metric_name()}", "Median views so far", "Views per 1K followers (24h)"):
        lb[col] = lb[col].map(fmt_num)  # text so blanks show as "–" (Streamlit ignores Styler number formats)
    st.dataframe(lb.style.apply(hl, axis=1).format({"Reels / week": "{:.2f}"}), hide_index=True, use_container_width=True,
                 height=min(38 + 35 * len(lb), 560))

    st.subheader("New since you last looked")
    state_f = s.data_dir / "dashboard_state.json"
    try:
        state = json.loads(state_f.read_text())
    except (OSError, ValueError):
        state = {}
    if "since" not in st.session_state:
        prev = state.get("last_visit")
        st.session_state["since"] = prev or (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            state_f.write_text(json.dumps({"last_visit": now.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        except OSError:
            pass
    since = pd.Timestamp(st.session_state["since"])
    new = scoped[scoped["first_seen_dt"] > since].sort_values("posted_dt", ascending=False)
    st.caption(f"Reels first collected after {local_label(since.to_pydatetime(), s.tz)} · {len(new)} new")
    if new.empty:
        st.write("Nothing new since your last visit.")
    else:
        cols = st.columns(6)
        for i, (_, r) in enumerate(new.head(12).iterrows()):
            with cols[i % 6]:
                img = card_image(r["ig_media_id"])
                if img is not None:
                    st.image(img, use_container_width=True)
                st.markdown(f"**{r['property']}**  \n<span class='rt-meta'>{local_label(r['posted_dt'], s.tz)}</span>  \n"
                            f"<span class='rt-chip'>{r['category_label']}</span>  \n"
                            f"<span class='rt-meta'>Views so far: {value_with_quality(r['so_far'], None)} · "
                            f"[open ↗]({r['permalink']})</span>", unsafe_allow_html=True)
c.close()
