"""Map captured Card family facts onto existing composition wrappers and W evidence."""
from copy import deepcopy
from math import isfinite

from .case_story_family import value

LENGTHS = (
    ("width", "root", "width"), ("height", "root", "height"),
    ("radius-left-top", "root", "topLeftRadius"), ("radius-right-top", "root", "topRightRadius"),
    ("radius-right-bottom", "root", "bottomRightRadius"), ("radius-left-bottom", "root", "bottomLeftRadius"),
    ("stroke", "root", "strokeWeight"), ("body-gap", "body", "itemSpacing"),
    ("body-padding", "body", "paddingTop"), ("footer-padding", "footer", "paddingBottom"),
    ("copy-gap", "copy", "itemSpacing"), ("label-gap", "labelBox", "itemSpacing"),
    ("underline", "underline", "height"))
TEXT = (("metric", "5XL/Semi Bold", "VariableID:291401:3636"),
        ("title", "XL/Semi Bold", "VariableID:291401:3636"),
        ("description", "SM/Medium", "VariableID:291403:3680"),
        ("label", "XS/Medium", "VariableID:291401:3648"))
CORNERS = {"--case-card-" + key for key, _, _ in LENGTHS if key.startswith("radius-")}


def px(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Expected a finite captured Card length")
    return f"{value:g}px"


def rgb(color):
    if color.get("a", 1) != 1:
        raise ValueError("Only captured opaque Card colors are supported")
    return "#" + "".join(f'{round(color[key] * 255):02x}' for key in "rgb")


def paint(snapshot, node_id, value, alias):
    if (value["type"] != "SOLID" or not value["visible"] or value["opacity"] != 1
            or value.get("boundVariables", {}).get("color", {}).get("id") != alias):
        raise ValueError("Card paint differs from its explicit binding")
    if rgb(value["color"]) != rgb(snapshot.resolve_variable(alias, node_id)):
        raise ValueError("Card paint differs from its captured variable mode")
    return rgb(value["color"])


def style_values(member):
    """The existing Card token contract, applied identically to every family member."""
    snapshot, roles = member.snapshot, member.roles
    result = {}
    for token, role, prop in LENGTHS:
        node = snapshot.nodes[roles[role]]
        fact = node["properties"][prop]
        if fact["unit"] != "px":
            raise ValueError("Card length has no captured pixel unit")
        number = value(node, prop)
        for reference in fact["references"]:
            if snapshot.resolve_variable(reference["id"], node["id"]) != number:
                raise ValueError("Card length differs from its bound variable")
        result["--case-card-" + token] = px(number)
    root = snapshot.nodes[roles["root"]]
    if not value(root, "visible") or value(root, "opacity") != 1:
        raise ValueError("Card visibility or opacity differs from its component contract")
    if value(root, "strokeAlign") != "INSIDE":
        raise ValueError("Only the captured inside Card border is supported")
    for role in ("root", "body", "copy", "footer"):
        if value(snapshot.nodes[roles[role]], "layoutMode") != "VERTICAL":
            raise ValueError("Card internal layout differs from its component contract")
    for role, side, others in (("body", "paddingTop", ("paddingLeft", "paddingRight", "paddingBottom")),
                              ("footer", "paddingBottom", ("paddingLeft", "paddingRight"))):
        node = snapshot.nodes[roles[role]]
        if any(value(node, key) != value(node, side) for key in others):
            raise ValueError("Card padding differs from the common component contract")
    for token, prop, alias in (("background", "fills", "VariableID:291405:3716"),
                               ("border", "strokes", "VariableID:291405:3717")):
        paints = [item for item in value(root, prop) if item.get("visible", True)]
        if len(paints) != 1:
            raise ValueError("Additional visible Card paint requires an explicit mapping")
        result["--case-card-" + token] = paint(snapshot, roles["root"], paints[0], alias)
    for role, style_name, alias in TEXT:
        node = snapshot.nodes[roles[role]]
        if not node["runs"] or len(node["runs"]) != 1:
            raise ValueError("Additional Card text runs require an explicit mapping")
        run, = node["runs"]
        if snapshot.styles.get(run["textStyleId"]) != style_name or run["fontName"]["family"] != "Inter":
            raise ValueError("Card typography differs from its component contract")
        paint(snapshot, node["id"], run["fills"][0], alias)
        tracking = run["letterSpacing"]
        height = run["lineHeight"]
        if tracking["unit"] != "PERCENT" or height["unit"] not in ("AUTO", "PIXELS"):
            raise ValueError("Unsupported Card typography units")
        prefix = "--case-card-" + role + "-"
        result.update({prefix + "line-height": "normal" if height["unit"] == "AUTO" else px(height["value"]),
                       prefix + "weight": str(run["fontName"]["variationSettings"]["wght"]),
                       prefix + "size": px(run["fontSize"]), prefix + "tracking": f'{tracking["value"] / 100:g}em'})
    return result


def apply_family(model, family):
    """Extend only the explicitly mapped existing row; never write accepted model files."""
    component = family.mapping["component"]
    reference = family.mapping["referenceInstance"]
    by_name = {member.instance: member for member in family.members}
    if reference not in model["instances"] or reference not in by_name:
        raise ValueError("Family reference instance is not present in the accepted model")
    accepted = model["instances"][reference]
    if accepted["component"] != component or accepted["data"] != by_name[reference].data:
        raise ValueError("Family reference differs from its accepted Card output")
    differences = {}
    for member in family.members:
        values = style_values(member)
        diff = {key: val for key, val in values.items() if model["values"].get(key) != val}
        if set(diff) - CORNERS:
            raise ValueError(f"Unsupported per-instance Card style difference: {member.node_id}")
        differences[member.node_id] = diff
    evidence = {entry["id"]: entry for entry in model["evidence"]}
    def proof(kind, path, sha, figma=None):
        identifier = kind + ":" + path
        record = {"id": identifier, "kind": kind, "path": path, "sha256": sha}
        if kind == "mapping": record["version"] = "1"
        if figma is not None: record["figma"] = figma
        if identifier in evidence and evidence[identifier] != record:
            raise ValueError("Family evidence conflicts with an accepted proof")
        evidence[identifier] = record
        return identifier
    def figma(page, version=None):
        return {"fileKey": family.contract["source"]["fileKey"], "pageId": page,
                "revision": {"status": "unavailable" if version is None else "unverified", "id": version}}
    mapping_ids = [proof("mapping", family.mapping_file, family.mapping_sha256),
                   proof("mapping", family.contract_file, family.contract_sha256)]
    master = proof("snapshot", family.master_file, family.master_sha256, figma(family.master["pageId"]))
    snapshots = {}
    for member in family.members:
        snapshot_id = proof("snapshot", member.snapshot_file, member.snapshot.sha256,
                            figma(member.snapshot.source["pageId"], member.snapshot.source.get("versionId")))
        snapshots[member.node_id] = snapshot_id
        proof("source-asset", member.asset_source, member.asset["sha256"])
        if member.instance != reference and member.instance in model["instances"]:
            raise ValueError("Family instance would replace another mapped component")
        model["instances"][member.instance] = {"component": component, "data": deepcopy(member.data), "assets": [member.data["logo"]["src"]]}
        existing = next((item for item in model["resources"] if item["path"] == member.data["logo"]["src"]), None)
        if existing is not None:
            if existing["sha256"] != member.asset["sha256"]:
                raise ValueError("Family asset collides with a model resource")
        else:
            model["resources"].append({"path": member.data["logo"]["src"], "source": member.asset_source,
                "sha256": member.asset["sha256"], "state": "generated", "origins": [{"snapshot": snapshot_id, "nodes": [member.roles["logo"]]}], "requires": []})
    matches = 0
    def visit(node):
        nonlocal matches
        if node.get("attrs", {}).get("data-figma-node") == family.row["id"]:
            if (node["kind"] != "stack" or node["layout"]["axis"] != family.row["axis"]
                    or node["layout"]["gap"] != family.row["gap"]
                    or any(node["geometry"][key] != family.row[key] for key in ("width", "height"))
                    or [c.get("attrs", {}).get("data-figma-node") for c in node["children"]] != [m.node_id for m in family.members]):
                raise ValueError("Family does not match the explicitly mapped composition row")
            matches += 1
            for wrapper, member, child in zip(node["children"], family.members, family.row["children"]):
                if any(wrapper["geometry"][key] != child[key] for key in ("x", "y", "width", "height")):
                    raise ValueError("Family composition geometry changed")
                origin = {"snapshot": snapshots[member.node_id], "nodes": [member.node_id]}
                wrapper["attrs"]["data-import-role"] = "component"
                wrapper["style"].update(differences[member.node_id])
                wrapper["origins"] = [*wrapper["origins"], origin]
                wrapper["children"] = [{"key": wrapper["key"] + "-component", "kind": "component",
                    "geometry": {"x": 0, "y": 0, "width": child["width"], "height": child["height"]},
                    "component": component, "instance": member.instance,
                    "origins": [origin, {"snapshot": master, "nodes": [family.master["id"]]}]}]
        for child in node.get("children", []):visit(child)
    visit(model["root"])
    for section in model.get("sections", {}).values():visit(section)
    if not matches:
        raise ValueError("Explicitly mapped family row is missing")
    model["evidence"] = list(evidence.values())
    model["mappings"] = [*model["mappings"], *mapping_ids]
    model["adapter"] = model["adapter"] + "+case-story-family-v1"
    return model
