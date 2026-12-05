# MATEROV Simulator — Team Handoff
**Last updated:** December 5, 2026  
**Software:** Ubuntu · ROS 2 Humble · Stonefish

## What we have working

- MATEROV robot model and moving test scenario in Stonefish.
- IMU sensor model with realistic noise, gyro/accelerometer bias, and temperature drift.
- Calibration node that compensates for bias and temperature.
- Orientation estimator using gyroscope integration and accelerometer correction.
- Scripts to measure orientation error against Stonefish's ground-truth pose.
- Stonefish and its ROS 2 wrapper rebuilt successfully after a TF-frame modification.

**Previously verified:** The sensor pipeline produced data at about **50 Hz** in earlier working runs.

## What is not working yet

**1. The moving simulator is not publishing the IMU.** The latest check showed **0 publishers** on `/materov/imu`. Its parser log says `Environment settings not defined!`. We have *not* confirmed whether that log error is the only cause.

**2. Orientation tracking is inaccurate during motion.** In a 60-second test, Stonefish rotated about **94°**, while the estimated heading changed about **4°**. A separate test showed about **90° of 3D orientation error**. The exact cause is still unknown; a TF-frame modification did not fix it.

**3. The last CSV was overwritten.** Save each test result under a new filename.

## How to run it

**Use a separate terminal for each program.** In every new terminal, run:

```bash
source /opt/ros/humble/setup.bash
source ~/stonefish_ws/install/setup.bash
```

### Terminal 1 — Start Stonefish

```bash
materov_sim          # preview/visual inspection
```

For the moving IMU test:

```bash
materov_sim_moving   # moving scenario; requires this function in ~/.bashrc
```

If the moving shortcut is unavailable, use:

```bash
ros2 launch stonefish_ros2 simulator.launch.py \
  simulation_data:="$HOME/stonefish_ws/src/stonefish_sim/stonefish_description" \
  scenario_desc:="$HOME/materov_sim/scenarios/materov_moving.scn" \
  rendering_quality:=medium
```

**Check the simulator before starting the rest:**

```bash
ros2 topic info /materov/imu
ros2 topic echo /materov/imu --once
```

Continue only when there is **1 publisher** and an IMU message appears. **This check currently fails for the moving scenario.**

### Terminals 2–4 — Start the sensors

Run one command in each terminal, **in this order**:

**Terminal 2 — Add simulated IMU errors**
```bash
/usr/bin/python3 ~/materov_sim/bridges/imu_sensor_model.py
```

**Terminal 3 — Calibrate the IMU**
```bash
/usr/bin/python3 ~/materov_sim/bridges/imu_calibration_temperature.py
```

**Terminal 4 — Estimate orientation**
```bash
/usr/bin/python3 ~/materov_sim/bridges/imu_orientation_estimator.py
```

### Terminal 5 — Check the pipeline

```bash
ros2 topic hz /imu/data_orientation
```

When everything works, the frequency should be about **50 Hz**.

Data flows like this:

```text
Stonefish (/materov/imu)
  → Sensor model (/imu/data_raw)
  → Calibration (/imu/data_estimated)
  → Orientation estimator (/imu/data_orientation)
```

### Optional — Test orientation accuracy

Only after the moving scenario and sensor pipeline are publishing:

```bash
/usr/bin/python3 ~/materov_sim/bridges/validate_dynamic_orientation.py
```

After the 60-second test, save a copy **before starting another test**:

```bash
cp ~/materov_sim/results/orientation_dynamic.csv \
   ~/materov_sim/results/orientation_$(date +%Y%m%d_%H%M%S).csv
```

## What to do next

1. **Fix the moving scenario startup.** Investigate `~/.ros/log/stonefish_ros2_parser.log`; compare its environment setup against a valid Stonefish example. Confirm `/materov/imu` publishes.
2. **Verify all four sensor topics** produce actual messages (not just that their ROS nodes exist).
3. **Run a fresh orientation test** and save the CSV. Compare the rotation *axes* and *angles* of IMU estimates against TF ground truth.
4. **Resolve the frame mismatch** before tuning the estimator. Recheck whether the recent Stonefish TF modification is correct.

## Common issues

- **ROS Python import errors:** use `/usr/bin/python3` instead of Conda's Python.
- **No sensor messages:** check `/materov/imu` first; downstream nodes cannot work without it.
- **Stopping programs:** use **Ctrl+C**, not Ctrl+Z.
- **Duplicate calibration:** run **only one** calibration script at a time.

**Project files:** `~/materov_sim/scenarios/` (scenarios), `~/materov_sim/bridges/` (sensor scripts), `~/materov_sim/results/` (test results).
