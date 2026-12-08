"""Bind pure content to an existing versioned composition model."""
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

from .data_providers import CompositionData
from ..output_contract import digest, parse_json, read_file

def assemble_model(project: Path, name: str, content: CompositionData, mapping_root: Path = Path("figma/importer")) -> Dict[str, Any]:
    if name not in ("o", "p", "s", "coffee"):
        raise ValueError(f"Unsupported explicit composition mapping: {name}")
    model = parse_json(read_file(project, (mapping_root / "models" / (name + ".json")).as_posix()))
    if model["format"] != "shorty-composition" or model["version"] != 1:
        raise ValueError("Unsupported composition model")
    if content.families:
        if name != "s" or len(content.families) != 1:
            raise ValueError("Family expansion requires one explicitly mapped Agency composition")
        from .family_model import apply_family
        model = apply_family(model, content.families[0])
    from .section_mapping import apply_sections
    model = apply_sections(model, project, name, mapping_root)
    provided = {instance.instance for instance in content.instances}
    if len(provided) != len(content.instances) or provided != model["instances"].keys():
        raise ValueError("Provider instances differ from the versioned model")
    for instance in content.instances:
        target = model["instances"][instance.instance]
        if target["component"] != instance.component:
            raise ValueError(f"Provider component differs from the project mapping: {instance.instance}")
        for field in instance.fields:
            if not field.path:
                raise ValueError("Empty instance field path")
            parent = target["data"]
            for step in field.path[:-1]:
                parent = parent[step]
            final = field.path[-1]
            if final not in parent:
                raise ValueError(f"Provider field is absent from model: {instance.instance}/{field.path}")
            parent[final] = deepcopy(field.value)
    resources = {resource["path"]: resource for resource in model["resources"]}
    for asset in content.assets:
        if asset.target not in resources or resources[asset.target]["sha256"] != asset.sha256:
            raise ValueError(f"Provider asset differs from its model reference: {asset.target}")
    # Keep W evidence IDs, ordering and hashes exactly as recorded in the accepted model.
    for evidence in model["evidence"]:
        if digest(read_file(project, evidence["path"])) != evidence["sha256"]:
            raise ValueError(f"Model evidence changed: {evidence['path']}")
    for resource in model["resources"]:
        if digest(read_file(project, resource["source"])) != resource["sha256"]:
            raise ValueError(f"Model resource changed: {resource['source']}")
    return model
