#!/usr/bin/env python3
"""Validate MATEROV's 6-axis orientation estimator during Stonefish motion.

ROS 2 Humble, /usr/bin/python3. Runs *alongside* the normal pipeline:
 Stonefish -> imu_sensor_model -> imu_calibration_temperature ->
 imu_orientation_estimator -> /imu/data_orientation

Reference TF: world_ned -> materov/base_link at each IMU message timestamp.
Estimator yaw is unobservable, so we align the *initial* quaternion once before
computing tracking error. Absolute tilt error is reported separately, without
alignment. Never uses TF to modify the estimator or its output.

Output: CSV of timestamp-synchronized quaternions + errors and a summary.
"""
import csv
import math
import statistics
import time
from collections import deque
from pathlib import Path

import numpy as np
import rclpy
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import Imu
from tf2_ros import Buffer, TransformException, TransformListener


def unit(q):
    n = float(np.linalg.norm(q))
    return q / n if math.isfinite(n) and n > 1e-10 else None


def qmul(a, b):
    w, x, y, z = a
    v, i, j, k = b
    return np.array([
        w*v - x*i - y*j - z*k,
        w*i + x*v + y*k - z*j,
        w*j - x*k + y*v + z*i,
        w*k + x*j - y*i + z*v,
    ], dtype=float)


def inv(q):
    return q * np.array([1., -1., -1., -1.])


def from_ros(msg):
    return unit(np.array([msg.w, msg.x, msg.y, msg.z], dtype=float))


def down_body(q):
    # q maps IMU/body coordinates -> NED world. World +Z is down.
    return np.array([
        2*(q[1]*q[3] - q[0]*q[2]),
        2*(q[2]*q[3] + q[0]*q[1]),
        1. - 2.*(q[1]**2 + q[2]**2),
    ])


def tilt_error_deg(est, truth):
    return math.degrees(math.acos(float(np.clip(np.dot(down_body(est), down_body(truth)), -1., 1.))))


def error_quaternion(est_aligned, truth):
    # World-frame rotation carrying true attitude to estimated attitude.
    return unit(qmul(est_aligned, inv(truth)))


def total_angle_deg(qerr):
    return math.degrees(2. * math.atan2(float(np.linalg.norm(qerr[1:])), abs(float(qerr[0]))))


def twist_down_deg(qerr):
    # Signed twist around the NED world +Z direction (heading component).
    a = math.degrees(2. * math.atan2(float(qerr[3]), float(qerr[0])))
    return (a + 180.) % 360. - 180.


def heading_delta_deg(q0, q1):
    return twist_down_deg(unit(qmul(q1, inv(q0))))


def describe(values):
    a = np.asarray(values, dtype=float)
    if len(a) == 0:
        return 'no samples'
    return f'mean={np.mean(a):7.3f}  RMSE={np.sqrt(np.mean(a*a)):7.3f}  p95={np.percentile(a,95):7.3f}  max={np.max(a):7.3f}'


