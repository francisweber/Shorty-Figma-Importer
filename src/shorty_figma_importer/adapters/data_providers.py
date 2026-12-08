"""Read content and reference facts only. Layout and output stay in the saved model."""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union, TYPE_CHECKING

from ..output_contract import parse_json, read_file

if TYPE_CHECKING:
    from .case_story_family import FamilyFacts

FieldPath = Tuple[str, ...]
JsonObject = Dict[str, Any]
TextRun = Union[JsonObject, List[Any]]


@dataclass(frozen=True)
class FieldValue:
    path: FieldPath
    value: Any


@dataclass(frozen=True)
class TextFact:
    snapshot: str
    node_id: str
    characters: str
    runs: Tuple[TextRun, ...]


@dataclass(frozen=True)
class ComponentFact:
    snapshot: str
    node_id: str
    master_id: str
    variant_properties: JsonObject


@dataclass(frozen=True)
class AssetReference:
    snapshot: str
    node_id: str
    master_id: str
    source_file: str
    target: str
    sha256: str


@dataclass(frozen=True)
class InstanceContent:
    component: str
    instance: str
    fields: Tuple[FieldValue, ...]


@dataclass(frozen=True)
class CompositionData:
    instances: Tuple[InstanceContent, ...]
    texts: Tuple[TextFact, ...]
    components: Tuple[ComponentFact, ...]
    assets: Tuple[AssetReference, ...]
    families: Tuple["FamilyFacts", ...] = ()


def _json(project: Path, path: str) -> JsonObject:
    return parse_json(read_file(project, path))


def _bindings(project: Path, mapping_root: Path) -> JsonObject:
    result = parse_json(read_file(project, (mapping_root / "provider-bindings.json").as_posix()))
    if result["version"] != 1:
        raise ValueError("Unsupported provider bindings version")
    return result


class _Capture:
    """A call-local reader. It never serializes or writes captured data."""

    def __init__(self, project: Path, path: str):
        self.path = path
        self.raw = _json(project, path)
        nodes = self.raw.get("nodes", self.raw.get("text", []))
        self.nodes = {node["id"]: node for node in nodes}
        if len(self.nodes) != len(nodes):
            raise ValueError(f"Duplicate captured node in {path}")

    def text(self, node_id: str) -> TextFact:
        node = self.nodes[node_id]
        if node.get("type", "TEXT") != "TEXT":
            raise ValueError(f"Expected captured text: {node_id}")
        text = node.get("characters", node.get("text"))
        if not isinstance(text, str):
            raise ValueError(f"Missing captured text: {node_id}")
        runs = node.get("segments", node.get("runs", []))
        if runs and isinstance(runs[0], dict) and "".join(run["characters"] for run in runs) != text:
            raise ValueError(f"Text runs differ from captured text: {node_id}")
        return TextFact(self.path, node_id, text, tuple(deepcopy(runs)))

    def component(self, node_id: str, expected_master: str) -> ComponentFact:
        node = self.nodes[node_id]
        if node["type"] != "INSTANCE" or node["main"]["id"] != expected_master:
            raise ValueError(f"Unexpected component reference: {node_id}")
        definition = self.raw.get("details", {}).get("components", {}).get(expected_master, node["main"])
        return ComponentFact(self.path, node_id, expected_master,
                             deepcopy(definition.get("variantProperties", {})))

    def asset(self, project: Path, node_id: str, master: str, source: str, target: str) -> AssetReference:
        self.component(node_id, master)
        return AssetReference(self.path, node_id, master, source, target,
                              sha256(read_file(project, source)).hexdigest())


def _merge(*providers: CompositionData) -> CompositionData:
    return CompositionData(
        tuple(item for data in providers for item in data.instances),
        tuple(item for data in providers for item in data.texts),
        tuple(item for data in providers for item in data.components),
        tuple(item for data in providers for item in data.assets),
        tuple(item for data in providers for item in data.families),
    )


