#!/usr/bin/env python3

import csv
import math
from pathlib import Path

import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry


def magnitude(v):
    return math.sqrt(sum(x * x for x in v))


def quaternion_to_rpy(q):
    """Convert quaternion (xyzw) to roll, pitch, yaw in radians."""

    x, y, z, w = q.x, q.y, q.z, q.w

    norm = math.sqrt(x*x + y*y + z*z + w*w)
    if norm < 1e-12:
        return None

    x, y, z, w = (
        x / norm, y / norm, z / norm, w / norm
    )

    roll = math.atan2(
        2.0 * (w*x + y*z),
        1.0 - 2.0 * (x*x + y*y)
    )

    pitch = math.asin(
        max(-1.0, min(1.0, 2.0 * (w*y - z*x)))
    )

    yaw = math.atan2(
        2.0 * (w*z + x*y),
        1.0 - 2.0 * (y*y + z*z)
    )

    return roll, pitch, yaw


class MotionRangeMonitor(Node):

    def __init__(self):
        super().__init__("motion_range_monitor")

        self.duration = 60.0
        self.samples = []
        self.start_time = None
        self.finished = False

        self.path = (
            Path(__file__).resolve().parent.parent
            / "results"
            / "motion_range.csv"
        )

        self.subscription = self.create_subscription(
            Odometry,
            "/materov/odometry",
            self.callback,
            100
        )

        self.get_logger().info(
            "Recording MATEROV motion for 60 seconds."
        )

    def callback(self, msg):

        if self.finished:
            return

        stamp = (
            msg.header.stamp.sec
            + msg.header.stamp.nanosec * 1e-9
        )

        if self.start_time is None:
            self.start_time = stamp

        t = stamp - self.start_time

        # Ignore duplicate/out-of-order timestamps.
        if self.samples and t <= self.samples[-1]["time"]:
            return

        if t < 0:
            return

        p = msg.pose.pose.position
        q = msg.pose.pose.orientation

        rpy = quaternion_to_rpy(q)

        if rpy is None:
            return

        roll, pitch, yaw = rpy

        v = msg.twist.twist.linear
        w = msg.twist.twist.angular

        # ROS Odometry convention:
        # pose in header.frame_id,
        # twist in child_frame_id.
        linear = [v.x, v.y, v.z]
        angular = [w.x, w.y, w.z]

        row = {
            "time": t,
            "x": p.x,
            "y": p.y,
            "z": p.z,
            "roll_deg": math.degrees(roll),
            "pitch_deg": math.degrees(pitch),
            "yaw_deg": math.degrees(yaw),
            "vx": v.x,
            "vy": v.y,
            "vz": v.z,
            "wx": w.x,
            "wy": w.y,
            "wz": w.z,
            "linear_speed": magnitude(linear),
            "angular_speed": magnitude(angular),
        }

        self.samples.append(row)

        if len(self.samples) % 1000 == 0:
            self.get_logger().info(
                f"Recorded {t:.1f}/{self.duration:.0f}s"
            )

        if t >= self.duration:
            self.finished = True
            self.report()

    def report(self):

        data = self.samples

        if len(data) < 2:
            print("Insufficient data.")
            return

        first = data[0]
        last = data[-1]

        # Position displacement from initial location.
        initial = [
            first["x"], first["y"], first["z"]
        ]

        final = [
            last["x"], last["y"], last["z"]
        ]

        displacement = magnitude([
            final[i] - initial[i]
            for i in range(3)
        ])

        max_displacement = max(
            magnitude([
                row["x"] - initial[0],
                row["y"] - initial[1],
                row["z"] - initial[2]
            ])
            for row in data
        )

        # Sum distances between recorded positions.
        total_distance = 0.0

        for a, b in zip(data[:-1], data[1:]):
            total_distance += magnitude([
                b["x"] - a["x"],
                b["y"] - a["y"],
                b["z"] - a["z"]
            ])

        # Unwrap yaw to distinguish continuous rotation
        # from the usual [-180, 180] degree representation.
        unwrapped_yaw = [data[0]["yaw_deg"]]

        for row in data[1:]:
            previous = unwrapped_yaw[-1]
            new_yaw = row["yaw_deg"]

            delta = (new_yaw - previous + 180) % 360 - 180

            unwrapped_yaw.append(previous + delta)

        yaw_change = (
            unwrapped_yaw[-1] - unwrapped_yaw[0]
        )

        yaw_range = (
            max(unwrapped_yaw) - min(unwrapped_yaw)
        )

        print("\n" + "=" * 60)
        print("MATEROV DYNAMIC MOTION REPORT")
        print("=" * 60)

        print(f"\nDuration: {last['time']:.2f} seconds")
        print(f"Samples: {len(data)}")

        print("\nORIENTATION")

        for axis in ["roll_deg", "pitch_deg"]:

            values = [row[axis] for row in data]

            print(
                f"{axis}: "
                f"min={min(values):+.2f}°, "
                f"max={max(values):+.2f}°, "
                f"range={max(values)-min(values):.2f}°"
            )

        print(f"Yaw net change: {yaw_change:+.2f}°")
        print(f"Yaw total range: {yaw_range:.2f}°")

        print("\nVELOCITY")

        print(
            "Maximum linear speed: "
            f"{max(row['linear_speed'] for row in data):.4f} m/s"
        )

        print(
            "Maximum angular speed: "
            f"{max(row['angular_speed'] for row in data):.4f} rad/s"
        )

        print("\nPOSITION")

        print(
            f"Final displacement: {displacement:.4f} m"
        )

        print(
            f"Maximum displacement: {max_displacement:.4f} m"
        )

        print(
            f"Total traveled distance: {total_distance:.4f} m"
        )

        # Save measurements for plotting.
        self.path.parent.mkdir(
            parents=True, exist_ok=True
        )

        with open(self.path, "w", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=list(data[0].keys())
            )

            writer.writeheader()
            writer.writerows(data)

        print(f"\nSaved CSV: {self.path}")
        print("=" * 60)


def main():

    rclpy.init()
    node = MotionRangeMonitor()

    try:
        while rclpy.ok() and not node.finished:
            rclpy.spin_once(node, timeout_sec=0.1)

    except KeyboardInterrupt:
        pass

    finally:
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
