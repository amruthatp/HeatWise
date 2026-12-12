"""Make SYNTHETIC demo runs so you can test the whole software stack before the hardware is ready.
These are NOT measurements. Never present them as real results.

    python software/simulate.py            # writes data/sample/*.csv
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg

# label -> (TEG output factor, cold-side fraction of (T_hot - T_amb))
CASES = {
    "normal": (1.00, 0.25),
    "loose_clamp": (0.50, 0.25),   # poor contact: less power for the same measured dT
    "no_paste": (0.75, 0.25),
    "fan_off": (1.00, 0.50),       # heat sink not cooled: cold side runs hot
}


def simulate_run(label: str, seed: int, n: int = 1100, t_stop_heat: float = 95.0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    teg_factor, cold_frac = CASES[label]
    ta = rng.uniform(26, 32)
    hA = rng.uniform(0.22, 0.28)                          # W/K true loss of the plate
    C = cfg.PLATE_MASS_G / 1000 * cfg.CP_J_PER_KG_K       # J/K
    p_in = hA * (130 - ta)                                # heater power giving ~130 C plateau
    T, Tc, heating = ta, ta, True
    rows = []
    for k in range(n):
        if heating and T >= t_stop_heat:
            heating = False
        T += ((p_in if heating else 0.0) - hA * (T - ta)) / C
        Tc += (ta + cold_frac * (T - ta) - Tc) / 60.0
        dT = max(T - Tc, 0.0)
        v = max(0.04 * dT * teg_factor * (1 + rng.normal(0, 0.02)), 0.0)
        i_ma = v / 10.0 * 1000.0                           # 10 ohm load
        rows.append([k * 1000, T + rng.normal(0, 0.3), Tc + rng.normal(0, 0.1), ta + rng.normal(0, 0.1),
                     v, i_ma, v * i_ma, label])
    return pd.DataFrame(rows, columns=["ms", "t_hot", "t_cold", "t_amb", "v", "i_ma", "p_mw", "label"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(cfg.DATA_SAMPLE))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    plan = {"normal": 6, "loose_clamp": 2, "no_paste": 2, "fan_off": 2}
    seed = 100
    for label, count in plan.items():
        for i in range(1, count + 1):
            seed += 1
            simulate_run(label, seed).round(3).to_csv(out / f"{label}_{i:02d}.csv", index=False)
    print(f"wrote {sum(plan.values())} synthetic runs to {out}")


if __name__ == "__main__":
    main()
