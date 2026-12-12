"""Finite set of native edits on an isolated copy of one of our own generated parts."""

import math

from .worker import invoke, measure, require


def extrusion(doc, name):
    feature = invoke(doc, "FeatureByName", name)
    require(feature is not None and feature.Name == name, "Named feature unavailable")
    kind = invoke(feature, "GetTypeName2")
    if kind == "ICE":
        kind = invoke(feature, "GetTypeName")
    require(kind in ("Boss", "Extrusion"), "Only forward solid extrusions can be edited")
    return feature


def depth(feature):
    definition = invoke(feature, "GetDefinition")
    require(
        definition is not None and invoke(definition, "GetEndCondition", True) == 0,
        "Expected a blind extrusion",
    )
    return invoke(definition, "GetDepth", True) * 1000


def set_depth(doc, feature, value, types):
    definition = invoke(feature, "GetDefinition")
    require(
        invoke(definition, "AccessSelections", doc, types.null), "Could not access extrusion selections"
    )
    try:
        invoke(definition, "SetDepth", True, value / 1000)
    except BaseException:
        # ReleaseSelectionAccess ends a rollback when no modification was committed.
        invoke(definition, "ReleaseSelectionAccess")
        raise
    require(invoke(feature, "ModifyDefinition", definition, doc, types.null), "Extrusion edit failed")


def circle(sketch):
    segments = invoke(sketch, "GetSketchSegments")
    require(segments and len(segments) == 1, "Expected exactly one sketch segment")
    segment = segments[0]
    require(
        invoke(segment, "GetType") == 1 and invoke(segment, "IsCircle") == 1,
        "Expected a complete circle",
    )
    return segment


def radius(feature):
    profiles = []
    sub = invoke(feature, "GetFirstSubFeature")
    while sub is not None:
        if invoke(sub, "GetTypeName2") == "ProfileFeature":
            profiles.append(sub)
        sub = invoke(sub, "GetNextSubFeature")
    require(len(profiles) == 1, "No unique underlying sketch")
    sketch = invoke(profiles[0], "GetSpecificFeature2")
    return invoke(circle(sketch), "GetRadius") * 1000


def set_radius(doc, feature, value):
    invoke(doc, "ClearSelection2", True)
    require(invoke(feature, "Select2", False, 0), "Could not select extrusion")
    invoke(doc, "EditSketch")
    manager = doc.SketchManager
    sketch = manager.ActiveSketch
    require(sketch is not None, "Could not enter underlying sketch")
    try:
        require(invoke(circle(sketch), "SetRadius", value / 1000), "Sketch radius edit failed")
    finally:
        invoke(manager, "InsertSketch", True)
    require(manager.ActiveSketch is None, "Sketch edit did not finish")


def verify_feature(doc, name, types):
    item = extrusion(doc, name)
    warning = types.out("BOOL", False)
    code = invoke(item, "GetErrorCode2", warning)
    require(code == 0, f"Edited feature reported a rebuild problem ({code})")
    return item


def revise(desktop):
    """Reacquire COM objects after every edit, rebuild, save and read-back."""
    spec = desktop.spec
    changes = spec["revise"]
    doc = desktop.reopen(str(desktop.folder / "source.SLDPRT"))
    desktop.tree = spec["features"]
    new = changes["new_configuration"]
    requested = new or changes["activate_configuration"]
    if new:
        require(
            invoke(doc, "AddConfiguration3", new, "", "", 0) is not None,
            "Could not create configuration",
        )
    if requested:
        require(invoke(doc, "ShowConfiguration2", requested), "Configuration activation failed")
        require(
            doc.ConfigurationManager.ActiveConfiguration.Name == requested, "Wrong active configuration"
        )
    records = []
    for field, requests in (("radius_mm", changes["radii_mm"]), ("depth_mm", changes["depths_mm"])):
        for name, value in requests.items():
            desktop.check()
            feature = extrusion(doc, name)
            if field == "radius_mm":
                before = radius(feature)
                set_radius(doc, feature, value)
            else:
                before = depth(feature)
                set_depth(doc, feature, value, desktop.types)
            require(math.isfinite(before) and before > 0, "Invalid previous dimension")
            verify_feature(doc, name, desktop.types)
            records.append({"native": name, "field": field, "before": before, "requested": value})
    require(invoke(doc, "ForceRebuild3", False), "Revision rebuild failed")
    for item in records:
        verify_feature(doc, item["native"], desktop.types)
    path = desktop.save(doc, "part0.SLDPRT")
    desktop.close(doc)
    doc = desktop.reopen(path)
    if requested:
        require(
            doc.ConfigurationManager.ActiveConfiguration.Name == requested,
            "Configuration did not survive native save",
        )
    for item in records:
        feature = verify_feature(doc, item["native"], desktop.types)
        actual = radius(feature) if item["field"] == "radius_mm" else depth(feature)
        require(
            math.isclose(actual, item["requested"], rel_tol=0.0, abs_tol=1e-6),
            "Reopened native dimension differs from requested value",
        )
        item["measured"] = actual
    bodies = invoke(doc, "GetBodies2", 0, False)
    require(bodies and len(bodies) == 1, "Revised part must contain exactly one solid")
    metrics = measure(bodies[0], desktop.types, spec["material"]["density_kg_m3"])
    desktop.save(doc, "part0.step")
    lineage = {k: changes[k] for k in ("source_job", "source_sha256", "part")}
    lineage.update(configuration=requested, dimensions=records)
    return doc, path, metrics, lineage
