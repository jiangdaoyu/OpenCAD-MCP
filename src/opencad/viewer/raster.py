"""Headless orthographic renderer. No window server, GL context or GPU required."""

import math
from pathlib import Path

import cadquery as cq
import numpy as np
from numba import njit
from PIL import Image

from .mesh import meshes


@njit(cache=True, nogil=True)
def _raster(depth, labels, rgb, projected, triangles, face_ids, colors):
    """Resolve visibility at individual pixels, including intersecting objects."""
    height, width = depth.shape
    for index, (a, b, c) in enumerate(triangles):
        x0, y0, z0 = projected[a]
        x1, y1, z1 = projected[b]
        x2, y2, z2 = projected[c]
        den = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(den) < 1e-10:
            continue
        left = max(0, math.ceil(min(x0, x1, x2)))
        right = min(width - 1, math.floor(max(x0, x1, x2)))
        for y in range(max(0, math.ceil(min(y0, y1, y2))), min(height, math.floor(max(y0, y1, y2)) + 1)):
            for x in range(left, right + 1):
                u = ((x - x0) * (y2 - y0) - (x2 - x0) * (y - y0)) / den
                v = ((x1 - x0) * (y - y0) - (x - x0) * (y1 - y0)) / den
                w = 1 - u - v
                if min(u, v, w) < -1e-8:
                    continue
                z = z0 * w + z1 * u + z2 * v
                if z > depth[y, x]:
                    depth[y, x] = z
                    labels[y, x] = face_ids[index]
                    for channel in range(3):
                        rgb[y, x, channel] = round(
                            colors[a, channel] * w + colors[b, channel] * u + colors[c, channel] * v
                        )


def _normalize(array: np.ndarray) -> np.ndarray:
    return array / np.maximum(np.linalg.norm(array, axis=-1, keepdims=True), 1e-15)


def _normals(vertices: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    # Vertices are shared only inside one OCCT face. Keep machined creases sharp.
    a, b, c = (vertices[triangles[:, i]] for i in range(3))
    normals = np.zeros_like(vertices)
    cross = _normalize(np.cross(b - a, c - a))
    for i in range(3):
        np.add.at(normals, triangles[:, i], cross)
    return _normalize(normals)


def _shade(normals: np.ndarray, base: np.ndarray) -> np.ndarray:
    key = _normalize(np.array([-0.48, 0.68, 0.78]))
    half_vector = _normalize(key + [0, 0, 1])
    normals = np.where(normals[:, 2:3] < 0, -normals, normals)
    diffuse = 0.54 + 0.66 * np.maximum(0, normals @ key)
    rim = 0.17 * np.maximum(0, normals @ [0.7, -0.4, 0.35])
    gloss = 84 * np.maximum(0, normals @ half_vector) ** 22
    return np.clip(base * (diffuse + rim)[:, None] + gloss[:, None], 0, 255)


def render_multiview(parts: dict[str, cq.Shape], directory: Path, width: int = 1600) -> dict[str, dict]:
    """Write four PNGs and return per-view pixel calibration for their common world frame."""
    if isinstance(width, bool) or not isinstance(width, int) or not 256 <= width <= 4096:
        raise ValueError("PNG width must be an integer in [256, 4096]")
    models = meshes(parts, inspectable=False)
    geometry = []
    first = 1
    for model in models:
        ends = [face["first"] for face in model.faces] + [len(model.triangles)]
        ids = np.repeat(np.arange(first, first + len(model.faces), dtype=np.int32), np.diff(ends))
        first += len(model.faces)
        color = np.array([(model.color >> s) & 255 for s in (16, 8, 0)])
        geometry.append((model, ids, color, _normals(model.vertices, model.triangles)))

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    results = {}
    # Supersample small and standard outputs. Bound memory at larger resolutions.
    size = (width, round(width * 0.75))
    supersample = 2 if width <= 1920 else 1
    w, h = (v * supersample for v in size)
    for name, direction in (
        ("front", (0, -1, 0)),
        ("side", (1, 0, 0)),
        ("top", (0, 0, 1)),
        ("iso", (1, -1, 1)),
    ):
        z = _normalize(np.array(direction, dtype=float))
        x = _normalize(np.cross([0, 1, 0] if name == "top" else [0, 0, 1], z))
        rotation = np.stack((x, np.cross(z, x), z), axis=1)
        projected = [model.vertices @ rotation for model in models]
        low = np.min([p.min(axis=0) for p in projected], axis=0)
        high = np.max([p.max(axis=0) for p in projected], axis=0)
        span = np.maximum(high - low, 1e-15)
        scale = 0.86 * min(w / span[0], h / span[1])
        depth = np.full((h, w), -np.inf, dtype=np.float32)
        labels = np.zeros((h, w), dtype=np.int32)
        pixels = np.empty((h, w, 3), dtype=np.uint8)
        pixels[:] = (246, 248, 251)
        for points, (model, face_ids, base, normals) in zip(projected, geometry):
            points -= (low + high) / 2
            points *= [scale, -scale, scale]
            points += [w / 2, h / 2, 0]
            colors = _shade(normals @ rotation, base)
            _raster(depth, labels, pixels, points, model.triangles, face_ids, colors)
        # Trace visible face boundaries. Never draw the triangulation.
        line = np.zeros((h, w), dtype=bool)
        line[:, 1:] = labels[:, 1:] != labels[:, :-1]
        line[1:] |= labels[1:] != labels[:-1]
        pixels[line] = (42, 60, 78)
        path = directory / f"{name}.png"
        image = Image.fromarray(pixels)
        if image.size != size:
            image = image.resize(size, Image.Resampling.LANCZOS)
        image.save(path, compress_level=4)
        # Raster samples lie on integer coordinates before resizing. Pillow
        # maps pixel centres by (x + 0.5) / supersample - 0.5, so the exact
        # reference pixel carries a subpixel offset on supersampled images.
        results[name] = {
            "file": path.name,
            "projection": "orthographic",
            "width_px": size[0],
            "height_px": size[1],
            "right_axis": x.tolist(),
            "up_axis": rotation[:, 1].tolist(),
            "toward_camera": z.tolist(),
            "world_center_mm": (((low + high) / 2) @ rotation.T).tolist(),
            "center_px": [(n / 2 + 0.5) / supersample - 0.5 for n in (w, h)],
            "mm_per_pixel": float(supersample / scale),
        }
        del depth, labels, pixels, line, image
    return results
