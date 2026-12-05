#!/usr/bin/env python3
"""Paired MATEROV static vs temperature-compensated gyro experiment.

Run while Stonefish (fixed=true) and imu_sensor_model.py are active.
Both orientation filters see the SAME /imu/data_raw messages and use exactly
matching initial quaternion, time steps, accelerometer readings, and gains.

Requires ROS 2 Humble Python, numpy and PyYAML. No other custom nodes needed.
Standalone; does not publish to /imu/data_estimated or override existing nodes.

IMPORTANT: gyro_bias.yaml represents gyro bias at a previously unrecorded
reference temperature. We *assume* 25 C for this experiment. The measured
comparison may show temperature-model benefit or a reference-bias mismatch.
"""

import csv
import math
import time
from pathlib import Path

import numpy as np
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu, Temperature
import yaml


def load_bias(path, group):
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    a = np.array([float(data[group][k]) for k in ('x', 'y', 'z')], dtype=float)
    if not np.all(np.isfinite(a)):
        raise ValueError(f'Nonfinite bias in {path}')
    return a


def unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else None


def multiply(a, b):
    w, x, y, z = a
    v, i, j, k = b
    return np.array([
        w*v - x*i - y*j - z*k,
        w*i + x*v + y*k - z*j,
        w*j - x*k + y*v + z*i,
        w*k + x*j - y*i + z*v,
    ], dtype=float)


def down_in_body(q):
    qc = q * np.array([1., -1., -1., -1.])
    return multiply(multiply(qc, np.array([0., 0., 0., 1.])), q)[1:]


def align(a, b):
    a, b = unit(a), unit(b)
    d = float(np.clip(np.dot(a, b), -1., 1.))
    if d < -0.999999:
        axis = np.cross(a, np.array([1., 0., 0.]))
        if np.linalg.norm(axis) < 1e-8:
            axis = np.cross(a, np.array([0., 1., 0.]))
        return np.array([0., *unit(axis)], dtype=float)
    return unit(np.array([1. + d, *np.cross(a, b)], dtype=float))


def propagate(q, gyro, down_measurement, dt, kp):
    corrected = gyro.copy()
    if down_measurement is not None:
        # Same feedback order as imu_orientation_estimator.py.
        error = np.cross(down_measurement, down_in_body(q))
        corrected += kp * error
    v = corrected * dt
    theta = float(np.linalg.norm(v))
    if theta < 1e-10:
        dq = unit(np.array([1., *(0.5 * v)]))
    else:
        dq = np.array([math.cos(theta / 2.),
                       *(math.sin(theta / 2.) / theta * v)])
    return unit(multiply(q, dq))


def angle_deg(a, b):
    d = abs(float(np.dot(a, b)))
    return math.degrees(2 * math.acos(max(-1., min(1., d))))


def tilt_deg(a, b):
    d = float(np.dot(down_in_body(a), down_in_body(b)))
    return math.degrees(math.acos(max(-1., min(1., d))))


def yaw_change_deg(q0, q1):
    # Relative rotation q1*conj(q0); twist around world NED down (+Z).
    rel = multiply(q1, q0 * np.array([1., -1., -1., -1.]))
    val = math.degrees(2 * math.atan2(float(rel[3]), float(rel[0])))
    return (val + 180.) % 360. - 180.


