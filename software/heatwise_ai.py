"""HeatWise AI core.

1. fit_cooling            learn the plate's real heat-loss constant from its cooling curve
2. train_anomaly / score  learn the NORMAL dT -> TEG power relation, flag drift, diagnose
3. forecast               physics-informed temperature forecast using the learned tau
4. rank_assets            rank hot surfaces by recoverable energy and payback
"""
from __future__ import annotations

import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import curve_fit
from scipy.signal import lfilter
from sklearn.ensemble import IsolationForest

import config as cfg

RAW = ["ms", "t_hot", "t_cold", "t_amb", "v", "i_ma", "p_mw"]
FEATS = ["t_hot_s", "t_cold", "dT_f", "ratio"]
LAG_GRID = [0, 5, 10, 20, 30, 45, 60, 90, 120]   # seconds, first-order lag candidates
RATIO_MIN_DT = 15.0                              # P/P_expected only trusted above this lagged dT
MODEL_PATH = cfg.MODELS / "anomaly.joblib"


# --------------------------------------------------------------------------- data
def _unwrap_ms(ms: np.ndarray) -> np.ndarray:
    """If the ESP32 rebooted mid-run, millis() restarts at 0. Make the time axis continuous."""
    ms = ms.astype(float).copy()
    pos = np.diff(ms)
    step = float(np.median(pos[pos > 0])) if (pos > 0).any() else 1000.0
    for r in np.where(np.diff(ms) < 0)[0]:
        ms[r + 1:] += (ms[r] - ms[r + 1]) + step
    return ms


def prepare(df: pd.DataFrame, run_id: str = "run", label: str | None = None) -> pd.DataFrame:
    df = df.copy()
    if label is None:
        label = str(df["label"].dropna().iloc[0]) if "label" in df and df["label"].notna().any() else "unknown"
    for c in RAW:
        if c not in df:
            raise ValueError(f"CSV is missing column '{c}'")
        df[c] = pd.to_numeric(df[c], errors="coerce")
    if "v_cap" not in df:
        df["v_cap"] = np.nan                       # optional supercapacitor voltage column
    df["v_cap"] = pd.to_numeric(df["v_cap"], errors="coerce")
    df = df.replace([np.inf, -np.inf], np.nan).dropna(subset=["ms", "t_hot"]).reset_index(drop=True)
    if len(df) < 10:
        raise ValueError("run has too few valid rows")
    for c, what in [("t_cold", "cold-side DS18B20"), ("t_amb", "ambient DS18B20")]:
        if df[c].isna().all():
            raise ValueError(f"no valid '{c}' readings: check the {what} wiring and the 4.7k pull-up")
    df["ms"] = _unwrap_ms(df["ms"].values)
    for c in ["t_cold", "t_amb", "v", "i_ma"]:
        df[c] = df[c].interpolate(limit_direction="both")
    df["v"] = df["v"].fillna(0.0)
    df["i_ma"] = df["i_ma"].fillna(0.0)
    df["p_mw"] = (df["v"] * df["i_ma"]).clip(lower=0)
    df["t"] = (df["ms"] - df["ms"].iloc[0]) / 1000.0
    df["t_hot_s"] = df["t_hot"].rolling(5, center=True, min_periods=1).median()
    df["dT"] = df["t_hot_s"] - df["t_cold"]
    df["label"] = label
    df["run_id"] = run_id
    return df


def load_csv(src, run_id: str | None = None) -> pd.DataFrame:
    df = pd.read_csv(src)
    if run_id is None:
        run_id = Path(str(getattr(src, "name", src))).stem
    return prepare(df, run_id=run_id)


def load_dir(*dirs: Path) -> list[pd.DataFrame]:
    runs = []
    for d in dirs:
        for p in sorted(Path(d).glob("*.csv")):
            try:
                runs.append(load_csv(p))
            except Exception as e:  # skip broken files, keep going
                print(f"skip {p.name}: {e}")
    return runs


def electrical_energy_mwh(df: pd.DataFrame) -> float:
    t, p = df["t"].values, df["p_mw"].values
    return float(np.sum((p[1:] + p[:-1]) / 2 * np.diff(t)) / 3600.0)


# --------------------------------------------------------------------------- 1. heat loss
def cooling_segment(df: pd.DataFrame) -> pd.DataFrame:
    """Part of the run after the last point within 0.5 C of the peak (heater off)."""
    y = df["t_hot_s"].values
    last = int(np.where(y >= y.max() - 0.5)[0][-1])
    return df.iloc[last:]


