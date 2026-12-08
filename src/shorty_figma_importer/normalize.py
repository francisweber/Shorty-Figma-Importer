"""Normalize captured Figma formats without Shorty or CSS policy."""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional
import hashlib
from .output_contract import parse_json


@dataclass
class Snapshot:
    source: dict
    sha256: str
    nodes: dict
    styles: dict
    variables: dict
    details: dict
    asset: Optional[dict]
    unavailable: tuple
    captured_fields: dict = field(default_factory=dict)

    def metadata(self, node_id, property_name):
        """Read capture availability, independently of downstream CSS support.

        Existing facts are unchanged. Missing keys never become explicit nulls.
        """
        node = self.nodes[node_id]
        fact = node['properties'].get(property_name)
        reason = None
        if property_name == 'hyperlinks':
            runs = node['runs']
            if runs is None:
                runs = node['properties'].get('runs', {}).get('value')
            links = []
            if not runs:
                reason = 'No captured text runs; hyperlink absence is not established'
            else:
                for run in runs:
                    if isinstance(run, dict) and 'hyperlink' in run:
                        start, end, target = run['start'], run['end'], run['hyperlink']
                    elif isinstance(run, list) and len(run) == 7:
                        start, end, target = run[0], run[1], run[6]
                    else:
                        reason = 'Hyperlink fields were not captured for every run'
                        break
                    if target is not None:
                        links.append({'start': start, 'end': end, 'target': target})
                if reason is None:
                    fact = _fact(property_name, links, [])
        elif fact is None and property_name in self.captured_fields.get(node_id, ()):
            # These fields are stored at node level by the existing normalizer.
            if property_name == 'segments':
                fact = _fact(property_name, node['runs'], [])
            elif property_name in ('main', 'characters', 'name', 'type', 'parent'):
                fact = _fact(property_name, node[property_name], [])
        result = {'nodeId': node_id, 'property': property_name,
                  'snapshotSha256': self.sha256,
                  'availability': 'not-captured' if fact is None else
                                  'explicit-null' if fact['value'] is None else 'captured'}
        if fact is not None:
            from copy import deepcopy
            result.update(deepcopy(fact))
        if reason:
            result['reason'] = reason
        return result

    def resolve_variable(self, ref_id, node_id):
        return self.variable_resolution(ref_id, node_id)[0]

    def variable_resolution(self, ref_id, node_id):
        """Return the value and the alias steps selected by the node's modes."""
        modes = self.nodes[node_id]["modes"]
        steps = {}
        while ref_id not in steps:
            variable = self.variables.get(ref_id)
            if not variable:
                raise ValueError(f"Variable definition unavailable: {ref_id}")
            mode = modes.get(variable["collectionId"])
            if mode not in variable["valuesByMode"]:
                raise ValueError(f"Variable mode unavailable: {ref_id}")
            steps[ref_id] = {"variableId": ref_id, "name": variable["name"], "modeId": mode}
            value = variable["valuesByMode"][mode]
            if not isinstance(value, dict) or value.get("type") != "VARIABLE_ALIAS":
                return value, list(steps.values())
            ref_id = value["id"]
        raise ValueError(f"Cyclic variable alias: {ref_id}")


def children_by_parent(snapshot):
    children = defaultdict(list)
    for node in snapshot.nodes.values():
        children[node["parent"]].append(node)
    return children


def component_variants(snapshot, set_id):
    """Index captured component definitions by their explicit variant axes."""
    family = snapshot.details.get("componentSet", {})
    options = family.get("variantOptions")
    if family.get("id") != set_id or not options:
        raise ValueError(f"Missing component set metadata: {set_id}")
    members = {key: component for key, component in snapshot.details.get("components", {}).items()
               if component.get("setId") == set_id}
    roots = {node["id"] for node in snapshot.nodes.values() if node["parent"] == set_id}
    if roots != members.keys():
        raise ValueError(f"{set_id}: missing or unverified variant references: {sorted(roots ^ members.keys())}")
    index = {}
    for node_id, component in members.items():
        node = snapshot.nodes[node_id]
        props = component.get("variantProperties")
        if (component.get("id") != node_id or node["type"] != "COMPONENT"
                or not props or props.keys() != options.keys()
                or any(value not in options[axis] for axis, value in props.items())):
            raise ValueError(f"{node_id}: invalid variant reference or properties")
        key = tuple(sorted(props.items()))
        if key in index:
            raise ValueError(f"Ambiguous variant {dict(key)}: {index[key]['id']}, {node_id}")
        index[key] = component
    return family, index


