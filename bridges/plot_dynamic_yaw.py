import csv
from pathlib import Path

import matplotlib.pyplot as plt

root = Path.home() / "materov_sim/results"

with (root / "dynamic_yaw.csv").open() as f:
    rows = list(csv.DictReader(f))

t = [float(r["time_s"]) for r in rows]

gt = [float(r["ground_truth_yaw_deg"]) for r in rows]
raw = [float(r["raw_yaw_deg"]) for r in rows]
cal = [float(r["calibrated_yaw_deg"]) for r in rows]

plt.figure(figsize=(10, 6))

plt.plot(
    t, raw,
    label="Raw IMU",
    color="orange",
    linewidth=2,
    alpha=0.8
)

plt.plot(
    t, cal,
    label="Calibrated IMU",
    color="green",
    linewidth=2,
    linestyle="--"
)

plt.plot(
    t, gt,
    label="Stonefish ground truth",
    color="blue",
    linewidth=1.5,
    linestyle=":",
    zorder=5
)

plt.xlabel("Time (seconds)")
plt.ylabel("Relative yaw (degrees)")
plt.title("MATEROV — Dynamic IMU Orientation Tracking")
plt.legend()
plt.grid(True)
plt.tight_layout()

output = root / "dynamic_yaw.png"

plt.savefig(output, dpi=200)
plt.show()

print(f"Saved plot to {output}")
