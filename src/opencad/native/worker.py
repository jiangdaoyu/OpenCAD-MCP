"""SOLIDWORKS desktop adapter. Every COM object stays inside the disposable STA process."""

import math
import os
from pathlib import Path

from .compile import verify

IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
TEMPLATES = {"PART": ".prtdot", "ASSEMBLY": ".asmdot", "DRAWING": ".drwdot"}
COMBINE = {"cut": 15902, "fuse": 15903, "intersect": 15901}
VIEWS = {"front": 1, "right": 4, "top": 5, "isometric": 7}


class NativeError(Exception):
    """Messages here may be sent to a client. Do not include paths or COM exception text."""


def require(cond, why):
    if not cond:
        raise NativeError(why)


def invoke(obj, method, *args):
    # All method names are constants in this module. Some late-bound type libraries
    # misidentify zero-argument methods as properties.
    flag = getattr(obj, "_FlagAsMethod", None)
    if flag is not None:
        flag(method)
    return getattr(obj, method)(*args)


def oriented_xy(transform):
    values = tuple(transform)
    return len(values) >= 13 and all(
        math.isclose(a, b, abs_tol=1e-10) for a, b in zip(values[:13], IDENTITY)
    )


def features(doc, kind):
    item = invoke(doc, "FirstFeature")
    while item is not None:
        if invoke(item, "GetTypeName2") == kind:
            yield item
        item = invoke(item, "GetNextFeature")


def one_body(feature):
    faces = invoke(feature, "GetFaces")
    require(faces is not None and len(faces) > 0, "Feature created no faces")
    # Each accepted operation must produce precisely one body. No topology index is persisted.
    bodies = {}
    for face in faces:
        body = invoke(face, "GetBody")
        bodies[body.Name] = body
    require(len(bodies) == 1, "Native feature produced multiple bodies")
    return next(iter(bodies.values()))


def revolve_direction(body):
    # For a one-sided profile on XY and an incomplete sweep, the signed integral
    # of sin(theta) over the sweep fixes the sign of the body's Z centroid.
    props = invoke(body, "GetMassProperties", 1.0)
    require(
        props is not None and len(props) >= 3 and math.isfinite(props[2]) and abs(props[2]) > 1e-12,
        "Cannot determine partial revolve direction",
    )
    return 1 if props[2] > 0 else -1


def template(kind):
    path = Path(os.environ.get(f"OPENCAD_{kind}_TEMPLATE", ""))
    require(
        path.is_absolute()
        and not path.drive.startswith("\\\\")
        and path.suffix.lower() == TEMPLATES[kind]
        and path.is_file(),
        f"Missing local {kind} template",
    )
    return str(path.resolve())


def measure(body, variants, density, surface=False):
    extrema = []
    for sign in (-1, 1):
        point = []
        for axis in range(3):
            direction = [0.0, 0.0, 0.0]
            direction[axis] = float(sign)
            xyz = [variants.out("R8", 0.0) for _ in range(3)]
            require(invoke(body, "GetExtremePoint", *direction, *xyz), "Body extent query failed")
            point.append(xyz[axis].value * 1000)
        extrema.append(point)
    props = invoke(body, "GetMassProperties", density or 1.0)
    require(props is not None and len(props) >= 6, "Body properties unavailable")
    values = [*extrema[0], *extrema[1], *props[:6]]
    require(all(math.isfinite(x) for x in values) and props[3] > 0, "Invalid body measurements")
    return {
        "min": extrema[0],
        "max": extrema[1],
        "center": [p * 1000 for p in props[:3]],
        "volume": None if surface else props[3] * 1e9,
        "area": props[3 if surface else 4] * 1e6,
        "mass": props[5] if density and not surface else None,
    }


class Variants:
    """Explicit automation types for by-reference scalars and SAFEARRAY arguments."""

    def __init__(self):
        import pythoncom
        from win32com.client import VARIANT

        self.com = pythoncom
        self.variant = VARIANT
        self.null = VARIANT(pythoncom.VT_DISPATCH, None)

    def out(self, kind, initial):
        return self.variant(self.com.VT_BYREF | getattr(self.com, "VT_" + kind), initial)

    def array(self, kind, values):
        return self.variant(self.com.VT_ARRAY | getattr(self.com, "VT_" + kind), values)


