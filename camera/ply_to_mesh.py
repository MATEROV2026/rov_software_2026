"""
Turns the point cloud from object_scan_fuse.py into a solid surface (a mesh).

Install once (on the Dell, or on the Jetson if it works there):
    pip install open3d

Usage:
    python ply_to_mesh.py object_scan.ply                    # writes object_mesh.ply
    python ply_to_mesh.py object_scan.ply -o box_mesh.ply --depth 9

Works best for roughly convex objects like a box, ball or bottle, with the table and
background already deleted from the point cloud (crop it in MeshLab/CloudCompare first,
or use a small --radius when scanning).
Normals are pointed away from the cloud's center, which is what Poisson needs.
"""
import argparse
import sys

import numpy as np
import open3d as o3d


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("input", help="point cloud .ply")
    p.add_argument("-o", "--output", default="object_mesh.ply")
    p.add_argument("--depth", type=int, default=8,
                   help="Poisson detail: 7-9 smooth, 10-11 more detail but noisier")
    p.add_argument("--normal-radius", type=float, default=0.03,
                   help="neighborhood size (m) for estimating surface direction")
    p.add_argument("--trim", type=float, default=0.08,
                   help="fraction of the least-supported mesh removed (0 = keep all)")
    args = p.parse_args()

    pcd = o3d.io.read_point_cloud(args.input)
    n = len(pcd.points)
    print(f"Loaded {n} points from {args.input}")
    if n < 2000:
        print("Warning: very few points. The mesh will be poor; scan longer / denser first.")
    if n == 0:
        return 1

    # Remove stray points far from everything else
    pcd, _ = pcd.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
    print(f"After outlier removal: {len(pcd.points)} points")

    # Estimate surface directions, then point them AWAY from the center of the object
    pcd.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=args.normal_radius, max_nn=40))
    pts = np.asarray(pcd.points)
    normals = np.asarray(pcd.normals).copy()
    outward = pts - pts.mean(axis=0)
    flip = (normals * outward).sum(axis=1) < 0
    normals[flip] *= -1
    pcd.normals = o3d.utility.Vector3dVector(normals)

    print("Building surface (this can take a minute)...")
    mesh, density = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        pcd, depth=args.depth, n_threads=1)             # 1 thread avoids a known crash

    if args.trim > 0:                                   # remove the "bubble" far from real points
        density = np.asarray(density)
        mesh.remove_vertices_by_mask(density < np.quantile(density, args.trim))

    mesh.compute_vertex_normals()
    print(f"Mesh: {len(mesh.vertices)} vertices, {len(mesh.triangles)} triangles")
    o3d.io.write_triangle_mesh(args.output, mesh)
    print(f"Saved {args.output}  (open it in MeshLab)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

