"""HeatWise dashboard.   streamlit run software/dashboard.py"""
import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config as cfg
import heatwise_ai as hw

st.set_page_config(page_title="HeatWise", layout="wide")
st.title("HeatWise: Smart Waste Heat Recovery and Estimation")


@st.cache_data(show_spinner=False)
def load_path(path: str, mtime: float) -> pd.DataFrame:
    return hw.load_csv(path)


# ------------------------------------------------------------------ sidebar: data + constants
sb = st.sidebar
sb.header("Data")
paths = sorted(cfg.DATA_RUNS.glob("*.csv")) + sorted(cfg.DATA_SAMPLE.glob("*.csv"))
runs: dict[str, pd.DataFrame] = {}
for p in paths:
    try:
        tag = "REAL" if p.parent == cfg.DATA_RUNS else "SYNTHETIC"
        runs[f"{p.stem} [{tag}]"] = load_path(str(p), p.stat().st_mtime)
    except Exception as e:
        sb.warning(f"skipped {p.name}: {e}")
for up in sb.file_uploader("Upload run CSV(s)", type="csv", accept_multiple_files=True) or []:
    try:
        runs[f"{up.name} [UPLOADED]"] = hw.load_csv(up, run_id=up.name)
    except Exception as e:
        sb.warning(f"{up.name}: {e}")
if not runs:
    st.info("No data yet. Run `python software/simulate.py` for demo data or log real runs with `software/logger.py`.")
    st.stop()

live = sb.checkbox("Live mode (newest real run, refresh every 5 s)")
names = list(runs)
if live:
    real = sorted(cfg.DATA_RUNS.glob("*.csv"), key=lambda p: p.stat().st_mtime)
    live_names = [n for n in names if real and n.startswith(real[-1].stem)]
    sel = live_names[0] if live_names else names[0]
else:
    sel = sb.selectbox("Run to analyse", names)
df = runs[sel]

sb.header("Constants")
mass = sb.number_input("Plate mass (g)", 1.0, 5000.0, float(cfg.PLATE_MASS_G))
area = sb.number_input("Exposed area (m²)", 0.0005, 5.0, float(cfg.EXPOSED_AREA_M2), format="%.4f")
limit = sb.number_input("Alarm limit (°C)", 40.0, 300.0, float(cfg.ALARM_C))
horizon = sb.number_input("Forecast horizon (s)", 30, 900, int(cfg.FORECAST_HORIZON_S))
cap_f = sb.number_input("Supercapacitor (F)", 0.01, 100.0, float(cfg.SUPERCAP_F))
tariff = sb.number_input("Tariff (₹/kWh)", 1.0, 50.0, float(cfg.TARIFF_INR_PER_KWH))
days = sb.number_input("Operating days / year", 1, 365, int(cfg.OPERATING_DAYS))
if "SYNTHETIC" in sel:
    sb.warning("This run is SYNTHETIC demo data, not a measurement.")

# ------------------------------------------------------------------ models
normal = [d for n, d in runs.items() if d["label"].iloc[0] == "normal" and "SYNTHETIC" not in n]
src = "real"
if not normal:   # no real normal runs yet: fall back to the synthetic demo runs
    normal = [d for d in runs.values() if d["label"].iloc[0] == "normal"]
    src = "synthetic"
bundle = hw.load_bundle()
stale = bundle is None or bundle.get("source") != src
if normal and (sb.button("Retrain anomaly model on 'normal' runs") or stale):
    bundle = hw.train_anomaly(pd.concat(normal, ignore_index=True), source=src)
    hw.save_bundle(bundle)
if bundle is not None:
    sb.caption(f"Anomaly model trained on {bundle.get('source', '?')} data")
cool = hw.fit_cooling(df, mass_g=mass, area_m2=area)
tau = cool["tau_s"] if cool else cfg.DEFAULT_TAU_S
scored = hw.score_anomaly(df, bundle) if bundle else None
diag = hw.diagnose(scored, bundle) if bundle else {"verdict": "n/a", "fraction": 0, "diagnosis": "no model yet"}
fc = hw.forecast_point(df["t"].values, df["t_hot_s"].values, tau, horizon, limit)
eta = hw.measured_conversion(df, cool["hA_W_per_K"]) if cool else None