class Desktop:
    def __init__(self, sw, spec, folder, variants, check, notify=None):
        self.sw, self.spec, self.folder = sw, spec, folder
        self.types, self.check = variants, check
        self.options = spec["options"]
        self.formats = spec["formats"]
        self.created = []
        self.files = []
        self.tree = []
        self.warnings = []
        self.notify = notify

    def progress(self, stage, finished):
        self.check()
        if self.notify:
            self.notify(
                {"stage": stage, "parts_complete": finished, "parts_total": len(self.spec["parts"])}
            )

    def new(self, kind):
        self.check()
        doc = invoke(self.sw, "NewDocument", template(kind), 0, 0.0, 0.0)
        require(doc is not None, f"Could not create {kind}")
        self.created.append(doc)
        return doc

    def close(self, doc):
        invoke(self.sw, "CloseDoc", invoke(doc, "GetTitle"))
        self.created.remove(doc)

    def sketch(self, doc, node):
        planes = [
            p
            for p in features(doc, "RefPlane")
            if oriented_xy(invoke(p, "GetSpecificFeature2").Transform.ArrayData)
        ]
        require(len(planes) == 1, "Need one unambiguous oriented XY datum at the origin")
        before = {f.Name for f in features(doc, "ProfileFeature")}
        invoke(doc, "ClearSelection2", True)
        require(invoke(planes[0], "Select2", False, 0), "Could not select XY datum")
        manager = doc.SketchManager
        invoke(manager, "InsertSketch", True)
        require(manager.ActiveSketch is not None, "No active 2D sketch")
        dx, dy, _ = node["offset"]
        axis = None
        old = manager.AddToDB
        try:
            manager.AddToDB = True
            for item in node["profile"]:
                self.entity(manager, item, dx, dy)
            if node["op"] == "revolve":
                coords = [v / 1000 for endpoint in node["axis"] for v in endpoint]
                axis = invoke(manager, "CreateCenterLine", *coords)
                require(axis is not None and axis.ConstructionGeometry, "Revolve axis creation failed")
        finally:
            manager.AddToDB = old
            invoke(manager, "InsertSketch", True)
        new = [f for f in features(doc, "ProfileFeature") if f.Name not in before]
        require(len(new) == 1, "Could not resolve the newly created sketch")
        invoke(doc, "ClearSelection2", True)
        require(invoke(new[0], "Select2", False, 0), "Sketch selection failed")
        if axis is not None:
            data = invoke(doc.SelectionManager, "CreateSelectData")
            data.Mark = 16
            require(invoke(axis, "Select4", True, data), "Revolve axis selection failed")

    @staticmethod
    def entity(manager, item, dx, dy):
        def point(xy):
            return (xy[0] + dx) / 1000, (xy[1] + dy) / 1000, 0.0

        kind = item["kind"]
        if kind == "circle":
            obj = invoke(manager, "CreateCircleByRadius", *point(item["center"]), item["radius"] / 1000)
        elif kind == "rectangle":
            x, y = item["origin"]
            opposite = (x + item["width"], y + item["height"])
            obj = invoke(manager, "CreateCornerRectangle", *point((x, y)), *point(opposite))
        elif kind == "ellipse":
            x, y = item["center"]
            axes = [(x + item["rx"], y), (x, y + item["ry"])]
            if item["rx"] < item["ry"]:
                axes.reverse()
            obj = invoke(manager, "CreateEllipse", *point((x, y)), *point(axes[0]), *point(axes[1]))
        elif kind == "polygon":
            vertices = item["points"]
            for start, end in zip(vertices, vertices[1:] + vertices[:1]):
                Desktop.entity(manager, {"kind": "line", "start": start, "end": end}, dx, dy)
            return
        elif kind == "line":
            obj = invoke(manager, "CreateLine", *point(item["start"]), *point(item["end"]))
        elif kind == "arc":
            obj = invoke(
                manager,
                "CreateArc",
                *point(item["center"]),
                *point(item["start"]),
                *point(item["end"]),
                item["direction"],
            )
        else:
            raise NativeError("Unsupported native sketch entity")
        require(obj is not None, "Sketch entity construction failed")

    def extrude(self, doc, node):
        self.sketch(doc, node)
        manager = doc.FeatureManager
        height = node["height"] / 1000
        offset = node["offset"][2] / 1000
        start = 3 if offset else 0
        mode = self.options["feature"]
        if mode == "sheet_base":
            result = invoke(
                manager,
                "InsertSheetMetalBaseFlange2",
                height,
                False,
                height,
                0.0,
                0.0,
                False,
                0,
                0,
                0,
                self.types.null,
                True,
                0,
                0.0,
                0.0,
                0.5,
                False,
                False,
                True,
                True,
            )
        elif mode == "surface":
            invoke(
                manager,
                "FeatureExtruRefSurface3",
                True,
                False,
                start,
                offset,
                0,
                0,
                height,
                0.0,
                False,
                False,
                False,
                False,
                0.0,
                0.0,
                False,
                False,
                False,
                False,
                False,
                False,
                False,
                False,
            )
            bodies = invoke(doc, "GetBodies2", 1, False)
            require(bodies and len(bodies) == 1, "Expected one extruded surface")
            self.tree.append({"source": node["id"], "operation": "surface"})
            return bodies[0]
        else:
            result = invoke(
                manager,
                "FeatureExtrusion3",
                True,
                False,
                False,
                0,
                0,
                height,
                0.0,
                False,
                False,
                False,
                False,
                0.0,
                0.0,
                False,
                False,
                False,
                False,
                False,
                True,
                True,
                start,
                abs(offset),
                offset < 0,
            )
        return self.feature_body(result, node)

    def revolve(self, doc, node):
        self.sketch(doc, node)
        self.check()
        radians = math.radians(abs(node["angle"]))
        feature = invoke(
            doc.FeatureManager,
            "FeatureRevolve2",
            True,  # single direction, solid boss
            True,
            False,
            False,
            node["angle"] < 0,
            False,
            0,  # blind end conditions
            0,
            radians,
            0.0,
            False,  # offsets disabled
            False,
            0.0,
            0.0,
            0,  # no thin walls
            0.0,
            0.0,
            False,  # keep separate until explicit IR Boolean
            True,
            True,
        )
        body = self.feature_body(feature, node)
        expected = node["side"] * (1 if node["angle"] > 0 else -1)
        if abs(node["angle"]) < 360 and revolve_direction(body) != expected:
            # The desktop may choose the opposite default sense for the selected axis.
            self.check()
            name = feature.Name
            definition = invoke(feature, "GetDefinition")
            require(
                invoke(definition, "AccessSelections", doc, self.types.null),
                "Could not access revolve selections",
            )
            try:
                definition.ReverseDirection = not definition.ReverseDirection
            except BaseException:
                invoke(definition, "ReleaseSelectionAccess")
                raise
            require(
                invoke(feature, "ModifyDefinition", definition, doc, self.types.null),
                "Revolve direction change failed",
            )
            require(invoke(doc, "ForceRebuild3", False), "Revolve rebuild failed")
            feature = invoke(doc, "FeatureByName", name)
            require(feature is not None and feature.Name == name, "Revolve feature unavailable")
            body = one_body(feature)
            require(revolve_direction(body) == expected, "Revolve direction mismatch")
        angle = invoke(invoke(feature, "GetDefinition"), "GetRevolutionAngle", True)
        require(math.isclose(angle, radians, abs_tol=1e-10), "Revolve angle mismatch")
        return body

    def feature_body(self, feature, node):
        require(feature is not None, f"{node['op']} failed")
        feature.Name = f"oc_{len(self.tree)}_{node['id']}"
        edits = []
        if node["op"] == "extrude" and self.options["feature"] == "solid":
            edits.append("depth_mm")
            if len(node["profile"]) == 1 and node["profile"][0]["kind"] == "circle":
                edits.append("radius_mm")
        self.tree.append(
            {"source": node["id"], "operation": node["op"], "native": feature.Name, "edits": edits}
        )
        return one_body(feature)

    def build(self, doc, node):
        self.check()
        if node["op"] == "extrude":
            return self.extrude(doc, node)
        if node["op"] == "revolve":
            return self.revolve(doc, node)
        left, right = [self.build(doc, c) for c in node["children"]]
        invoke(doc, "ClearSelection2", True)
        cut = node["op"] == "cut"
        tools = self.types.array("DISPATCH", [right] if cut else [left, right])
        result = invoke(
            doc.FeatureManager,
            "InsertCombineFeature",
            COMBINE[node["op"]],
            left if cut else self.types.null,
            tools,
        )
        return self.feature_body(result, node)

    def configure(self, doc):
        config = self.options["configuration"]
        if config:
            require(
                invoke(doc, "AddConfiguration3", config, "", "", 0) is not None, "Configuration failed"
            )
            require(invoke(doc, "ShowConfiguration2", config), "Configuration activation failed")
        if self.spec["parameters"]:
            mgr = invoke(doc, "GetEquationMgr")
            for key, value in self.spec["parameters"].items():
                # Keys are CAD-IR identifiers. User-supplied expressions never reach COM.
                equation = f'"oc_{key}" = {value:.15g}'
                require(invoke(mgr, "Add2", -1, equation, True) >= 0, "Global equation rejected")
        name = self.spec["material"]["name"]
        if name != "unspecified":
            invoke(doc, "SetMaterialPropertyName2", config or "", "", name)
            db = self.types.out("BSTR", "")
            actual = invoke(doc, "GetMaterialPropertyName2", config or "", db)
            require(actual == name, "Material not found in default SOLIDWORKS database")
        if rgb := self.options["rgb"]:
            doc.MaterialPropertyValues = self.types.array("R8", [*rgb, 0.3, 0.7, 0.2, 0.3, 0.0, 0.0])
            actual = doc.MaterialPropertyValues
            require(
                actual and all(abs(a - b) < 1e-6 for a, b in zip(actual[:3], rgb)), "Appearance failed"
            )

    def save(self, doc, name):
        self.check()
        require(
            invoke(doc, "GetTitle") == invoke(self.sw.ActiveDoc, "GetTitle"),
            "Target document lost focus",
        )
        invoke(doc, "ClearSelection2", True)
        path = self.folder / name
        errors = self.types.out("I4", 0)
        warnings = self.types.out("I4", 0)
        ok = invoke(doc.Extension, "SaveAs", str(path), 0, 1, self.types.null, errors, warnings)
        require(ok and errors.value == 0 and path.is_file(), f"Save failed ({errors.value})")
        if warnings.value:
            self.warnings.append({"file": name, "save_warnings": warnings.value})
        self.files.append(name)
        return str(path)

    def reopen(self, path):
        # Open only a locally generated artifact or its digest-checked private copy.
        errors = self.types.out("I4", 0)
        warnings = self.types.out("I4", 0)
        doc = invoke(self.sw, "OpenDoc6", path, 1, 1, "", errors, warnings)
        if doc is not None:
            if "revise" in self.spec:
                require(
                    Path(invoke(doc, "GetPathName")) == Path(path),
                    "Opened document differs from the controlled copy",
                )
            self.created.append(doc)
        require(doc is not None and not errors.value, "Native part read-back failed")
        if warnings.value:
            self.warnings.append({"file": Path(path).name, "open_warnings": warnings.value})
        active = invoke(self.sw, "ActivateDoc3", Path(path).name, False, 2, errors)
        require(active is not None and errors.value == 0, "Native part reactivation failed")
        if "revise" in self.spec:
            require(
                Path(invoke(active, "GetPathName")) == Path(path),
                "Opened document differs from the controlled copy",
            )
        return doc

    def part(self, idx, node):
        doc = self.new("PART")
        require(
            not invoke(doc, "GetBodies2", 0, False) and not invoke(doc, "GetBodies2", 1, False),
            "Template must have no existing solid or surface bodies",
        )
        self.build(doc, node)
        if self.options["feature"] == "weldment":
            require(
                invoke(doc.FeatureManager, "InsertWeldmentFeature") is not None, "Weldment setup failed"
            )
        self.configure(doc)
        require(invoke(doc, "ForceRebuild3", False), "Native part rebuild failed")
        path = self.save(doc, f"part{idx}.SLDPRT")
        if "step" in self.formats:
            self.save(doc, f"part{idx}.step")
        self.close(doc)
        doc = self.reopen(path)
        surface = self.options["feature"] == "surface"
        bodies = invoke(doc, "GetBodies2", int(surface), False)
        require(bodies and len(bodies) == 1, "Read-back expected exactly one body")
        metrics = measure(bodies[0], self.types, self.spec["material"]["density_kg_m3"], surface)
        return doc, path, metrics

    def assembly(self, paths):
        doc = self.new("ASSEMBLY")
        require(not invoke(doc, "GetComponents", False), "Assembly template must have no components")
        mathutil = invoke(self.sw, "GetMathUtility")
        for path in paths:
            self.check()
            comp = invoke(doc, "AddComponent5", path, 0, "", False, "", 0.0, 0.0, 0.0)
            require(comp is not None, "Assembly insertion failed")
            if invoke(comp, "IsFixed"):
                require(
                    invoke(comp, "Select4", False, self.types.null, False), "Component selection failed"
                )
                invoke(doc, "UnfixComponent")
            comp.Transform2 = invoke(mathutil, "CreateTransform", self.types.array("R8", IDENTITY))
            invoke(doc, "ClearSelection2", True)
            require(invoke(comp, "Select4", False, self.types.null, False), "Component selection failed")
            invoke(doc, "FixComponent")
            require(
                invoke(comp, "IsFixed") and oriented_xy(comp.Transform2.ArrayData),
                "Fixed component placement read-back failed",
            )
        require(invoke(doc, "ForceRebuild3", False), "Assembly rebuild failed")
        return doc, self.save(doc, "assembly.SLDASM")

    def run(self):
        require(
            invoke(self.sw, "GetDocumentCount") == 0, "Use a dedicated desktop with no open documents"
        )
        try:
            parts = {}
            paths = []
            extra = {}
            for i, (key, node) in enumerate(self.spec["parts"].items()):
                if "revise" in self.spec:
                    from .revision import revise

                    self.progress("revise", 0)
                    doc, path, parts[key], extra["lineage"] = revise(self)
                else:
                    self.progress("part", i)
                    start = len(self.tree)
                    doc, path, parts[key] = self.part(i, node)
                    for item in self.tree[start:]:
                        item["part"] = i
                paths.append(path)
            self.progress("checks", len(parts))
            checks = verify(self.spec, parts)
            report = {
                **extra,
                "native_mode": self.options["feature"],
                "density_kg_m3": self.spec["material"]["density_kg_m3"],
                "measurements": parts,
                "checks": checks,
                "features": self.tree,
                "notes": self.spec["notes"],
                "warnings": self.warnings,
                "revision": invoke(self.sw, "RevisionNumber"),
            }
            if any(not c["passed"] for c in checks):
                return "failed", {**report, "error": "Native geometry failed CAD-IR checks"}
            if "sldasm" in self.formats:
                self.progress("assembly", len(parts))
                doc, path = self.assembly(paths)
            invoke(doc, "ShowNamedView2", "", VIEWS[self.options["view"]])
            invoke(doc, "ViewZoomtofit2")
            if "bmp" in self.formats:
                require(
                    invoke(doc, "SaveBMP", str(self.folder / "view.bmp"), 1920, 1080),
                    "Screenshot failed",
                )
                self.files.append("view.bmp")
            if "slddrw" in self.formats:
                self.progress("drawing", len(parts))
                drawing = self.new("DRAWING")
                require(invoke(drawing, "Create3rdAngleViews2", path), "Third-angle drawing failed")
                self.save(drawing, "drawing.SLDDRW")
            return "done", {**report, "files": self.files}
        finally:
            for doc in self.created[::-1]:
                self.close(doc)


