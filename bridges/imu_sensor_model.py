

#!/usr/bin/env python3

import copy
import math
import random

import rclpy
from rclpy.node import Node
from rclpy.time import Time
from rclpy.duration import Duration

from sensor_msgs.msg import Imu, Temperature
from tf2_ros import Buffer, TransformListener, TransformException


class SimulatedICM(Node):

    def __init__(self):
        super().__init__("simulated_icm")

        # Reproducible random sequence.
        self.rng = random.Random(42)

        # --------------------------------------------------
        # 1. CONSTANT GYROSCOPE BIAS (rad/s)
        # --------------------------------------------------
        self.gyro_bias = [0.0, 0.0, 0.01]
        self.gyro_noise_std = 0.002

        # --------------------------------------------------
        # 2. TIME-VARYING GYROSCOPE BIAS
        # --------------------------------------------------
        self.gyro_rw_std = 0.00008
        self.gyro_rw_bias = [0.0, 0.0, 0.0]

        # --------------------------------------------------
        # 3. TEMPERATURE-DEPENDENT GYROSCOPE BIAS
        # --------------------------------------------------
        self.reference_temperature = 25.0

        self.temperature_rise = 8.0
        self.temperature_tau = 120.0

        self.gyro_temp_coeff = [
            0.00005,
            -0.00005,
            0.00030,
        ]

        self.temperature_noise_std = 0.05

        # --------------------------------------------------
        # 4. ACCELEROMETER ERRORS
        # --------------------------------------------------
        self.accel_bias = [
            0.03,
            -0.02,
            0.05,
        ]

        self.accel_noise_std = 0.04

        # --------------------------------------------------
        # 5. GRAVITY MODEL
        # --------------------------------------------------
        # Stonefish uses a North-East-Down world frame.
        # Gravity points along world +Z.
        self.gravity = 9.81

        self.world_frame = "world_ned"
        self.body_frame = "materov/base_link"

        # Maximum permitted age when falling back to the
        # latest available transform.
        self.max_tf_age = 0.10

        # --------------------------------------------------
        # 6. SIMULATION TIME
        # --------------------------------------------------
        self.start_time = None
        self.last_time = None

        # --------------------------------------------------
        # 7. TF LISTENER
        # --------------------------------------------------
        self.tf_buffer = Buffer()

        self.tf_listener = TransformListener(
            self.tf_buffer,
            self,
        )

        self.last_tf_warning = None

        # --------------------------------------------------
        # 8. ROS INTERFACES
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
            "temperature drift, accelerometer errors, "
            "and gravity model enabled."
        )

    # --------------------------------------------------
    # HELPERS
    # --------------------------------------------------
    @staticmethod
    def timestamp(msg):
        return (
            msg.header.stamp.sec
            + msg.header.stamp.nanosec * 1e-9
        )

    @staticmethod
    def stamp_seconds(stamp):
        return (
            stamp.sec
            + stamp.nanosec * 1e-9
        )

    def simulated_temperature(self, elapsed):
        return (
            self.reference_temperature
            + self.temperature_rise
            * (1.0 - math.exp(
                -elapsed / self.temperature_tau
            ))
        )

    def warn_tf(self, message):
        # Limit repeated warnings to approximately
        # one every two seconds.
        now = self.get_clock().now().nanoseconds * 1e-9

        if (
            self.last_tf_warning is None
            or now - self.last_tf_warning >= 2.0
            or now < self.last_tf_warning
        ):
            self.get_logger().warn(message)
            self.last_tf_warning = now

    # --------------------------------------------------
    # GET VEHICLE ORIENTATION
    # --------------------------------------------------
    def get_vehicle_orientation(self, msg):

        sample_time = Time.from_msg(msg.header.stamp)

        try:
            # Prefer the transform corresponding to
            # the IMU measurement timestamp.
            transform = self.tf_buffer.lookup_transform(
                self.world_frame,
                self.body_frame,
                sample_time,
                timeout=Duration(seconds=0.0),
            )

        except TransformException:

            # A slightly newer IMU sample may arrive
            # before the matching TF update.
            # Fall back to the latest transform only
            # when it is sufficiently close in time.
            try:
                transform = self.tf_buffer.lookup_transform(
                    self.world_frame,
                    self.body_frame,
                    Time(),
                    timeout=Duration(seconds=0.0),
                )

                age = abs(
                    self.timestamp(msg)
                    - self.stamp_seconds(
                        transform.header.stamp
                    )
                )

                if age > self.max_tf_age:
                    self.warn_tf(
                        f"TF is {age:.3f}s from IMU timestamp; "
                        "skipping sample."
                    )
                    return None

            except TransformException as error:
                self.warn_tf(
                    f"Waiting for vehicle TF: {error}"
                )
                return None

        return transform.transform.rotation

    # --------------------------------------------------
    # GRAVITY IN IMU COORDINATES
    # --------------------------------------------------
    def gravity_in_imu_frame(self, q):

        # Quaternion from body frame to world frame.
        x = q.x
        y = q.y
        z = q.z
        w = q.w

        norm = math.sqrt(
            x*x + y*y + z*z + w*w
        )

        if norm < 1e-12:
            return None

        x /= norm
        y /= norm
        z /= norm
        w /= norm

        # R maps body-frame vectors to world.
        #
        # Gravity in NED:
        #
        #     g_world = [0, 0, +9.81]
        #
        # We need:
        #
        #     g_body = R^T * g_world
        #
        # Since gravity has only a Z component,
        # only the third row of R is required.

        gx = self.gravity * 2.0 * (x*z - w*y)

        gy = self.gravity * 2.0 * (y*z + w*x)

        gz = self.gravity * (
            1.0 - 2.0 * (x*x + y*y)
        )

        return [gx, gy, gz]

    # --------------------------------------------------
    # IMU CALLBACK
    # --------------------------------------------------
    def imu_callback(self, msg):

        current_time = self.timestamp(msg)

        # ----------------------------------------------
        # Obtain orientation and calculate gravity
        # ----------------------------------------------
        orientation = self.get_vehicle_orientation(msg)

        if orientation is None:
            return

        gravity_imu = self.gravity_in_imu_frame(
            orientation
        )

        if gravity_imu is None:
            self.warn_tf("Invalid TF quaternion.")
            return

        # ----------------------------------------------
        # Time initialization
        # ----------------------------------------------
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

        elif dt == 0 and current_time != self.start_time:
            return

        elapsed = max(
            0.0,
            current_time - self.start_time
        )

        self.last_time = current_time

        # ----------------------------------------------
        # Temperature model
        # ----------------------------------------------
        true_temp = self.simulated_temperature(
            elapsed
        )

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

            # ------------------------------------------
            # Gyroscope error model
            # ------------------------------------------
            temperature_bias = (
                self.gyro_temp_coeff[i]
                * temp_change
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

            # ------------------------------------------
            # Accelerometer model
            # ------------------------------------------
            # Specific force = linear acceleration
            #                  - gravity in sensor frame
            #
            # Assumes Stonefish's acceleration does
            # not already include specific force.
            measured_accel.append(
                original_accel[i]
                - gravity_imu[i]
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

        # IMU is aligned with base_link in the scenario.
        # Use an existing TF frame instead of inventing
        # an unconnected "imu_link".
        raw.header.frame_id = self.body_frame

        raw.angular_velocity.x = measured_gyro[0]
        raw.angular_velocity.y = measured_gyro[1]
        raw.angular_velocity.z = measured_gyro[2]

        raw.linear_acceleration.x = measured_accel[0]
        raw.linear_acceleration.y = measured_accel[1]
        raw.linear_acceleration.z = measured_accel[2]

        # Raw IMU does not provide orientation.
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
        # This removes only the known constant gyro bias.
        reference = copy.deepcopy(raw)

        reference.angular_velocity.x -= self.gyro_bias[0]
        reference.angular_velocity.y -= self.gyro_bias[1]
        reference.angular_velocity.z -= self.gyro_bias[2]

        self.reference_pub.publish(reference)

        # ----------------------------------------------
        # Publish temperature
        # ----------------------------------------------
        temp_msg = Temperature()

        temp_msg.header = copy.deepcopy(msg.header)
        temp_msg.header.frame_id = self.body_frame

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
