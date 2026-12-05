import sys
import time

import pyzed.sl as sl

# ---- Settings for scanning a single small object ----
SCAN_SECONDS = 60          # how long to scan (Ctrl+C also stops early and still saves)
MIN_DEPTH_M = 0.3          # ZED 2i can't measure closer than this
MAX_DEPTH_M = 1.0          # ignore everything farther than this (walls, clutter)
MAP_RESOLUTION_M = 0.01    # 1 cm detail (was 0.05); 0.01 is about the lowest allowed
MAP_RANGE_M = 1.0          # should match MAX_DEPTH_M
USE_TEXTURE = True         # set False if a viewer has trouble with the .obj
OUTPUT_FILE = "map.obj"


def main() -> int:
    init = sl.InitParameters()
    init.camera_resolution = sl.RESOLUTION.HD1080
    init.depth_mode = sl.DEPTH_MODE.NEURAL          # or NEURAL / NEURAL_LIGHT (SDK 5.x)
    init.camera_fps = 30
    init.coordinate_units = sl.UNIT.METER
    init.coordinate_system = sl.COORDINATE_SYSTEM.RIGHT_HANDED_Y_UP
    init.depth_minimum_distance = MIN_DEPTH_M
    init.depth_maximum_distance = MAX_DEPTH_M

    zed = sl.Camera()
    status = zed.open(init)
    if status != sl.ERROR_CODE.SUCCESS:
        print(f"Failed to open ZED camera: {status}")
        return 1

    try:
        info = zed.get_camera_information()
        print(info)

        # Positional tracking must be enabled before spatial mapping
        status = zed.enable_positional_tracking(sl.PositionalTrackingParameters())
        if status != sl.ERROR_CODE.SUCCESS:
            print(f"Failed to enable positional tracking: {status}")
            return 1

        mapping = sl.SpatialMappingParameters()
        mapping.map_type = sl.SPATIAL_MAP_TYPE.MESH
        mapping.resolution_meter = MAP_RESOLUTION_M
        mapping.range_meter = MAP_RANGE_M
        mapping.save_texture = USE_TEXTURE
        status = zed.enable_spatial_mapping(mapping)
        if status != sl.ERROR_CODE.SUCCESS:
            print(f"Failed to enable spatial mapping: {status}")
            return 1

        # Capture loop: mapping updates in the background on every grab()
        print(f"Scanning for {SCAN_SECONDS} s... move slowly around the object. "
              "Ctrl+C to stop early.")
        mesh = sl.Mesh()
        pose = sl.Pose()
        start = last_report = time.time()
        try:
            while time.time() - start < SCAN_SECONDS:
                if zed.grab() == sl.ERROR_CODE.SUCCESS:
                    state = zed.get_position(pose, sl.REFERENCE_FRAME.WORLD)
                    now = time.time()
                    if now - last_report >= 2.0:
                        print(f"[{now - start:5.1f}s] tracking: {state}")
                        if state != sl.POSITIONAL_TRACKING_STATE.OK:
                            print("  ! Tracking not OK: slow down or show more textured background.")
                        last_report = now
        except KeyboardInterrupt:
            print("\nScan stopped early.")

        # Extract, clean up, (texture) and save
        print("Extracting map...")
        status = zed.extract_whole_spatial_map(mesh)
        if status != sl.ERROR_CODE.SUCCESS:
            print(f"Failed to extract map: {status}")
            return 1
        print(f"Raw mesh: {len(mesh.vertices)} vertices, {len(mesh.triangles)} triangles")

        # LOW filter keeps small objects; MEDIUM/HIGH can delete them as "noise"
        filt = sl.MeshFilterParameters()
        filt.set(sl.MESH_FILTER.LOW)
        mesh.filter(filt)
        print(f"Filtered mesh: {len(mesh.vertices)} vertices, {len(mesh.triangles)} triangles")

        if USE_TEXTURE:
            mesh.apply_texture(sl.MESH_TEXTURE_FORMAT.RGB)

        mesh.save(OUTPUT_FILE)
        print(f"Saved {OUTPUT_FILE}")

        zed.disable_spatial_mapping()
        zed.disable_positional_tracking()
    finally:
        zed.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
