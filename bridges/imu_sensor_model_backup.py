

import copy
import random

import rclpy
from rclpy.node import Node
#!/usr/bin/env python3

import copy
import math
import random

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu, Temperature


class SimulatedICM(Node):

    def __init__(self):
        super().__init__("simulated_icm")

        # Reproducible random sequence for debugging.
        self.rng = random.Random(42)

        # --------------------------------------------------
        # 1. CONSTANT GYROSCOPE BIAS (rad/s)
        # --------------------------------------------------
        # Keep the same baseline bias as our first experiment.
        self.gyro_bias = [0.0, 0.0, 0.01]

        # Per-sample white noise (rad/s).
        self.gyro_noise_std = 0.002

        # --------------------------------------------------
        # 2. TIME-VARYING GYROSCOPE BIAS
        # --------------------------------------------------
        # Bias random-walk coefficient: rad/s/sqrt(s).
        self.gyro_rw_std = 0.00008

        # Random-walk bias state.
        self.gyro_rw_bias = [0.0, 0.0, 0.0]

        # --------------------------------------------------
        # 3. TEMPERATURE-DEPENDENT GYROSCOPE BIAS
        # --------------------------------------------------
        self.reference_temperature = 25.0  # Celsius

        # Simulate sensor warming from 25 C toward 33 C.
        self.temperature_rise = 8.0
        self.temperature_tau = 120.0  # seconds

        # Bias sensitivity per degree C: rad/s/C.
        self.gyro_temp_coeff = [
            0.00005,
            -0.00005,
            0.00030,
        ]

        self.temperature_noise_std = 0.05

        # --------------------------------------------------
        # 4. ACCELEROMETER ERRORS
        # --------------------------------------------------
        # Constant accelerometer bias (m/s^2).
        self.accel_bias = [
            0.03,
            -0.02,
            0.05,
        ]

        # Per-sample accelerometer noise (m/s^2).
        self.accel_noise_std = 0.04

        # --------------------------------------------------
        # 5. SIMULATION TIME
        # --------------------------------------------------
        self.start_time = None
        self.last_time = None

        # --------------------------------------------------
        # 6. ROS INTERFACES
        # --------------------------------------------------
        self.imu_sub = self.create_subscription(
            Imu,
            "/materov/imu",
            self.imu_callback,
            10,
        )

        self.raw_pub = self.create_publisher(
            Imu,
            "/imu/data_raw",
            10,
        )

        # Reference correction: removes ONLY the known
        # constant bias. It deliberately leaves temperature
        # and random-walk errors in the signal.
        self.reference_pub = self.create_publisher(
            Imu,
            "/imu/data_calibrated",
            10,
        )

        self.temperature_pub = self.create_publisher(
            Temperature,
            "/imu/temperature",
            10,
        )

        self.get_logger().info(
            "Simulated ICM started: gyro bias, random walk, "
            "temperature drift, and accelerometer errors enabled."
        )

    @staticmethod
    def timestamp(msg):
        return (
            msg.header.stamp.sec
            + msg.header.stamp.nanosec * 1e-9
        )

    def simulated_temperature(self, elapsed):
        return (
            self.reference_temperature
            + self.temperature_rise * (
                1.0 - math.exp(
                    -elapsed / self.temperature_tau
                )
            )
        )

    def imu_callback(self, msg):

        current_time = self.timestamp(msg)

        if self.start_time is None:
            self.start_time = current_time
            self.last_time = current_time

        dt = current_time - self.last_time

        if dt < 0:
            self.get_logger().warn(
                "IMU timestamp moved backward; "
                "resetting simulated sensor clock."
            )
            self.start_time = current_time
            self.last_time = current_time
            self.gyro_rw_bias = [0.0, 0.0, 0.0]
            dt = 0.0

        # Skip duplicate or older samples.
        if dt == 0 and current_time != self.start_time:
            return

        elapsed = max(
            0.0,
            current_time - self.start_time
        )

        self.last_time = current_time

        # ----------------------------------------------
        # Temperature model
        # ----------------------------------------------
        true_temp = self.simulated_temperature(elapsed)

        measured_temp = (
            true_temp
            + self.rng.gauss(
                0.0,
                self.temperature_noise_std
            )
        )

        temp_change = (
            true_temp - self.reference_temperature
        )

        # ----------------------------------------------
        # Gyroscope bias random walk
        # ----------------------------------------------
        for i in range(3):
            self.gyro_rw_bias[i] += (
                self.gyro_rw_std
                * math.sqrt(max(dt, 0.0))
                * self.rng.gauss(0.0, 1.0)
            )

        # ----------------------------------------------
        # Read Stonefish measurements
        # ----------------------------------------------
        original_gyro = [
            msg.angular_velocity.x,
            msg.angular_velocity.y,
            msg.angular_velocity.z,
        ]

        original_accel = [
            msg.linear_acceleration.x,
            msg.linear_acceleration.y,
            msg.linear_acceleration.z,
        ]

        measured_gyro = []
        measured_accel = []

        for i in range(3):

            temperature_bias = (
                self.gyro_temp_coeff[i] * temp_change
            )

            total_gyro_bias = (
                self.gyro_bias[i]
                + self.gyro_rw_bias[i]
                + temperature_bias
            )

            measured_gyro.append(
                original_gyro[i]
                + total_gyro_bias
                + self.rng.gauss(
                    0.0,
                    self.gyro_noise_std
                )
            )

            measured_accel.append(
                original_accel[i]
                + self.accel_bias[i]
                + self.rng.gauss(
                    0.0,
                    self.accel_noise_std
                )
            )

        # ----------------------------------------------
        # Publish raw IMU
        # ----------------------------------------------
        raw = copy.deepcopy(msg)

        raw.header.frame_id = "imu_link"

        raw.angular_velocity.x = measured_gyro[0]
        raw.angular_velocity.y = measured_gyro[1]
        raw.angular_velocity.z = measured_gyro[2]

        raw.linear_acceleration.x = measured_accel[0]
        raw.linear_acceleration.y = measured_accel[1]
        raw.linear_acceleration.z = measured_accel[2]

        # No orientation estimate is being generated by
        # this raw sensor model.
        raw.orientation.x = 0.0
        raw.orientation.y = 0.0
        raw.orientation.z = 0.0
        raw.orientation.w = 1.0

        raw.orientation_covariance = [
            -1.0, 0.0, 0.0,
             0.0, 0.0, 0.0,
             0.0, 0.0, 0.0,
        ]

        raw.angular_velocity_covariance = [
            self.gyro_noise_std ** 2, 0.0, 0.0,
            0.0, self.gyro_noise_std ** 2, 0.0,
            0.0, 0.0, self.gyro_noise_std ** 2,
        ]

        raw.linear_acceleration_covariance = [
            self.accel_noise_std ** 2, 0.0, 0.0,
            0.0, self.accel_noise_std ** 2, 0.0,
            0.0, 0.0, self.accel_noise_std ** 2,
        ]

        self.raw_pub.publish(raw)

        # ----------------------------------------------
        # Reference constant-bias correction
        # ----------------------------------------------
        # This is NOT our learned calibration estimator.
        reference = copy.deepcopy(raw)

        reference.angular_velocity.x -= self.gyro_bias[0]
        reference.angular_velocity.y -= self.gyro_bias[1]
        reference.angular_velocity.z -= self.gyro_bias[2]

        self.reference_pub.publish(reference)

        # ----------------------------------------------
        # Publish simulated temperature
        # ----------------------------------------------
        temp_msg = Temperature()

        temp_msg.header = copy.deepcopy(msg.header)
        temp_msg.header.frame_id = "imu_link"

        temp_msg.temperature = measured_temp

        temp_msg.variance = (
            self.temperature_noise_std ** 2
        )

        self.temperature_pub.publish(temp_msg)


def main():
    rclpy.init()

    node = SimulatedICM()

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