def extract_o_data(project: Path, mapping_root: Path = Path("figma/importer")) -> CompositionData:
    contract = _json(project, "figma/contact-composition-contract.json")
    fields_contract = _json(project, "figma/input-component-contract.json")
    field_refs = _json(project, "figma/comparison/phase-k/import-manifest.json")
    inputs = _Capture(project, "figma/input-source.json")
    section = _Capture(project, "figma/contact-section-source.json")
    root_children = [node for node in inputs.nodes.values() if node["parent"] == field_refs["groupNodeId"]]
    explicit_kinds = fields_contract["design"]["agencyControlByNode"]
    if {node["id"] for node in root_children} != explicit_kinds.keys():
        raise ValueError("Captured field instances differ from the project mapping")
    inverse_states = {value: key for key, value in fields_contract["design"]["states"].items()}
    texts: List[TextFact] = []
    components: List[ComponentFact] = []
    fields = []
    for node in root_children:
        reference = inputs.component(node["id"], field_refs["component"]["id"])
        components.append(reference)
        state = reference.variant_properties["State"]
        if state not in inverse_states:
            raise ValueError(f"Unmapped input variant: {state}")
        text = inputs.text(field_refs["fields"][node["id"]]["textNodeId"])
        texts.append(text)
        fields.append({"kind": explicit_kinds[node["id"]], "state": inverse_states[state],
                       "placeholder": text.characters})
    note = section.text(contract["note"]["textNodeId"])
    label = section.text(contract["action"]["labelId"])
    texts.extend((note, label))
    action = contract["action"]
    components.append(section.component(action["instanceId"], action["mainId"]))
    icon = action["icon"]
    asset = section.asset(project, icon["nodeId"], icon["mainId"],
                          "figma/" + icon["sourceFile"], icon["outputFile"])
    # Component and instance identities come from the existing explicit project contract.
    roles = {entry["data"]: entry for entry in contract["children"].values()}
    return CompositionData((
        InstanceContent(roles["accepted-inputs"]["component"], roles["accepted-inputs"]["instance"],
                        (FieldValue(("fields",), fields),)),
        InstanceContent(roles["note"]["component"], roles["note"]["instance"],
                        (FieldValue(("text",), note.characters),)),
        InstanceContent(roles["static-action"]["component"], roles["static-action"]["instance"],
                        (FieldValue(("label",), label.characters), FieldValue(("iconSrc",), asset.target))),
    ), tuple(texts), tuple(components), (asset,))


def extract_p_data(project: Path, mapping_root: Path = Path("figma/importer")) -> CompositionData:
    base = extract_o_data(project, mapping_root)
    contract = _json(project, "figma/contacts-composition-contract.json")
    manifest = _json(project, "figma/comparison/phase-p/import-manifest.json")
    capture = _Capture(project, "figma/contacts-section-source.json")
    specs = {}
    pending = [(contract["source"]["nodeId"], contract["tree"])]
    while pending:
        node_id, entry = pending.pop()
        specs[node_id] = entry
        pending.extend(entry.get("children", {}).items())
    records = []
    pending = [manifest["tree"]]
    while pending:
        entry = pending.pop(0)
        records.append(entry)
        pending.extend(entry.get("children", []))
    instances, texts, components, assets = [], [], [], []
    for entry in records:
        if "instance" not in entry:
            continue
        spec = specs[entry["nodeId"]]
        title = capture.text(spec["titleNodeId"])
        description = capture.text(spec["textNodeId"])
        texts.extend((title, description))
        fields = [FieldValue(("title",), title.characters)]
        if entry["kind"] == "heading":
            fields.append(FieldValue(("text",), description.characters))
        elif entry["kind"] == "channel":
            fields.append(FieldValue(("lines",), description.characters.split("\u2028")))
            icon = spec["icon"]
            proof = entry["origin"]["icon"]
            asset = capture.asset(project, icon["nodeId"], icon["mainId"],
                                  "figma/" + proof["file"], proof["target"])
            assets.append(asset)
            fields.append(FieldValue(("icon", "src"), asset.target))
            if "action" in spec:
                action = spec["action"]
                text = capture.text(action["labelId"])
                texts.append(text)
                components.append(capture.component(action["instanceId"], action["mainId"]))
                icon = action["icon"]
                proof = entry["origin"]["action"]["icon"]
                asset = capture.asset(project, icon["nodeId"], icon["mainId"],
                                      "figma/" + proof["file"], proof["target"])
                assets.append(asset)
                fields.extend((FieldValue(("action", "label"), text.characters),
                               FieldValue(("action", "icon", "src"), asset.target)))
        else:
            raise ValueError(f"Unknown explicit contact content role: {entry['kind']}")
        instances.append(InstanceContent(entry["component"], entry["instance"], tuple(fields)))
    return _merge(CompositionData(tuple(instances), tuple(texts), tuple(components), tuple(assets)), base)