def desktop_job(spec, folder, abort, notify):
    import pythoncom
    import win32gui
    import win32process
    from win32com.client import dynamic

    app = pythoncom.GetActiveObject("SldWorks.Application")
    sw = dynamic.DumbDispatch(app.QueryInterface(pythoncom.IID_IDispatch))
    pid = invoke(sw, "GetProcessID")

    def check():
        pythoncom.PumpWaitingMessages()
        require(not abort.is_set(), "Cancelled")
        dialogs = []

        def collect(hwnd, _):
            if (
                win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and win32gui.IsWindowVisible(hwnd)
                and win32gui.GetClassName(hwnd) == "#32770"
            ):
                dialogs.append(hwnd)
            return True

        win32gui.EnumWindows(collect, None)
        require(not dialogs, "SOLIDWORKS dialog requires local attention")

    check()
    return Desktop(sw, spec, folder, Variants(), check, notify).run()


def run_worker(pipe, spec, folder, abort):
    for key in ("OPENCAD_BRIDGE_TOKEN", "OPENCAD_HTTP_TOKEN", "OPENCAD_BRIDGE_KEY"):
        os.environ.pop(key, None)

    def notify(data):
        pipe.send(("progress", data))

    try:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            result = desktop_job(spec, folder, abort, notify)
        finally:
            pythoncom.CoUninitialize()
    except NativeError as e:
        result = "failed", {"error": str(e)}
    except ImportError:
        result = "failed", {"error": "Windows pywin32 desktop integration is unavailable"}
    except Exception as e:  # noqa: BLE001 - isolate vendor exceptions and suppress private paths
        result = (
            "failed",
            {"error": "SOLIDWORKS automation error", "hresult": getattr(e, "hresult", None)},
        )
    try:
        pipe.send(result)
    finally:
        pipe.close()