class PairedComparison(Node):
    def __init__(self):
        super().__init__('imu_temperature_paired_comparison')
        self.declare_parameter('duration_s', 60.0)
        self.declare_parameter('reference_temperature_c', 25.0)
        self.declare_parameter('gyro_temp_coeff_rad_s_per_c', [0.00005, -0.00005, 0.00030])
        self.declare_parameter('max_temperature_age_s', 1.0)
        self.declare_parameter('kp', 1.5)
        self.declare_parameter('gravity', 9.81)
        self.declare_parameter('accel_gate', 1.5)
        self.declare_parameter('output_csv', str(Path.home() / 'materov_sim' / 'results' / 'imu_temperature_paired.csv'))
        self.declare_parameter('gyro_bias_file', str(Path.home() / 'materov_sim' / 'calibration' / 'gyro_bias.yaml'))
        self.declare_parameter('accel_bias_file', str(Path.home() / 'materov_sim' / 'calibration' / 'accel_bias.yaml'))
        self.duration = float(self.get_parameter('duration_s').value)
        self.t_ref = float(self.get_parameter('reference_temperature_c').value)
        self.kt = np.array(self.get_parameter('gyro_temp_coeff_rad_s_per_c').value, dtype=float)
        self.max_age = float(self.get_parameter('max_temperature_age_s').value)
        self.kp = float(self.get_parameter('kp').value)
        self.gravity = float(self.get_parameter('gravity').value)
        self.gate = float(self.get_parameter('accel_gate').value)
        if self.kt.shape != (3,) or not np.all(np.isfinite(self.kt)) or self.duration <= 0 or self.max_age <= 0:
            raise ValueError('Invalid parameters')
        self.gyro_bias = load_bias(Path(self.get_parameter('gyro_bias_file').value), 'gyro_bias')
        self.accel_bias = load_bias(Path(self.get_parameter('accel_bias_file').value), 'accel_bias')
        out = Path(self.get_parameter('output_csv').value).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        self.file = out.open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.file)
        self.writer.writerow(['stamp_ns', 'elapsed_s', 'temp_c', 'delta_temp_c',
                              'gyro_static_x', 'gyro_static_y', 'gyro_static_z',
                              'gyro_temp_x', 'gyro_temp_y', 'gyro_temp_z',
                              'static_qx', 'static_qy', 'static_qz', 'static_qw',
                              'temp_qx', 'temp_qy', 'temp_qz', 'temp_qw'])
        self.out_path = out
        self.last_temperature = None
        self.last_temp_monotonic = None
        self.last_stamp_ns = None
        self.initial_stamp_ns = None
        self.q_static = None
        self.q_temp = None
        self.q0_static = None
        self.q0_temp = None
        self.n = 0
        self.done = False
        self.last_notice = 0.0
        self.temp_sub = self.create_subscription(Temperature, '/imu/temperature', self.on_temp, 10)
        self.imu_sub = self.create_subscription(Imu, '/imu/data_raw', self.on_imu, 10)
        self.get_logger().info('Ready. Waiting for fresh temperature and raw IMU. Both filters will start from the SAME quaternion and use identical samples.')
        self.get_logger().warn('Reference-temperature caveat: stored gyro_bias.yaml may NOT be a 25 C bias; comparison is paired but not a guarantee of improvement.')

    def on_temp(self, msg):
        t = float(msg.temperature)
        if math.isfinite(t) and -40 < t < 125:
            self.last_temperature = t
            self.last_temp_monotonic = time.monotonic()

    def on_imu(self, msg):
        if self.done:
            return
        now = time.monotonic()
        if self.last_temperature is None or self.last_temp_monotonic is None or now - self.last_temp_monotonic > self.max_age:
            if now - self.last_notice > 5.0:
                self.get_logger().warn('Waiting for fresh /imu/temperature; skipping BOTH branches equally.')
                self.last_notice = now
            return
        stamp = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        if stamp <= 0:
            return
        raw_g = np.array([msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z], dtype=float)
        raw_a = np.array([msg.linear_acceleration.x, msg.linear_acceleration.y, msg.linear_acceleration.z], dtype=float)
        if not np.all(np.isfinite(raw_g)) or not np.all(np.isfinite(raw_a)):
            return
        a = raw_a - self.accel_bias
        amag = float(np.linalg.norm(a))
        down = -a / amag if amag > 1e-6 and abs(amag - self.gravity) <= self.gate else None
        if self.q_static is None:
            if down is None:
                return
            q0 = align(down, np.array([0., 0., 1.]))
            self.q_static = q0.copy()
            self.q_temp = q0.copy()
            self.q0_static = q0.copy()
            self.q0_temp = q0.copy()
            self.initial_stamp_ns = stamp
            self.last_stamp_ns = stamp
            self.get_logger().info(f'Collecting {self.duration:.1f} s paired data, starting at T={self.last_temperature:.2f} C.')
        else:
            dt = (stamp - self.last_stamp_ns) * 1e-9
            if dt <= 0:
                return
            self.last_stamp_ns = stamp
            if dt > 0.2:
                self.get_logger().warn(f'Gap of {dt:.3f} s; skipping integration in BOTH branches.')
            else:
                g_static = raw_g - self.gyro_bias
                g_temp = g_static - self.kt * (self.last_temperature - self.t_ref)
                self.q_static = propagate(self.q_static, g_static, down, dt, self.kp)
                self.q_temp = propagate(self.q_temp, g_temp, down, dt, self.kp)
        elapsed = (stamp - self.initial_stamp_ns) * 1e-9
        g_static = raw_g - self.gyro_bias
        g_temp = g_static - self.kt * (self.last_temperature - self.t_ref)
        def ros_xyzw(q):
            return (float(q[1]), float(q[2]), float(q[3]), float(q[0]))
        self.writer.writerow([stamp, elapsed, self.last_temperature, self.last_temperature-self.t_ref,
                              *g_static, *g_temp, *ros_xyzw(self.q_static), *ros_xyzw(self.q_temp)])
        self.n += 1
        if self.n % 500 == 0:
            self.get_logger().info(f'{elapsed:.1f}/{self.duration:.1f}s, {self.n} paired samples, T={self.last_temperature:.2f}C')
        if elapsed >= self.duration:
            self.finish()

    def finish(self):
        if self.done:
            return
        self.done = True
        self.file.flush()
        self.file.close()
        s_yaw = yaw_change_deg(self.q0_static, self.q_static)
        t_yaw = yaw_change_deg(self.q0_temp, self.q_temp)
        s_tilt = tilt_deg(self.q0_static, self.q_static)
        t_tilt = tilt_deg(self.q0_temp, self.q_temp)
        s_total = angle_deg(self.q0_static, self.q_static)
        t_total = angle_deg(self.q0_temp, self.q_temp)
        report = (f'\n=== SAME-INPUT STATIC vs TEMPERATURE CORRECTION ===\n'
                  f'Paired samples: {self.n}; CSV: {self.out_path}\n'
                  f'                          STATIC          TEMP-AWARE\n'
                  f'3D endpoint change:      {s_total:9.4f} deg   {t_total:9.4f} deg\n'
                  f'Tilt endpoint change:    {s_tilt:9.4f} deg   {t_tilt:9.4f} deg\n'
                  f'Heading endpoint change: {s_yaw:9.4f} deg   {t_yaw:9.4f} deg\n'
                  f'Absolute heading drift:  {abs(s_yaw):9.4f} deg   {abs(t_yaw):9.4f} deg\n'
                  'These are endpoint changes in a FIXED scenario, not absolute error against TF.\n'
                  'A single run cannot identify a correct reference temperature or random-walk bias.\n')
        self.get_logger().info(report)
        print(report, flush=True)

    def close(self):
        if not self.file.closed:
            self.file.flush()
            self.file.close()


def main():
    rclpy.init()
    node = None
    try:
        node = PairedComparison()
        while rclpy.ok() and not node.done:
            rclpy.spin_once(node, timeout_sec=0.5)
    except KeyboardInterrupt:
        if node is not None:
            node.get_logger().warn('Interrupted before target duration; partial CSV retained.')
    finally:
        if node is not None:
            node.close()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()

if __name__ == '__main__':
    main()
