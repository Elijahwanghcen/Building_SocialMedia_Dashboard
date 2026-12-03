"""This Week: KPI tiles, comp leaderboard (with a week slider), and new posts since the last visit."""
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from common import (  # noqa: E402
    COUNTING,
    OURS_BG,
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
w = words()
page_header("This Week", f"How the comps' {w['many']} are doing, and who is posting the most.")
status_bar(c)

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
    wk7 = " (7 days)" if w["measure"] == "views" else ""  # likes + comments labels are long: say "7 days" in help
    k1.metric("Posts by comps (7 days)", f"{len(this_wk):,}", delta=f"{len(this_wk) - len(last_wk):+d} vs prior week")
    m_now, m_prev = med(this_wk, "metric"), med(last_wk, "metric")
    if m_now is not None:
        delta = f"{(m_now - m_prev) / m_prev:+.0%} vs prior week" if m_prev else None
        k2.metric(f"Median {metric_name()}{wk7}", fmt_num(m_now), delta=delta,
                  help=f"{w['measure'].capitalize()} each {w['one']} posted in the last 7 days had 24 hours after "
                       "posting, from hourly snapshots (interpolated).")
    else:
        so_far = med(this_wk, "so_far")
        k2.metric(f"Median {metric_name()}{wk7}", "–",
                  help=f"Needs a snapshot near each {w['one']}'s 24-hour mark; fills in as `serve` keeps polling.")
        k2.caption(f"Not enough hourly snapshots yet · median {w['so_far']}: **{fmt_num(so_far)}**")
    top = this_wk.sort_values("so_far", ascending=False).head(1)
    if len(top):
        t = top.iloc[0]
        k3.metric(f"Top {w['one']} (7 days, {w['so_far']})" if wk7 else f"Top {w['one']} (7 days)",
                  fmt_num(t["so_far"]))
        k3.markdown(f"<div class='rt-kpi-note'>{'' if wk7 else w['so_far'] + ' · '}{t['property']} · <a href='{t['permalink']}' target='_blank'>"
                    "open on Instagram ↗</a></div>", unsafe_allow_html=True)
    else:
        k3.metric(f"Top {w['one']} (7 days)", "–")
    if len(this_wk):
        counts = this_wk.groupby("property").size().sort_values(ascending=False)
        prev_counts = last_wk.groupby("property").size()
        name = counts.index[0]
        k4.metric("Most active property (7 days)", name)
        k4.markdown(f"<div class='rt-kpi-note'>{counts.iloc[0]} posts this week "
                    f"({counts.iloc[0] - int(prev_counts.get(name, 0)):+d} vs prior week)</div>",
                    unsafe_allow_html=True)
    else:
        k4.metric("Most active property (7 days)", "–")

    st.subheader("Comp leaderboard")
    today = datetime.now(s.tz).date()
    cur_wk = today - timedelta(days=today.weekday())
    week_of = (scoped["posted_local"].dt.normalize()
               - pd.to_timedelta(scoped["posted_local"].dt.day_of_week, unit="D")).dt.date
    first_wk = max(min(week_of.min(), cur_wk) if len(week_of) else cur_wk, cur_wk - timedelta(weeks=51))
    weeks = [first_wk + timedelta(weeks=i) for i in range((cur_wk - first_wk).days // 7 + 1)]

    def wk_label(d):
        yr = f", {d + timedelta(days=6):%Y}" if (d + timedelta(days=6)).year != today.year else ""
        return f"{d:%b %-d} – {d + timedelta(days=6):%b %-d}{yr}" + (" (this week)" if d == cur_wk else "")

    wk = st.select_slider("Week", options=weeks, value=cur_wk, format_func=wk_label, key="lb_week",
                          help="Weeks run Monday to Sunday in the report timezone. Drag to flip between weeks.")
    prev_wk = wk - timedelta(weeks=1)
    # oldest post collected per account: weeks before it were never fetched, so they show "–" instead of 0
    oldest = dict(c.execute("SELECT pr.name, MIN(p.posted_at) FROM posts p JOIN properties pr ON pr.id=p.property_id "
                            "GROUP BY pr.id").fetchall())
    st.caption(f"Post counts ({COUNTING[kind()]}) for the week of **{wk_label(wk)}** and the week before; 4-week average is the 4 weeks "
               f"ending with the selected week. {metric_name().capitalize()} medians are for {w['many']} posted in the "
               f"sidebar date range ({f.start:%b %-d} – {f.end:%b %-d}). “–” in a week column means that account's "
               f"history has not been collected back that far yet. ≈ marks {w['many']} whose 24h value came from a single "
               "nearby snapshot. Your own properties (group “Ours”) are highlighted.")
    in_range = f.apply(df_all)
    rows = []
    for (prop, grp), g in scoped.groupby(["property", "grp"]):
        r = in_range[in_range["property"] == prop]
        cats = r["category_label"][r["category"].notna()]
        pw = week_of[g.index]
        since = pd.Timestamp(oldest[prop]).tz_convert(s.tz).date() if oldest.get(prop) else today

        def count(start, n=1, pw=pw, since=since):
            if since > start + timedelta(weeks=n, days=-1):
                return None
            return int(((pw >= start) & (pw < start + timedelta(weeks=n))).sum())

        this_n, prev_n, four_n = count(wk), count(prev_wk), count(wk - timedelta(weeks=3), 4)
        rows.append({
            "Property": prop, "Group": grp,
            "Posts this week": this_n,
            "Week before": prev_n,
            "Change": this_n - prev_n if this_n is not None and prev_n is not None else None,
            "Posts / week (4-wk avg)": round(four_n / 4, 2) if four_n is not None else None,
            f"Median {metric_name()}": med(r, "metric"),
            f"Median {w['so_far']}": med(r, "so_far"),
            w["per1k"]: med(r, "per_1k"),
            "Top category": cats.mode().iloc[0] if len(cats) else "–",
            "Last posted": local_label(g["posted_dt"].max(), s.tz),
            "Posts in range": len(r),
        })
    lb = pd.DataFrame(rows).sort_values(["Posts this week", "Posts / week (4-wk avg)",
                                         f"Median {w['so_far']}"],
                                        ascending=False, na_position="last")

    def hl(row):
        return [f"background-color: {OURS_BG}" if row["Group"] == "Ours" else "" for _ in row]

    def as_text(v, fmt="{:,.0f}"):
        return "–" if v is None or pd.isna(v) else fmt.format(v)

    for col in (f"Median {metric_name()}", f"Median {w['so_far']}", w["per1k"]):
        lb[col] = lb[col].map(fmt_num)  # text so blanks show as "–" (Streamlit ignores Styler number formats)
    for col in ("Posts this week", "Week before"):
        lb[col] = lb[col].map(as_text)
    lb["Change"] = lb["Change"].map(lambda v: as_text(v, "{:+.0f}") if v else as_text(v))
    avg_col = "Posts / week (4-wk avg)"
    lb[avg_col] = lb[avg_col].map(lambda v: as_text(v, "{:.2f}"))
    st.dataframe(lb.style.apply(hl, axis=1), hide_index=True, use_container_width=True,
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
    st.caption(f"{w['Many']} first collected after {local_label(since.to_pydatetime(), s.tz)} · {len(new)} new")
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
                            f"<span class='rt-chip'>{r['format_label']}</span> "
                            f"<span class='rt-chip'>{r['category_label']}</span>  \n"
                            f"<span class='rt-meta'>{w['so_far'].capitalize()}: {value_with_quality(r['so_far'], None)} · "
                            f"[open ↗]({r['permalink']})</span>", unsafe_allow_html=True)
c.close()