def fit_cooling(df: pd.DataFrame, mass_g=None, area_m2=None, cp=None) -> dict | None:
    """Fit T(t) = Ta + (T0-Ta) exp(-t/tau) to the cooling curve.
    Returns tau, effective loss conductance hA (W/K) and effective h (W/m2K)."""
    mass_g = mass_g or cfg.PLATE_MASS_G
    area_m2 = area_m2 or cfg.EXPOSED_AREA_M2
    cp = cp or cfg.CP_J_PER_KG_K
    seg = cooling_segment(df)
    if len(seg) < 60:
        return None
    t = seg["t"].values - seg["t"].values[0]
    y = seg["t_hot_s"].values
    ta = float(np.median(df["t_amb"]))
    if y[0] - ta < 10:
        return None

    def f(tt, T0, tau):
        return ta + (T0 - ta) * np.exp(-tt / tau)

    try:
        popt, _ = curve_fit(f, t, y, p0=[y[0], 200.0], bounds=([ta, 5.0], [500.0, 5000.0]))
    except Exception:
        return None
    res = y - f(t, *popt)
    ss_tot = float(np.sum((y - y.mean()) ** 2)) or 1e-9
    C = mass_g / 1000.0 * cp
    hA = C / popt[1]
    return {
        "tau_s": float(popt[1]), "T0": float(popt[0]), "T_amb": ta,
        "r2": float(1 - np.sum(res ** 2) / ss_tot), "rmse_c": float(np.sqrt(np.mean(res ** 2))),
        "C_J_per_K": C, "hA_W_per_K": float(hA), "h_eff": float(hA / area_m2),
        "t": t, "y": y, "fit": f(t, *popt),
    }


def measured_conversion(df: pd.DataFrame, hA: float) -> float | None:
    """Fraction of the lost heat that left as electricity (cooling phase, no heater)."""
    seg = cooling_segment(df)
    seg = seg[(seg["t_hot_s"] - seg["t_amb"]) > 10]
    if len(seg) < 20 or hA <= 0:
        return None
    q = hA * (seg["t_hot_s"] - seg["t_amb"]).mean()
    return float((seg["p_mw"].mean() / 1000.0) / q)


# --------------------------------------------------------------------------- 2. anomaly
def lowpass(x, tau: float, t) -> np.ndarray:
    """Causal first-order lag. The TEG's real dT trails the measured plate-to-heat-sink dT because of thermal mass."""
    x = np.asarray(x, float)
    if tau <= 0 or len(x) < 2:
        return x.copy()
    dt = float(np.median(np.diff(np.asarray(t, float)))) or 1.0
    alpha = 1.0 - np.exp(-dt / tau)
    y, _ = lfilter([alpha], [1.0, -(1.0 - alpha)], x, zi=[(1.0 - alpha) * x[0]])
    return y


def add_lagged_dT(df: pd.DataFrame, tau: float) -> pd.DataFrame:
    out = df.copy()
    parts = []
    for _, g in out.groupby("run_id", sort=False):
        parts.append(pd.Series(lowpass(g["dT"].clip(lower=0), tau, g["t"]), index=g.index))
    out["dT_f"] = pd.concat(parts).reindex(out.index)
    return out


def fit_teg_model(df: pd.DataFrame) -> dict:
    """P_expected = a*dT_f + b*dT_f^2, where dT_f is the lagged dT. The lag is chosen to minimise the
    relative spread of P/P_expected over the normal runs."""
    best = None
    for tau in LAG_GRID:
        d = add_lagged_dT(df, tau)
        fit = d[d["dT_f"] > cfg.ACTIVE_DT_MIN]
        if len(fit) < 20:
            continue
        X = np.c_[fit["dT_f"], fit["dT_f"] ** 2]
        coef, *_ = np.linalg.lstsq(X, fit["p_mw"].values, rcond=None)
        ev = d[d["dT_f"] > RATIO_MIN_DT]
        pred = coef[0] * ev["dT_f"] + coef[1] * ev["dT_f"] ** 2
        r = (ev["p_mw"] / pred.clip(lower=1e-6)).values
        if len(r) < 20:
            continue
        sigma = 1.4826 * np.median(np.abs(r - np.median(r)))
        if best is None or sigma < best["sigma_rel"]:
            best = {"a": float(coef[0]), "b": float(coef[1]), "lag_s": float(tau), "sigma_rel": float(max(sigma, 0.01))}
    if best is None:
        raise ValueError("not enough heated samples (dT > %.0f C) to learn the TEG model" % cfg.ACTIVE_DT_MIN)
    best["tol"] = float(max(0.20, 3.0 * best["sigma_rel"]))   # allowed band around P/P_expected = 1
    return best


def cold_ratio(df: pd.DataFrame) -> float:
    d = df[(df["t_hot_s"] - df["t_amb"]) > 15]
    if d.empty:
        return float("nan")
    return float(np.median((d["t_cold"] - d["t_amb"]) / (d["t_hot_s"] - d["t_amb"])))


