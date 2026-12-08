"""Read a captured component family through one explicit master/slot rule. No emitters."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Tuple

from ..normalize import Snapshot, children_by_parent, load_snapshot
from ..output_contract import digest, parse_json, read_file, parts
from ..svg_assets import SvgAssets


@dataclass(frozen=True)
class FamilyMember:
    node_id: str
    instance: str
    snapshot_file: str
    snapshot: Snapshot
    roles: Dict[str, str]
    data: Dict[str, Any]
    asset: Dict[str, Any]
    asset_source: str


@dataclass(frozen=True)
class FamilyFacts:
    mapping_file: str
    mapping: Dict[str, Any]
    mapping_sha256: str
    contract_file: str
    contract: Dict[str, Any]
    contract_sha256: str
    master_file: str
    master: Dict[str, Any]
    master_sha256: str
    row: Dict[str, Any]
    members: Tuple[FamilyMember, ...]


def value(node, name):
    fact = node["properties"][name]
    if fact["status"] != "observed":
        raise ValueError(f"Unavailable family property: {node['id']}/{name}")
    return fact["value"]


def component(node, expected):
    if node["type"] != "INSTANCE" or not node["main"] or node["main"]["id"] != expected:
        raise ValueError(f"Unexpected family component master: {node['id']}")


def slots_for(snapshot, spec, instance_spec):
    """Resolve roles by declared slot identity, child order/type and master identity."""
    children = children_by_parent(snapshot)
    root = snapshot.source["nodeId"]
    def select(parent, types):
        nodes = children[parent]
        if tuple(node["type"] for node in nodes) != types:
            raise ValueError(f"Missing or ambiguous family slot structure: {parent}")
        return nodes
    body, footer = select(root, ("SLOT", "SLOT"))
    if not body["id"].endswith(";" + spec["slots"]["body"]) or not footer["id"].endswith(";" + spec["slots"]["footer"]):
        raise ValueError(f"Family slots do not match their master: {root}")
    logo, metric, copy = select(body["id"], ("INSTANCE", "TEXT", "FRAME"))
    title, description = select(copy["id"], ("TEXT", "TEXT"))
    link, = select(footer["id"], ("INSTANCE",))
    core, = select(link["id"], ("INSTANCE",))
    label_box, = select(core["id"], ("FRAME",))
    label, underline = select(label_box["id"], ("TEXT", "RECTANGLE"))
    component(snapshot.nodes[root], spec["master"]["id"])
    component(link, spec["slots"]["linkMaster"])
    component(core, spec["slots"]["labelMaster"])
    component(logo, instance_spec["asset"]["mainId"])
    if logo["id"] != instance_spec["asset"]["nodeId"]:
        raise ValueError(f"Family asset does not match its role: {root}")
    for node in snapshot.nodes.values():
        if node["properties"].get("reactions", {}).get("value") or any(run.get("hyperlink") for run in node["runs"] or []):
            raise ValueError(f"Family interaction requires explicit mapping: {node['id']}")
    return {"root": root, **{key: node["id"] for key, node in {
        "body": body, "footer": footer, "logo": logo, "metric": metric, "copy": copy,
        "title": title, "description": description, "labelBox": label_box,
        "label": label, "underline": underline}.items()}}


def read_family(project, mapping_root):
    path = (mapping_root / "case-story-family-mapping.json").as_posix()
    try:
        payload = read_file(project, path)
    except FileNotFoundError:
        return None  # Explicit opt-in. Existing four accepted models keep their exact behavior.
    mapping = parse_json(payload)
    if (mapping["format"] != "shorty-figma-case-story-family" or mapping["version"] != 1
            or mapping["composition"] != "s" or mapping["component"] != "case-story-card"):
        raise ValueError("Unsupported explicit Case Stories family mapping")
    contract_file = mapping["contract"]
    contract_bytes = read_file(project, contract_file)
    spec = parse_json(contract_bytes)
    if spec["version"] != 1:
        raise ValueError("Unsupported Case Stories source contract")
    source_dir = Path(contract_file).parent
    def captured_path(filename):
        if Path(filename).name != filename:
            raise ValueError("Family snapshot name must be a filename")
        return (source_dir / filename).as_posix()
    master_file = captured_path(spec["master"]["snapshot"])
    master_bytes = read_file(project, master_file)
    master = parse_json(master_bytes)
    if any(master[key] != spec["master"][key] for key in ("id", "key")):
        raise ValueError("Family master snapshot differs from its contract")
    if not {spec["slots"]["body"], spec["slots"]["footer"]}.issubset({node["id"] for node in master["visibleSlots"]}):
        raise ValueError("Required slots are missing from the family master")
    # The existing SVG adapter performs hashing, format/dimension checks and safe deduplication.
    exports = Path(mapping["exportsDirectory"])
    parts(exports.as_posix())
    assets = SvgAssets(project / exports, project)
    members, row = [], None
    for node_id, entry in spec["instances"].items():
        filename = captured_path(entry["snapshot"])
        snapshot_bytes = read_file(project, filename)
        snapshot = load_snapshot(project / filename)
        if snapshot.sha256 != digest(snapshot_bytes):
            raise ValueError("Snapshot changed during family extraction")
        if any(snapshot.source[key] != spec["source"][key] for key in ("fileKey", "pageId")) or snapshot.source["nodeId"] != node_id:
            raise ValueError(f"Family snapshot identity differs: {node_id}")
        if node_id not in snapshot.nodes:
            raise ValueError(f"Missing captured family root: {node_id}")
        root = snapshot.nodes[node_id]
        component(root, master["id"])
        definition = snapshot.details["component"]
        if (any(definition[key] != master[key] or root["main"][key] != master[key] for key in ("id", "key"))
                or root["parent"] != spec["source"]["groupNodeId"]):
            raise ValueError(f"Instance does not reference the common family master: {node_id}")
        current_row = snapshot.details["row"]
        if row is not None and current_row != row:
            raise ValueError("Family snapshots disagree on their row")
        row = current_row
        roles = slots_for(snapshot, spec, entry)
        logo = snapshot.nodes[roles["logo"]]
        source = entry["asset"].get("reuse") or (exports / entry["asset"]["filename"]).as_posix()
        read_file(project, source)  # Reject aliases/symlinks before passing paths to the adapter.
        target, proof = assets.map(entry["asset"], [value(logo, "width"), value(logo, "height")])
        data = {"logo": {"src": target, "alt": entry["brand"], "width": value(logo, "width"), "height": value(logo, "height")}}
        for role in ("metric", "title", "description", "label"):
            text = snapshot.nodes[roles[role]]["characters"]
            if not isinstance(text, str) or not text:
                raise ValueError(f"Missing captured family text: {node_id}/{role}")
            data[role] = text
        members.append(FamilyMember(node_id, entry["instance"], filename, snapshot, roles, data, proof, source))
    if (not row or row["id"] != spec["source"]["groupNodeId"] or row["axis"] != "HORIZONTAL"
            or row["wrap"] != "NO_WRAP"):
        raise ValueError("Family must reference one captured non-wrapping row")
    order = [item["id"] for item in row["children"]]
    if len(set(order)) != len(order) or set(order) != {member.node_id for member in members}:
        raise ValueError("Family mapping does not cover the complete captured row")
    if len({member.instance for member in members}) != len(members):
        raise ValueError("Ambiguous family instance names")
    by_id = {member.node_id: member for member in members}
    for child in row["children"]:
        member = by_id[child["id"]]
        if any(value(member.snapshot.nodes[member.node_id], key) != child[key] for key in ("x", "y", "width", "height")):
            raise ValueError("Family row geometry differs from its instance")
    return FamilyFacts(path, mapping, digest(payload), contract_file, spec, digest(contract_bytes),
                       master_file, master, digest(master_bytes), deepcopy(row), tuple(by_id[node] for node in order))
