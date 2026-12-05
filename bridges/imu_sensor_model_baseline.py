#!/usr/bin/env python3

import copy
import random

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


class SimulatedICM(Node):

    def __init__(self):
        super().__init__("simulated_icm")

        # Illustrative values, not measured ICM specifications.
        self.gyro_bias = [0.0, 0.0, 0.01]
        self.gyro_noise_std = 0.002

        self.raw_pub = self.create_publisher(
            Imu, "/imu/data_raw", 10
        )

        self.cal_pub = self.create_publisher(
            Imu, "/imu/data_calibrated", 10
        )

        self.sub = self.create_subscription(
            Imu,
            "/materov/imu",
            self.imu_callback,
            10
        )

        self.get_logger().info("Simulated ICM running")

    def imu_callback(self, msg):

        raw = copy.deepcopy(msg)
        calibrated = copy.deepcopy(msg)

        raw.header.frame_id = "imu_link"
        calibrated.header.frame_id = "imu_link"

        axes = ["x", "y", "z"]

        for i, axis in enumerate(axes):

            true_w = getattr(
                msg.angular_velocity, axis
            )

            measured_w = (
                true_w
                + self.gyro_bias[i]
                + random.gauss(0, self.gyro_noise_std)
            )

            setattr(
                raw.angular_velocity,
                axis,
                measured_w
            )

            corrected_w = (
                measured_w - self.gyro_bias[i]
            )

            setattr(
                calibrated.angular_velocity,
                axis,
                corrected_w
            )

        # Match the real driver: no estimated orientation.
        raw.orientation_covariance[0] = -1.0
        calibrated.orientation_covariance[0] = -1.0

        # This first model adds no accelerometer noise.
        # Report the injected gyro measurement variance.
        for i in (0, 4, 8):
            raw.angular_velocity_covariance[i] = (
                self.gyro_noise_std ** 2
            )
            calibrated.angular_velocity_covariance[i] = (
                self.gyro_noise_std ** 2
            )

        self.raw_pub.publish(raw)
        self.cal_pub.publish(calibrated)


def main():

    rclpy.init()

    node = SimulatedICM()

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
