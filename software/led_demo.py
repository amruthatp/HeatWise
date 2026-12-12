import time, pathlib
import pandas as pd
import streamlit as st

RUNS = pathlib.Path(__file__).resolve().parent.parent / "data" / "runs"
st.set_page_config(page_title="HeatWise LED demo", layout="wide")
st.title("HeatWise: heat difference lights the LEDs")
st.caption("Temperatures are measured. LED power/energy are ESTIMATED (assumed 3 mA per LED at 3.3 V).")

files = sorted(RUNS.glob("*.csv"), key=lambda p: p.stat().st_mtime)
if not files:
    st.warning("No run files yet."); st.stop()
f = files[-1]
df = pd.read_csv(f)
for c in ["ms", "t_hot", "t_cold"]:
    df[c] = pd.to_numeric(df[c], errors="coerce")
df = df.dropna(subset=["ms", "t_hot", "t_cold"]).reset_index(drop=True)
if len(df) < 2:
    st.info(f"Waiting for data in {f.name} ..."); time.sleep(2); st.rerun()

df["dT"] = df.t_hot - df.t_cold
state = [False, False, False]
on_hist = []
for d in df.dT:                       # same hysteresis as the ESP32 code
    for k, (hi, lo) in enumerate([(15, 13), (25, 23), (35, 33)]):
        if d >= hi: state[k] = True
        elif d < lo: state[k] = False
    on_hist.append(sum(state))
df["leds_on"] = on_hist
df["est_mw"] = df.leds_on * 3.3 * 3.0          # 3 mA each, mW
dt_h = df.ms.diff().fillna(0) / 3.6e6
energy_mwh = float((df.est_mw * dt_h).sum())

last = df.iloc[-1]
c = st.columns(5)
c[0].metric("Hot plate", f"{last.t_hot:.1f} °C")
c[1].metric("Cold side", f"{last.t_cold:.1f} °C")
c[2].metric("ΔT", f"{last.dT:.1f} °C")
c[3].metric("LEDs on", f"{int(last.leds_on)} / 3")
c[4].metric("Est. energy", f"{energy_mwh:.3f} mWh")

lc = st.columns(3)
for k, (hi, col) in enumerate(zip([15, 25, 35], lc)):
    col.markdown(f"## {'🟢' if state[k] else '⚫'} LED {k+1}")
    col.caption(f"turns on at ΔT ≥ {hi} °C")

df["t"] = (df.ms - df.ms.iloc[0]) / 1000
st.subheader("Temperatures (°C)")
st.line_chart(df.set_index("t")[["t_hot", "t_cold"]])
st.subheader("ΔT and LEDs on")
st.line_chart(df.set_index("t")[["dT", "leds_on"]])
st.caption(f"Reading {f.name}, {len(df)} rows. Refreshes every 3 s.")
time.sleep(3)
st.rerun()
