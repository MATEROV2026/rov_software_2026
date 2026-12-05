#!/usr/bin/env python3

import bisect
import csv
import math
import time
from pathlib import Path

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu, Temperature
from nav_msgs.msg import Odometry


DURATION = 180.0

ROOT = Path.home() / "materov_sim"
BIAS_FILE = ROOT / "calibration/gyro_bias.yaml"
OUTPUT = ROOT / "results/dynamic_yaw.csv"


def load_bias(path):
    values = {}

    for line in path.read_text().splitlines():
        if ":" in line:
            key, value = line.strip().split(":", 1)

            if key in ("x", "y", "z"):
                values[key] = float(value.strip())

    return tuple(values[k] for k in ("x", "y", "z"))


def stamp(msg):
    s = msg.header.stamp
    return s.sec + s.nanosec * 1e-9


def normalize(q):
    n = math.sqrt(sum(v * v for v in q))

    if n < 1e-12:
        raise ValueError("Invalid quaternion")

    return tuple(v / n for v in q)


def multiply(a, b):
    w, x, y, z = a
    W, X, Y, Z = b

    return (
        w*W - x*X - y*Y - z*Z,
        w*X + x*W + y*Z - z*Y,
        w*Y - x*Z + y*W + z*X,
        w*Z + x*Y - y*X + z*W,
    )


def integrate(q, omega, dt):
    magnitude = math.sqrt(sum(w*w for w in omega))
    angle = magnitude * dt

    if magnitude < 1e-12:
        return q

    s = math.sin(angle / 2) / magnitude

    dq = (
        math.cos(angle / 2),
        omega[0] * s,
        omega[1] * s,
        omega[2] * s,
    )

    return normalize(multiply(q, dq))


def yaw(q):
    w, x, y, z = q

    return math.atan2(
        2 * (w*z + x*y),
        1 - 2 * (y*y + z*z)
    )


def wrap(angle):
    return math.atan2(
        math.sin(angle),
        math.cos(angle)
    )


def interpolate_q(q0, q1, fraction):
    if sum(a*b for a, b in zip(q0, q1)) < 0:
        q1 = tuple(-v for v in q1)

    return normalize(tuple(
        (1 - fraction)*a + fraction*b
        for a, b in zip(q0, q1)
    ))


