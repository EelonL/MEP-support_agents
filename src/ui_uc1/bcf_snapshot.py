"""Deterministic BCF issue camera and PNG from IfcOpenShell triangle meshes."""

from __future__ import annotations

import struct
import zlib

import numpy as np


WIDTH = 480
HEIGHT = 360


def _mesh(shape):
    vertices = np.asarray(shape.geometry.verts, dtype=np.float64).reshape(-1, 3)
    faces = np.asarray(shape.geometry.faces, dtype=np.int64).reshape(-1, 3)
    if not len(vertices) or not len(faces) or not np.all(np.isfinite(vertices)):
        raise ValueError("IFC shape has no usable triangles for a BCF snapshot")
    return vertices, faces


def issue_camera(generated_shape, source_shape, clash_point) -> dict:
    """Frame the measured clash in metres with a stable isometric camera."""
    generated, _ = _mesh(generated_shape)
    source, _ = _mesh(source_shape)
    clash = np.asarray(clash_point, dtype=np.float64)
    if clash.shape != (3,) or not np.all(np.isfinite(clash)):
        raise ValueError("IFC clash point is invalid")
    centre = 0.7 * clash + 0.3 * (generated.min(axis=0) + generated.max(axis=0)) / 2
    rod_axis = np.linalg.svd(generated - generated.mean(axis=0), full_matrices=False)[2][0]
    source_axis = np.linalg.svd(source - source.mean(axis=0), full_matrices=False)[2][0]
    direction = np.cross(rod_axis, source_axis)
    if np.linalg.norm(direction) < 0.2:
        direction = np.array([1.0, 1.0, -0.8])
    direction /= np.linalg.norm(direction)
    up = np.array([0.0, 0.0, 1.0])
    up -= direction * np.dot(up, direction)
    up /= np.linalg.norm(up)
    right = np.cross(direction, up)
    right /= np.linalg.norm(right)
    # A close view makes millimetre-scale rod penetration visible.
    generated_extent = np.ptp(generated, axis=0).max()
    scale = float(np.clip(generated_extent * 0.6, 0.25, 0.6))
    position = centre - direction * (scale * 2.5)
    return {"position": position, "direction": direction, "up": up,
            "right": right, "target": centre, "clash": clash, "scale": scale}


def _chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xffffffff)


def _png(rgb: np.ndarray) -> bytes:
    rows = b"".join(b"\x00" + rgb[y].tobytes() for y in range(rgb.shape[0]))
    return (b"\x89PNG\r\n\x1a\n" +
            _chunk(b"IHDR", struct.pack(">IIBBBBB", rgb.shape[1], rgb.shape[0], 8, 2, 0, 0, 0)) +
            _chunk(b"IDAT", zlib.compress(rows, 6)) + _chunk(b"IEND", b""))


def _draw_triangles(image, vertices, faces, camera, color, opacity):
    right, up, direction = camera["right"], camera["up"], camera["direction"]
    relative = vertices - camera["target"]
    projected = np.column_stack((relative @ right, relative @ up, relative @ direction))
    pixels = np.empty((len(vertices), 2), dtype=np.float64)
    pixels[:, 0] = WIDTH / 2 + projected[:, 0] * HEIGHT / camera["scale"]
    pixels[:, 1] = HEIGHT / 2 - projected[:, 1] * HEIGHT / camera["scale"]
    ordered = sorted(faces, key=lambda f: float(projected[f, 2].mean()), reverse=True)
    light = np.array([0.4, -0.5, 0.8])
    light /= np.linalg.norm(light)
    for face in ordered:
        triangle = pixels[face]
        x0 = max(0, int(np.floor(triangle[:, 0].min())))
        x1 = min(WIDTH, int(np.ceil(triangle[:, 0].max())) + 1)
        y0 = max(0, int(np.floor(triangle[:, 1].min())))
        y1 = min(HEIGHT, int(np.ceil(triangle[:, 1].max())) + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        a, b, c = triangle
        denominator = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if abs(denominator) < 1e-9:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1]
        px, py = xx + 0.5 - a[0], yy + 0.5 - a[1]
        u = (px * (c[1] - a[1]) - py * (c[0] - a[0])) / denominator
        v = ((b[0] - a[0]) * py - (b[1] - a[1]) * px) / denominator
        mask = (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8)
        if not np.any(mask):
            continue
        normal = np.cross(vertices[face[1]] - vertices[face[0]],
                          vertices[face[2]] - vertices[face[0]])
        length = np.linalg.norm(normal)
        shade = 0.55 + 0.45 * abs(float(np.dot(normal / length, light))) if length else 0.7
        patch = image[y0:y1, x0:x1]
        patch[mask] = patch[mask] * (1 - opacity) + np.asarray(color) * shade * opacity


