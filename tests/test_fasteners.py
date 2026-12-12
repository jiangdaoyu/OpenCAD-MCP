"""Check joint stack-up, geometric envelopes and the size-indexed parts list."""

import json
from math import pi, sqrt

import pytest

from opencad.analysis import interference
from opencad.engine import build as build_plan
from opencad.ir import Plan
from opencad.mechanics import build, fastener_catalog, fastener_schedule


@pytest.mark.parametrize(
    ("diameter", "pitch", "across", "head", "nut", "bore", "outer", "t", "hole", "first", "last"),
    [
        (5, 0.8, 8, 3.5, 4.7, 5.3, 10, 1, 5.5, 10, 50),
        (6, 1, 10, 4, 5.2, 6.4, 12, 1.6, 6.6, 12, 60),
        (8, 1.25, 13, 5.3, 6.8, 8.4, 16, 1.6, 9, 16, 80),
        (10, 1.5, 16, 6.4, 8.4, 10.5, 20, 2, 11, 20, 100),
        (12, 1.75, 18, 7.5, 10.8, 13, 24, 2.5, 13.5, 25, 120),
        (16, 2, 24, 10, 14.8, 17, 30, 3, 17.5, 35, 160),
    ],
)
def test_catalog_sizes(diameter, pitch, across, head, nut, bore, outer, t, hole, first, last):
    row = fastener_catalog()[f"M{diameter}"]
    assert row["lengths"] == [
        x for x in (10, 12, 16, *range(20, 71, 5), *range(80, 161, 10)) if first <= x <= last
    ]
    for length in row["lengths"]:
        # A constant two pitches of nominal protrusion, also exercising
        # fractional grip values at the shortest and longest catalogue lengths.
        grip = length - 2 * t - nut - 2 * pitch
        params = {"diameter": diameter, "length": length, "grip": grip}
        schedule = fastener_schedule(params)
        assert schedule["thread"] == f"M{diameter}x{pitch:g}"
        assert schedule["representation"] == "simplified"
        fit = schedule["fit"]
        assert fit["clearance_hole_mm"] == hole
        assert fit["projection_pitches"] == pytest.approx(2)
        assert fit["minimum_length_mm"] == pytest.approx(length - 2 * pitch)
        assert fit["washer_radial_clearance_mm"] == pytest.approx((bore - diameter) / 2)
        assert fit["plate_radial_clearance_mm"] == pytest.approx((hole - diameter) / 2)
        parts = build("metric_joint", params)
        assert parts.keys() == {"bolt", "nut", "head_washer", "nut_washer"}
        names = [key for item in schedule["items"] for key in item["components"]]
        assert sorted(names) == sorted(parts)
        assert [(item["reference"], item["quantity"]) for item in schedule["items"]] == [
            ("ISO 4017", 1),
            ("ISO 4032", 1),
            ("ISO 7089", 2),
        ]
        # Test circular and hexagonal cross sections independently of the
        # generator's construction sequence.
        bolt = parts["bolt"]
        hex_area = sqrt(3) * across**2 / 2
        shank = pi * (diameter / 2) ** 2
        assert bolt.Volume() == pytest.approx(hex_area * head + shank * length)
        assert parts["nut"].Volume() == pytest.approx((hex_area - shank) * nut)
        assert bolt.BoundingBox().xlen == pytest.approx(across)
        assert bolt.BoundingBox().zmin == pytest.approx(-t - head)
        assert bolt.BoundingBox().zmax == pytest.approx(length - t)
        assert parts["nut"].BoundingBox().zmin == pytest.approx(grip + t)
        assert parts["nut"].BoundingBox().zmax == pytest.approx(grip + t + nut)
        for key, z in [("head_washer", -t), ("nut_washer", grip)]:
            washer = parts[key]
            assert washer.Volume() == pytest.approx(pi * (outer**2 - bore**2) * t / 4)
            assert washer.BoundingBox().zmin == pytest.approx(z)
            assert washer.BoundingBox().xlen == pytest.approx(outer)
        assert not interference(parts)["interference"]


def test_default_schedule_and_flush_boundary():
    catalog = fastener_catalog()
    assert sum(len(v["lengths"]) for v in catalog.values()) == 80
    catalog["M8"]["lengths"].clear()
    default = fastener_schedule({})
    json.dumps(default, allow_nan=False)
    assert [i["designation"] for i in default["items"]] == ["M8x1.25x30", "M8x1.25", "M8"]
    assert default["fit"]["shortest_catalog_length_mm"] == 30
    assert default["fit"]["projection_mm"] == 4
    flush = fastener_schedule({"grip": 15, "length": 25})
    assert flush["fit"]["projection_mm"] == 0
    with pytest.raises(ValueError, match="at least 30"):
        fastener_schedule({"grip": 15.001, "length": 25})


@pytest.mark.parametrize(
    "params",
    [
        {"diameter": 7},
        {"diameter": 8.5},
        {"length": 75},
        {"length": 15},
        {"length": 30.1},
        {"length": 20},
        {"length": float("inf")},
        {"grip": 0},
        {"grip": 100},
        {"pitch": 1},
        {"grip": False},
    ],
)
def test_reject_unspecified_or_impossible_selections(params):
    with pytest.raises(ValueError):
        fastener_schedule(params)
    with pytest.raises(ValueError):
        build("metric_joint", params)


def test_two_plate_assembly_uses_through_hole_and_reports_an_undersized_hole():
    plan = Plan.model_validate(
        {
            "name": "Joint",
            "parameters": {"t": 8, "hole": 9},
            "features": [
                {"id": "blank", "op": "cylinder", "args": {"radius": 30, "height": "=t"}},
                {"id": "drill", "op": "cylinder", "args": {"radius": "=hole/2", "height": "=t"}},
                {"id": "bottom", "op": "cut", "inputs": ["blank", "drill"]},
                {"id": "top", "op": "instance", "inputs": ["bottom"], "args": {"offset": [0, 0, "=t"]}},
                {
                    "id": "hardware",
                    "op": "mechanical",
                    "args": {
                        "kind": "metric_joint",
                        "params": {"diameter": 8, "length": 30, "grip": "=2*t"},
                    },
                },
                {"id": "joint", "op": "assembly", "inputs": ["bottom", "top", "hardware"]},
            ],
        }
    )
    model = build_plan(plan)
    assert len(model.parts) == 6
    assert not interference(model.parts)["interference"]
    assert model.parts["joint.hardware.bolt"].distance(model.parts["joint.bottom"]) == pytest.approx(0.5)
    plan.parameters["hole"] = 7.5
    clashes = interference(build_plan(plan).parts)["interference"]
    assert len(clashes) == 2
    for hit in clashes:
        assert hit["volume_mm3"] == pytest.approx(pi / 4 * (8**2 - 7.5**2) * 8)