class DynamicYawExperiment(Node):

    def __init__(self):
        super().__init__("dynamic_yaw_experiment")

        self.bias = load_bias(BIAS_FILE)

        self.imu = []
        self.odom = []
        self.temperatures = []

        self.start_wall = None

        self.create_subscription(
            Imu,
            "/imu/data_raw",
            self.imu_cb,
            100
        )

        self.create_subscription(
            Odometry,
            "/materov/odometry",
            self.odom_cb,
            100
        )

        self.create_subscription(
            Temperature,
            "/imu/temperature",
            self.temperature_cb,
            100
        )

        self.get_logger().info(
            f"Loaded saved gyro bias: {self.bias}"
        )

        self.get_logger().info(
            "Waiting for IMU, odometry, and temperature..."
        )

    def imu_cb(self, msg):
        if self.start_wall is None:
            self.start_wall = time.monotonic()

        w = msg.angular_velocity

        self.imu.append((
            stamp(msg),
            (w.x, w.y, w.z)
        ))

    def odom_cb(self, msg):
        q = msg.pose.pose.orientation

        self.odom.append((
            stamp(msg),
            normalize((q.w, q.x, q.y, q.z))
        ))

    def temperature_cb(self, msg):
        self.temperatures.append((
            stamp(msg),
            msg.temperature
        ))

    def evaluate(self):

        if len(self.imu) < 2 or len(self.odom) < 2:
            raise RuntimeError(
                "Not enough IMU or odometry samples"
            )

        if not self.temperatures:
            raise RuntimeError(
                "No temperature measurements received"
            )

        imu = sorted(self.imu)
        odom = sorted(self.odom)
        temps = sorted(self.temperatures)

        odom_times = [t for t, _ in odom]
        temp_times = [t for t, _ in temps]
        temp_values = [v for _, v in temps]

        # -----------------------------------
        # Interpolate ground-truth orientation
        # -----------------------------------
        def ground_truth(t):
            i = bisect.bisect_right(odom_times, t)

            if i == 0 or i == len(odom):
                return None

            t0, q0 = odom[i - 1]
            t1, q1 = odom[i]

            if t1 <= t0:
                return None

            f = (t - t0) / (t1 - t0)

            return interpolate_q(q0, q1, f)

        # -----------------------------------
        # Interpolate IMU temperature
        # -----------------------------------
        def temperature_at(t):
            i = bisect.bisect_left(temp_times, t)

            if i == 0 or i >= len(temps):
                return None

            t0 = temp_times[i - 1]
            t1 = temp_times[i]

            v0 = temp_values[i - 1]
            v1 = temp_values[i]

            if t1 <= t0:
                return None

            f = (t - t0) / (t1 - t0)

            return v0 + f * (v1 - v0)

        # Only use timestamps covered by all three streams.
        samples = [
            (t, w) for t, w in imu
            if (
                odom_times[0] < t < odom_times[-1]
                and temp_times[0] < t < temp_times[-1]
            )
        ]

        if len(samples) < 2:
            raise RuntimeError(
                "No overlapping sensor timestamps"
            )

        start_t = samples[0][0]
        q0 = ground_truth(start_t)

        q_raw = q0
        q_cal = q0

        previous_t, previous_w = samples[0]

        previous_angles = None
        continuous = [0.0, 0.0, 0.0]

        rows = []

        # -----------------------------------
        # Integrate gyroscope measurements
        # -----------------------------------
        for t, w in samples:

            dt = t - previous_t

            if dt < 0:
                continue

            # Skip duplicate timestamps.
            if dt == 0 and t != start_t:
                continue

            if dt > 0:
                avg_raw = tuple(
                    (a + b) / 2
                    for a, b in zip(previous_w, w)
                )

                avg_cal = tuple(
                    a - b
                    for a, b in zip(avg_raw, self.bias)
                )

                q_raw = integrate(q_raw, avg_raw, dt)
                q_cal = integrate(q_cal, avg_cal, dt)

            gt_q = ground_truth(t)
            temperature = temperature_at(t)

            if gt_q is None or temperature is None:
                continue

            angles = (
                yaw(gt_q),
                yaw(q_raw),
                yaw(q_cal),
            )

            if previous_angles is not None:
                for i in range(3):
                    continuous[i] += wrap(
                        angles[i] - previous_angles[i]
                    )

            previous_angles = angles
            previous_t = t
            previous_w = w

            gt, raw, cal = continuous

            raw_error = math.degrees(wrap(raw - gt))
            cal_error = math.degrees(wrap(cal - gt))

            rows.append([
                t - start_t,
                math.degrees(gt),
                math.degrees(raw),
                math.degrees(cal),
                raw_error,
                cal_error,
                temperature,
            ])

        if not rows:
            raise RuntimeError(
                "No synchronized measurements"
            )

        # -----------------------------------
        # Save CSV
        # -----------------------------------
        OUTPUT.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with OUTPUT.open("w", newline="") as f:
            writer = csv.writer(f)

            writer.writerow([
                "time_s",
                "ground_truth_yaw_deg",
                "raw_yaw_deg",
                "calibrated_yaw_deg",
                "raw_error_deg",
                "calibrated_error_deg",
                "temperature_c",
            ])

            writer.writerows(rows)

        # -----------------------------------
        # Calculate accuracy metrics
        # -----------------------------------
        raw_errors = [r[4] for r in rows]
        cal_errors = [r[5] for r in rows]

        temperatures = [r[6] for r in rows]

        def rmse(errors):
            return math.sqrt(
                sum(e*e for e in errors) / len(errors)
            )

        raw_rmse = rmse(raw_errors)
        cal_rmse = rmse(cal_errors)

        self.get_logger().info(
            "===== DYNAMIC TEMPERATURE RESULTS ====="
        )

        self.get_logger().info(
            f"Duration: {rows[-1][0]:.2f}s"
        )

        self.get_logger().info(
            f"Temperature range: "
            f"{min(temperatures):.2f} - "
            f"{max(temperatures):.2f} C"
        )

        self.get_logger().info(
            f"Ground-truth yaw change: "
            f"{rows[-1][1]:.3f} deg"
        )

        self.get_logger().info(
            f"Raw final yaw error: "
            f"{raw_errors[-1]:.3f} deg"
        )

        self.get_logger().info(
            f"Calibrated final yaw error: "
            f"{cal_errors[-1]:.3f} deg"
        )

        self.get_logger().info(
            f"Raw RMSE: {raw_rmse:.3f} deg"
        )

        self.get_logger().info(
            f"Calibrated RMSE: {cal_rmse:.3f} deg"
        )

        self.get_logger().info(
            f"Raw maximum error: "
            f"{max(map(abs, raw_errors)):.3f} deg"
        )

        self.get_logger().info(
            f"Calibrated maximum error: "
            f"{max(map(abs, cal_errors)):.3f} deg"
        )

        if raw_rmse > 1e-9:
            improvement = 100 * (
                1 - cal_rmse / raw_rmse
            )

            self.get_logger().info(
                f"RMSE reduction: {improvement:.2f}%"
            )

        self.get_logger().info(
            f"Saved results to {OUTPUT}"
        )


def main():

    rclpy.init()

    node = DynamicYawExperiment()

    try:
        while rclpy.ok():
            rclpy.spin_once(
                node,
                timeout_sec=0.1
            )

            if (
                node.start_wall is not None
                and time.monotonic() - node.start_wall >= DURATION
            ):
                break

        node.evaluate()

    except KeyboardInterrupt:
        node.get_logger().warn(
            "Experiment interrupted"
        )

    except Exception as e:
        node.get_logger().error(str(e))

    finally:
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
