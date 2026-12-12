"""Train the anomaly model on your NORMAL runs and (optionally) evaluate honestly.

    python software/train.py              # train on every run labelled 'normal' and save models/anomaly.joblib
    python software/train.py --evaluate   # hold out some runs and print the numbers to quote to judges
Searches data/runs first; falls back to data/sample (synthetic) if you have no real runs yet.
"""
import argparse

import numpy as np
import pandas as pd

import config as cfg
import heatwise_ai as hw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--evaluate", action="store_true")
    a = ap.parse_args()

    runs = hw.load_dir(cfg.DATA_RUNS)
    src, tag = "data/runs (real)", "real"
    if not any(r["label"].iloc[0] == "normal" for r in runs):
        runs = hw.load_dir(cfg.DATA_SAMPLE)
        src, tag = "data/sample (SYNTHETIC demo data)", "synthetic"
    normal = [r for r in runs if r["label"].iloc[0] == "normal"]
    if len(normal) < 3:
        raise SystemExit("Need at least 3 runs labelled 'normal'.")
    print(f"source: {src}; {len(runs)} runs, {len(normal)} normal")

    # ---- heat-loss learning
    fits = [hw.fit_cooling(r) for r in normal]
    fits = [f for f in fits if f]
    if fits:
        taus = np.array([f["tau_s"] for f in fits])
        r2 = np.array([f["r2"] for f in fits])
        print(f"cooling fit: tau = {taus.mean():.0f} +/- {taus.std():.0f} s over {len(fits)} runs, mean R2 = {r2.mean():.3f}")
        print(f"  -> put TAU_S {taus.mean():.0f}.0 in firmware/heatwise_esp32/config.h and DEFAULT_TAU_S in software/config.py")

    # ---- train (all normal runs) and save
    bundle = hw.train_anomaly(pd.concat(normal, ignore_index=True), source=tag)
    hw.save_bundle(bundle)
    print(f"saved {hw.MODEL_PATH}  (TEG model: P = {bundle['teg']['a']:.3f}*dTf + {bundle['teg']['b']:.4f}*dTf^2 mW, "
          f"fitted lag {bundle['teg']['lag_s']:.0f} s, allowed band +/-{bundle['teg']['tol'] * 100:.0f}%)")

    if not a.evaluate:
        return

    # ---- honest hold-out evaluation: train on all but the last 2 normal runs
    train_runs, test_normal = normal[:-2], normal[-2:]
    b = hw.train_anomaly(pd.concat(train_runs, ignore_index=True), source=tag)
    tests = test_normal + [r for r in runs if r["label"].iloc[0] != "normal"]
    rows = []
    for r in tests:
        s = hw.score_anomaly(r, b)
        d = hw.diagnose(s, b)
        rows.append({"run": r["run_id"].iloc[0], "label": r["label"].iloc[0], "flagged_%": 100 * d["fraction"],
                     "verdict": d["verdict"], "diagnosis": d["diagnosis"]})
    res = pd.DataFrame(rows)
    print("\nAnomaly detection on held-out runs")
    print(res.to_string(index=False, float_format=lambda x: f"{x:.0f}"))
    is_fault = res["label"] != "normal"
    caught = (res["verdict"] == "FAULT") & is_fault
    false_alarm = (res["verdict"] == "FAULT") & ~is_fault
    print(f"\nfaults caught: {caught.sum()}/{is_fault.sum()}   false alarms: {false_alarm.sum()}/{(~is_fault).sum()}")

    # ---- forecast backtest
    print("\nForecast backtest (horizon %d s, mean abs error in C; lower is better)" % cfg.FORECAST_HORIZON_S)
    for r in test_normal:
        f = hw.fit_cooling(r)
        tau = f["tau_s"] if f else cfg.DEFAULT_TAU_S
        bt = hw.backtest_forecast(r, tau)
        for ph in ("heating", "cooling"):
            if bt and ph in bt:
                m = bt[ph]
                print(f"  {r['run_id'].iloc[0]} {ph:8s}: ours {m['mae_c']:.1f} | linear {m['mae_linear_c']:.1f} | "
                      f"stay-same {m['mae_stay_c']:.1f}  (n={m['n']})")


if __name__ == "__main__":
    main()