class DynamicValidator(Node):
    def __init__(self):
        super().__init__('materov_dynamic_orientation_validator')
        self.declare_parameter('imu_topic', '/imu/data_orientation')
        self.declare_parameter('world_frame', 'world_ned')
        self.declare_parameter('body_frame', 'materov/base_link')
        self.declare_parameter('duration_s', 60.0)
        self.declare_parameter('max_wait_for_tf_s', 2.0)
        self.declare_parameter('output_csv', str(Path.home() / 'materov_sim/results/orientation_dynamic.csv'))

        self.imu_topic = str(self.get_parameter('imu_topic').value)
        self.world = str(self.get_parameter('world_frame').value)
        self.body = str(self.get_parameter('body_frame').value)
        self.duration = float(self.get_parameter('duration_s').value)
        self.tf_wait = float(self.get_parameter('max_wait_for_tf_s').value)
        if self.duration <= 0 or self.tf_wait <= 0:
            raise ValueError('duration_s and max_wait_for_tf_s must be > 0')
        output = Path(str(self.get_parameter('output_csv').value)).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        self.output = output
        self.csv_file = output.open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.csv_file)
        self.writer.writerow([
            'elapsed_s','stamp_ns',
            'est_x','est_y','est_z','est_w',
            'truth_x','truth_y','truth_z','truth_w',
            'tilt_error_deg','aligned_3d_error_deg','aligned_heading_error_deg',
            'truth_rotation_from_start_deg','est_rotation_from_start_deg',
            'truth_heading_change_deg','est_heading_change_deg',
        ])

        self.tf_buffer = Buffer(cache_time=Duration(seconds=15.0))
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.sub = self.create_subscription(Imu, self.imu_topic, self.on_imu, 50)
        self.pending = deque()
        self.timer = self.create_timer(0.01, self.flush_pending)
        self.first_stamp_ns = None
        self.last_stamp_ns = None
        self.q0_est = None
        self.q0_truth = None
        self.alignment = None
        self.first_tick_wall = time.monotonic()
        self.last_status_wall = self.first_tick_wall
        self.n_received = 0
        self.n_valid = 0
        self.n_no_tf = 0
        self.n_bad = 0
        self.n_old = 0
        self.n_incomplete = 0
        self.finished = False
        self.tilt_errors = []
        self.full_errors = []
        self.head_errors = []
        self.last_truth = None
        self.last_est = None
        self.truth_motion = 0.0
        self.get_logger().info(
            f'Ready. Listening to {self.imu_topic} and TF {self.world} -> {self.body}. '
            f'Collecting {self.duration:g} s of timestamp-aligned samples; CSV: {output}')
        self.get_logger().info(
            'Estimator must already be running. Change vehicle fixed="false" and use the moving scenario. '
            'Initial relative orientation is aligned once; absolute tilt is evaluated without alignment.')

    def on_imu(self, msg):
        if self.finished:
            return
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        q = from_ros(msg.orientation)
        self.n_received += 1
        if stamp_ns <= 0 or q is None:
            self.n_bad += 1
            return
        if self.first_stamp_ns is not None and stamp_ns > self.first_stamp_ns + int(self.duration*1e9):
            return
        # Avoid reuse of a moving mutable ROS message in the queue.
        self.pending.append((msg.header.stamp, stamp_ns, q, time.monotonic()))
        if len(self.pending) > 500:
            self.pending.popleft()
            self.n_no_tf += 1

    def flush_pending(self):
        if self.finished:
            return
        now = time.monotonic()
        while self.pending:
            stamp_msg, stamp_ns, est, received_at = self.pending[0]
            try:
                trans = self.tf_buffer.lookup_transform(self.world, self.body, Time.from_msg(stamp_msg))
            except TransformException:
                if now - received_at >= self.tf_wait:
                    self.pending.popleft()
                    self.n_no_tf += 1
                    continue
                break  # Preserve ordering until TF for oldest sample is available.
            self.pending.popleft()
            truth = from_ros(trans.transform.rotation)
            if truth is None:
                self.n_bad += 1
                continue
            self.store(stamp_ns, est, truth)
            if self.finished:
                return
        if now-self.last_status_wall > 10.:
            self.last_status_wall = now
            if self.first_stamp_ns is None:
                self.get_logger().warn(
                    f'Waiting for IMU/TF matching timestamps; imu={self.n_received}, '
                    f'no_tf={self.n_no_tf}, queued={len(self.pending)}. '
                    'Check /tf, frame names, ROS_DOMAIN_ID, /use_sim_time, and active Stonefish.')
            else:
                elapsed = (self.last_stamp_ns-self.first_stamp_ns)*1e-9
                self.get_logger().info(
                    f'{elapsed:.1f}/{self.duration:.1f}s; matched={self.n_valid}, '
                    f'queued={len(self.pending)}, no_tf={self.n_no_tf}, '
                    f'latest tilt={self.tilt_errors[-1]:.3f}deg, '
                    f'aligned 3D={self.full_errors[-1]:.3f}deg')

    def store(self, stamp_ns, est, truth):
        if self.last_stamp_ns is not None and stamp_ns <= self.last_stamp_ns:
            self.n_old += 1
            return
        if self.q0_est is None:
            self.first_stamp_ns = stamp_ns
            self.q0_est, self.q0_truth = est.copy(), truth.copy()
            # Full initial alignment is needed because a 6-axis IMU lacks
            # absolute heading. This makes errors changes relative to t0;
            # absolute tilt error is reported separately and unaligned.
            self.alignment = unit(qmul(truth, inv(est)))
        elapsed = (stamp_ns-self.first_stamp_ns)*1e-9
        if elapsed > self.duration + 0.05:
            self.finish()
            return
        aligned = unit(qmul(self.alignment, est))
        qerr = error_quaternion(aligned, truth)
        tilt = tilt_error_deg(est, truth)
        full = total_angle_deg(qerr)
        head = twist_down_deg(qerr)
        truth_moved = total_angle_deg(unit(qmul(truth, inv(self.q0_truth))))
        est_moved = total_angle_deg(unit(qmul(est, inv(self.q0_est))))
        true_head = heading_delta_deg(self.q0_truth, truth)
        est_head = heading_delta_deg(self.q0_truth, aligned)
        self.writer.writerow([
            f'{elapsed:.8f}', stamp_ns,
            *[float(c) for c in (est[1],est[2],est[3],est[0])],
            *[float(c) for c in (truth[1],truth[2],truth[3],truth[0])],
            tilt, full, head, truth_moved, est_moved, true_head, est_head,
        ])
        self.n_valid += 1
        self.last_stamp_ns = stamp_ns
        self.last_truth = truth
        self.last_est = est
        self.tilt_errors.append(tilt)
        self.full_errors.append(full)
        self.head_errors.append(head)
        self.truth_motion = max(self.truth_motion, truth_moved)
        if elapsed >= self.duration:
            self.finish()

    def finish(self):
        if self.finished:
            return
        self.finished = True
        self.csv_file.flush()
        self.csv_file.close()
        if self.n_valid == 0:
            self.get_logger().error('No matched data. Check TF frame names and timestamp synchronization.')
            return
        elapsed = (self.last_stamp_ns-self.first_stamp_ns)*1e-9
        h = self.head_errors
        report = (
            '\n================ MATEROV DYNAMIC ORIENTATION VALIDATION ================\n'
            f'Matched samples: {self.n_valid}; elapsed: {elapsed:.2f}s; rate: {self.n_valid/max(elapsed,1e-9):.2f} Hz\n'
            f'Unmatched TF: {self.n_no_tf}; invalid IMU: {self.n_bad}; out-of-order: {self.n_old}\n'
            f'Ground-truth largest rotation from start: {self.truth_motion:.3f} deg\n'
            f'Absolute tilt error (deg):   {describe(self.tilt_errors)}\n'
            f'Initially aligned 3D error: {describe(self.full_errors)}\n'
            f'Initially aligned heading:  mean={np.mean(h):+.3f}deg  '
            f'RMSE={np.sqrt(np.mean(np.square(h))):.3f}deg  '
            f'p95(abs)={np.percentile(np.abs(h),95):.3f}deg  '
            f'end={h[-1]:+.3f}deg\n'
            f'CSV: {self.output}\n'
            'NOTE: Initial full-attitude alignment makes 3D/heading errors RELATIVE to the start.\n'
            'Absolute tilt error is independent of this alignment.\n'
            'Acceleration during translation can corrupt accelerometer-based tilt correction.\n'
            '=======================================================================\n')
        print(report, flush=True)
        self.get_logger().info('Experiment complete.')
        if self.truth_motion < 5.:
            self.get_logger().warn('Ground-truth rotation <5 deg: little dynamic rotation occurred. Check fixed="false"/moving scenario.')

    def close(self):
        if not self.csv_file.closed:
            self.csv_file.flush()
            self.csv_file.close()


def main():
    rclpy.init()
    node = None
    try:
        node = DynamicValidator()
        while rclpy.ok() and not node.finished:
            rclpy.spin_once(node, timeout_sec=0.1)
    except KeyboardInterrupt:
        print('Stopped early. Partial CSV was saved.', flush=True)
    finally:
        if node is not None:
            node.close()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