def _draw_edges(image, vertices, faces, camera, color):
    relative = vertices - camera["target"]
    x = WIDTH / 2 + (relative @ camera["right"]) * HEIGHT / camera["scale"]
    y = HEIGHT / 2 - (relative @ camera["up"]) * HEIGHT / camera["scale"]
    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals /= np.maximum(lengths[:, None], 1e-12)
    edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    edge_faces = np.tile(np.arange(len(faces)), 3)
    edges = np.sort(edges, axis=1)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges, edge_faces = edges[order], edge_faces[order]
    unique, first_index, counts = np.unique(edges, axis=0, return_index=True, return_counts=True)
    draw = counts != 2
    paired = np.flatnonzero(counts == 2)
    if len(paired):
        first_normals = normals[edge_faces[first_index[paired]]]
        second_normals = normals[edge_faces[first_index[paired] + 1]]
        draw[paired] = np.sum(first_normals * second_normals, axis=1) < 0.96
    edges = unique[draw]
    if len(edges) > 2000:
        edges = edges[::int(np.ceil(len(edges) / 2000))]
    for first, second in edges:
        steps = min(1000, max(2, int(max(abs(x[first] - x[second]), abs(y[first] - y[second])))))
        xx = np.rint(np.linspace(x[first], x[second], steps)).astype(int)
        yy = np.rint(np.linspace(y[first], y[second], steps)).astype(int)
        inside = (xx >= 0) & (xx < WIDTH) & (yy >= 0) & (yy < HEIGHT)
        image[yy[inside], xx[inside]] = color


def issue_snapshot(generated_shape, source_shape, camera: dict) -> bytes:
    """Render orange generated geometry and translucent blue source geometry."""
    generated_vertices, generated_faces = _mesh(generated_shape)
    source_vertices, source_faces = _mesh(source_shape)
    image = np.empty((HEIGHT, WIDTH, 3), dtype=np.float64)
    image[:] = (239, 243, 247)
    _draw_triangles(image, source_vertices, source_faces, camera, (50, 115, 190), 0.75)
    _draw_triangles(image, generated_vertices, generated_faces, camera, (235, 90, 30), 0.62)
    _draw_edges(image, source_vertices, source_faces, camera, (32, 88, 160))
    _draw_edges(image, generated_vertices, generated_faces, camera, (171, 55, 20))
    # An outline locates the measured clash without painting over its centre.
    relative = camera["clash"] - camera["target"]
    x = int(round(WIDTH / 2 + float(relative @ camera["right"]) * HEIGHT / camera["scale"]))
    y = int(round(HEIGHT / 2 - float(relative @ camera["up"]) * HEIGHT / camera["scale"]))
    if 10 <= x < WIDTH - 10 and 10 <= y < HEIGHT - 10:
        yy, xx = np.ogrid[-10:11, -10:11]
        distance_sq = xx * xx + yy * yy
        ring = (distance_sq >= 81) & (distance_sq <= 100)
        patch = image[y - 10:y + 11, x - 10:x + 11]
        patch[ring] = (185, 20, 35)
    return _png(np.clip(image, 0, 255).astype(np.uint8))