if bundle is not None and bundle.get("source") == "synthetic" and "SYNTHETIC" not in sel:
    st.error("The fault model was trained on SYNTHETIC data, so the verdict below is not valid for this real run. "
             "Record 8-10 runs labelled 'normal' with software/logger.py, then retrain.")
if df["p_mw"].max() <= 0:
    st.warning("No TEG output was recorded in this run (voltage and current are zero). "
               "Check the INA219 wiring, the test-load mode and that the TEG is connected.")

tabs = st.tabs(["Overview", "Heat-loss learning", "Fault detection", "Forecast", "Opportunity ranking", "Report"])

# ------------------------------------------------------------------ overview
with tabs[0]:
    last = df.iloc[-1]
    c = st.columns(5)
    c[0].metric("Hot plate", f"{last['t_hot_s']:.1f} °C")
    c[1].metric("ΔT hot–cold", f"{last['dT']:.1f} °C")
    c[2].metric("TEG voltage", f"{last['v']:.2f} V")
    c[3].metric("TEG power", f"{last['p_mw']:.0f} mW")
    c[4].metric("Condition", diag["verdict"])
    if last["t_hot_s"] >= limit:
        st.error("Plate is over the alarm limit. Switch the heat source off.")
    f1 = go.Figure()
    for col, nm in [("t_hot_s", "Hot plate"), ("t_cold", "Cold side"), ("t_amb", "Ambient")]:
        f1.add_scatter(x=df["t"], y=df[col], name=nm)
    f1.add_hline(y=limit, line_dash="dash", line_color="red", annotation_text="alarm limit")
    f1.update_layout(title="Temperatures", xaxis_title="time (s)", yaxis_title="°C", height=340, margin=dict(t=40, b=10))
    st.plotly_chart(f1)
    f2 = go.Figure()
    f2.add_scatter(x=df["t"], y=df["p_mw"], name="TEG power (mW)", line=dict(color="green"))
    f2.update_layout(title="Electrical output", xaxis_title="time (s)", yaxis_title="mW", height=260, margin=dict(t=40, b=10))
    st.plotly_chart(f2)
    st.caption(f"Energy delivered into the 10 ohm test load this run: {hw.electrical_energy_mwh(df):.1f} mWh | "
               f"peak {df['p_mw'].max():.0f} mW (test-load mode only; storage is shown below if the supercap is monitored)")
    if df["v_cap"].notna().any() and df["v_cap"].max() > 0.05:
        e_j = 0.5 * cap_f * df["v_cap"].fillna(0) ** 2
        st.metric("Energy stored in supercapacitor now", f"{e_j.iloc[-1]:.2f} J", f"{df['v_cap'].iloc[-1]:.2f} V")
        f3 = go.Figure()
        f3.add_scatter(x=df["t"], y=df["v_cap"], name="supercap voltage", line=dict(color="purple"))
        f3.add_hline(y=5.5, line_dash="dash", line_color="red", annotation_text="5.5 V rating")
        f3.update_layout(title="Supercapacitor voltage", xaxis_title="time (s)", yaxis_title="V", height=240, margin=dict(t=40, b=10))
        st.plotly_chart(f3)
    else:
        st.caption("Supercapacitor voltage is not logged (ENABLE_VCAP is 0 in the firmware, or no divider is wired).")

