import csv
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt

root = Path.home() / "materov_sim/results"
csv_path = root / "dynamic_yaw.csv"

with csv_path.open() as f:
    rows = list(csv.DictReader(f))

# Group measurements into 0.2 C temperature intervals.
# This smooths the graph without discarding the original data.
bins = defaultdict(lambda: {"raw": [], "cal": []})

for row in rows:
    temperature = float(row["temperature_c"])

    raw_error = float(row["raw_error_deg"])
    calibrated_error = float(row["calibrated_error_deg"])

    bin_temp = round(temperature / 0.2) * 0.2

    bins[bin_temp]["raw"].append(abs(raw_error))
    bins[bin_temp]["cal"].append(abs(calibrated_error))

temperatures = sorted(bins)

raw_errors = [
    sum(bins[t]["raw"]) / len(bins[t]["raw"])
    for t in temperatures
]

calibrated_errors = [
    sum(bins[t]["cal"]) / len(bins[t]["cal"])
    for t in temperatures
]

plt.figure(figsize=(10, 6))

plt.plot(
    temperatures,
    raw_errors,
    label="Raw IMU",
    linewidth=2
)

plt.plot(
    temperatures,
    calibrated_errors,
    label="Constant-bias calibrated IMU",
    linewidth=2
)

plt.xlabel("IMU temperature (°C)")
plt.ylabel("Mean absolute yaw error (degrees)")

plt.title(
    "MATEROV — Yaw Estimation Error vs IMU Temperature"
)

plt.grid(True)
plt.legend()
plt.tight_layout()

output = root / "yaw_error_vs_temperature.png"

plt.savefig(output, dpi=200)
plt.show()

print(f"Saved plot to {output}")
