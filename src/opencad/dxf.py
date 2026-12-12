"""Turn a selected 2D DXF model-space contour into a checked, editable extrusion."""

import base64
import hashlib
import math
from collections import Counter
from io import StringIO
from typing import Literal

from ezdxf.entities import factory
from ezdxf.lldxf.const import DXFStructureError
from ezdxf.lldxf.extendedtags import ExtendedTags
from ezdxf.lldxf.tagger import ascii_tags_loader, tag_compiler
from ezdxf.lldxf.types import DXFTag
from pydantic import Field

from .ir import Id, Plan, Strict

UNITS = {1: ("in", 25.4), 4: ("mm", 1.0), 5: ("cm", 10.0), 6: ("m", 1000.0)}
REQUIRED = {
    "LINE": (10, 20, 11, 21),
    "CIRCLE": (10, 20, 40),
    "ARC": (10, 20, 40, 50, 51),
    "LWPOLYLINE": (90,),
}
TOL = 1e-7


class ProfileRequest(Strict):
    dxf_base64: str = Field(min_length=1, max_length=3_000_000)
    thickness_mm: float = Field(gt=1e-5, le=1e5)
    name: Id = "drawing_part"
    layers: list[str] | None = Field(default=None, min_length=1, max_length=32)
    units: Literal["mm", "cm", "m", "in"] | None = None


def _sections(raw):
    """Read only header units and model entities. Never open blocks or external resources."""
    source = raw.decode("utf-8-sig")
    if "\0" in source or len(source.splitlines()) > 160_000:
        raise ValueError("expected a bounded, text DXF")
    try:
        tags = list(ascii_tags_loader(StringIO(source, newline=None)))
    except DXFStructureError as exc:
        raise ValueError("invalid DXF group code") from exc
    if not tags or tags[-1] != (0, "EOF") or any(len(tag.value) > 4096 for tag in tags):
        raise ValueError("invalid DXF end or oversized tag")
    found = {}
    i = 0
    while i < len(tags) - 1:
        if tags[i] != (0, "SECTION") or tags[i + 1].code != 2:
            raise ValueError("malformed DXF section")
        name = tags[i + 1].value
        if name in found:
            raise ValueError("duplicate DXF section")
        start = i + 2
        i = start
        while i < len(tags) and tags[i] != (0, "ENDSEC"):
            i += 1
        if i == len(tags):
            raise ValueError("missing ENDSEC")
        found[name] = tags[start:i]
        i += 1
    units = None
    header = found.get("HEADER", [])
    for i, tag in enumerate(header):
        if tag == (9, "$INSUNITS"):
            if units is not None or i + 1 >= len(header) or header[i + 1].code != 70:
                raise ValueError("ambiguous $INSUNITS")
            units = int(header[i + 1].value)
    entities = found.get("ENTITIES")
    if not entities or entities[0].code != 0:
        raise ValueError("no DXF entities")
    return units or 0, entities


def _records(tags, layers):
    starts = [i for i, tag in enumerate(tags) if tag.code == 0] + [len(tags)]
    if len(starts) > 4097:
        raise ValueError("too many DXF entities")
    selected = []
    skipped = Counter()
    used = Counter()
    for first, stop in zip(starts, starts[1:]):
        block = tags[first:stop]
        fields = Counter(t.code for t in block)
        if fields[8] > 1 or fields[67] > 1:
            raise ValueError("ambiguous layer or paper space")
        layer = next((t.value for t in block if t.code == 8), "0")
        if any(t.code == 67 and int(t.value) != 0 for t in block):
            skipped["paper_space"] += 1
            continue
        if layers is not None and layer not in layers:
            skipped["other_layers"] += 1
            continue
        kind = block[0].value
        if kind not in REQUIRED:
            raise ValueError(f"unsupported profile entity {kind[:40]}, select contour layers explicitly")
        if len(layer) > 255 or len(block) > 2400 or any(fields[k] != 1 for k in REQUIRED[kind]):
            raise ValueError(f"invalid {kind} fields")
        if any(fields[c] > 1 for c in (39, 210, 220, 230)) or any(
            t.code == 60 and int(t.value) != 0 for t in block
        ):
            raise ValueError("hidden or ambiguous geometry")
        if kind == "LWPOLYLINE":
            count = int(next(t.value for t in block if t.code == 90))
            if not 2 <= count <= 256 or count != fields[10] or count != fields[20]:
                raise ValueError("invalid polyline vertex count")
        if fields[210] and any(fields[c] != 1 for c in (210, 220, 230)):
            raise ValueError("incomplete normal")
        normal = {t.code: float(t.value) for t in block if t.code in (210, 220, 230)}
        if normal and (normal.get(210) != 0 or normal.get(220) != 0 or abs(normal.get(230, 0)) != 1):
            raise ValueError("only XY contours with a vertical normal are supported")
        try:
            # tag_compiler looks ahead for an optional Z coordinate. Without a following
            # tag, a record ending with an XY pair would silently lose its last vertex.
            end = DXFTag(0, "ENDSEC")
            compiled = list(tag_compiler(iter([*block, end])))
            if not compiled or compiled.pop() != end:
                raise ValueError("truncated entity")
            entity = factory.load(ExtendedTags(compiled))
            if kind == "LWPOLYLINE" and len(entity) != count:
                raise ValueError("polyline lost vertices")
        except Exception as exc:
            raise ValueError(f"bad DXF {kind} record") from exc
        if entity.dxf.get("thickness", 0):
            raise ValueError("DXF entity thickness cannot be interpreted as a planar boundary")
        used[layer] += 1
        selected.append(entity)
        if len(selected) > 256:
            raise ValueError("more than 256 selected entities")
    if not selected or layers is not None and set(layers) != used.keys():
        raise ValueError("missing or empty contour layer")
    return selected, dict(used), dict(skipped)