_LENGTHS = {
    "width", "height", "minWidth", "maxWidth", "minHeight", "maxHeight",
    "itemSpacing", "paddingTop", "paddingBottom", "paddingLeft", "paddingRight",
    "topLeftRadius", "topRightRadius", "bottomRightRadius", "bottomLeftRadius", "strokeWeight",
}


def _fact(key, value, references):
    return {
        "value": value, "unit": "px" if key in _LENGTHS and value is not None else None,
        "references": references, "status": "observed",
        "origin": "bound" if references else "observed",
    }


def compact_runs(raw):
    """Decode the existing seven-column capture; leave uncaptured paints/tracking absent."""
    text=raw.get('characters',raw.get('text'));records=raw.get('runs')
    if not isinstance(text,str) or not isinstance(records,list):return None
    result=[];offset=0;encoded=text.encode('utf-16-le')
    for row in records:
        if not isinstance(row,list) or len(row)!=7 or type(row[0]) is not int or row[0]!=offset or type(row[1]) is not int or row[1]<offset:
            raise ValueError('Invalid compact text ranges')
        start,end,style,font,size,height,link=row
        content=encoded[2*start:2*end].decode('utf-16-le')
        result.append({'start':start,'end':end,'characters':content,'textStyleId':style,'fontName':font,
                       'fontSize':size,'lineHeight':height,'hyperlink':link})
        offset=end
    if 2*offset!=len(encoded):raise ValueError('Incomplete compact text ranges')
    return result


def _node(raw):
    runs = raw.get("segments")
    if runs is None:runs=compact_runs(raw)
    if runs is not None and "".join(run["characters"] for run in runs) != raw.get("characters",raw.get("text")):
        raise ValueError(f"Text runs do not match full text: {raw['id']}")
    return {
        "id": raw["id"], "name": raw.get("name"), "type": raw.get("type"), "parent": raw.get("parent"),
        "main": raw.get("main"), "modes": raw.get("resolvedVariableModes", {}),
        "characters": raw.get("characters",raw.get("text")), "runs": runs, "properties": {},
    }


def load_snapshot(path, *, payload=None):
    payload = path.read_bytes() if payload is None else payload
    raw = parse_json(payload)
    source = dict(raw["source"])
    unavailable = []
    if source.get("versionId") is None:
        unavailable.append("verifiedFigmaVersion")
    if "variables" not in raw:
        unavailable.append("variableDefinitions")
    if "nodes" in raw:
        nodes = {item["id"]: _node(item) for item in raw["nodes"]}
        if len(nodes) != len(raw["nodes"]):
            raise ValueError("Duplicate Figma node ID in snapshot")
        for item in raw["nodes"]:
            bindings = item.get("boundVariables", {})
            properties = nodes[item["id"]]["properties"]
            for key, value in item.items():
                if key in ("id", "type", "name", "parent", "main", "resolvedVariableModes",
                           "characters", "segments", "boundVariables"):
                    continue
                refs = bindings.get(key, [])
                if isinstance(refs, dict):
                    refs = [refs]
                properties[key] = _fact(key, value, [{"id": ref["id"], "kind": "variable"} for ref in refs])
        if "cornerRadii" in raw.get("details", {}):
            # The supplemental capture contains separate values for mixed corner radii.
            corners = ("topLeftRadius", "topRightRadius", "bottomRightRadius", "bottomLeftRadius")
            root_properties = nodes[source["nodeId"]]["properties"]
            root_raw = next(item for item in raw["nodes"] if item["id"] == source["nodeId"])
            radii = raw["details"]["cornerRadii"]
            if len(radii) != len(corners):
                raise ValueError("Incomplete Figma corner radii")
            for key, value in zip(corners, radii):
                ref = root_raw.get("boundVariables", {}).get(key)
                root_properties[key] = _fact(key, value, [{"id": ref["id"], "kind": "variable"}] if ref else [])
    else:
        source["nodeId"] = raw["heroId"]
        nodes = {item["id"]: _node(item) for item in raw["text"]}
        for finding in raw["layout"]:
            node_id = finding["nodeId"]
            node = nodes.setdefault(node_id, _node({"id": node_id}))
            key = finding["property"]
            node["properties"][key] = _fact(key, finding["value"], finding["references"])
            if finding["verification"] != "verified":
                node["properties"][key]["status"] = "unavailable"
        unavailable.extend(("nodeHierarchy", "resolvedVariableModes"))
    captured = {item['id']: frozenset(set(item)|({'characters'} if 'text'in item else set())) for item in raw.get('nodes', raw.get('text', []))}
    if 'styles' not in raw:
        unavailable.append('styleDefinitions')
    return Snapshot(source, hashlib.sha256(payload).hexdigest(), nodes, raw.get("styles", {}),
                    raw.get("variables", {}), raw.get("details", {}), raw.get("asset"),
                    tuple(unavailable), captured)
