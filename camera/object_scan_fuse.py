"""
Builds a 3D point cloud of ONE object using the ZED's own depth and camera tracking.

How it works:
  1. After a short countdown it looks at the CENTER of the image and locks onto whatever
     is there (so aim the camera at the middle of your object before it starts).
  2. As you walk slowly around the (still) object, every --interval seconds it takes the
     depth point cloud, moves it into one shared world frame using the camera's tracked
     position, and keeps ONLY the points inside a sphere around the locked object.
     Background points are thrown away.
  3. At the end it merges everything, thins out duplicate points, and saves a .ply.

Usage:
    python3 object_scan_fuse.py                        # 60 s scan, 25 cm radius
    python3 object_scan_fuse.py --radius 0.12          # small object (~20 cm across)
    python3 object_scan_fuse.py --seconds 90 -o thing.ply

Close ZED Explorer / Depth Viewer first. Ctrl+C stops early and still saves.
Open the .ply in MeshLab or CloudCompare.
"""
import argparse
import sys
import time

import numpy as np
import pyzed.sl as sl

RESOLUTIONS = {
    "HD720": sl.RESOLUTION.HD720,
    "HD1080": sl.RESOLUTION.HD1080,
}


def voxel_downsample(xyz, rgb, voxel):
    """Merge all points in the same small cube into their AVERAGE.
    Keeps the cloud small AND smooths out depth noise from repeated captures."""
    keys = np.floor(xyz / voxel).astype(np.int64)
    _, inverse, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    n = len(counts)
    out_xyz = np.empty((n, 3), dtype=np.float64)
    out_rgb = np.empty((n, 3), dtype=np.float64)
    for k in range(3):
        out_xyz[:, k] = np.bincount(inverse, weights=xyz[:, k], minlength=n) / counts
        out_rgb[:, k] = np.bincount(inverse, weights=rgb[:, k], minlength=n) / counts
    return out_xyz.astype(np.float32), np.round(out_rgb).astype(np.uint8)


