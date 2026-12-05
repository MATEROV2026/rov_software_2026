import csv
from pathlib import Path

import matplotlib.pyplot as plt

path = Path.home() / "materov_sim/results/yaw_drift.csv"

time = []
raw = []
calibrated = []
ground_truth = []

with path.open() as f:
    reader = csv.DictReader(f)

    for row in reader:
        time.append(float(row["time_s"]))
        raw.append(float(row["raw_yaw_deg"]))
        calibrated.append(float(row["calibrated_yaw_deg"]))
        ground_truth.append(
            float(row["ground_truth_relative_yaw_deg"])
        )

plt.figure(figsize=(10, 6))

plt.plot(
    time, raw,
    label="Raw IMU",
    linewidth=2
)

plt.plot(
    time, calibrated,
    label="Calibrated IMU",
    linewidth=2
)

plt.plot(
    time, ground_truth,
    label="Ground Truth",
    linestyle="--",
    linewidth=2
)

plt.xlabel("Time (seconds)")
plt.ylabel("Relative Yaw (degrees)")
plt.title("MATEROV — IMU Yaw Drift Experiment")

plt.legend()
plt.grid(True)
plt.tight_layout()

output = path.parent / "yaw_drift.png"

plt.savefig(output, dpi=200)
plt.show()

print(f"Saved plot to {output}")

