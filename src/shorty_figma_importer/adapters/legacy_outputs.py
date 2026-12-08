"""Adapt G, N and U manifests and their existing payloads to the common contract."""
import argparse
from pathlib import Path
import re

from ..output_contract import (
    FORMAT, VERSION, checked, digest, file_kind, file_set, parse_json, read_bundle,
    read_file, stage_bundle, verify_payload,
)

CALL = re.compile(r"""\{\{\s*component\(['"]([a-z0-9-]+)['"],\s*['"]([a-z0-9-]+)['"]\)\s*\}\}""")
EXTENDS = re.compile(r"""{%\s*extends ['"]([^'"]+)['"]\s*%}""")


def figma_path(path):
    return "figma/" + path


def origin(snapshot, *nodes):
    return {"snapshot": snapshot, "nodes": sorted(set(nodes))}


def walk(node):
    yield node
    for child in node.get("children", []):
        yield from walk(child)


class Adapter:
    def __init__(self, project, outputs):
        self.project = project
        self.outputs = outputs
        self.evidence = {}
        self.files = {}
        self.snapshot_nodes = {}

    def proof(self, kind, path, sha256=None, **fields):
        key = f"{kind}:{path}"
        raw = read_file(self.project, path)
        entry = {"id": key, "kind": kind, "path": path, "sha256": digest(raw), **fields}
        if sha256 is not None and sha256 != entry["sha256"]:
            raise ValueError(f"Legacy evidence SHA-256 mismatch: {path}")
        if key in self.evidence and self.evidence[key] != entry:
            raise ValueError(f"Conflicting evidence: {key}")
        self.evidence[key] = entry
        return key, raw

    def snapshot(self, source, file, sha256, verified=False):
        revision = source.get("versionId")
        status = "unavailable" if revision is None else "verified" if verified else "unverified"
        key, raw = self.proof("snapshot", figma_path(file), sha256, figma={
            "fileKey": source["fileKey"], "pageId": source["pageId"],
            "revision": {"status": status, "id": revision},
        })
        capture = parse_json(raw)
        captured = capture.get("source")
        if captured is not None and (
            any(captured.get(field) != source.get(field) for field in ("fileKey", "pageId", "versionId"))
            or captured.get("nodeId", capture.get("heroId")) != source["nodeId"]
        ):
            raise ValueError(f"Legacy snapshot identity mismatch: {file}")
        listed = {item["id"] for item in capture.get("nodes", capture.get("text", []))}
        listed.update(item["nodeId"] for item in capture.get("layout", []))
        self.snapshot_nodes[key] = listed | {source["nodeId"]}
        return key

    def advanced_snapshot(self, record):
        source = record["source"]
        return self.snapshot(source, source["snapshot"], source["sha256"], record.get("figmaVersionVerified", False))

    def mapping(self, file, sha256=None, version=None):
        if version is None:
            contract = parse_json(read_file(self.project, figma_path(file)))
            version = str(contract.get("contractVersion", contract.get("version", "")))
        return self.proof("mapping", figma_path(file), sha256, version=version)[0]

    def payload(self, path):
        if path in self.outputs:
            return self.outputs[path]
        return read_file(self.project, path)

    def register(self, path, origins=(), mappings=(), requires=(), evidence=(), expected=None):
        for ref in origins:
            unknown = set(ref["nodes"]) - self.snapshot_nodes[ref["snapshot"]]
            if unknown:
                raise ValueError(f"Nodes missing from snapshot for {path}: {sorted(unknown)}")
        content = self.payload(path)
        if expected is not None:
            checked(content, {"path": path, "sha256": expected})
        entry = {"path": path, "sha256": digest(content), "kind": file_kind(path),
                 "state": "generated" if path in self.outputs else "reused",
                 "origins": list(origins), "mappings": sorted(set(mappings)),
                 "requires": sorted(set(requires)), "evidence": sorted(set(evidence))}
        if path in self.files and entry != self.files[path]:
            raise ValueError(f"Conflicting artifact declarations: {path}")
        self.files[path] = entry
        return path

    def component(self, name, origins, mappings, values=None):
        prefix = f"components/{name}/{name}"
        metadata = self.register(prefix + ".json", origins, mappings)
        if not isinstance(parse_json(self.payload(metadata))["dataSchema"], dict):
            raise ValueError(f"Missing Shorty data schema: {metadata}")
        css = self.register(prefix + ".scss", origins, mappings, [values] if values else [])
        return self.register(prefix + ".tpl", origins, mappings, [metadata, css])

    def instance(self, page, name, component, origins, mappings, assets=()):
        path = f"data/pages/{page}/components/{name}.json"
        model = parse_json(self.payload(path))
        actual = set(image_refs(model))
        if actual != set(assets):
            raise ValueError(f"Unmapped or unused image dependency in {path}: {sorted(actual ^ set(assets))}")
        return self.register(path, origins, mappings, [component, *assets])

    def page(self, name, origins, mappings, instances, styles):
        template = f"pages/{name}/{name}.tpl"
        source = self.payload(template).decode()
        expected = {(component, Path(path).stem) for component, path in instances}
        found = CALL.findall(source)
        if set(found) != expected or source.count("component(") != len(expected) or len(found) != len(expected):
            raise ValueError(f"Page component calls differ from mapped instances: {template}")
        layout, = EXTENDS.findall(source)
        self.register("assets/fonts/InterVariable.woff2")
        base = self.register("assets/styles/base.scss", requires=["assets/fonts/InterVariable.woff2"])
        data = self.register(f"data/pages/{name}/page.json", origins, mappings)
        self.register(layout)
        self.register(template, origins, mappings, [data, layout, base, *styles, *(path for _, path in instances)])

    def source_asset(self, target, origins, mappings, spec, evidence=()):
        source = []
        if spec.get("file"):
            source.append(self.proof("source-asset", figma_path(spec["file"]), spec["sha256"])[0])
        return self.register(target, origins, mappings, evidence=[*source, *evidence], expected=spec["sha256"])


