"""Rigid-body forward kinematics. All joint axes and poses are local to preceding links."""

import cadquery as cq

from ._common import box, capsule, cylinder, part, polar, require, spin, tube
from .parts import flange


def _leg(thigh, shin, hip, knee):
    require(65 <= thigh <= 300 and 65 <= shin <= 300, "Use 65–300 mm leg links")
    require(-60 <= hip <= 60 and 0 <= knee <= 140, "Hip or knee joint limit")
    x, y = polar(thigh, hip - 90)
    a, b = polar(shin, hip - knee - 90)
    return {
        "dof": 2,
        "points": {"hip": [0, 0, 0], "knee": [x, y, 0], "foot": [x + a, y + b, 0]},
        "angles": {"hip": hip, "knee": knee},
    }


@part(("hip_motor", "z", 28, 0.05), {"hip": 35}, motion=_leg)
def robot_leg(thigh=110, shin=105, hip=25, knee=65):
    """Sagittal quadruped leg, two rotary joints, drive envelopes and foot pad."""
    points = _leg(thigh, shin, hip, knee)["points"]
    x, y, _ = points["knee"]
    a, b, _ = points["foot"]
    upper = capsule(thigh, 14, 10, 5.1, 1)
    lower = capsule(shin, 10, 8, 5.1, -8)
    lighten = cq.Workplane("XY").center(thigh / 2, 0).slot2D(thigh - 45, 12).extrude(15).val()
    return {
        "hip_motor": tube(26, 5.1, 28, -28),
        "hip_pin": cylinder(5, 40, -28),
        "upper": spin(upper.cut(lighten), hip - 90),
        "knee_motor": tube(18, 5.1, 17, 12).translate((x, y, 0)),
        "knee_pin": cylinder(5, 39, -9, x, y),
        "lower": spin(lower, hip - knee - 90).translate((x, y, 0)),
        "foot_pin": cylinder(5, 16, -9, a, b),
        "foot_pad": tube(13, 5.1, 6, 1).translate((a, b, 0)),
    }


def _frames(upper, forearm, j1, j2, j3, j4, j5, j6):
    require(90 <= upper <= 500 and 80 <= forearm <= 500, "Arm lengths outside model envelope")
    require(
        abs(j1) <= 180
        and abs(j2) <= 60
        and abs(j3) <= 105
        and abs(j4) <= 180
        and abs(j5) <= 60
        and abs(j6) <= 360,
        "Arm joint limit",
    )
    loc = cq.Location
    yaw = loc(0, 0, 0, 0, 0, j1)
    shoulder = yaw * loc(0, 0, 68, 0, j2, 0)
    elbow = shoulder * loc(0, 0, upper, 0, j3, 0)
    roll = elbow * loc(0, 0, forearm, 0, 0, j4)
    pitch = roll * loc(0, 0, 35, 0, j5, 0)
    tool = pitch * loc(0, 0, 26, 0, 0, j6)
    return {
        "yaw": yaw,
        "shoulder": shoulder,
        "elbow": elbow,
        "roll": roll,
        "pitch": pitch,
        "tool": tool,
        "tcp": tool * loc(0, 0, 8),
    }


def _arm(upper, forearm, j1, j2, j3, j4, j5, j6):
    frames = _frames(upper, forearm, j1, j2, j3, j4, j5, j6)
    angles = {f"j{i}": v for i, v in enumerate((j1, j2, j3, j4, j5, j6), start=1)}
    return {"dof": 6, "points": {k: list(v.toTuple()[0]) for k, v in frames.items()}, "angles": angles}


def _axle(radius, y, length, z=0):
    return cq.Solid.makeCylinder(radius, length, (0, y, z), (0, 1, 0))


@part(("base", "x", 108, 0.05), {"j1": 25}, motion=_arm)
def robot_arm(upper=140, forearm=120, j1=15, j2=25, j3=45, j4=15, j5=20, j6=10):
    """Six-axis serial arm with shoulder, elbow, roll-pitch-roll wrist and tool flange."""
    frame = _frames(upper, forearm, j1, j2, j3, j4, j5, j6)
    base = flange(108, 28, 12, 88, 8, 6)
    turret = (
        cylinder(35, 17, 12.2)
        .fuse(box(-15, -12, 27, 30, 24, 41), _axle(15, -12, 24, 68))
        .clean()
        .cut(_axle(6.1, -13, 26, 68))
    )
    side = cq.Location(cq.Plane((0, 14, 0), xDir=(0, 0, 1), normal=(0, 1, 0)))
    link = capsule(upper, 18, 18, 6.1)
    pocket = cq.Workplane("XY").center(upper / 2, 0).slot2D(upper - 55, 15).extrude(19).val()
    lower = (
        _axle(15, -12, 24)
        .fuse(box(-11, -12, 0, 22, 24, forearm - 12), cylinder(18, 15, forearm - 15))
        .clean()
        .cut(_axle(6.1, -13, 26))
    )
    fork = cylinder(18, 16.6, 0.2)
    for y in [-16, 9]:
        ear = box(-8, y, 14, 16, 7, 21).fuse(_axle(8, y, 7, 35)).clean()
        fork = fork.fuse(ear)
    fork = fork.cut(_axle(3.1, -17, 34, 35))
    wrist = _axle(9, -8, 16).fuse(cylinder(7, 25.8)).cut(_axle(3.1, -10, 20))
    return {
        "base": base,
        "turret": turret.moved(frame["yaw"]),
        "shoulder_pin": _axle(6, -14, 48).moved(frame["shoulder"]),
        "upper": link.cut(pocket).moved(frame["shoulder"] * side),
        "elbow_pin": _axle(6, -14, 48).moved(frame["elbow"]),
        "forearm": lower.moved(frame["elbow"]),
        "fork": fork.moved(frame["roll"]),
        "wrist_pin": _axle(3, -17, 34).moved(frame["pitch"]),
        "wrist": wrist.moved(frame["pitch"]),
        "flange": flange(31, 7, 8, 23, 6, 3).moved(frame["tool"]),
    }
