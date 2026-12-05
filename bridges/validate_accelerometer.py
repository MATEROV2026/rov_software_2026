#!/usr/bin/env python3

import math
import statistics

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


NUM_SAMPLES = 500


class AccelerometerValidator(Node):

    def __init__(self):
        super().__init__("accelerometer_validator")

        self.stonefish = {}
        self.raw = {}

        self.differences = []

        self.create_subscription(
            Imu,
            "/materov/imu",
            self.stonefish_callback,
            100
        )

        self.create_subscription(
            Imu,
            "/imu/data_raw",
            self.raw_callback,
            100
        )

        self.get_logger().info(
            "Collecting synchronized accelerometer measurements..."
        )

    @staticmethod
    def stamp(msg):
        return (
            msg.header.stamp.sec,
            msg.header.stamp.nanosec
        )

    @staticmethod
    def accel(msg):
        a = msg.linear_acceleration

        return (a.x, a.y, a.z)

    def stonefish_callback(self, msg):
        self.stonefish[self.stamp(msg)] = self.accel(msg)
        self.match(self.stamp(msg))

    def raw_callback(self, msg):
        self.raw[self.stamp(msg)] = self.accel(msg)
        self.match(self.stamp(msg))

    def match(self, timestamp):

        if timestamp not in self.stonefish:
            return

        if timestamp not in self.raw:
            return

        original = self.stonefish.pop(timestamp)
        measured = self.raw.pop(timestamp)

        difference = tuple(
            measured[i] - original[i]
            for i in range(3)
        )

        self.differences.append(difference)

        # Prevent stale unmatched messages accumulating.
        if len(self.stonefish) > 1000:
            self.stonefish.clear()

        if len(self.raw) > 1000:
            self.raw.clear()

    def finished(self):
        return len(self.differences) >= NUM_SAMPLES

    def report(self):

        axes = list(zip(*self.differences))

        names = ["X", "Y", "Z"]
        expected = [0.03, -0.02, 0.05]

        self.get_logger().info(
            "===== ACCELEROMETER VALIDATION ====="
        )

        for name, values, truth in zip(
            names, axes, expected
        ):

            mean = statistics.mean(values)
            std = statistics.stdev(values)

            self.get_logger().info(
                f"{name}: mean bias = {mean:.6f} m/s², "
                f"expected = {truth:.6f} m/s², "
                f"noise std = {std:.6f} m/s²"
            )


def main():
    rclpy.init()

    node = AccelerometerValidator()

    try:
        while rclpy.ok() and not node.finished():
            rclpy.spin_once(node, timeout_sec=0.1)

        node.report()

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()#!/usr/bin/env python3

import math
import statistics

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


NUM_SAMPLES = 500


class AccelerometerValidator(Node):

    def __init__(self):
        super().__init__("accelerometer_validator")

        self.stonefish = {}
        self.raw = {}

        self.differences = []

        self.create_subscription(
            Imu,
            "/materov/imu",
            self.stonefish_callback,
            100
        )

        self.create_subscription(
            Imu,
            "/imu/data_raw",
            self.raw_callback,
            100
        )

        self.get_logger().info(
            "Collecting synchronized accelerometer measurements..."
        )

    @staticmethod
    def stamp(msg):
        return (
            msg.header.stamp.sec,
            msg.header.stamp.nanosec
        )

    @staticmethod
    def accel(msg):
        a = msg.linear_acceleration

        return (a.x, a.y, a.z)

    def stonefish_callback(self, msg):
        self.stonefish[self.stamp(msg)] = self.accel(msg)
        self.match(self.stamp(msg))

    def raw_callback(self, msg):
        self.raw[self.stamp(msg)] = self.accel(msg)
        self.match(self.stamp(msg))

    def match(self, timestamp):

        if timestamp not in self.stonefish:
            return

        if timestamp not in self.raw:
            return

        original = self.stonefish.pop(timestamp)
        measured = self.raw.pop(timestamp)

        difference = tuple(
            measured[i] - original[i]
            for i in range(3)
        )

        self.differences.append(difference)

        # Prevent stale unmatched messages accumulating.
        if len(self.stonefish) > 1000:
            self.stonefish.clear()

        if len(self.raw) > 1000:
            self.raw.clear()

    def finished(self):
        return len(self.differences) >= NUM_SAMPLES

    def report(self):

        axes = list(zip(*self.differences))

        names = ["X", "Y", "Z"]
        expected = [0.03, -0.02, 0.05]

        self.get_logger().info(
            "===== ACCELEROMETER VALIDATION ====="
        )

        for name, values, truth in zip(
            names, axes, expected
        ):

            mean = statistics.mean(values)
            std = statistics.stdev(values)

            self.get_logger().info(
                f"{name}: mean bias = {mean:.6f} m/s², "
                f"expected = {truth:.6f} m/s², "
                f"noise std = {std:.6f} m/s²"
            )


def main():
    rclpy.init()

    node = AccelerometerValidator()

    try:
        while rclpy.ok() and not node.finished():
            rclpy.spin_once(node, timeout_sec=0.1)

        node.report()

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
