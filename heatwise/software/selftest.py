"""Quick software self-test. Run before the demo and after any code change:

    python software/selftest.py

It checks the AI code against SYNTHETIC data with known answers. A pass means the SOFTWARE is
behaving; it says nothing about your hardware, wiring or real sensor data.
"""
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

import heatwise_ai as hw
import simulate

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


# 1. cooling fit recovers the known heat-loss conductance
errs = []
for seed in (101, 102, 103):
    hA_true = np.random.default_rng(seed)
    hA_true.uniform(26, 32)
    hA_true = hA_true.uniform(0.22, 0.28)
    f = hw.fit_cooling(hw.prepare(simulate.simulate_run("normal", seed), "t"))
    errs.append(abs(f["hA_W_per_K"] - hA_true) / hA_true if f else 1.0)
check("cooling-curve fit recovers known hA", max(errs) < 0.03, f"worst error {100 * max(errs):.1f}%")

# 2. fault detection on synthetic runs (circular test: proves the code runs, not that it works on real data)
normal = [hw.prepare(simulate.simulate_run("normal", 200 + i), f"n{i}") for i in range(6)]
b = hw.train_anomaly(pd.concat(normal[:5], ignore_index=True), source="synthetic")
fa = hw.diagnose(hw.score_anomaly(normal[5], b), b)["verdict"] == "FAULT"
caught = {lab: hw.diagnose(hw.score_anomaly(hw.prepare(simulate.simulate_run(lab, 300), lab), b), b)["verdict"] == "FAULT"
          for lab in ("loose_clamp", "no_paste", "fan_off")}
check("no false alarm on a held-out normal run", not fa)
check("detects loose clamp, missing paste and fan off", all(caught.values()), str(caught))

# 3. forecast formula
t = np.arange(0, 60.0)
y = 30 + 70 * (1 - np.exp(-t / 240.0))            # exact first-order heating curve
fp = hw.forecast_point(t, y, 240.0, 120.0)
truth = 30 + 70 * (1 - np.exp(-(59 + 120) / 240.0))
# the slope is fitted over the last 30 s, so on a curving heating line it lags slightly: about 1 C is expected
check("forecast within 1.5 C of the exact first-order answer", abs(fp["pred_c"] - truth) < 1.5, f"{fp['pred_c']:.1f} vs {truth:.1f} C")

# 4. robustness: ESP32 reboot, sensor glitch, missing probe
d = simulate.simulate_run("normal", 7)
d2 = d.copy()
d2.loc[500:, "ms"] -= 500000
check("time axis survives an ESP32 reboot", bool((np.diff(hw.prepare(d2, "x")["t"]) > 0).all()))
d3 = d.copy()
d3.loc[100:130, "t_hot"] = np.nan
check("thermocouple dropout rows are skipped", len(hw.prepare(d3, "x")) == len(d) - 31)
d4 = d.copy()
d4["t_cold"] = np.nan
try:
    hw.prepare(d4, "x")
    check("missing cold-side probe is reported", False)
except ValueError:
    check("missing cold-side probe is reported", True)

# 5. ranking arithmetic
a = pd.DataFrame({"name": ["a"], "surface_c": [100.0], "ambient_c": [30.0], "area_m2": [10.0],
                  "hours_per_day": [10.0], "system_cost_inr": [10000.0]})
r = hw.rank_assets(a, h=10.0, eta=0.02, tariff=8.0, days=300).iloc[0]
exp_kwh = 10.0 * 10.0 * 70 / 1000 * 0.02 * 10 * 300
check("ranking arithmetic", abs(r["recoverable_kwh_yr"] - exp_kwh) < 1e-6, f"{r['recoverable_kwh_yr']:.1f} kWh/yr")

# 6. model file round trip
with tempfile.TemporaryDirectory() as tmp:
    p = Path(tmp) / "m.joblib"
    hw.save_bundle(b, p)
    check("model save/load", hw.load_bundle(p) is not None)

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
