#!/usr/bin/env python3

import math
import os
from pathlib import Path

import rclpy
from rclpy.node import Node
from rclpy.time import Time
from rclpy.duration import Duration

from sensor_msgs.msg import Imu
from tf2_ros import Buffer, TransformListener, TransformException


class AccelerometerCalibrator(Node):

    def __init__(self):
        super().__init__("accelerometer_calibrator")

        # Number of stationary samples.
        self.target_samples = 500

        # Gravity in the NED world frame.
        self.gravity = 9.81

        self.world_frame = "world_ned"
        self.body_frame = "materov/base_link"

        # Reject transforms too far from the measurement.
        self.max_tf_age = 0.10

        self.samples = []
        self.finished = False

        # Save calibration alongside this script's
        # parent simulation directory.
        self.output_path = (
            Path(__file__).resolve().parent.parent
            / "calibration"
            / "accel_bias.yaml"
        )

        # TF listener.
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(
            self.tf_buffer,
            self,
        )

        # Subscribe to our simulated raw ICM.
        self.subscription = self.create_subscription(
            Imu,
            "/imu/data_raw",
            self.imu_callback,
            10,
        )

        self.get_logger().info(
            "Accelerometer calibrator started. "
            "Keep MATEROV stationary."
        )

    @staticmethod
    def stamp_seconds(stamp):
        return stamp.sec + stamp.nanosec * 1e-9

    def get_orientation(self, msg):

        sample_time = Time.from_msg(msg.header.stamp)

        try:
            transform = self.tf_buffer.lookup_transform(
                self.world_frame,
                self.body_frame,
                sample_time,
                timeout=Duration(seconds=0.0),
            )

        except TransformException:
            try:
                transform = self.tf_buffer.lookup_transform(
                    self.world_frame,
                    self.body_frame,
                    Time(),
                    timeout=Duration(seconds=0.0),
                )

                age = abs(
                    self.stamp_seconds(msg.header.stamp)
                    - self.stamp_seconds(
                        transform.header.stamp
                    )
                )

                if age > self.max_tf_age:
                    return None

            except TransformException:
                return None

        return transform.transform.rotation

    def gravity_in_body(self, q):

        x, y, z, w = q.x, q.y, q.z, q.w

        norm = math.sqrt(
            x*x + y*y + z*z + w*w
        )

        if norm < 1e-12:
            return None

        x /= norm
        y /= norm
        z /= norm
        w /= norm

        # R^T * [0, 0, +g], where R maps
        # body coordinates into world NED.
        gx = self.gravity * 2.0 * (x*z - w*y)
        gy = self.gravity * 2.0 * (y*z + w*x)
        gz = self.gravity * (
            1.0 - 2.0 * (x*x + y*y)
        )

        return [gx, gy, gz]

    def imu_callback(self, msg):

        if self.finished:
            return

        orientation = self.get_orientation(msg)

        if orientation is None:
            return

        gravity_body = self.gravity_in_body(
            orientation
        )

        if gravity_body is None:
            return

        measured_accel = [
            msg.linear_acceleration.x,
            msg.linear_acceleration.y,
            msg.linear_acceleration.z,
        ]

        # Stationary expected measurement:
        #
        #     f_true = -R^T * gravity
        #
        # Measured:
        #
        #     f_measured = f_true + bias + noise
        #
        # Therefore:
        #
        #     bias_sample = f_measured + R^T * gravity

        bias_sample = [
            measured_accel[i] + gravity_body[i]
            for i in range(3)
        ]

        self.samples.append(bias_sample)

        count = len(self.samples)

        if count % 100 == 0:
            self.get_logger().info(
                f"Collected {count}/{self.target_samples} "
                "samples"
            )

        if count >= self.target_samples:
            self.finish_calibration()

    def finish_calibration(self):

        self.finished = True

        n = len(self.samples)

        mean_bias = [
            sum(sample[i] for sample in self.samples) / n
            for i in range(3)
        ]

        std_dev = []

        for i in range(3):
            variance = sum(
                (sample[i] - mean_bias[i]) ** 2
                for sample in self.samples
            ) / (n - 1)

            std_dev.append(math.sqrt(variance))

        print("\n" + "=" * 55)
        print("ACCELEROMETER CALIBRATION RESULTS")
        print("=" * 55)

        print(f"\nSamples: {n}")

        for i, axis in enumerate(["X", "Y", "Z"]):
            print(
                f"{axis}: bias = {mean_bias[i]:+.7f} m/s^2"
                f"    noise std = {std_dev[i]:.7f} m/s^2"
            )

        print("\nEstimated bias vector:")

        print(
            f"[{mean_bias[0]:+.7f}, "
            f"{mean_bias[1]:+.7f}, "
            f"{mean_bias[2]:+.7f}]"
        )

        # Save calibration.
        self.output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with open(self.output_path, "w") as f:
            f.write("accel_bias:\n")
            f.write(f"  x: {mean_bias[0]:.10f}\n")
            f.write(f"  y: {mean_bias[1]:.10f}\n")
            f.write(f"  z: {mean_bias[2]:.10f}\n")

        print(
            f"\nSaved calibration to: "
            f"{self.output_path}"
        )

        print("=" * 55 + "\n")

def main():
    rclpy.init()
    node = AccelerometerCalibrator()

    try:
        while rclpy.ok() and not node.finished:
            rclpy.spin_once(node, timeout_sec=0.1)

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