def extract_s_data(project: Path, mapping_root: Path = Path("figma/importer")) -> CompositionData:
    from .case_story_family import read_family
    base = extract_p_data(project, mapping_root)
    binding = _bindings(project, mapping_root)
    hero = _Capture(project, binding["hero"]["snapshot"])
    page = _Capture(project, "figma/agency-page-source.json")
    manifest = _json(project, "figma/comparison/phase-s/import-manifest.json")
    pending, records = [manifest["tree"]], []
    while pending:
        item = pending.pop(0)
        records.append(item)
        pending.extend(item.get("children", []))
    heading, = [record for record in records if record["kind"] == "heading"]
    title = page.text(heading["titleNodeId"])
    description = page.text(heading["textNodeId"])
    primary = hero.text(binding["hero"]["heading"])
    primary_run, remainder_run = primary.runs
    copy = hero.text(binding["hero"]["description"])
    hero_record, = [record for record in records if record.get("instance") == "hero"]
    instances = [InstanceContent(hero_record["component"], hero_record["instance"], (
        FieldValue(("primary",), primary_run["characters"]),
        FieldValue(("headingRemainder",), remainder_run["characters"]), FieldValue(("description",), copy.characters))),
        InstanceContent(heading["component"], heading["instance"], (
        FieldValue(("title",), title.characters), FieldValue(("text",), description.characters)))]
    texts, components, assets, families = [primary, copy, title, description], [], [], []
    family = read_family(project, mapping_root)
    if family is not None:
        families.append(family)
        for member in family.members:
            instances.append(InstanceContent(family.mapping["component"], member.instance,
                             tuple(FieldValue((key,), value) for key, value in member.data.items())))
            for role in ("metric", "title", "description", "label"):
                node = member.snapshot.nodes[member.roles[role]]
                texts.append(TextFact(member.snapshot_file, node["id"], node["characters"], tuple(deepcopy(node["runs"]))))
            components.append(ComponentFact(member.snapshot_file, member.node_id, family.master["id"],
                                           deepcopy(member.snapshot.details["component"].get("variantProperties") or {})))
            assets.append(AssetReference(member.snapshot_file, member.roles["logo"], member.asset["mainId"],
                                         member.asset_source, member.data["logo"]["src"], member.asset["sha256"]))
    else:
        card = _Capture(project, binding["card"]["snapshot"])
        card_texts = {name: card.text(node) for name, node in binding["card"]["texts"].items()}
        logo = card.raw["asset"]
        master = card.nodes[logo["nodeId"]]["main"]["id"]
        asset = card.asset(project, logo["nodeId"], master, logo["localPath"], logo["localPath"])
        card_record, = [record for record in records if record.get("instance") == "mailchimp"]
        instances.append(InstanceContent(card_record["component"], card_record["instance"], (
            FieldValue(("logo", "src"), asset.target),
            *(FieldValue((name,), text.characters) for name, text in card_texts.items()))))
        texts.extend(card_texts.values())
        assets.append(asset)
    from .section_mapping import extract_section_data
    return _merge(CompositionData(tuple(instances), tuple(texts), tuple(components), tuple(assets), tuple(families)),
                  base, extract_section_data(project, "s", mapping_root))


def extract_coffee_data(project: Path, mapping_root: Path = Path("figma/importer")) -> CompositionData:
    contract = _json(project, "figma/coffee-composition-contract.json")
    capture = _Capture(project, "figma/" + contract["snapshot"])
    texts, instances = [], []
    for node_id, entry in contract["nodes"].items():
        if entry["kind"] != "text":
            continue
        text = capture.text(node_id)
        texts.append(text)
        instances.append(InstanceContent(contract["textComponent"], entry["instance"],
                                        (FieldValue(("text",), text.characters),)))
    icon = contract["icon"]
    asset = capture.asset(project, icon["node"], icon["master"], icon["file"], _bindings(project, mapping_root)["coffee"]["iconTarget"])
    if asset.sha256 != icon["sha256"]:
        raise ValueError("Coffee icon bytes differ from the source contract")
    instances.append(InstanceContent(contract["imageComponent"], contract["nodes"][icon["node"]]["instance"],
                                    (FieldValue(("src",), asset.target),)))
    return CompositionData(tuple(instances), tuple(texts), (), (asset,))
