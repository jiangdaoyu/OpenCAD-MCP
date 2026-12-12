"""Coarse metric fastener envelopes. Sources and modelling limits in docs/fasteners.md."""

from dataclasses import dataclass

from ._common import _resolve, cylinder, part, require
from .parts import _hex, washer


@dataclass(frozen=True)
class _Size:
    pitch: float
    across: int
    head_height: float
    nut_height: float
    washer_bore: float
    washer_outer: int
    washer_width: float
    clearance: float


# ISO 4017 head, ISO 4032 style 1 nut, ISO 7089 normal washer and
# ISO 273 medium through-hole dimensions, all in millimetres.
_SIZES = {
    5: _Size(0.8, 8, 3.5, 4.7, 5.3, 10, 1, 5.5),
    6: _Size(1, 10, 4, 5.2, 6.4, 12, 1.6, 6.6),
    8: _Size(1.25, 13, 5.3, 6.8, 8.4, 16, 1.6, 9),
    10: _Size(1.5, 16, 6.4, 8.4, 10.5, 20, 2, 11),
    12: _Size(1.75, 18, 7.5, 10.8, 13, 24, 2.5, 13.5),
    16: _Size(2, 24, 10, 14.8, 17, 30, 3, 17.5),
}


def _lengths(diameter):
    series = (10, 12, 16, *range(20, 71, 5), *range(80, 161, 10))
    return [v for v in series if 2 * diameter <= v <= 10 * diameter]


def fastener_catalog() -> dict[str, dict]:
    """Return independent JSON-ready records indexed by nominal thread size."""
    return {
        f"M{d}": {
            "diameter": d,
            "pitch": s.pitch,
            "lengths": _lengths(d),
            "head_across": s.across,
            "head_height": s.head_height,
            "nut_across": s.across,
            "nut_height": s.nut_height,
            "washer_bore": s.washer_bore,
            "washer_outer": s.washer_outer,
            "washer_width": s.washer_width,
            "clearance_hole_mm": s.clearance,
        }
        for d, s in _SIZES.items()
    }


def _fit(diameter, length, grip):
    require(diameter in _SIZES, "Choose a supported metric thread diameter: 5, 6, 8, 10, 12 or 16 mm")
    s = _SIZES[diameter]
    lengths = _lengths(diameter)
    require(length in lengths, f"Choose an M{diameter:g} under-head length from {lengths} mm")
    # No additional projection is prescribed. Flush seating is accepted at
    # nominal dimensions, with a tiny allowance for floating-point arithmetic.
    total = grip + 2 * s.washer_width + s.nut_height
    shortest = next((v for v in lengths if v + 1e-10 >= total), None)
    require(shortest is not None, f"No listed length covers the {total:g} mm joint stack")
    require(length >= shortest, f"Length does not cover the joint stack. Choose at least {shortest} mm")
    projection = max(0.0, length - total)
    return s, {
        "clearance_hole_mm": s.clearance,
        "clearance_reference": "ISO 273 medium",
        "plate_radial_clearance_mm": round((s.clearance - diameter) / 2, 6),
        "washer_radial_clearance_mm": round((s.washer_bore - diameter) / 2, 6),
        "minimum_length_mm": round(total, 10),
        "shortest_catalog_length_mm": shortest,
        "projection_mm": round(projection, 10),
        "projection_pitches": round(projection / s.pitch, 10),
    }


def fastener_schedule(params: dict[str, float]) -> dict:
    """Return the nominal joint stack and three bill-of-materials lines."""
    _, _, values = _resolve("metric_joint", params)
    size, fit = _fit(**values)
    d = int(values["diameter"])
    length = int(values["length"])
    thread = f"M{d}x{size.pitch:g}"

    def item(kind, reference, designation, *components):
        return {
            "kind": kind,
            "reference": reference,
            "designation": designation,
            "quantity": len(components),
            "components": list(components),
        }

    return {
        "thread": thread,
        "diameter": d,
        "pitch": size.pitch,
        "length": length,
        "grip": values["grip"],
        "fit": fit,
        "items": [
            item("bolt", "ISO 4017", f"{thread}x{length}", "bolt"),
            item("nut", "ISO 4032", thread, "nut"),
            item("washer", "ISO 7089", f"M{d}", "head_washer", "nut_washer"),
        ],
        "representation": "simplified",
    }


@part(("bolt", "z", 35.3, 0.01), {"length": 35})
def metric_joint(diameter=8, length=30, grip=16):
    """Coarse metric bolt, nut and two washers. Plates span Z=0 to grip, smooth thread envelopes."""
    size, _ = _fit(diameter, length, grip)
    t = size.washer_width
    head = _hex(size.across, size.head_height, -t - size.head_height)
    bolt = head.fuse(cylinder(diameter / 2, length, -t))
    flat = washer(size.washer_outer, size.washer_bore, t)
    nut = _hex(size.across, size.nut_height, grip + t).cut(
        cylinder(diameter / 2, size.nut_height, grip + t)
    )
    return {
        "bolt": bolt,
        "head_washer": flat.translate((0, 0, -t)),
        "nut_washer": flat.translate((0, 0, grip)),
        "nut": nut,
    }