def _with_ratio(df: pd.DataFrame, m: dict) -> pd.DataFrame:
    out = add_lagged_dT(df, m["lag_s"])
    out["teg_pred_mw"] = m["a"] * out["dT_f"] + m["b"] * out["dT_f"] ** 2
    ok = out["dT_f"] > RATIO_MIN_DT
    out["ratio"] = np.where(ok, out["p_mw"] / out["teg_pred_mw"].clip(lower=1e-6), 1.0)
    return out


def train_anomaly(df_normal: pd.DataFrame, contamination: float = 0.01, source: str = "real") -> dict:
    teg = fit_teg_model(df_normal)
    d = _with_ratio(df_normal, teg)
    act = d[d["dT_f"] > cfg.ACTIVE_DT_MIN]
    iso = IsolationForest(n_estimators=200, contamination=contamination, random_state=0).fit(act[FEATS])
    return {"iso": iso, "teg": teg, "cold_ratio": cold_ratio(df_normal),
            "n_train": int(len(act)), "n_runs": int(df_normal["run_id"].nunique()), "source": source}


def save_bundle(b: dict, path: Path = MODEL_PATH) -> None:
    joblib.dump(b, path)


def load_bundle(path: Path = MODEL_PATH) -> dict | None:
    if not Path(path).exists():
        return None
    b = joblib.load(path)
    # a model saved by an older version of this code cannot be used: force a retrain
    return b if isinstance(b, dict) and "lag_s" in b.get("teg", {}) else None


def score_anomaly(df: pd.DataFrame, b: dict) -> pd.DataFrame:
    m = b["teg"]
    out = _with_ratio(df, m)
    out["active"] = out["dT_f"] > cfg.ACTIVE_DT_MIN
    out["z"] = (out["ratio"] - 1.0) / m["sigma_rel"]
    ratio_flag = (out["dT_f"] > RATIO_MIN_DT) & ((out["ratio"] - 1.0).abs() > m["tol"])
    iso_flag = pd.Series(False, index=out.index)
    if out["active"].any():
        iso_flag[out["active"]] = b["iso"].predict(out.loc[out["active"], FEATS]) == -1
    raw = out["active"] & (ratio_flag | iso_flag)
    out["anomaly"] = raw.astype(float).rolling(10, min_periods=1).mean() >= 0.6   # needs persistence
    return out


def diagnose(scored: pd.DataFrame, b: dict) -> dict:
    act = scored[scored["active"]]
    if act.empty:
        return {"verdict": "No data", "fraction": 0.0, "diagnosis": "TEG never became active"}
    frac = float(act["anomaly"].mean())
    cr = cold_ratio(scored)
    cold_bad = bool(np.isfinite(cr) and np.isfinite(b["cold_ratio"]) and cr > 1.4 * b["cold_ratio"])
    if cold_bad:   # independent check: heat sink not removing heat, even if power still matches dT
        return {"verdict": "FAULT", "fraction": frac,
                "diagnosis": "Cold side is not cooling (check fan, heat sink contact)"}
    if frac < 0.25:
        return {"verdict": "NORMAL", "fraction": frac, "diagnosis": "Behaviour matches the learned normal pattern"}
    med = float(act.loc[act["dT_f"] > RATIO_MIN_DT, "ratio"].median()) if (act["dT_f"] > RATIO_MIN_DT).any() else 1.0
    tol = b["teg"]["tol"]
    if med < 1 - tol:
        d = "Poor thermal contact (check clamp pressure, thermal paste)"
    elif med > 1 + tol:
        d = "TEG output higher than learned normal (check sensor or INA219 wiring)"
    else:
        d = "Unusual pattern (inspect the setup)"
    return {"verdict": "FAULT", "fraction": frac, "diagnosis": d}


# --------------------------------------------------------------------------- 3. forecast
def forecast_point(t: np.ndarray, y: np.ndarray, tau: float, horizon: float, limit: float | None = None,
                   window: float = 30.0) -> dict | None:
    """T(t+H) = T + slope*tau*(1-exp(-H/tau)), where slope is fitted on the last `window` seconds.
    Same formula runs on the ESP32 (firmware), with tau from config.h."""
    m = t >= t[-1] - window
    if m.sum() < 8:
        return None
    slope = float(np.polyfit(t[m], y[m], 1)[0])
    T = float(np.mean(y[m][-5:]))
    pred = T + slope * tau * (1 - np.exp(-horizon / tau))
    tinf = T + slope * tau
    cross = None
    if limit is not None and T < limit < tinf:
        cross = float(-tau * np.log((tinf - limit) / (tinf - T)))
    return {"T_now": T, "slope_c_per_s": slope, "pred_c": float(pred), "T_inf": float(tinf), "t_to_limit_s": cross}


