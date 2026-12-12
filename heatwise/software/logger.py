"""Log the ESP32 serial stream into a CSV for the AI part.

    python software/logger.py --port COM5 --label normal
    python software/logger.py --port /dev/ttyUSB0 --label loose_clamp --duration 1200

Labels used for training/evaluation: normal, loose_clamp, no_paste, fan_off (or anything you like).
Record ~10 normal runs first, then a few runs per fault. Press Ctrl+C to stop and save.
"""
import argparse
import csv
import time
from datetime import datetime

import serial
from serial.tools import list_ports

import config as cfg

HEADER = ["ms", "t_hot", "t_cold", "t_amb", "v", "i_ma", "p_mw", "v_cap", "label"]   # v_cap is blank if not monitored


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", help="e.g. COM5 or /dev/ttyUSB0 (auto-detect if omitted)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--label", default="normal")
    ap.add_argument("--duration", type=float, default=0, help="seconds, 0 = until Ctrl+C")
    ap.add_argument("--out", default=str(cfg.DATA_RUNS))
    ap.add_argument("--loads", type=int, choices=[0, 1, 2, 3], help="switch this many load LEDs on after the ESP32 starts")
    a = ap.parse_args()

    port = a.port
    if not port:
        ports = list(list_ports.comports())
        if not ports:
            raise SystemExit("No serial port found. Plug in the ESP32 or pass --port.")
        port = ports[0].device
        print("using", port)

    path = f"{a.out}/{datetime.now():%Y%m%d_%H%M%S}_{a.label}.csv"
    n, t0 = 0, time.time()
    with serial.serial_for_url(port, baudrate=a.baud, timeout=2) as ser, open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        print(f"logging to {path}  (Ctrl+C to stop)")
        if a.loads is not None:
            time.sleep(2.5)                      # opening the port resets the ESP32; wait for it to boot
            ser.write(str(a.loads).encode())
        try:
            while a.duration <= 0 or time.time() - t0 < a.duration:
                line = ser.readline().decode(errors="ignore").strip()
                if not line or line.startswith("#"):
                    if line:
                        print(line)
                    continue
                parts = line.split(",")
                if len(parts) not in (7, 8):     # 7 columns, or 8 when the firmware has ENABLE_VCAP 1
                    continue
                try:
                    vals = [float(x) for x in parts]
                except ValueError:
                    continue
                w.writerow(vals[:7] + [vals[7] if len(vals) == 8 else "", a.label])
                fh.flush()
                n += 1
                if n % 10 == 0:
                    print(f"{n:5d} rows | hot {vals[1]:6.1f} C | cold {vals[2]:6.1f} C | {vals[6]:7.1f} mW")
        except KeyboardInterrupt:
            pass
    print(f"saved {n} rows -> {path}")


if __name__ == "__main__":
    main()
