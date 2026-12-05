#!/usr/bin/env python3

import copy
from pathlib import Path

import yaml

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


class IMUCalibration(Node):

    def __init__(self):
        super().__init__("imu_calibration")

        # ----------------------------------------------
        # 1. CONFIGURATION
        # ----------------------------------------------
        self.declare_parameter(
            "input_topic",
            "/imu/data_raw"
        )

        self.declare_parameter(
            "output_topic",
            "/imu/data_estimated"
        )

        self.declare_parameter(
            "calibration_dir",
            str(
                Path(__file__).resolve().parent.parent
                / "calibration"
            )
        )

        input_topic = self.get_parameter(
            "input_topic"
        ).value

        output_topic = self.get_parameter(
            "output_topic"
        ).value

        calibration_dir = Path(
            self.get_parameter("calibration_dir").value
        )

        # ----------------------------------------------
        # 2. LOAD CALIBRATION PARAMETERS
        # ----------------------------------------------
        self.gyro_bias = self.load_bias(
            calibration_dir / "gyro_bias.yaml",
            "gyro_bias"
        )

        self.accel_bias = self.load_bias(
            calibration_dir / "accel_bias.yaml",
            "accel_bias"
        )

        # ----------------------------------------------
        # 3. ROS INTERFACES
        # ----------------------------------------------
        self.subscription = self.create_subscription(
            Imu,
            input_topic,
            self.imu_callback,
            10
        )

        self.publisher = self.create_publisher(
            Imu,
            output_topic,
            10
        )

        # ----------------------------------------------
        # 4. STARTUP INFORMATION
        # ----------------------------------------------
        self.get_logger().info(
            "IMU calibration node started."
        )

        self.get_logger().info(
            f"Input:  {input_topic}"
        )

        self.get_logger().info(
            f"Output: {output_topic}"
        )

        self.get_logger().info(
            "Loaded gyroscope bias: "
            f"{self.gyro_bias}"
        )

        self.get_logger().info(
            "Loaded accelerometer bias: "
            f"{self.accel_bias}"
        )

    # ----------------------------------------------
    # LOAD A BIAS VECTOR FROM YAML
    # ----------------------------------------------
    def load_bias(self, filepath, key):

        if not filepath.is_file():
            raise FileNotFoundError(
                f"Calibration file not found: {filepath}"
            )

        with open(filepath, "r") as file:
            data = yaml.safe_load(file)

        if not isinstance(data, dict) or key not in data:
            raise ValueError(
                f"Missing '{key}' in {filepath}"
            )

        values = data[key]

        bias = [
            float(values["x"]),
            float(values["y"]),
            float(values["z"])
        ]

        self.get_logger().info(
            f"Loaded {filepath}"
        )

        return bias

    # ----------------------------------------------
    # CALIBRATE INCOMING IMU DATA
    # ----------------------------------------------
    def imu_callback(self, msg):

        # Preserve timestamps, frame IDs, orientation
        # metadata, and covariance information.
        calibrated = copy.deepcopy(msg)

        # ------------------------------------------
        # GYROSCOPE CALIBRATION
        # ------------------------------------------
        calibrated.angular_velocity.x -= (
            self.gyro_bias[0]
        )

        calibrated.angular_velocity.y -= (
            self.gyro_bias[1]
        )

        calibrated.angular_velocity.z -= (
            self.gyro_bias[2]
        )

        # ------------------------------------------
        # ACCELEROMETER CALIBRATION
        # ------------------------------------------
        calibrated.linear_acceleration.x -= (
            self.accel_bias[0]
        )

        calibrated.linear_acceleration.y -= (
            self.accel_bias[1]
        )

        calibrated.linear_acceleration.z -= (
            self.accel_bias[2]
        )

        # ------------------------------------------
        # PUBLISH CALIBRATED MEASUREMENTS
        # ------------------------------------------
        self.publisher.publish(calibrated)


def main():

    rclpy.init()

    node = None

    try:
        node = IMUCalibration()
        rclpy.spin(node)

    except KeyboardInterrupt:
        pass

    finally:
        if node is not None:
            node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
