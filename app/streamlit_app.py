"""Manufacturing OEE & anomaly dashboard.   Run:  streamlit run app/streamlit_app.py"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from mfgkpi import anomaly, oee, pipeline, summary, weekly  # noqa: E402
from mfgkpi import config as C  # noqa: E402

SENSOR_TITLES = {
    "temperature_c": "Temperature (°C)",
    "vibration_mm_s": "Vibration (mm/s)",
    "pressure_bar": "Pressure (bar)",
    "motor_current_a": "Motor current (A)",
}
METHOD_LABELS = {"zscore": "Robust z-score rule", "iforest": "Isolation Forest"}
PROVIDER_LABELS = {
    "auto": "Auto (LLM if API key set)",
    "template": "Template (no LLM)",
    "anthropic": "Anthropic Claude",
}
COLORS = {"Plant": "#9ca3af", "Line-1": "#2563eb", "Line-2": "#f59e0b", "Line-3": "#10b981"}

st.set_page_config(page_title="Manufacturing OEE & Anomaly Dashboard", page_icon="🏭", layout="wide")


@st.cache_data(show_spinner="Loading data (generating it on first run)...")
def load_tables() -> dict[str, pd.DataFrame]:
    return pipeline.load_or_generate()


@st.cache_data(show_spinner="Running anomaly detection...")
def detect(method: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return anomaly.run_detection(load_tables()["sensors"], method)


def pct(x: float) -> str:
    return "n/a" if pd.isna(x) else f"{x:.1%}"


def pts(cur: float, prev: float | None) -> str | None:
    if prev is None or pd.isna(cur) or pd.isna(prev):
        return None
    return f"{(cur - prev) * 100:+.1f} pts"


def pareto_chart(df: pd.DataFrame, cat: str, val: str, title: str, unit: str) -> go.Figure:
    p = oee.pareto(df, cat, val)
    p[cat] = p[cat].str.replace("_", " ")
    fig = go.Figure()
    fig.add_bar(x=p[cat], y=p[val], name=unit, marker_color="#2563eb")
    fig.add_scatter(x=p[cat], y=p["cumulative_share"] * 100, name="Cumulative %", yaxis="y2", mode="lines+markers", line=dict(color="#dc2626"))
    fig.update_layout(
        title=title,
        yaxis=dict(title=unit),
        yaxis2=dict(title="Cumulative %", overlaying="y", side="right", range=[0, 105], tickvals=[0, 25, 50, 75, 100], showgrid=False),
        legend=dict(orientation="h", y=-0.2),
        margin=dict(t=50, b=10),
    )
    return fig


tables = load_tables()
production = oee.add_week_start(tables["production"])
downtime = oee.add_week_start(tables["downtime"])
defects = oee.add_week_start(tables["defects"])
weeks = weekly.available_weeks(tables["production"])

# ---- sidebar -------------------------------------------------------------
st.sidebar.title("Filters")
week = st.sidebar.selectbox(
    "Week (Mon-Sun)", weeks, index=len(weeks) - 1, format_func=lambda w: f"{w:%Y-%m-%d}"
)
line_choice = st.sidebar.multiselect("Lines", C.LINES, default=C.LINES)
if not line_choice:
    st.sidebar.warning("Select at least one line.")
    st.stop()
method = st.sidebar.radio(
    "Anomaly method",
    anomaly.METHODS,
    index=anomaly.METHODS.index(anomaly.DEFAULT_METHOD),
    format_func=lambda m: METHOD_LABELS.get(m, m),
    help="See docs/anomaly_benchmark.md for how the two compare.",
)
st.sidebar.caption(
    "Data is **synthetic** (3 lines, 12 weeks) with deliberately injected faults, "
    "so detector quality can be measured."
)

flagged, events = detect(method)
prev_week = week - pd.Timedelta(days=7)
sel = production[production["line"].isin(line_choice)]
cur = oee.compute_oee(sel[sel["week_start"] == week]).iloc[0]
prev_df = sel[sel["week_start"] == prev_week]
prev = oee.compute_oee(prev_df).iloc[0] if len(prev_df) else None

st.title("🏭 Manufacturing OEE & Anomaly Dashboard")
st.caption(f"Week of {week:%d %b %Y} · {', '.join(line_choice)}")

tab_overview, tab_loss, tab_anom, tab_ai = st.tabs(
    ["Overview", "Downtime & quality", "Anomalies", "Weekly AI summary"]
)

# ---- overview ------------------------------------------------------------
with tab_overview:
    cols = st.columns(4)
    for col, (key, label) in zip(
        cols,
        [("oee", "OEE"), ("availability", "Availability"), ("performance", "Performance"), ("quality", "Quality")],
    ):
        col.metric(label, pct(cur[key]), pts(cur[key], None if prev is None else prev[key]))
    st.caption("Deltas are percentage points versus the previous week.")

    left, right = st.columns([3, 2])
    trend = oee.compute_oee(sel, ["week_start", "line"])
    plant_trend = oee.compute_oee(sel, ["week_start"])
    fig = go.Figure()
    for line in line_choice:
        t = trend[trend["line"] == line]
        fig.add_scatter(x=t["week_start"], y=t["oee"] * 100, name=line, mode="lines+markers", line=dict(color=COLORS[line]))
    fig.add_scatter(x=plant_trend["week_start"], y=plant_trend["oee"] * 100, name="Selection", mode="lines", line=dict(color=COLORS["Plant"], dash="dash"))
    mark = plant_trend[plant_trend["week_start"] == week]
    fig.add_scatter(x=mark["week_start"], y=mark["oee"] * 100, name="Selected week", mode="markers", marker=dict(size=14, color="rgba(220,38,38,0.35)", line=dict(color="#dc2626", width=2)))
    fig.update_layout(title="Weekly OEE (%)", yaxis_title="OEE %", legend=dict(orientation="h", y=-0.2), margin=dict(t=50, b=10))
    left.plotly_chart(fig, width="stretch")

    wk = oee.compute_oee(sel[sel["week_start"] == week], ["line"])
    bars = go.Figure()
    for key, label, color in [("availability", "Availability", "#93c5fd"), ("performance", "Performance", "#fcd34d"), ("quality", "Quality", "#86efac"), ("oee", "OEE", "#a78bfa")]:
        bars.add_bar(x=wk["line"], y=wk[key] * 100, name=label, marker_color=color)
    bars.update_layout(title="OEE factors by line (%)", barmode="group", yaxis=dict(range=[0, 100]), legend=dict(orientation="h", y=-0.2), margin=dict(t=50, b=10))
    right.plotly_chart(bars, width="stretch")

    loss = oee.loss_breakdown(sel[sel["week_start"] == week]).iloc[0]
    h = lambda m: m / 60  # noqa: E731
    wf = go.Figure(
        go.Waterfall(
            x=["Planned time", "Availability loss", "Performance loss", "Quality loss", "Fully productive"],
            measure=["absolute", "relative", "relative", "relative", "total"],
            y=[h(loss["planned_min"]), -h(loss["availability_loss_min"]), -h(loss["performance_loss_min"]), -h(loss["quality_loss_min"]), 0],
            text=[f"{v:,.0f} h" for v in map(h, [loss["planned_min"], loss["availability_loss_min"], loss["performance_loss_min"], loss["quality_loss_min"], loss["fully_productive_min"]])],
            decreasing=dict(marker=dict(color="#ef4444")),
            totals=dict(marker=dict(color="#10b981")),
        )
    )
    wf.update_layout(title="Where the planned time went (hours)", showlegend=False, margin=dict(t=50, b=10))
    st.plotly_chart(wf, width="stretch")

# ---- downtime & quality --------------------------------------------------
with tab_loss:
    dt_sel = downtime[(downtime["week_start"] == week) & downtime["line"].isin(line_choice)]
    de_sel = defects[(defects["week_start"] == week) & defects["line"].isin(line_choice)]
    a, b = st.columns(2)
    if len(dt_sel):
        a.plotly_chart(pareto_chart(dt_sel, "reason", "minutes", "Downtime Pareto (selected week)", "Minutes"), width="stretch")
    if len(de_sel):
        b.plotly_chart(pareto_chart(de_sel, "defect_type", "count", "Defect Pareto (selected week)", "Units"), width="stretch")

    all_def = defects[defects["line"].isin(line_choice)].groupby(["week_start", "defect_type"], as_index=False)["count"].sum()
    stack = go.Figure()
    for dtype in C.DEFECT_TYPES:
        d = all_def[all_def["defect_type"] == dtype]
        stack.add_bar(x=d["week_start"], y=d["count"], name=dtype.replace("_", " "))
    stack.update_layout(title="Defective units per week by type", barmode="stack", legend=dict(orientation="h", y=-0.2), margin=dict(t=50, b=10))
    st.plotly_chart(stack, width="stretch")

    rate = oee.compute_oee(sel, ["week_start", "line"])
    rate["reject_pct"] = (1 - rate["quality"]) * 100
    rf = go.Figure()
    for line in line_choice:
        t = rate[rate["line"] == line]
        rf.add_scatter(x=t["week_start"], y=t["reject_pct"], name=line, mode="lines+markers", line=dict(color=COLORS[line]))
    rf.update_layout(title="Reject rate (%) by week", yaxis_title="% of units rejected", legend=dict(orientation="h", y=-0.2), margin=dict(t=50, b=10))
    st.plotly_chart(rf, width="stretch")

# ---- anomalies -----------------------------------------------------------
with tab_anom:
    week_end = week + pd.Timedelta(days=7)
    c1, c2, c3 = st.columns(3)
    line_for_chart = c1.selectbox("Line", line_choice)
    sensor = c2.selectbox("Sensor", C.SENSORS, format_func=SENSOR_TITLES.get)
    show_truth = c3.checkbox("Show injected faults (simulation ground truth)", value=False)

    s = flagged[(flagged["line"] == line_for_chart) & (flagged["timestamp"] >= week) & (flagged["timestamp"] < week_end)]
    fig = go.Figure()
    fig.add_scatter(x=s["timestamp"], y=s[sensor], mode="lines", name=SENSOR_TITLES[sensor], line=dict(color="#2563eb", width=1))
    hits = s[s["is_anomaly"]]
    fig.add_scatter(x=hits["timestamp"], y=hits[sensor], mode="markers", name="Flagged reading", marker=dict(color="#dc2626", size=5))
    ev = events[(events["line"] == line_for_chart) & (events["start"] >= week) & (events["start"] < week_end)]
    for e in ev.itertuples():
        fig.add_vrect(x0=e.start, x1=e.end, fillcolor="#dc2626", opacity=0.12, line_width=0)
    if show_truth:
        for f in tables["faults"].query("line == @line_for_chart and start < @week_end and end > @week").itertuples():
            fig.add_vrect(x0=f.start, x1=f.end, fillcolor="#6b7280", opacity=0.18, line_width=0, annotation_text=f.fault_type.replace("_", " "), annotation_position="top left")
    fig.update_layout(title=f"{line_for_chart}: {SENSOR_TITLES[sensor]} (red bands = alerts)", legend=dict(orientation="h", y=-0.2), margin=dict(t=50, b=10), height=420)
    st.plotly_chart(fig, width="stretch")

    st.subheader("Alerts this week")
    wk_ev = events[(events["start"] >= week) & (events["start"] < week_end) & events["line"].isin(line_choice)].copy()
    if wk_ev.empty:
        st.info("No alerts in this week for the selected lines.")
    else:
        wk_ev["top_sensor"] = wk_ev["top_sensor"].map(SENSOR_TITLES)
        st.dataframe(
            wk_ev[["line", "start", "end", "duration_min", "top_sensor", "peak_score"]].rename(columns={"top_sensor": "most deviating sensor"}),
            width="stretch",
            hide_index=True,
        )

    st.subheader("Detector scorecard (whole 12 weeks vs injected faults)")
    m = anomaly.evaluate(flagged, events, tables["faults"])
    k = st.columns(4)
    k[0].metric("Faults caught", f"{m['faults_detected']}/{m['faults']}", f"{m['event_recall']:.0%} recall", delta_color="off")
    k[1].metric("False alerts / week", f"{m['false_alerts_per_week']:.2f}")
    k[2].metric("Point F1", f"{m['point_f1']:.2f}")
    k[3].metric("Median detection delay", f"{m['median_detection_delay_min']:.0f} min")
    st.caption("Simulated data only: this shows the pipeline works, not how it would perform on a real plant.")

# ---- AI summary ----------------------------------------------------------
with tab_ai:
    st.markdown(
        "The summary is written from a fixed set of weekly KPI facts (always **plant-wide**, "
        "independent of the line filter). Every number in the text is checked against those facts."
    )
    provider = st.radio(
        "Writer",
        ["auto", "template", "anthropic"],
        horizontal=True,
        format_func=lambda p: PROVIDER_LABELS.get(p, p),
    )
    facts = weekly.weekly_facts(tables["production"], tables["downtime"], tables["defects"], events, week)
    if st.button("Generate summary", type="primary"):
        with st.spinner("Writing summary..."):
            st.session_state["summary"] = (week, method, summary.generate_summary(facts, provider=provider))

    stored = st.session_state.get("summary")
    if stored and stored[0] == week and stored[1] == method:
        result = stored[2]
        st.info(result.text)
        badge = "✅ every number verified against the KPI facts" if result.grounded else "⚠️ not verified"
        who = f"{result.provider}" + (f" ({result.model})" if result.provider == "anthropic" else "")
        st.caption(f"Written by: {who} · {badge}")
        if result.note:
            st.warning(result.note)
        st.download_button("Download as Markdown", pipeline.render_report(facts, result), file_name=f"weekly_{facts['week_start']}.md")
    else:
        st.caption("Press the button to generate a summary for the selected week.")
    with st.expander("Facts given to the writer (JSON)"):
        st.json(facts)
