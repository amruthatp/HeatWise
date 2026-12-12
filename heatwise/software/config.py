"""HeatWise settings. Edit the physical constants to match YOUR plate."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_RUNS = ROOT / "data" / "runs"      # real logged runs go here
DATA_SAMPLE = ROOT / "data" / "sample"  # synthetic demo runs (simulate.py)
MODELS = ROOT / "models"
DATA_RUNS.mkdir(parents=True, exist_ok=True)
MODELS.mkdir(parents=True, exist_ok=True)

# Aluminium plate 100 x 50 x 5 mm
PLATE_MASS_G = 67.5          # 100*50*5 mm = 25 cm3 x 2.70 g/cm3
CP_J_PER_KG_K = 900.0        # specific heat of aluminium
EXPOSED_AREA_M2 = 0.0065     # top + 4 sides (bottom is covered by the TEGs)

ALARM_C = 100.0              # same as ALARM_C in firmware/config.h
FORECAST_HORIZON_S = 120     # same as FORECAST_H_S in firmware/config.h
DEFAULT_TAU_S = 240.0        # used until you have a fitted tau
ACTIVE_DT_MIN = 5.0          # below this hot-cold difference the TEG is idle

TARIFF_INR_PER_KWH = 8.0
OPERATING_DAYS = 300

# Standard Bi2Te3 modules such as the SP1848-27145 are listed for about 150 C on the hot side.
# Keep a margin: surfaces hotter than this need a high-temperature TEG module.
STANDARD_TEG_MAX_SURFACE_C = 130.0

# Optional supercapacitor monitoring (needs ENABLE_VCAP 1 in firmware/heatwise_esp32/config.h)
SUPERCAP_F = 1.0