def save_ply(path, xyz, rgb):
    verts = np.empty(len(xyz), dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                      ("red", "u1"), ("green", "u1"), ("blue", "u1")])
    verts["x"], verts["y"], verts["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    verts["red"], verts["green"], verts["blue"] = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    with open(path, "wb") as f:
        f.write(("ply\nformat binary_little_endian 1.0\n"
                 f"element vertex {len(verts)}\n"
                 "property float x\nproperty float y\nproperty float z\n"
                 "property uchar red\nproperty uchar green\nproperty uchar blue\n"
                 "end_header\n").encode("ascii"))
        verts.tofile(f)


def split_cloud(data, stride):
    """data: H x W x 4 from XYZRGBA -> (N x 3 float32 xyz, N x 3 uint8 rgb)."""
    sub = np.ascontiguousarray(data[::stride, ::stride, :])
    xyz = sub[:, :, :3].reshape(-1, 3)
    packed = np.ascontiguousarray(sub[:, :, 3]).view(np.uint32).reshape(-1)
    rgb = np.stack([(packed & 0xFF), ((packed >> 8) & 0xFF), ((packed >> 16) & 0xFF)],
                   axis=1).astype(np.uint8)
    ok = np.isfinite(xyz).all(axis=1)
    return xyz[ok], rgb[ok]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("-o", "--output", default="object_scan.ply")
    p.add_argument("--seconds", type=float, default=60.0, help="scan length")
    p.add_argument("--interval", type=float, default=0.5, help="seconds between captures")
    p.add_argument("--radius", type=float, default=0.25,
                   help="keep points within this many meters of the object center")
    p.add_argument("--push", type=float, default=0.05,
                   help="move the locked center this far behind the surface (about half the object's depth)")
    p.add_argument("--voxel", type=float, default=0.003, help="point spacing in meters")
    p.add_argument("--stride", type=int, default=2,
                   help="1 = use every pixel (densest), 2 = every other pixel, ...")
    p.add_argument("--res", choices=list(RESOLUTIONS), default="HD720")
    p.add_argument("--delay", type=float, default=5.0, help="countdown before locking on")
    args = p.parse_args()

    init = sl.InitParameters()
    init.camera_resolution = RESOLUTIONS[args.res]
    init.camera_fps = 30
    init.depth_mode = sl.DEPTH_MODE.ULTRA            # or NEURAL_LIGHT / NEURAL (see notes)
    init.coordinate_units = sl.UNIT.METER
    init.coordinate_system = sl.COORDINATE_SYSTEM.RIGHT_HANDED_Y_UP
    init.depth_minimum_distance = 0.3
    init.depth_maximum_distance = 2.0

    zed = sl.Camera()
    status = zed.open(init)
    if status != sl.ERROR_CODE.SUCCESS:
        print(f"Failed to open ZED camera: {status}")
        return 1

    try:
        status = zed.enable_positional_tracking(sl.PositionalTrackingParameters())
        if status != sl.ERROR_CODE.SUCCESS:
            print(f"Failed to enable positional tracking: {status}")
            return 1

        runtime = sl.RuntimeParameters()
        try:
            runtime.confidence_threshold = 70        # lower = stricter, fewer noisy points
        except Exception:
            pass

        cloud = sl.Mat()
        pose = sl.Pose()

        def world_transform():
            state = zed.get_position(pose, sl.REFERENCE_FRAME.WORLD)
            T = np.array(pose.pose_data(sl.Transform()).m, dtype=np.float64)
            return state, T

        # ---- countdown ----
        print(f"Aim the CENTER of the image at the object. Locking on in {args.delay:.0f} s...")
        t_end = time.time() + args.delay
        while time.time() < t_end:
            zed.grab(runtime)

        # ---- lock onto the object at the image center ----
        center_world = None
        for _ in range(60):
            if zed.grab(runtime) != sl.ERROR_CODE.SUCCESS:
                continue
            state, T = world_transform()
            if state != sl.POSITIONAL_TRACKING_STATE.OK:
                continue
            zed.retrieve_measure(cloud, sl.MEASURE.XYZRGBA)
            data = cloud.get_data()
            h, w = data.shape[:2]
            win = data[h // 2 - 30: h // 2 + 30, w // 2 - 30: w // 2 + 30, :3].reshape(-1, 3)
            win = win[np.isfinite(win).all(axis=1)]
            if len(win) < 0.3 * 60 * 60:
                continue
            anchor = np.median(win, axis=0)                  # surface point, camera frame
            dist = float(np.linalg.norm(anchor))
            center_cam = anchor + anchor / dist * args.push
            center_world = T[:3, :3] @ center_cam + T[:3, 3]
            print(f"Locked on: object surface is {dist:.2f} m from the camera "
                  f"(sphere radius {args.radius:.2f} m).")
            # Save a picture with a red cross at the spot it locked onto, so you can check
            left = sl.Mat()
            zed.retrieve_image(left, sl.VIEW.LEFT)
            img = left.get_data()
            ih, iw = img.shape[:2]
            img[ih // 2 - 2: ih // 2 + 3, iw // 2 - 60: iw // 2 + 61, :] = (0, 0, 255, 255)
            img[ih // 2 - 60: ih // 2 + 61, iw // 2 - 2: iw // 2 + 3, :] = (0, 0, 255, 255)
            left.write("lock_check.png")
            print("Saved lock_check.png: the red cross is what it locked onto.")
            if dist < 0.35 or dist > 1.5:
                print("  ! That distance looks off. Is the object in the CENTER of the image "
                      "and 0.4-1.0 m away? Press Ctrl+C and try again if not.")
            break

        if center_world is None:
            print("Could not lock onto an object: no valid depth at the image center. "
                  "Move to 0.5 m, aim at a textured part of the object, and retry.")
            return 1

        # ---- scan ----
        print(f"Scanning for {args.seconds:.0f} s. Keep the object STILL and walk slowly "
              "around it. Ctrl+C to stop early.")
        all_xyz, all_rgb = [], []
        total = 0
        frames = 0
        start = time.time()
        last = 0.0
        try:
            while time.time() - start < args.seconds:
                if zed.grab(runtime) != sl.ERROR_CODE.SUCCESS:
                    continue
                now = time.time()
                if now - last < args.interval:
                    continue

                state, T = world_transform()
                if state != sl.POSITIONAL_TRACKING_STATE.OK:
                    print("  ! Tracking not OK: slow down / show more textured background.")
                    continue
                last = now

                zed.retrieve_measure(cloud, sl.MEASURE.XYZRGBA)
                xyz_cam, rgb = split_cloud(cloud.get_data(), stride=args.stride)
                xyz_world = xyz_cam.astype(np.float64) @ T[:3, :3].T + T[:3, 3]

                near = np.linalg.norm(xyz_world - center_world, axis=1) <= args.radius
                if not near.any():
                    print(f"[{now - start:5.1f}s] +0 points (object not in view?)")
                    continue
                all_xyz.append(xyz_world[near].astype(np.float32))
                all_rgb.append(rgb[near])
                frames += 1
                total += int(near.sum())
                print(f"[{now - start:5.1f}s] frame {frames}: +{int(near.sum())} points "
                      f"(running total {total})")

                if frames % 10 == 0:                     # keep memory in check
                    xyz, col = voxel_downsample(np.concatenate(all_xyz),
                                                np.concatenate(all_rgb), args.voxel)
                    all_xyz, all_rgb = [xyz], [col]
                    total = len(xyz)
        except KeyboardInterrupt:
            print("\nStopped by user.")

        if not all_xyz:
            print("No object points were captured.")
            return 1

        print("Merging and saving...")
        xyz, rgb = voxel_downsample(np.concatenate(all_xyz), np.concatenate(all_rgb), args.voxel)
        save_ply(args.output, xyz, rgb)
        print(f"Saved {args.output}: {len(xyz)} points from {frames} captures.")

        zed.disable_positional_tracking()
    finally:
        zed.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