def _geometry(entities, factor):
    curves = []
    circles = []
    elevation = None

    def point(v):
        nonlocal elevation
        x, y, z = (coord * factor for coord in v)
        if not all(abs(coord) <= 1e7 for coord in (x, y, z)):
            raise ValueError("invalid DXF coordinates")
        if elevation is None:
            elevation = z
        if abs(z - elevation) > TOL:
            raise ValueError("contour must be coplanar")
        return [x, y]

    def edge(start, end, mid=None, area=0.0):
        if math.dist(start, end) <= TOL or not math.isfinite(area):
            raise ValueError("degenerate DXF segment")
        data = dict(kind="line", start=start, end=end)
        if mid is not None:
            data.update(kind="arc", mid=mid)
        curves.append((data, area))

    for e in entities:
        kind = e.dxftype()
        if kind == "LINE":
            edge(point(e.dxf.start), point(e.dxf.end))
        elif kind == "LWPOLYLINE":
            if e.has_width or e.dxf.const_width or any(p[2] or p[3] for p in e):
                raise ValueError("polyline with width is ambiguous")
            points = [point(v) for v in e.vertices_in_wcs()]
            for i in range(len(points) if e.closed else len(points) - 1):
                start, end = points[i], points[(i + 1) % len(points)]
                bulge = float(e[i][4]) * e.dxf.extrusion.z
                if not bulge:
                    edge(start, end)
                    continue
                if not 1e-10 <= abs(bulge) <= 1e5:
                    raise ValueError("bulge outside supported range")
                x, y = start
                dx, dy = end[0] - x, end[1] - y
                mid = [x + (dx + dy * bulge) / 2, y + (dy - dx * bulge) / 2]
                theta = 4 * math.atan(bulge)
                radius = math.hypot(dx, dy) * (1 + bulge**2) / (4 * abs(bulge))
                edge(start, end, mid, 0.5 * radius**2 * (theta - math.sin(theta)))
        else:
            radius = e.dxf.radius * factor
            if not TOL < radius <= 1e7:
                raise ValueError("invalid DXF radius")
            if kind == "CIRCLE":
                circles.append((point(e.ocs().to_wcs(e.dxf.center)), radius))
            else:
                begin = e.dxf.start_angle
                extent = (e.dxf.end_angle - begin) % 360
                if not 0 < extent < 360:
                    raise ValueError("ambiguous arc sweep")
                a, m, b = map(point, e.vertices([begin, begin + extent / 2, begin + extent]))
                theta = math.radians(extent) * e.dxf.extrusion.z
                edge(a, b, m, 0.5 * radius**2 * (theta - math.sin(theta)))
        if len(curves) + len(circles) > 256 or len(circles) > 60:
            raise ValueError("profile exceeds 256 edges or 60 circles")
    return curves, circles, elevation


def _areas(curves):
    """Trace unoriented, unbranched loops and sum chord and circular segment areas."""
    ends = [p for e, _ in curves for p in (e["start"], e["end"])]
    mates = {}
    for i, p in enumerate(ends):
        choices = [j for j, q in enumerate(ends) if j != i and math.dist(p, q) <= TOL]
        if len(choices) != 1:
            raise ValueError("profile is open or branched at a segment endpoint")
        mates[i] = choices[0]
    used = set()
    loops = []
    for first in range(0, len(ends), 2):
        if first // 2 in used:
            continue
        origin = ends[first]
        cursor = first
        contributions = []
        while True:
            index = cursor // 2
            if index in used:
                raise ValueError("repeated profile edge")
            used.add(index)
            a, b = ends[cursor], ends[cursor ^ 1]
            chord = (
                (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])
            ) / 2
            contributions.append(chord + curves[index][1] * (-1 if cursor % 2 else 1))
            cursor = mates[cursor ^ 1]
            if cursor == first:
                break
        area = abs(math.fsum(contributions))
        if not area > 1e-10:
            raise ValueError("zero area contour")
        loops.append(area)
    return loops


