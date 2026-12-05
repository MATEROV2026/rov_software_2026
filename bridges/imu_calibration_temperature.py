#!/usr/bin/env python3
"""MATEROV ROS 2 temperature-aware IMU calibration.

Inputs:
  /imu/data_raw       sensor_msgs/msg/Imu
  /imu/temperature    sensor_msgs/msg/Temperature
Files:
  ~/materov_sim/calibration/gyro_bias.yaml
  ~/materov_sim/calibration/accel_bias.yaml
Output:
  /imu/data_estimated sensor_msgs/msg/Imu

Gyro: omega_cal = omega_raw - b_g(T_ref) - K_T*(T - T_ref)
Accel: a_cal = a_raw - b_a

Defaults match our *simulated* ICM sensor. They are NOT real IMU coefficients.
The reference gyro bias must be determined at (or adjusted to) T_ref.
"""
from pathlib import Path
import math
import time

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu, Temperature
import yaml


def load_vector(path, group):
    with open(path, 'r', encoding='utf-8') as stream:
        data = yaml.safe_load(stream)
    if not isinstance(data, dict) or not isinstance(data.get(group), dict):
        raise ValueError(f'{path} must contain {group}: {{x: ..., y: ..., z: ...}}')
    result = []
    for axis in ('x', 'y', 'z'):
        value = float(data[group][axis])
        if not math.isfinite(value):
            raise ValueError(f'Nonfinite {group}.{axis} in {path}')
        result.append(value)
    return result


class TemperatureAwareImuCalibration(Node):
    def __init__(self):
        super().__init__('imu_calibration')
        base = Path.home() / 'materov_sim' / 'calibration'
        self.declare_parameter('gyro_bias_file', str(base / 'gyro_bias.yaml'))
        self.declare_parameter('accel_bias_file', str(base / 'accel_bias.yaml'))
        self.declare_parameter('imu_topic', '/imu/data_raw')
        self.declare_parameter('temperature_topic', '/imu/temperature')
        self.declare_parameter('output_topic', '/imu/data_estimated')
        self.declare_parameter('reference_temperature_c', 25.0)
        self.declare_parameter('gyro_temp_coeff_rad_s_per_c', [0.00005, -0.00005, 0.00030])
        self.declare_parameter('max_temperature_age_s', 1.0)

        self.gyro_bias = load_vector(
            Path(str(self.get_parameter('gyro_bias_file').value)), 'gyro_bias')
        self.accel_bias = load_vector(
            Path(str(self.get_parameter('accel_bias_file').value)), 'accel_bias')
        self.t_ref = float(self.get_parameter('reference_temperature_c').value)
        self.k_t = [float(v) for v in
                    self.get_parameter('gyro_temp_coeff_rad_s_per_c').value]
        self.max_temp_age = float(self.get_parameter('max_temperature_age_s').value)
        if len(self.k_t) != 3 or not all(math.isfinite(v) for v in self.k_t):
            raise ValueError('gyro_temp_coeff_rad_s_per_c needs 3 finite elements')
        if not math.isfinite(self.t_ref) or self.max_temp_age <= 0:
            raise ValueError('Invalid reference temperature or max_temperature_age_s')

        self.last_temperature = None
        self.last_temp_received_monotonic = None
        self.temp_warning_issued = False
        self.last_log_monotonic = 0.0
        self.used_temperature_samples = 0
        self.static_only_samples = 0

        self.pub = self.create_publisher(
            Imu, str(self.get_parameter('output_topic').value), 10)
        self.temp_sub = self.create_subscription(
            Temperature,
            str(self.get_parameter('temperature_topic').value),
            self.temperature_callback, 10)
        self.imu_sub = self.create_subscription(
            Imu, str(self.get_parameter('imu_topic').value), self.imu_callback, 10)
        self.get_logger().info(
            'Temperature-aware IMU calibration active. '
            f'Gyro bias at {self.t_ref:.2f} C: {self.gyro_bias}; '
            f'K_T (rad/s/C): {self.k_t}; accel bias: {self.accel_bias}. '
            'Output: /imu/data_estimated')
        self.get_logger().warn(
            'The saved gyro_bias.yaml must represent bias at the reference '
            'temperature; otherwise an offset remains. Coefficients are SIMULATION defaults.')

    def temperature_callback(self, msg):
        temperature = float(msg.temperature)
        if math.isfinite(temperature) and -40.0 < temperature < 125.0:
            self.last_temperature = temperature
            self.last_temp_received_monotonic = time.monotonic()
            self.temp_warning_issued = False

    def imu_callback(self, msg):
        now = time.monotonic()
        has_fresh_temp = (
            self.last_temperature is not None
            and self.last_temp_received_monotonic is not None
            and now - self.last_temp_received_monotonic <= self.max_temp_age)
        if not has_fresh_temp and not self.temp_warning_issued:
            self.get_logger().warn(
                'No recent /imu/temperature; publishing static-bias-only correction '
                'until temperature becomes available.')
            self.temp_warning_issued = True

        delta_t = (self.last_temperature - self.t_ref) if has_fresh_temp else 0.0
        output = Imu()
        # Keep original ROS stamp and frame; keep accel-specific-force signal.
        output.header = msg.header
        output.orientation = msg.orientation
        output.orientation_covariance = msg.orientation_covariance
        output.angular_velocity_covariance = msg.angular_velocity_covariance
        output.linear_acceleration_covariance = msg.linear_acceleration_covariance

        for i, axis in enumerate(('x', 'y', 'z')):
            gyro_raw = float(getattr(msg.angular_velocity, axis))
            accel_raw = float(getattr(msg.linear_acceleration, axis))
            setattr(output.angular_velocity, axis,
                    gyro_raw - self.gyro_bias[i] - self.k_t[i] * delta_t)
            setattr(output.linear_acceleration, axis,
                    accel_raw - self.accel_bias[i])

        self.pub.publish(output)
        if has_fresh_temp:
            self.used_temperature_samples += 1
        else:
            self.static_only_samples += 1
        if now - self.last_log_monotonic >= 10.0:
            if has_fresh_temp:
                correction = [k * delta_t for k in self.k_t]
                self.get_logger().info(
                    f'T={self.last_temperature:.2f} C; dT={delta_t:+.2f} C; '
                    f'additional gyro correction (rad/s): '
                    f'[{correction[0]:+.6f}, {correction[1]:+.6f}, '
                    f'{correction[2]:+.6f}]; '
                    f'temp-corrected samples={self.used_temperature_samples}')
            self.last_log_monotonic = now


def main():
    rclpy.init()
    node = None
    try:
        node = TemperatureAwareImuCalibration()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