def image_refs(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from image_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from image_refs(item)
    elif isinstance(value, str) and value.startswith("assets/images/"):
        yield value


def phase_g(adapter, old):
    mapping = adapter.mapping("mapping.py", version=old["mappingVersion"])
    limits = {
        "hero": ("agency", "hero", "agency-hero", "assets/styles/agency-values.scss"),
        "card": ("case-story", "mailchimp", "case-story-card", "assets/styles/card-values.scss"),
    }
    for import_id, entry in old["imports"].items():
        page, instance, name, stylesheet = limits[import_id]
        src = entry["snapshot"]
        snapshot = adapter.snapshot(entry["source"], src["file"], src["sha256"], entry["figmaVersionVerified"])
        origins = [origin(snapshot, *entry["nodeIds"])]
        adapter.register(stylesheet, origins, [mapping])
        template = adapter.component(name, origins, [mapping], stylesheet)
        assets = []
        if import_id == "card":
            card = parse_json(read_file(adapter.project, figma_path(src["file"])))["asset"]
            target = card["localPath"]
            assets.append(adapter.register(target, [origin(snapshot, card["nodeId"])], [mapping]))
        path = adapter.instance(page, instance, template, origins, [mapping], assets)
        adapter.page(page, origins, [mapping], [(name, path)], [stylesheet])


def phase_n(adapter, old):
    snap = adapter.advanced_snapshot(old)
    spec = old["contract"]
    mapping = adapter.mapping(spec["file"], spec["sha256"])
    component = "agency-input-structure"
    page = "input-structure"
    origins = [origin(snap, old["source"]["nodeId"], *old["variants"])]
    values = adapter.register("assets/styles/input-structure-values.scss", origins, [mapping])
    template = adapter.component(component, origins, [mapping], values)
    adapter.register("figma/comparison/phase-n/input-structure-model.json", origins, [mapping])
    model = parse_json(adapter.payload("figma/comparison/phase-n/input-structure-model.json"))
    instances = []
    for node in model["variants"]:
        component_id = node["source"]["id"]
        name = "input-" + node["source"]["variantProperties"]["State"].lower()
        record = old["variants"][component_id]
        nodes = [component_id, *record["roles"].values(),
                 *(item["sourceNodeId"] for item in record["optionalLayers"].values())]
        data = adapter.instance(page, name, template, [origin(snap, *nodes)], [mapping])
        instances.append((component, data))
    adapter.page(page, origins, [mapping], instances, [values])


def accepted_section(adapter, path, sha256):
    proof, data = adapter.proof("legacy-manifest", path, sha256)
    record = parse_json(data)
    contract = record["contract"]
    return record, adapter.advanced_snapshot(record), adapter.mapping(contract["file"], contract["sha256"]), proof


def contacts(adapter, composition):
    p, ps, pm, pp = accepted_section(adapter, composition["manifest"], composition["manifestSha256"])
    o_spec, = (node for node in walk(p["tree"]) if node["kind"] == "composition")
    o, os, om, op = accepted_section(adapter, o_spec["manifest"], o_spec["sha256"])
    results, styles = {}, {}
    for node in walk(p["tree"]):
        if "instance" not in node:
            continue
        source = [origin(ps, node["nodeId"])]
        assets = []
        if node["kind"] == "channel":
            icons = [node["origin"]["icon"]]
            if node["origin"].get("action"):
                icons.append(node["origin"]["action"]["icon"])
            for asset in icons:
                assets.append(adapter.source_asset(asset["target"], [origin(ps, asset["nodeId"])], [pm], asset, [pp]))
        results[node["instance"]] = (node["component"], source, [pm], assets)
    for node_id, node in o["children"].items():
        source = [origin(os, node_id)]
        assets = []
        data = node["provenance"]
        mappings = [om]
        if "asset" in data:
            asset = data["asset"]
            assets.append(adapter.source_asset(asset["outputFile"], [origin(os, asset["nodeId"])], [om],
                                              {**asset, "file": asset["sourceFile"]}, [op]))
        if "reusedFiles" in data:
            input_proof, parked = adapter.proof("legacy-manifest", figma_path("comparison/phase-m/import-manifest.json"))
            accepted = parse_json(parked)
            contract = accepted["contract"]
            input_mapping = adapter.mapping(contract["file"], contract["sha256"])
            mappings.append(input_mapping)
            input_origins = []
            for group in ("agency", "library"):
                entry = accepted[group]
                snapshot = entry["snapshot"]
                ref = adapter.snapshot(entry["source"], snapshot["file"], snapshot["sha256"], entry["figmaVersionVerified"])
                input_origins.append(origin(ref, node_id if group == "agency" else entry["source"]["nodeId"]))
                if group == "agency" and snapshot != {"file": data["snapshot"], "sha256": data["sha256"]}:
                    raise ValueError("Phase O input proof differs from Phase M")
            source += input_origins[:1]
            for path, hash_value in data["reusedFiles"].items():
                if accepted["outputs"][path] != hash_value:
                    raise ValueError(f"Phase O input SHA-256 differs from Phase M: {path}")
                checked(adapter.payload(path), {"path": path, "sha256": hash_value})
            path = "assets/styles/input-preview-values.scss"
            styles[path] = adapter.register(path, input_origins, [input_mapping], evidence=[input_proof, op])
        results[node["instance"]] = (node["component"], source, mappings, assets)
    if results.keys() != set(composition["instances"]):
        raise ValueError("Contacts dependency names differ from the page composition")
    for stem, snapshot, root, mapping, proof in (
        ("assets/styles/contacts-preview-", ps, p["source"]["nodeId"], pm, pp),
        ("assets/styles/contact-composition", os, o["source"]["nodeId"], om, op),
    ):
        for suffix in (("layout", "values") if stem.endswith("-") else ("",)):
            path = stem + suffix + ".scss"
            styles[path] = adapter.register(path, [origin(snapshot, root)], [mapping], evidence=[proof],
                                            expected=(p if suffix else o)["outputs"][path])
    return results, styles


def phase_u(adapter, old):
    page = "agency-assets-preview"
    snap = adapter.advanced_snapshot(old)
    spec = old["contract"]
    mapping = adapter.mapping(spec["file"], spec["sha256"])
    root = old["source"]["nodeId"]
    page_origins = [origin(snap, root)]
    family = old["caseStoryFamily"]
    family_spec = family["contract"]
    family_mapping = adapter.mapping(family_spec["file"], family_spec["sha256"])
    master_record = family["master"]
    master = parse_json(read_file(adapter.project, figma_path(master_record["snapshot"])))
    master_id = master_record["id"]
    if master["id"] != master_id:
        raise ValueError("Case Story master ID mismatch")
    master_ref = adapter.snapshot({"fileKey": old["source"]["fileKey"], "pageId": master["pageId"],
                                   "nodeId": master_id}, master_record["snapshot"], master_record["snapshotSha256"])
    images = old["imageAssets"]
    capture = images["capture"]
    image_snap = adapter.snapshot(capture["figma"], capture["path"], capture["sha256"])
    image_mapping = adapter.mapping("agency-image-assets-contract.json", images["contractSha256"])
    g_proof, g_bytes = adapter.proof("legacy-manifest", figma_path("comparison/phase-g/import-manifest.json"))
    accepted_g = parse_json(g_bytes)
    base_mapping = adapter.mapping("mapping.py", version=accepted_g["mappingVersion"])
    base_css = {}
    records = {}
    styles = {}
    component_origins = {}
    component_mappings = {}

    for node in walk(old["tree"]):
        node_id = node["nodeId"]
        kind = node["kind"]
        if kind == "composition":
            records_from_contacts, styles_from_contacts = contacts(adapter, node)
            records.update(records_from_contacts)
            styles.update(styles_from_contacts)
        if "instance" not in node:
            continue
        name, instance = node["component"], node["instance"]
        origins, mappings, assets = [origin(snap, node_id)], [mapping], []
        entry = node.get("import")
        if kind == "image":
            img = images["sources"][images["placements"][node["assetPlacement"]]["source"]]
            image_origin = origin(image_snap, node["assetPlacement"])
            origins.append(image_origin)
            mappings.append(image_mapping)
            assets.append(adapter.source_asset(img["target"], [image_origin], [image_mapping], img))
        elif entry and "roles" in entry:
            source = {"fileKey": old["source"]["fileKey"], "pageId": old["source"]["pageId"], "nodeId": node_id}
            card_snap = adapter.snapshot(source, entry["snapshot"], entry["snapshotSha256"])
            origins.extend([origin(card_snap, *entry["roles"].values()), origin(master_ref, master_id)])
            mappings.append(family_mapping)
            asset = entry["asset"]
            spec = {**asset, "sha256": asset["storedSha256"]}
            if "reuse" not in asset:
                spec["file"] = "case-story-assets/" + asset["filename"]
            assets.append(adapter.source_asset(asset["output"], [origin(card_snap, asset["nodeId"])],
                                               [family_mapping], spec))
        elif entry:
            if entry != accepted_g["imports"]["hero"]:
                raise ValueError("Phase U Hero differs from Phase G")
            src = entry["snapshot"]
            hero_snap = adapter.snapshot(entry["source"], src["file"], src["sha256"], entry["figmaVersionVerified"])
            hero = origin(hero_snap, *entry["nodeIds"])
            origins.append(hero)
            mappings.append(base_mapping)
            path = "assets/styles/agency-values.scss"
            base_css[name] = adapter.register(path, [hero], [base_mapping], evidence=[g_proof], expected=entry["outputs"][path])
        records[instance] = (name, origins, mappings, assets)

    shared = family["sharedStyles"]
    base_css["case-story-card"] = adapter.register(shared["file"], [origin(master_ref, master_id)],
                                                   [family_mapping], expected=shared["sha256"])
    base_css["agency-input-fields"] = "assets/styles/input-preview-values.scss"
    for name, origins, mappings, _ in records.values():
        for ref in origins:
            component_origins.setdefault(name, {}).setdefault(ref["snapshot"], set()).update(ref["nodes"])
        component_mappings.setdefault(name, set()).update(mappings)
    for name in ("agency-contacts-heading", "agency-contacts-channel"):
        base_css[name] = "assets/styles/contacts-preview-values.scss"

    templates = {
        name: adapter.component(name, [origin(key, *nodes) for key, nodes in sorted(refs.items())],
                                component_mappings[name], base_css.get(name))
        for name, refs in component_origins.items()
    }
    instances = [(name, adapter.instance(page, instance, templates[name], origins, mappings, assets))
                 for instance, (name, origins, mappings, assets) in records.items()]
    styles.update({path: adapter.register(path, page_origins, [mapping, family_mapping, image_mapping])
                   for path in (f"assets/styles/{page}-layout.scss", f"assets/styles/{page}-values.scss")})
    adapter.page(page, page_origins, [mapping], instances, styles)


ADAPTERS = {
    "g": ("import-manifest.json", "transform/phase-g", phase_g),
    "n": ("figma/comparison/phase-n/import-manifest.json", "agency-input-structure-v1", phase_n),
    "u": ("figma/comparison/phase-u/import-manifest.json", "shorty-page-composition-v1", phase_u),
}


def adapt(phase, legacy_dir, project):
    """Return a validated manifest, unmodified payload and original legacy manifest bytes."""
    legacy_dir, project = Path(legacy_dir), Path(project)
    legacy_path, generator, convert = ADAPTERS[phase]
    legacy = read_file(legacy_dir, legacy_path)
    old = parse_json(legacy)
    if phase == "g":
        checksums = {}
        for entry in old["imports"].values():
            for path, sha256 in entry["outputs"].items():
                if path in checksums:
                    raise ValueError(f"Duplicate legacy target path: {path}")
                checksums[path] = sha256
    else:
        if old["generator"] != generator:
            raise ValueError(f"Unexpected legacy generator for phase {phase}")
        checksums = old["outputs"]
    if file_set(legacy_dir) != {legacy_path, *checksums}:
        raise ValueError("Legacy artifact directory contains missing or unexpected files")
    payload = {path: checked(read_file(legacy_dir, path), {"path": path, "sha256": sha256})
               for path, sha256 in checksums.items()}
    adapter = Adapter(project, payload)
    convert(adapter, old)
    manifest = {"format": FORMAT, "version": VERSION, "producer": {
                    "generator": generator, "adapter": f"phase-{phase}-v1"},
                "legacyManifest": {"path": legacy_path, "sha256": digest(legacy)},
                "evidence": [adapter.evidence[key] for key in sorted(adapter.evidence)],
                "files": [adapter.files[path] for path in sorted(adapter.files)]}
    verify_payload(manifest, payload)
    return manifest, payload, legacy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("adapt")
    create.add_argument("--phase", choices=ADAPTERS, required=True)
    create.add_argument("--legacy", type=Path, required=True)
    create.add_argument("--project", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--project", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "adapt":
            manifest, payload, legacy = adapt(args.phase, args.legacy, args.project)
            stage_bundle(args.output, args.project, manifest, payload, legacy, [args.legacy])
        else:
            manifest, payload = read_bundle(args.bundle, args.project)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(f"{len(payload)} generated files, {len(manifest['files']) - len(payload)} verified project dependencies")


if __name__ == "__main__":
    main()
