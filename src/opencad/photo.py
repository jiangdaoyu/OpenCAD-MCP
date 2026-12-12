"""Fit one filled, axis-aligned plate in a calibrated, orthographic raster."""

import base64
import math
from io import BytesIO

import numpy as np
from PIL import Image
from pydantic import TypeAdapter
from scipy import ndimage
from scipy.optimize import minimize_scalar

from .ir import Id, Plan, bounded


class _Ambiguous(Exception):
    """Valid input but insufficient evidence for the supported geometry."""


def _decode(data):
    if not isinstance(data, str) or len(data) > 6_000_000:
        raise ValueError("expected at most 6000000 base64 characters")
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > 12_000_000 or max(image.size) > 16384:
                raise ValueError("image exceeds pixel budget")
            if getattr(image, "is_animated", False) or image.getexif().get(274, 1) != 1:
                raise ValueError("expected one upright frame in stored pixel coordinates")
            if "A" in image.getbands() or "transparency" in image.info:
                if image.convert("RGBA").getextrema()[3] != (255, 255):
                    raise ValueError("transparent backgrounds are unsupported")
            return np.asarray(image.convert("RGB"))
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid PNG or JPEG") from exc


def _vector(values, length):
    if not isinstance(values, list) or len(values) != length:
        raise ValueError(f"expected a vector with {length} coordinates")
    return [bounded(v) for v in values]


def _scale(view, scale_mm, calibration, size):
    def point(values):
        p = _vector(values, 2)
        if not all(0 <= v < limit for v, limit in zip(p, size)):
            raise ValueError("point outside image")
        return p

    source = "view" if view is not None else "calibration"
    scale = dict(source=source, relative_error=None, span_error_mm=None)
    if view is not None:
        if (
            not isinstance(view, dict)
            or view.get("projection") != "orthographic"
            or [view.get("width_px"), view.get("height_px")] != size
            or _vector(view.get("right_axis"), 3) != [1, 0, 0]
            or _vector(view.get("up_axis"), 3) != [0, 1, 0]
            or _vector(view.get("toward_camera"), 3) != [0, 0, 1]
        ):
            raise ValueError("expected an orthographic XY top view matching the image dimensions")
        point(view.get("center_px"))
        _vector(view.get("world_center_mm"), 3)
        scale["mm_per_pixel"] = bounded(view.get("mm_per_pixel"))
    if scale_mm is not None or calibration is not None:
        if (
            not isinstance(calibration, list)
            or len(calibration) != 2
            or not 0 < bounded(scale_mm) <= 1e6
        ):
            raise ValueError("provide two calibration points and their positive distance in mm")
        span = math.dist(*map(point, calibration))
        if span < 20:
            raise ValueError("calibration segment must span at least 20 pixels")
        ratio = scale_mm / span
        if not 1e-6 <= ratio <= 1e6:
            raise ValueError("unsupported calibration scale")
        # Moving each endpoint by up to half a pixel per axis changes a
        # Euclidean span by at most sqrt(2) pixels, by triangle inequality.
        scale.update(
            calibration_px=span,
            calibration_mm_per_pixel=ratio,
            endpoint_relative_bound=math.sqrt(2) / (span - math.sqrt(2)),
        )
        if view is not None:
            error = abs(scale["mm_per_pixel"] * span - scale_mm)
            scale.update(
                relative_error=error / scale_mm,
                span_error_mm=error,
                endpoint_span_bound_mm=math.sqrt(2) * scale["mm_per_pixel"],
            )
        else:
            scale["mm_per_pixel"] = ratio
    if not 1e-6 <= scale.get("mm_per_pixel", 0) <= 1e6:
        raise ValueError("provide a view or a calibration giving 1e-6 to 1e6 mm per pixel")
    return scale


