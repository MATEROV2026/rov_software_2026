#!/usr/bin/env python3
"""MATEROV 6-axis IMU orientation estimator (ROS 2 Humble).

Inputs:  sensor_msgs/Imu at /imu/data_estimated (gyro rad/s, accel m/s^2).
Outputs: sensor_msgs/Imu at /imu/data_orientation (original fields plus orientation).

Quaternion represents body -> world_ned. Yaw is relative/unobservable from
6-axis IMU; no Stonefish ground truth or TF is used.
"""
import math

import numpy as np
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


def normalize(x):
    n = float(np.linalg.norm(x))
    return x / n if n > 1e-12 else None


def qmul(a, b):
    w, x, y, z = a
    v, i, j, k = b
    return np.array([
        w*v - x*i - y*j - z*k,
        w*i + x*v + y*k - z*j,
        w*j - x*k + y*v + z*i,
        w*k + x*j - y*i + z*v,
    ], dtype=float)


def rotate_world_to_body(q, v_world):
    q_conj = q * np.array([1., -1., -1., -1.])
    return qmul(qmul(q_conj, np.array([0., *v_world])), q)[1:]


def quaternion_align_vectors(a, b):
    """Unit quaternion rotating vector a onto vector b."""
    a = normalize(a)
    b = normalize(b)
    dot = float(np.clip(np.dot(a, b), -1., 1.))
    if dot < -0.999999:
        axis = np.cross(a, [1., 0., 0.])
        if np.linalg.norm(axis) < 1e-8:
            axis = np.cross(a, [0., 1., 0.])
        return np.array([0., *normalize(axis)])
    return normalize(np.array([1. + dot, *np.cross(a, b)], dtype=float))


class ImuOrientationEstimator(Node):
    def __init__(self):
        super().__init__('imu_orientation_estimator')
        self.declare_parameter('input_topic', '/imu/data_estimated')
        self.declare_parameter('output_topic', '/imu/data_orientation')
        self.declare_parameter('kp', 1.5)
        self.declare_parameter('ki', 0.0)  # start with no integral correction
        self.declare_parameter('gravity', 9.81)
        self.declare_parameter('accel_gate', 1.5)  # reject non-gravity accel
        self.declare_parameter('max_dt', 0.2)

        self.kp = float(self.get_parameter('kp').value)
        self.ki = float(self.get_parameter('ki').value)
        self.gravity = float(self.get_parameter('gravity').value)
        self.accel_gate = float(self.get_parameter('accel_gate').value)
        self.max_dt = float(self.get_parameter('max_dt').value)
        self.integral = np.zeros(3)
        self.q = None  # quaternion in w,x,y,z order
        self.last_stamp_ns = None
        self.publisher = self.create_publisher(
            Imu, str(self.get_parameter('output_topic').value), 10)
        self.subscriber = self.create_subscription(
            Imu, str(self.get_parameter('input_topic').value), self.callback, 10)
        self.get_logger().info('6-axis orientation filter ready; yaw is relative (unobservable).')

    def callback(self, msg):
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        if stamp_ns <= 0:
            return
        omega = np.array([msg.angular_velocity.x,
                          msg.angular_velocity.y,
                          msg.angular_velocity.z], dtype=float)
        acceleration = np.array([msg.linear_acceleration.x,
                                 msg.linear_acceleration.y,
                                 msg.linear_acceleration.z], dtype=float)
        if not np.all(np.isfinite(omega)) or not np.all(np.isfinite(acceleration)):
            return

        accel_norm = float(np.linalg.norm(acceleration))
        valid_gravity = (accel_norm > 1e-6 and
                         abs(accel_norm - self.gravity) <= self.accel_gate)
        # In NED, down is +Z. At rest, specific force points opposite down.
        down_measured_body = -acceleration / accel_norm if valid_gravity else None
        if self.q is None:
            if not valid_gravity:
                return
            # Choose arbitrary initial heading. Gravity fixes tilt, NOT yaw.
            self.q = quaternion_align_vectors(down_measured_body,
                                              np.array([0., 0., 1.]))
            self.last_stamp_ns = stamp_ns
            self.publish(msg)
            self.get_logger().info('Initialized tilt from accelerometer; heading is arbitrary.')
            return

        dt = (stamp_ns - self.last_stamp_ns) * 1e-9
        if dt <= 0.0:
            return
        self.last_stamp_ns = stamp_ns
        if dt > self.max_dt:
            self.integral[:] = 0.0
            self.publish(msg)
            return

        omega_corrected = omega.copy()
        if valid_gravity:
            down_predicted_body = rotate_world_to_body(self.q,
                                                        np.array([0., 0., 1.]))
            # For q mapping body -> world, this cross-product order provides
            # negative feedback on the gravity-direction error.
            error = np.cross(down_measured_body, down_predicted_body)
            if self.ki > 0.0:
                self.integral += self.ki * error * dt
                self.integral = np.clip(self.integral, -0.1, 0.1)
            omega_corrected += self.kp * error + self.integral

        # Integrate body-frame angular velocity with exponential quaternion update.
        rotation = omega_corrected * dt
        angle = float(np.linalg.norm(rotation))
        if angle < 1e-10:
            delta = normalize(np.array([1., *(0.5 * rotation)]))
        else:
            delta = np.array([math.cos(angle / 2.),
                              *(math.sin(angle / 2.) / angle * rotation)])
        self.q = normalize(qmul(self.q, delta))
        self.publish(msg)

    def publish(self, msg):
        result = Imu()
        result.header = msg.header
        result.angular_velocity = msg.angular_velocity
        result.linear_acceleration = msg.linear_acceleration
        result.angular_velocity_covariance = msg.angular_velocity_covariance
        result.linear_acceleration_covariance = msg.linear_acceleration_covariance
        # ROS quaternion message uses x,y,z,w; internally we store w,x,y,z.
        result.orientation.w = float(self.q[0])
        result.orientation.x = float(self.q[1])
        result.orientation.y = float(self.q[2])
        result.orientation.z = float(self.q[3])
        # Orientation estimate exists, but covariance isn't measured yet.
        # Diagonal is a placeholder; tune from empirical tests, not an accuracy claim.
        result.orientation_covariance = [0.0] * 9
        result.orientation_covariance[0] = 0.05
        result.orientation_covariance[4] = 0.05
        result.orientation_covariance[8] = 1e3  # yaw is not absolutely observable
        self.publisher.publish(result)


def main():
    rclpy.init()
    node = ImuOrientationEstimator()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