# ------------------------------------------------------------------ heat-loss learning
with tabs[1]:
    st.subheader("Learn the real heat loss from the cooling curve")
    if not cool:
        st.info("Needs a run that heats up and then cools for at least a minute (heater off).")
    else:
        c = st.columns(4)
        c[0].metric("Time constant τ", f"{cool['tau_s']:.0f} s")
        c[1].metric("Loss conductance hA", f"{cool['hA_W_per_K']:.3f} W/K")
        c[2].metric("Effective h", f"{cool['h_eff']:.1f} W/m²K")
        c[3].metric("Fit R² / RMSE", f"{cool['r2']:.3f} / {cool['rmse_c']:.2f} °C")
        f = go.Figure()
        f.add_scatter(x=cool["t"], y=cool["y"], name="measured", mode="markers", marker=dict(size=4))
        f.add_scatter(x=cool["t"], y=cool["fit"], name="fitted exponential", line=dict(color="red"))
        f.update_layout(xaxis_title="time since heater off (s)", yaxis_title="°C", height=340)
        st.plotly_chart(f)
        st.write(f"The textbook value h ≈ 10 W/m²K was an assumption. Our measured effective value is "
                 f"**{cool['h_eff']:.1f} W/m²K**. It includes heat leaving through the TEG and heat sink, "
                 "so it is specific to this plate and setup.")
        if eta is not None:
            st.write(f"Measured conversion: **{eta * 100:.2f}%** of the lost heat left as electricity "
                     f"(replaces the assumed 2%).")

# ------------------------------------------------------------------ anomaly
with tabs[2]:
    st.subheader("Fault detection against the learned normal behaviour")
    if scored is None:
        st.info("Needs at least one run labelled 'normal' to learn from.")
    else:
        (st.success if diag["verdict"] == "NORMAL" else st.error)(
            f"{diag['verdict']}: {diag['diagnosis']} (flagged {diag['fraction'] * 100:.0f}% of active samples)")
        f = go.Figure()
        f.add_scatter(x=scored["dT_f"], y=scored["p_mw"], mode="markers", name="measured",
                      marker=dict(size=4, color=np.where(scored["anomaly"], "red", "steelblue")))
        xs = np.linspace(0, max(scored["dT_f"].max(), 1), 100)
        m = bundle["teg"]
        ex = m["a"] * xs + m["b"] * xs ** 2
        f.add_scatter(x=xs, y=ex, name="learned normal", line=dict(color="black"))
        f.add_scatter(x=xs, y=ex * (1 - m["tol"]), name="allowed band", line=dict(color="gray", dash="dot"))
        f.add_scatter(x=xs, y=ex * (1 + m["tol"]), showlegend=False, line=dict(color="gray", dash="dot"))
        f.update_layout(xaxis_title=f"ΔT hot–cold, lagged {m['lag_s']:.0f} s (°C)", yaxis_title="TEG power (mW)", height=380)
        st.plotly_chart(f)
        st.caption(f"Model trained on {bundle.get('n_runs', '?')} normal run(s); allowed band ±{m['tol'] * 100:.0f}% around the learned curve.")
        st.caption("Red points disagree with what the model learned from normal runs. "
                   "Try loosening a clamp bolt, removing paste, or switching the fan off.")

# ------------------------------------------------------------------ forecast
with tabs[3]:
    st.subheader(f"Temperature {horizon // 60 if horizon >= 60 else horizon} {'min' if horizon >= 60 else 's'} ahead")
    tmax = float(df["t"].iloc[-1])
    t_sel = st.slider("Make the forecast at time (s)", 60.0, tmax, tmax, step=1.0) if tmax > 61 else tmax
    sub = df[df["t"] <= t_sel]
    fcs = hw.forecast_point(sub["t"].values, sub["t_hot_s"].values, tau, horizon, limit)
    if fcs:
        c = st.columns(3)
        c[0].metric("At selected time", f"{fcs['T_now']:.1f} °C")
        c[1].metric("Forecast", f"{fcs['pred_c']:.1f} °C")
        c[2].metric("Reaches limit in", f"{fcs['t_to_limit_s'] / 60:.1f} min" if fcs["t_to_limit_s"] else "not expected")
        if fcs["pred_c"] >= limit and fcs["T_now"] < limit:
            st.warning("Early warning: the plate is forecast to exceed the limit.")
        ff = go.Figure()
        ff.add_scatter(x=df["t"], y=df["t_hot_s"], name="measured")
        ff.add_scatter(x=[t_sel, t_sel + horizon], y=[fcs["T_now"], fcs["pred_c"]], name="forecast", mode="lines+markers",
                       line=dict(color="red", dash="dash"))
        ff.add_hline(y=limit, line_dash="dot", line_color="red")
        ff.update_layout(xaxis_title="time (s)", yaxis_title="°C", height=320, margin=dict(t=20, b=10))
        st.plotly_chart(ff)
    if tau == cfg.DEFAULT_TAU_S and not cool:
        st.caption("This run has no usable cooling phase, so the forecast uses the default time constant from config.py.")
    bt = hw.backtest_forecast(df, tau, horizon)
    if bt:
        st.write("**Backtest on this run** (mean absolute error, °C, lower is better)")
        rows = [{"phase": k, "ours": v["mae_c"], "plain linear": v["mae_linear_c"], "stay the same": v["mae_stay_c"],
                 "n": v["n"]} for k, v in bt.items() if isinstance(v, dict)]
        st.dataframe(pd.DataFrame(rows).round(1), hide_index=True)
        st.caption("A forecast cannot know when the operator will switch the heat source off, so errors are larger while heating.")

