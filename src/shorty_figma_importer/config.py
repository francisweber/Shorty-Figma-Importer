"""Small project-local contract and explicit importer version binding."""
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import re
import subprocess
from . import __version__
from .output_contract import parse_json, read_file, parts, NODE

CONTRACTS = {"output": 1, "composition": 1, "providerBindings": 1}

@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    data: dict
    mapping_root: Path
    preflight: Optional[dict] = None


def git_revision():
    checkout = Path(__file__).resolve().parents[2]
    result = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def load_project(root: Path, *, inspection=False) -> ProjectConfig:
    root = root.resolve()
    read_file(root, "shorty.config.json")
    data = parse_json(read_file(root, "shorty.figma.json"))
    if data.get("format") != "shorty-figma-project" or data.get("version") != 1:
        raise ValueError("Unsupported Figma project configuration version")
    pin = data["importer"]
    if pin["version"] != __version__:
        raise ValueError(f"Importer version mismatch: project {pin['version']}, running {__version__}")
    revision = pin.get("gitRevision")
    if revision is not None:
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            raise ValueError("Expected a full importer Git revision")
        if revision != git_revision():
            raise ValueError("Importer Git revision mismatch or unavailable")
    modern = {**CONTRACTS, "composition":2, "frontend":1}
    if data["contracts"] not in (CONTRACTS, modern):
        raise ValueError("Unsupported project data contract versions; no automatic migration")
    if data["mapping"]["adapter"] not in ("agency-coffee-v1", "model-v1"):
        raise ValueError("Unsupported explicit project adapter")
    relative = data["mapping"]["directory"]
    parts(relative)
    mapping_root = Path(relative)
    for name, entry in data["compositions"].items():
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            raise ValueError("Unsafe composition name")
        if not isinstance(entry, dict) or not isinstance(entry.get("nodeId"), str) or not NODE.fullmatch(entry["nodeId"]):
            raise ValueError("Missing explicitly selected Figma node")
        parts(entry["model"])
        if "materialization" in entry:
            if data["mapping"]["adapter"] != "model-v1":
                raise ValueError("Materialization requires the explicit model-v1 adapter")
            parts(entry["materialization"])
            if not inspection:
                read_file(root, entry["materialization"])
        if "frontend" in entry:
            if data["contracts"] != modern:
                raise ValueError("Frontend mapping requires explicit composition v2/frontend v1 opt-in")
            parts(entry["frontend"])
            if not inspection:
                read_file(root, entry["frontend"])
        if not inspection:
            validate_composition_model(root, data, entry)
        if data["mapping"]["adapter"] == "agency-coffee-v1":
            expected = (mapping_root / "models" / (name + ".json")).as_posix()
            if entry["model"] != expected or name not in ("o", "p", "s", "coffee"):
                raise ValueError("Composition differs from explicit project adapter mapping")
    from .project_import import check_profile
    check_profile(data)
    preflight = None
    if 'preflight' in data:
        from .preflight import load_preflight
        preflight = load_preflight(root, data['preflight'], data)
    return ProjectConfig(root, data, mapping_root, preflight)


def validate_composition_model(root, data, entry):
    """Shared strict source-model check; inspection calls it per independent area."""
    # Read safely now; a symlink cannot substitute a project mapping.
    model = parse_json(read_file(root, entry["model"]))
    if model.get("version") == 2 and data["contracts"] != {**CONTRACTS, "composition":2, "frontend":1}:
        raise ValueError("Composition v2 requires explicit frontend contract versions")
    keys = {x["figma"]["fileKey"] for x in model["evidence"] if x["kind"] == "snapshot"}
    if keys != {data["figma"]["fileKey"]}:
        raise ValueError("Configured Figma file differs from model provenance")
    if not entry.get("nodeId") or entry["nodeId"] not in {node for origin in model["root"]["origins"] for node in origin["nodes"]}:
        raise ValueError("Missing explicitly selected Figma node")
