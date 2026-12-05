#!/usr/bin/env python3

import math
import csv
from collections import OrderedDict
from pathlib import Path

import rclpy
from rclpy.node import Node
from rclpy.time import Time
from rclpy.duration import Duration

from sensor_msgs.msg import Imu
from tf2_ros import Buffer, TransformListener, TransformException


class IMUValidator(Node):

    def __init__(self):
        super().__init__("imu_validator")

        self.target_samples =  500
        self.gravity = 9.81

        self.samples = []
        self.pending = OrderedDict()
        self.finished = False

        self.output_path = (
            Path(__file__).resolve().parent.parent
            / "results"
            / "imu_pitchneg30.csv"
        )

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(
            self.tf_buffer, self
        )

        self.create_subscription(
            Imu, "/materov/imu",
            lambda msg: self.receive("truth", msg), 50
        )

        self.create_subscription(
            Imu, "/imu/data_raw",
            lambda msg: self.receive("raw", msg), 50
        )

        self.create_subscription(
            Imu, "/imu/data_estimated",
            lambda msg: self.receive("calibrated", msg), 50
        )

        # Retry TF lookups if the matching transform
        # has not arrived yet.
        self.create_timer(0.05, self.process_pending)

        self.get_logger().info(
            "IMU validation started. "
            "Collecting 3000 synchronized samples."
        )

    @staticmethod
    def key(msg):
        stamp = msg.header.stamp
        return stamp.sec * 1000000000 + stamp.nanosec

    @staticmethod
    def vector(v):
        return [v.x, v.y, v.z]

    def receive(self, name, msg):

        if self.finished:
            return

        key = self.key(msg)

        if key not in self.pending:
            self.pending[key] = {}

        self.pending[key][name] = msg

        # Prevent unbounded memory growth if one
        # of the topics is missing.
        while len(self.pending) > 1000:
            self.pending.popitem(last=False)

    def gravity_body(self, q):

        x, y, z, w = q.x, q.y, q.z, q.w

        n = math.sqrt(
            x*x + y*y + z*z + w*w
        )

        if n < 1e-12:
            return None

        x /= n
        y /= n
        z /= n
        w /= n

        # Gravity in NED: [0, 0, +9.81].
        # Transform from world to body using R^T.
        return [
            self.gravity * 2.0 * (x*z - w*y),
            self.gravity * 2.0 * (y*z + w*x),
            self.gravity * (
                1.0 - 2.0 * (x*x + y*y)
            )
        ]

    def get_gravity(self, msg):

        try:
            tf = self.tf_buffer.lookup_transform(
                "world_ned",
                "materov/base_link",
                Time.from_msg(msg.header.stamp),
                timeout=Duration(seconds=0.0),
            )

        except TransformException:
            # Keep the sample pending until its
            # timestamped TF becomes available.
            return None

        return self.gravity_body(
            tf.transform.rotation
        )

    def process_pending(self):

        if self.finished:
            return

        completed = []

        for key, group in list(self.pending.items()):

            if not all(
                name in group
                for name in ("truth", "raw", "calibrated")
            ):
                continue

            truth = group["truth"]
            raw = group["raw"]
            calibrated = group["calibrated"]

            gravity = self.get_gravity(truth)

            if gravity is None:
                continue

            # Stonefish angular velocity is the
            # reference gyroscope measurement.
            true_gyro = self.vector(
                truth.angular_velocity
            )

            # Stonefish acceleration is treated as
            # gravity-free, matching our sensor model.
            true_accel = [
                a - g
                for a, g in zip(
                    self.vector(truth.linear_acceleration),
                    gravity
                )
            ]

            raw_gyro = self.vector(
                raw.angular_velocity
            )

            calibrated_gyro = self.vector(
                calibrated.angular_velocity
            )

            raw_accel = self.vector(
                raw.linear_acceleration
            )

            calibrated_accel = self.vector(
                calibrated.linear_acceleration
            )

            self.samples.append({
                "stamp_ns": key,
                "gyro_raw": [
                    raw_gyro[i] - true_gyro[i]
                    for i in range(3)
                ],
                "gyro_cal": [
                    calibrated_gyro[i] - true_gyro[i]
                    for i in range(3)
                ],
                "accel_raw": [
                    raw_accel[i] - true_accel[i]
                    for i in range(3)
                ],
                "accel_cal": [
                    calibrated_accel[i] - true_accel[i]
                    for i in range(3)
                ],
            })

            completed.append(key)

            n = len(self.samples)

            if n % 100 == 0:
                self.get_logger().info(
                    f"Collected {n}/{self.target_samples}"
                )

            if n >= self.target_samples:
                self.finished = True
                break

        for key in completed:
            self.pending.pop(key, None)

        if self.finished:
            self.report()

    @staticmethod
    def statistics(samples, field):

        errors = [s[field] for s in samples]
        n = len(errors)

        mean = [
            sum(e[i] for e in errors) / n
            for i in range(3)
        ]

        rmse = [
            math.sqrt(
                sum(e[i] ** 2 for e in errors) / n
            )
            for i in range(3)
        ]

        std = [
            math.sqrt(
                sum(
                    (e[i] - mean[i]) ** 2
                    for e in errors
                ) / (n - 1)
            )
            for i in range(3)
        ]

        vector_rmse = math.sqrt(
            sum(
                sum(value * value for value in e)
                for e in errors
            ) / n
        )

        bias_norm = math.sqrt(
            sum(value * value for value in mean)
        )

        return mean, std, rmse, vector_rmse, bias_norm

    def report(self):

        print("\n" + "=" * 65)
        print("MATEROV IMU CALIBRATION VALIDATION")
        print("=" * 65)

        print(f"\nSynchronized samples: {len(self.samples)}")

        for sensor, unit in [
            ("gyro", "rad/s"),
            ("accel", "m/s^2"),
        ]:

            raw = self.statistics(
                self.samples, sensor + "_raw"
            )

            cal = self.statistics(
                self.samples, sensor + "_cal"
            )

            print(f"\n{sensor.upper()} ({unit})")
            print("-" * 65)

            print(
                f"{'Axis':<6}"
                f"{'Raw bias':>14}"
                f"{'Cal bias':>14}"
                f"{'Raw RMSE':>14}"
                f"{'Cal RMSE':>14}"
            )

            for i, axis in enumerate("XYZ"):
                print(
                    f"{axis:<6}"
                    f"{raw[0][i]:>+14.6f}"
                    f"{cal[0][i]:>+14.6f}"
                    f"{raw[2][i]:>14.6f}"
                    f"{cal[2][i]:>14.6f}"
                )

            reduction = (
                100.0 * (1.0 - cal[3] / raw[3])
                if raw[3] > 0 else 0.0
            )

            bias_reduction = (
                100.0 * (1.0 - cal[4] / raw[4])
                if raw[4] > 0 else 0.0
            )

            print(
                f"\nRaw vector RMSE:        {raw[3]:.6f}"
            )
            print(
                f"Calibrated vector RMSE: {cal[3]:.6f}"
            )
            print(
                f"Vector RMSE reduction:  {reduction:.2f}%"
            )
            print(
                f"Mean bias reduction:    {bias_reduction:.2f}%"
            )

            print(
                "Residual noise std "
                f"(raw): {[round(x, 6) for x in raw[1]]}"
            )
            print(
                "Residual noise std "
                f"(cal): {[round(x, 6) for x in cal[1]]}"
            )

        # Save every paired error for later plotting.
        self.output_path.parent.mkdir(
            parents=True, exist_ok=True
        )

        fields = ["stamp_ns"]

        for sensor in ("gyro", "accel"):
            for kind in ("raw", "cal"):
                for axis in "xyz":
                    fields.append(
                        f"{sensor}_{kind}_{axis}"
                    )

        with open(self.output_path, "w", newline="") as file:

            writer = csv.DictWriter(
                file, fieldnames=fields
            )

            writer.writeheader()

            for sample in self.samples:

                row = {
                    "stamp_ns": sample["stamp_ns"]
                }

                for sensor in ("gyro", "accel"):
                    for kind in ("raw", "cal"):
                        values = sample[
                            f"{sensor}_{kind}"
                        ]

                        for i, axis in enumerate("xyz"):
                            row[
                                f"{sensor}_{kind}_{axis}"
                            ] = values[i]

                writer.writerow(row)

        print(
            f"\nSaved results to: {self.output_path}"
        )
        print("=" * 65)


def main():

    rclpy.init()
    node = IMUValidator()

    try:
        while rclpy.ok() and not node.finished:
            rclpy.spin_once(
                node, timeout_sec=0.1
            )

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
