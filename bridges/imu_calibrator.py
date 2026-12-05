#!/usr/bin/env python3

import copy

import numpy as np
import rclpy

from rclpy.node import Node
from sensor_msgs.msg import Imu


class IMUCalibrator(Node):

    def __init__(self):
        super().__init__("imu_calibrator")

        self.num_samples = 500

        self.samples = []
        self.bias = None

        self.subscriber = self.create_subscription(
            Imu,
            "/imu/data_raw",
            self.imu_callback,
            10
        )

        self.publisher = self.create_publisher(
            Imu,
            "/imu/data_estimated",
            10
        )

        self.get_logger().info(
            "Collecting 500 stationary IMU samples..."
        )

    def imu_callback(self, msg):

        w = np.array([
            msg.angular_velocity.x,
            msg.angular_velocity.y,
            msg.angular_velocity.z
        ])

        # Calibration phase
        if self.bias is None:

            self.samples.append(w)

            if len(self.samples) >= self.num_samples:

                self.bias = np.mean(
                    self.samples,
                    axis=0
                )

                self.get_logger().info(
                    f"Estimated gyro bias: {self.bias}"
                )

                self.get_logger().info(
                    "Calibration complete!"
                )

            return

        # Normal operation
        corrected = w - self.bias

        output = copy.deepcopy(msg)

        output.angular_velocity.x = float(corrected[0])
        output.angular_velocity.y = float(corrected[1])
        output.angular_velocity.z = float(corrected[2])

        self.publisher.publish(output)


def main():

    rclpy.init()

    node = IMUCalibrator()

    try:
        rclpy.spin(node)

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
