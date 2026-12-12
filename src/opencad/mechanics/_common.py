"""Typed-by-convention registry for bounded, built-in OCCT generators."""

from copy import deepcopy
from inspect import signature
from math import cos, isfinite, radians, sin, tau

import cadquery as cq

_REGISTRY = {}
_ORIGIN = (0, 0, 0)
_Z = (0, 0, 1)


def part(check, variant, *, representation="simplified", motion=None):
    """Declare a measurable design target, not one obtained from the finished B-Rep."""

    def register(fn):
        defaults = {k: v.default for k, v in signature(fn).parameters.items()}
        component, axis, size, tolerance = check
        meta = {
            "description": fn.__doc__,
            "defaults": defaults,
            "representation": representation,
            "check": {"component": component, "axis": axis, "size": size, "tolerance": tolerance},
            "variant": variant,
        }
        _REGISTRY[fn.__name__] = fn, motion, meta
        return fn

    return register


def catalog() -> dict[str, dict]:
    """Defaults are millimetres, angles in degrees, counts integral."""
    return {k: deepcopy(v[2]) for k, v in _REGISTRY.items()}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def count(value, minimum, maximum, name):
    require(
        int(value) == value and minimum <= value <= maximum,
        f"{name} must be an integer in [{minimum}, {maximum}]",
    )
    return int(value)


def _resolve(kind, params):
    require(kind in _REGISTRY, f"Unknown mechanical component: {kind}")
    fn, motion, meta = _REGISTRY[kind]
    defaults = meta["defaults"]
    require(isinstance(params, dict), "Mechanical parameters must be an object")
    extra = params.keys() - defaults.keys()
    require(not extra, f"Unexpected {kind} parameters: {extra}")
    data = defaults | params
    for key, value in data.items():
        require(
            type(value) in (float, int) and abs(value) <= 1e5 and isfinite(value),
            f"{key} must be a finite number within +/-100000",
        )
        if key not in {"angle", "hip", "knee", "helix", "j1", "j2", "j3", "j4", "j5", "j6"}:
            minimum = 0 if key in {"backlash", "bore"} else 0.01
            require(value >= minimum, f"{key} must be at least {minimum}")
    return fn, motion, data


def build(kind: str, params: dict[str, float]) -> dict[str, cq.Shape]:
    """One named, validated OCCT solid per component in assembly coordinates."""
    fn, _, data = _resolve(kind, params)
    result = fn(**data)
    components = result if isinstance(result, dict) else {"body": result}
    for name, shape in components.items():
        solids = shape.Solids()
        require(
            len(solids) == 1 and solids[0].isValid() and solids[0].Volume() > 0,
            f"{kind}.{name} must contain one valid solid of positive volume",
        )
        components[name] = solids[0]
    return components


def kinematics(kind: str, params: dict[str, float]) -> dict:
    """Forward kinematics, conditional on a valid build at these dimensions."""
    _, motion, data = _resolve(kind, params)
    return motion(**data) if motion else {}


def spin(shape, angle):
    return shape.rotate(_ORIGIN, _Z, angle)


def xy(radius, angle):
    return radius * cos(angle), radius * sin(angle)


def around(radius, n):
    for i in range(n):
        yield xy(radius, tau * i / n)


def cylinder(radius, height, z=0, x=0, y=0):
    return cq.Solid.makeCylinder(radius, height, (x, y, z))


def tube(outer, inner, height, z=0):
    require(0 < inner < outer, "Expected 0 < inner radius < outer radius")
    return cq.Workplane("XY", origin=(0, 0, z)).circle(outer).circle(inner).extrude(height).val()


def box(x, y, z, sx, sy, sz):
    """Box using the lower-left-bottom corner."""
    return cq.Solid.makeBox(sx, sy, sz, (x, y, z))


def capsule(span, radius, depth, bore, z=0):
    """Double-eye link along X in the XY plane with eye centres at 0 and span."""
    require(0 < bore < radius and 2 * bore < span, "Link eyes must fit")
    return (
        cq.Workplane("XY", origin=(span / 2, 0, z))
        .slot2D(span + 2 * radius, 2 * radius)
        .pushPoints([(-span / 2, 0), (span / 2, 0)])
        .circle(bore)
        .extrude(depth)
        .val()
    )


def polar(radius, angle):
    return xy(radius, radians(angle))