def import_profile(request):
    from .engine import build

    req = ProfileRequest.model_validate(request)
    raw = base64.b64decode(req.dxf_base64, validate=True)
    code, tags = _sections(raw)
    if code == 0:
        if not req.units:
            raise ValueError("unitless DXF requires explicit units")
        code = next(k for k, (u, _) in UNITS.items() if u == req.units)
    if code not in UNITS:
        raise ValueError("unsupported model-space units")
    units, factor = UNITS[code]
    if req.units and units != req.units:
        raise ValueError("supplied units disagree with DXF $INSUNITS")
    records, used, skipped = _records(tags, req.layers)
    curves, circles, z = _geometry(records, factor)
    loops = _areas(curves)
    areas = loops + [math.pi * r * r for _, r in circles]
    outer = areas.index(max(areas))
    area = 2 * areas[outer] - math.fsum(areas)
    if not area > 1e-8:
        raise ValueError("one outer loop with non-overlapping internal voids required")

    def scaled(x):
        return f"=scale*({x!r})"

    params = {"scale": 1.0, "thickness": req.thickness_mm}
    entities = [
        {"kind": e["kind"], **{k: list(map(scaled, v)) for k, v in e.items() if k != "kind"}}
        for e, _ in curves
    ]
    checks = [dict(metric="z", target="=thickness", tolerance=1e-6)]
    signed = math.fsum(a if i == outer else -a for i, a in enumerate(loops))
    terms = [repr(signed)]
    for i, (center, radius) in enumerate(circles):
        x, y, r = f"c{i + 1}_x", f"c{i + 1}_y", f"c{i + 1}_r"
        params.update({x: center[0], y: center[1], r: radius})
        entities.append(dict(kind="circle", center=[f"=scale*{x}", f"=scale*{y}"], radius=f"=scale*{r}"))
        sign = "+" if len(loops) + i == outer else "-"
        terms.append(f"{sign}{math.pi}*{r}*{r}")
        checks.append(
            dict(
                metric="diameter",
                target=f"=scale*2*{r}",
                tolerance=1e-6,
                selector=dict(
                    geometry="CYLINDER", near=[f"=scale*({x}+{r})", f"=scale*{y}", "=thickness/2"]
                ),
            )
        )
    chunks = []
    for i in range(0, len(terms), 5):
        key = f"net_area_{i // 5}"
        params[key] = "=" + "".join(terms[i : i + 5])
        chunks.append(key)
    params["area_mm2"] = "=scale*scale*(" + "+".join(chunks) + ")"
    checks.append(
        dict(
            metric="volume",
            target="=area_mm2*thickness",
            tolerance=max(1e-6, 1e-9 * area * req.thickness_mm),
        )
    )
    digest = hashlib.sha256(raw).hexdigest()
    assumptions = [
        f"DXF source SHA-256 {digest}. Selected model-space layers only. Input units {units}.",
        f"The common source elevation {z:.12g} mm is reset to zero. Extrusion thickness was supplied separately.",
        "Constant section in +Z. Inner loops are through voids. No threads, blind features, hidden details or dimensions inferred.",
        "The volume and diameter checks test translation consistency. Review manufacturing tolerances and material independently.",
    ]
    if skipped:
        assumptions.append(
            f"Skipped {sum(skipped.values())} records outside the selected model-space layers."
        )
    plan = Plan(
        name=req.name,
        parameters=params,
        features=[
            dict(id="contour", op="sketch", args=dict(entities=entities)),
            dict(
                id="part",
                op="extrude",
                inputs=["contour"],
                args=dict(height="=thickness", direction=[0, 0, 1]),
            ),
        ],
        checks=checks,
        assumptions=assumptions,
    )
    model = build(plan)
    stats = model.report["total"]
    if stats["solids"] != 1 or not stats["valid"]:
        raise ValueError("expected one valid extruded solid")
    return dict(
        plan=plan.model_dump(mode="json"),
        source_sha256=digest,
        units=units,
        selected=used,
        excluded=skipped,
        elevation_mm=z,
        loops=len(areas),
        area_mm2=area,
        verification=model.report["checks"],
        geometry=stats,
    )