def backtest_forecast(df: pd.DataFrame, tau: float, horizon: float = None, step: int = 5) -> dict | None:
    """Replay the run, forecast `horizon` seconds ahead at each step, compare with what happened.
    Reported separately while heating and while cooling, against two simple baselines."""
    horizon = horizon or cfg.FORECAST_HORIZON_S
    t, y = df["t"].values, df["t_hot_s"].values
    peak_t = t[int(np.argmax(y))]
    acc = {"heating": ([], [], []), "cooling": ([], [], [])}
    for i in range(45, len(t), step):
        if t[i] + horizon > t[-1]:
            break
        f = forecast_point(t[: i + 1], y[: i + 1], tau, horizon)
        if f is None:
            continue
        j = min(int(np.searchsorted(t, t[i] + horizon)), len(t) - 1)
        a = acc["heating" if t[i] < peak_t else "cooling"]
        a[0].append(abs(f["pred_c"] - y[j]))
        a[1].append(abs(y[i] + f["slope_c_per_s"] * horizon - y[j]))
        a[2].append(abs(y[i] - y[j]))
    out = {"horizon_s": horizon}
    for k, (e, lin, nav) in acc.items():
        if e:
            out[k] = {"mae_c": float(np.mean(e)), "mae_linear_c": float(np.mean(lin)),
                      "mae_stay_c": float(np.mean(nav)), "n": len(e)}
    return out if len(out) > 1 else None


# --------------------------------------------------------------------------- 4. ranking
def band(temp_c: float) -> str:
    return "High" if temp_c > 100 else "Medium" if temp_c >= 50 else "Low"


def rank_assets(assets: pd.DataFrame, h: float, eta: float, tariff: float, days: int) -> pd.DataFrame:
    """assets columns: name, surface_c, ambient_c, area_m2, hours_per_day, system_cost_inr"""
    a = assets.copy()
    a["priority"] = a["surface_c"].apply(band)
    a["teg_module"] = np.where(a["surface_c"] > cfg.STANDARD_TEG_MAX_SURFACE_C, "high-temp TEG needed", "standard (SP1848 class)")
    a["loss_kw"] = h * a["area_m2"] * (a["surface_c"] - a["ambient_c"]).clip(lower=0) / 1000.0
    a["recoverable_kwh_yr"] = a["loss_kw"] * eta * a["hours_per_day"] * days
    a["saving_inr_yr"] = a["recoverable_kwh_yr"] * tariff
    a["payback_yr"] = np.where(a["saving_inr_yr"] > 0, a["system_cost_inr"] / a["saving_inr_yr"], np.inf)
    return a.sort_values("saving_inr_yr", ascending=False).reset_index(drop=True)


# --------------------------------------------------------------------------- report
def build_report(s: dict) -> str:
    L = [f"HeatWise report for run '{s.get('run', '?')}'", ""]
    if s.get("tau_s"):
        L.append(f"Heat loss: the plate cools with a time constant of {s['tau_s']:.0f} s "
                 f"(fit R2 = {s['r2']:.3f}), giving an effective loss of {s['hA']:.3f} W/K "
                 f"(h = {s['h_eff']:.1f} W/m2K, measured, not assumed).")
    if s.get("eta") is not None:
        L.append(f"Conversion: {s['eta'] * 100:.2f}% of the lost heat left as electricity "
                 f"(peak TEG output {s['peak_mw']:.0f} mW, {s['energy_mwh']:.1f} mWh this run).")
    L.append(f"Peak temperature: {s['peak_c']:.1f} C.")
    L.append(f"Condition: {s['verdict']} - {s['diagnosis']}.")
    if s.get("pred_c") is not None:
        L.append(f"Forecast: {s['pred_c']:.1f} C in {s['horizon_s'] / 60:.0f} min"
                 + (f"; alarm limit reached in {s['t_to_limit_s'] / 60:.1f} min." if s.get("t_to_limit_s") else "."))
    if s.get("top_asset"):
        L.append(f"Best recovery candidate (scenario values): {s['top_asset']}.")
    L.append("")
    L.append("Savings figures are estimates that depend on the scenario assumptions entered in the Ranking tab.")
    return "\n".join(L)


def llm_report(text: str) -> str:
    """Optional: rewrite the report for a plant manager. The numbers come from the code above."""
    try:
        import anthropic
        client = anthropic.Anthropic()  # needs ANTHROPIC_API_KEY
        msg = client.messages.create(
            model=os.environ.get("HEATWISE_LLM_MODEL", "claude-sonnet-5-5"), max_tokens=500,
            messages=[{"role": "user", "content":
                       "Rewrite this waste-heat report for a plant manager in under 120 words. "
                       "Do not change or invent any number.\n\n" + text}])
        return msg.content[0].text
    except Exception as e:
        return f"(LLM report unavailable: {e})\n\n{text}"
