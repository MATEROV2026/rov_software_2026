import open3d as o3d

mesh = o3d.io.read_triangle_mesh("map.obj")

print("Vertices:", len(mesh.vertices))
print("Triangles:", len(mesh.triangles))
print("Has vertex colors:", mesh.has_vertex_colors())

o3d.io.write_triangle_mesh("map.ply", mesh)