def _segment(rgb):
    """Threshold the RGB distance to the border using two histogram classes."""
    border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1])).astype(np.int16)
    bg = np.median(border, axis=0).astype(np.int16)
    if np.abs(border - bg).max() > 18:
        raise _Ambiguous("Reference needs a plain background and a clear margin on every side.")
    distance = np.zeros(rgb.shape[:2], dtype=np.uint8)
    for i in range(3):
        delta = np.abs(rgb[:, :, i].astype(np.int16) - bg[i])
        np.maximum(distance, delta, out=distance, casting="unsafe")
    histogram = np.histogram(distance, bins=256, range=(0, 256))[0]
    count = np.cumsum(histogram)
    total = np.cumsum(histogram * np.arange(256))
    low = total / count.clip(min=1)
    high = (total[-1] - total) / (count[-1] - count).clip(min=1)
    split = np.argmax(count * (count[-1] - count) * (high - low) ** 2)
    if high[split] - low[split] < 36:
        raise _Ambiguous("Insufficient foreground contrast.")
    mask = distance > (high[split] + low[split]) / 2
    if mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any():
        raise _Ambiguous("The foreground touches the frame.")
    if ndimage.label(mask)[1] != 1:
        raise _Ambiguous("Expected one connected plate. Separate objects, text or noise are ambiguous.")
    if np.any(distance[ndimage.minimum_filter(~mask, size=5)] > 35):
        raise _Ambiguous("Background or opening colour varies. Verify pockets, shading and markings.")
    # A pocket or a printed circle darker than the face, but distinct from
    # the background, must not silently disappear into the plate silhouette.
    core = ndimage.minimum_filter(mask, size=5)
    if not core.any():
        raise _Ambiguous("No resolved, filled plate interior.")
    rim = mask & ~ndimage.binary_erosion(mask)
    ink = np.zeros(np.count_nonzero(rim), dtype=bool)
    for i, channel in enumerate(np.moveaxis(rgb, -1, 0)):
        interior = channel[core]
        if np.ptp(interior) > 50:
            raise _Ambiguous("Multiple face colours, shading or markings obscure the plate.")
        # A contrasting outline extends beyond the RGB range of both fills.
        # Locate the contour at the centres of those boundary pixels when
        # most of the rim shows this signal. Do not change the source raster.
        face = int(np.median(interior[:: max(1, len(interior) // 16384)]))
        samples = channel[rim].astype(np.int16)
        ink |= (samples < min(face, bg[i]) - 25) | (samples > max(face, bg[i]) + 25)
    return mask, 0.5 if ink.mean() >= 0.5 else 0.0


def _boundary(region):
    """Use half-pixel crossings on every row and column of a tight convex crop."""

    def edges(rows):
        left = rows.argmax(axis=1)
        right = rows.shape[1] - rows[:, ::-1].argmax(axis=1)
        if np.any(right - left != rows.sum(axis=1)):
            raise _Ambiguous("Disconnected spans indicate a notch, concavity or noisy boundary.")
        return np.concatenate((left, right)) - 0.5, np.tile(np.arange(len(rows)), 2)

    x1, y1 = edges(region)
    y2, x2 = edges(region.T)
    return np.concatenate((x1, x2)), np.concatenate((y1, y2))


def _residuals(errors, shape):
    rms = float(np.sqrt(np.mean(errors**2)))
    peak = float(np.max(np.abs(errors)))
    if rms > 0.75 or peak > 1.6:
        raise _Ambiguous(f"Unsupported {shape} boundary (RMS {rms:.2f} px, peak {peak:.2f} px).")
    return dict(rms_px=rms, max_error_px=peak)


def _outline(region):
    height, width = region.shape
    if min(height, width) < 32:
        raise _Ambiguous("Plate must be at least 32 pixels on each axis.")
    x, y = _boundary(region)

    def distance(x, y, radius):
        # Signed Euclidean distance to a rectangle rounded by a disk.
        qx = np.abs(x - (width - 1) / 2) - width / 2 + radius
        qy = np.abs(y - (height - 1) / 2) - height / 2 + radius
        return np.hypot(qx.clip(min=0), qy.clip(min=0)) + np.minimum(np.maximum(qx, qy), 0) - radius

    maximum = min(height, width) / 2
    result = minimize_scalar(
        lambda r: np.mean(distance(x, y, r) ** 2), method="bounded", bounds=(0, maximum)
    )
    radius = float(result.x) if result.x >= 2.5 else 0.0
    if maximum - radius < 2:
        raise _Ambiguous("Straight sides too short to distinguish a plate from a disk or capsule.")
    fit = _residuals(distance(x, y, radius), "plate")
    return radius, fit, lambda a, b: -float(distance(a, b, radius))


def _circle(region):
    height, width = region.shape
    if min(height, width) < 8:
        raise _Ambiguous("Unresolved opening or noise below 8 pixels across.")
    if abs(width - height) > 2 or not 0.65 <= region.mean() <= 0.90:
        raise _Ambiguous("Non-circular opening. Check for slots, perspective or unresolved holes.")
    x, y = _boundary(region)
    u, v = x - x.mean(), y - y.mean()
    matrix = np.column_stack((2 * u, 2 * v, np.ones_like(u)))
    a, b, _ = np.linalg.lstsq(matrix, u**2 + v**2, rcond=None)[0]
    lengths = np.hypot(u - a, v - b)
    radius = lengths.mean()
    return float(a + x.mean()), float(b + y.mean()), float(radius), _residuals(lengths - radius, "hole")


def _measure(rgb, mpp, view):
    mask, inset = _segment(rgb)
    labels, count = ndimage.label(~mask)
    if count > 33:
        raise _Ambiguous("More than 32 possible holes. Check for image noise.")
    # The clear frame is one exterior component. Everything else, including
    # enclosed background regions, belongs to the outer plate silhouette.
    silhouette = labels != labels[0, 0]
    rows, cols = ndimage.find_objects(silhouette, max_label=1)[0]
    radius, fit, clearance = _outline(silhouette[rows, cols])
    x0, y0 = cols.start - 0.5 + inset, rows.stop - 0.5 - inset
    outline = dict(
        length_mm=(cols.stop - cols.start - 2 * inset) * mpp,
        width_mm=(rows.stop - rows.start - 2 * inset) * mpp,
        corner_radius_mm=max(0, radius - inset) * mpp,
        edge_inset_px=inset,
        lower_left_px=[x0, y0],
        upper_right_px=[cols.stop - 0.5 - inset, rows.start - 0.5 + inset],
        **fit,
    )
    if view is not None:
        cx, cy = view["center_px"]
        wx, wy, _ = view["world_center_mm"]
        outline["world_lower_left_xy_mm"] = [wx + (x0 - cx) * mpp, wy + (cy - y0) * mpp]

    holes = []
    for index, (r, c) in enumerate(ndimage.find_objects(labels), start=1):
        if index == labels[0, 0]:
            continue
        x, y, rad, fit = _circle(labels[r, c] == index)
        x += c.start
        y += r.start
        rad += inset
        # Include observed boundary deviations. Otherwise two almost touching
        # rims can show more than two pixels of web between their fitted circles.
        limit = rad + fit["max_error_px"]
        if clearance(x - cols.start, y - rows.start) - inset - limit - outline["max_error_px"] < 2:
            raise _Ambiguous("Opening too close to the estimated plate edge.")
        for other in holes:
            gap = math.dist([x, y], other["center_px"]) - limit - other["radius_px"]
            if gap - other["max_error_px"] < 2:
                raise _Ambiguous("Openings too close together to resolve separate holes.")
        hole = dict(
            center_px=[x, y],
            radius_px=rad,
            x_mm=(x - x0) * mpp,
            y_mm=(y0 - y) * mpp,
            radius_mm=rad * mpp,
            **fit,
        )
        if view is not None:
            hole["world_xy_mm"] = [wx + (x - cx) * mpp, wy + (cy - y) * mpp]
        holes.append(hole)
    return outline, sorted(holes, key=lambda hole: (hole["x_mm"], hole["y_mm"]))


def _candidate(name, thickness, outline, holes, assumptions):
    params = dict(length=outline["length_mm"], width=outline["width_mm"], thickness=thickness)
    features = [
        dict(id="stock", op="box", args=dict(length="=length", width="=width", height="=thickness"))
    ]
    if outline["corner_radius_mm"]:
        params["corner_radius"] = outline["corner_radius_mm"]
        features.append(
            dict(
                id="rounded",
                op="fillet",
                inputs=["stock"],
                args=dict(radius="=corner_radius", selector=dict(parallel=[0, 0, 1], all=True)),
            )
        )
    for i, hole in enumerate(holes, start=1):
        for k in ("x", "y", "radius"):
            params[f"h{i}_{k}"] = hole[f"{k}_mm"]
        previous = features[-1]["id"]
        features.extend(
            [
                dict(
                    id=f"drill{i}",
                    op="cylinder",
                    args=dict(radius=f"=h{i}_radius", height="=thickness+2"),
                ),
                dict(
                    id=f"place{i}",
                    op="translate",
                    inputs=[f"drill{i}"],
                    args=dict(offset=[f"=h{i}_x", f"=h{i}_y", -1]),
                ),
                dict(id=f"cut{i}", op="cut", inputs=[previous, f"place{i}"]),
            ]
        )
    plan = Plan(name=name, parameters=params, features=features, assumptions=assumptions)
    plan.resolved()
    return plan.model_dump(mode="json")


def fit_plate(
    data: str,
    thickness_mm: float,
    view: dict | None = None,
    scale_mm: float | None = None,
    calibration: list[list[float]] | None = None,
    name: str = "reference_plate",
) -> dict:
    """Infer a tentative CAD-IR plate. No model execution, file I/O or network access."""
    TypeAdapter(Id).validate_python(name, strict=True)
    if not 1e-4 <= bounded(thickness_mm) <= 1e6:
        raise ValueError("supply thickness_mm between 0.0001 and 1e6")
    rgb = _decode(data)
    size = list(rgb.shape[1::-1])
    scale = _scale(view, scale_mm, calibration, size)
    assumptions = [
        "Orthographic XY view, uniform scale, square pixels, one axis-aligned plate with equal corners.",
        "Origin at lower-left bounding corner on the lower face. X right, Y up. Thickness supplied separately.",
        "Background-coloured circular regions are tentative through holes. Verify depth and hidden features.",
        "Image estimates only. Verify dimensions, scale, material and tolerances independently before use.",
    ]
    result = dict(
        status="ambiguous",
        plan=None,
        size=size,
        scale=scale,
        outline=None,
        holes=[],
        ambiguities=[],
        assumptions=assumptions,
    )
    if scale["span_error_mm"] is not None and scale["span_error_mm"] > scale["endpoint_span_bound_mm"]:
        result["ambiguities"].append("View scale conflicts with the independent calibration segment.")
        return result
    try:
        outline, holes = _measure(rgb, scale["mm_per_pixel"], view)
    except _Ambiguous as exc:
        result["ambiguities"].append(str(exc))
        return result
    if not outline["corner_radius_mm"]:
        assumptions.append("No resolved corner radius. Sharp corners assumed.")
    if outline["edge_inset_px"]:
        assumptions.append("Contrasting rim detected. Contours estimated at one-pixel stroke centres.")
    plan = _candidate(name, thickness_mm, outline, holes, assumptions)
    result.update(status="candidate", plan=plan, outline=outline, holes=holes)
    return result