# ------------------------------------------------------------------ ranking
with tabs[4]:
    st.subheader("Which hot surface is worth recovering?")
    st.caption("The table below holds PLACEHOLDER values for typical textile-mill heat sources. "
               "Replace them with surfaces you measured or surveyed (a mill visit, an IR-gun reading, the plant's drawings).")
    base = pd.DataFrame({
        "name": ["Stenter heat-setting exhaust duct", "Boiler flue / economiser casing", "Thermic-fluid heater pipeline",
                 "Dyeing machine (HTHP) vessel wall", "Dryer / drying-cylinder hood", "Hot condensate return line"],
        "surface_c": [140.0, 180.0, 120.0, 95.0, 100.0, 85.0], "ambient_c": [32.0] * 6,
        "area_m2": [12.0, 20.0, 15.0, 8.0, 10.0, 6.0], "hours_per_day": [18.0, 20.0, 20.0, 16.0, 16.0, 20.0],
        "system_cost_inr": [120000.0, 200000.0, 150000.0, 90000.0, 100000.0, 60000.0]})
    assets = st.data_editor(base, num_rows="dynamic")
    c = st.columns(2)
    h_src = c[0].radio("Heat-loss coefficient", ["Learned from our data", "Textbook (10 W/m²K)"],
                       index=0 if cool else 1)
    h_use = cool["h_eff"] if (cool and h_src.startswith("Learned")) else 10.0
    e_src = c[1].radio("Conversion efficiency", ["Measured on prototype", "Scenario"], index=0 if eta else 1)
    eta_use = eta if (eta and e_src.startswith("Measured")) else c[1].slider("Scenario efficiency (%)", 0.5, 8.0, 2.0) / 100
    rk = hw.rank_assets(assets.dropna(), h_use, eta_use, tariff, days)
    show = rk[["name", "priority", "surface_c", "teg_module", "loss_kw", "recoverable_kwh_yr", "saving_inr_yr", "payback_yr"]]
    st.dataframe(show.round(2), hide_index=True)
    st.caption(f"Using h = {h_use:.1f} W/m²K and efficiency = {eta_use * 100:.2f}%. "
               "Estimates scale from a small prototype, so treat them as an order of magnitude for ranking, not a quote.")
    top = rk.iloc[0]["name"] if len(rk) else None

# ------------------------------------------------------------------ report
with tabs[5]:
    summary = {"run": sel, "peak_c": float(df["t_hot_s"].max()), "peak_mw": float(df["p_mw"].max()),
               "energy_mwh": hw.electrical_energy_mwh(df), "verdict": diag["verdict"], "diagnosis": diag["diagnosis"],
               "top_asset": top, "horizon_s": horizon, "eta": eta}
    if cool:
        summary.update(tau_s=cool["tau_s"], r2=cool["r2"], hA=cool["hA_W_per_K"], h_eff=cool["h_eff"])
    if fc:
        summary.update(pred_c=fc["pred_c"], t_to_limit_s=fc["t_to_limit_s"])
    text = hw.build_report(summary)
    st.text(text)
    if st.button("Rewrite for a plant manager (needs ANTHROPIC_API_KEY)"):
        st.write(hw.llm_report(text))

if live:
    time.sleep(5)
    st.rerun()
