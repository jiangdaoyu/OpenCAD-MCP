"""Tessellate private copies, preserving B-Rep provenance for the display layer."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cadquery as cq
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location

from ..analysis import edge_length, surface_area, volume_properties

# Components alternate cool machining finishes and warmer accents.
PALETTE = (0x749AB8, 0xDE9968, 0x54A89F, 0xA9B8CB, 0xA89DC7, 0xD3AE58, 0x537795)


@dataclass
class Mesh:
    name: str
    vertices: np.ndarray
    triangles: np.ndarray
    # Each entry starts a contiguous range of triangle indices.
    faces: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    bounds: list[float]
    volumes: list[float]
    color: int

    def document(self, origin: np.ndarray) -> dict:
        """Keep float32 vertex buffers local to each part even in a large assembly."""
        local = (np.array(self.bounds[:3]) + np.array(self.bounds[3:])) / 2
        return {
            "name": self.name,
            "offset": (local - origin).tolist(),
            "positions": (self.vertices - local).ravel().round(8).tolist(),
            "indices": self.triangles.ravel().tolist(),
            "faces": self.faces,
            "edges": [
                {**e, "points": (e["points"] - local).ravel().round(8).tolist()} for e in self.edges
            ],
            "bounds": self.bounds,
            "volumes": self.volumes,
            "color": self.color,
        }


def _part(name: str, shape: cq.Shape, color: int, inspectable: bool) -> Mesh:
    part = shape.copy(mesh=False)
    box = part.BoundingBox()
    bounds = [box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax]
    # Absolute chord error in mm. Never expose this as a dimensional tolerance.
    chord = max(1.0e-5, box.DiagonalLength / 4000)
    mesher = BRepMesh_IncrementalMesh(part.wrapped, chord, False, 0.12, False)
    if not mesher.IsDone():
        raise ValueError(f"OCCT could not generate a display mesh for {name}")

    bodies = part.Solids() if inspectable else []
    # Split solids can share one topological face with opposite orientations.
    # Keep its full incidence list even though Faces() emits the face only once.
    owners = defaultdict(list)
    for index, body in enumerate(bodies):
        for boundary in body.Faces():
            owners[boundary].append(index)
    vertices, triangles, faces, edges = [], [], [], []
    for face in part.Faces():
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
        if mesh is None or not mesh.NbTriangles():
            raise ValueError(f"Unmeshed face in {name}")
        if len(triangles) + mesh.NbTriangles() > 1_500_000:
            raise ValueError(f"Display mesh exceeds the per-part triangle limit for {name}")
        meta: dict[str, Any] = {"first": len(triangles)}
        if inspectable:
            ids = owners[face]
            meta.update(
                kind=face.geomType(),
                area=surface_area(face),
                owners=ids,
                body=ids[0] if len(ids) == 1 else None,
            )
        faces.append(meta)
        transform = location.Transformation()
        offset = len(vertices) - 1  # OCCT nodes start at 1
        for i in range(1, mesh.NbNodes() + 1):
            vertices.append(mesh.Node(i).Transformed(transform).Coord())
        reverse = face.wrapped.Orientation() == TopAbs_REVERSED
        for i in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(i).Get()
            if reverse:
                b, c = c, b
            triangles.append((a + offset, b + offset, c + offset))
    if not triangles:
        raise ValueError(f"{name} has no displayable faces")

    if inspectable:
        for edge in part.Edges():
            if BRep_Tool.Degenerated_s(edge.wrapped):
                continue
            length = edge_length(edge)
            # The part's global chord error can exceed a small bore diameter.
            # Adapt to local edge length, and limit circular steps to ~5.6°.
            local = min(chord, max(1e-7, length / 4096))
            if edge.geomType() == "CIRCLE":
                local = min(local, max(1e-7, edge.radius() * (1 - np.cos(np.pi / 64))))
            points, _ = edge.sample(float(local))
            if edge.IsClosed():
                if len(points) < 64:
                    points, _ = edge.sample(64)
                points.append(points[0])
            if len(points) < 2:
                raise ValueError(f"Unsampled edge in {name}")
            edges.append(
                {
                    "kind": edge.geomType(),
                    "length": length,
                    "points": np.array([p.toTuple() for p in points], dtype=float),
                }
            )
    return Mesh(
        name,
        np.array(vertices, dtype=float),
        np.array(triangles, dtype=np.int32),
        faces,
        edges,
        bounds,
        [volume_properties(body).Mass() for body in bodies],
        color,
    )


def meshes(parts: dict[str, cq.Shape], *, inspectable: bool) -> list[Mesh]:
    if not parts:
        raise ValueError("At least one CAD part is required")
    result = []
    count = 0
    for i, (name, shape) in enumerate(parts.items()):
        model = _part(name, shape, PALETTE[i % len(PALETTE)], inspectable)
        count += len(model.triangles)
        if count > 2_000_000:
            raise ValueError("Display scene exceeds two million triangles")
        result.append(model)
    return result
