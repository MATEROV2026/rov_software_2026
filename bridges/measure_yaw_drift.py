#!/usr/bin/env python3

import csv
import math
from pathlib import Path

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


DURATION = 60.0


class YawDriftExperiment(Node):

    def __init__(self):
        super().__init__("yaw_drift_experiment")

        self.pending = {}
        self.start_ns = None
        self.last_ns = None

        self.raw_yaw = 0.0
        self.cal_yaw = 0.0

        self.last_raw_w = None
        self.last_cal_w = None

        self.rows = []
        self.complete = False

        self.create_subscription(
            Imu, "/imu/data_raw",
            lambda msg: self.receive(msg, "raw"), 10
        )

        self.create_subscription(
            Imu, "/imu/data_estimated",
            lambda msg: self.receive(msg, "cal"), 10
        )

        self.get_logger().info(
            "Waiting for synchronized IMU measurements..."
        )

    @staticmethod
    def stamp_ns(msg):
        return (
            msg.header.stamp.sec * 1_000_000_000
            + msg.header.stamp.nanosec
        )

    def receive(self, msg, source):
        if self.complete:
            return

        stamp = self.stamp_ns(msg)

        if stamp == 0:
            self.get_logger().error(
                "IMU has zero timestamps; cannot integrate."
            )
            return

        if self.last_ns is not None and stamp <= self.last_ns:
            return

        if stamp not in self.pending:
            self.pending[stamp] = {}

        self.pending[stamp][source] = msg.angular_velocity.z

        # Wait until both measurements for this timestamp arrive.
        if len(self.pending[stamp]) != 2:
            return

        raw_w = self.pending[stamp]["raw"]
        cal_w = self.pending[stamp]["cal"]

        del self.pending[stamp]

        if self.start_ns is None:
            self.start_ns = stamp
            self.last_ns = stamp
            self.last_raw_w = raw_w
            self.last_cal_w = cal_w

            self.get_logger().info(
                "Recording yaw drift for 60 simulation seconds."
            )
            return

        dt = (stamp - self.last_ns) / 1e9

        if dt <= 0:
            return

        if dt > 1.0:
            self.get_logger().warn(
                f"Large IMU timestamp gap: {dt:.3f}s"
            )

        # Trapezoidal integration
        self.raw_yaw += (
            0.5 * (self.last_raw_w + raw_w) * dt
        )

        self.cal_yaw += (
            0.5 * (self.last_cal_w + cal_w) * dt
        )

        elapsed = (stamp - self.start_ns) / 1e9

        raw_deg = math.degrees(self.raw_yaw)
        cal_deg = math.degrees(self.cal_yaw)

        self.rows.append([
            elapsed,
            raw_deg,
            cal_deg,
            0.0
        ])

        self.last_ns = stamp
        self.last_raw_w = raw_w
        self.last_cal_w = cal_w

        # Prevent pending-message storage from growing indefinitely
        if len(self.pending) > 1000:
            oldest = sorted(self.pending)[:500]
            for key in oldest:
                del self.pending[key]

        if elapsed >= DURATION:
            self.complete = True
            self.finish(elapsed)

    def finish(self, elapsed):

        output_dir = Path.home() / "materov_sim" / "results"
        output_dir.mkdir(parents=True, exist_ok=True)

        path = output_dir / "yaw_drift.csv"

        with path.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "time_s",
                "raw_yaw_deg",
                "calibrated_yaw_deg",
                "ground_truth_relative_yaw_deg"
            ])
            writer.writerows(self.rows)

        raw_error = abs(math.degrees(self.raw_yaw))
        cal_error = abs(math.degrees(self.cal_yaw))

        self.get_logger().info("===== RESULTS =====")
        self.get_logger().info(
            f"Elapsed simulation time: {elapsed:.2f}s"
        )
        self.get_logger().info(
            f"Raw yaw error: {raw_error:.4f} degrees"
        )
        self.get_logger().info(
            f"Calibrated yaw error: {cal_error:.4f} degrees"
        )

        if raw_error > 1e-9:
            improvement = 100 * (1 - cal_error / raw_error)

            self.get_logger().info(
                f"Drift reduction: {improvement:.2f}%"
            )

        self.get_logger().info(f"Saved results to {path}")


def main():
    rclpy.init()
    node = YawDriftExperiment()

    try:
        while rclpy.ok() and not node.complete:
            rclpy.spin_once(node, timeout_sec=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
