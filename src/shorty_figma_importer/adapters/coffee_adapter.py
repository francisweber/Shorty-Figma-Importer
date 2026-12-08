"""Bind captured Coffee Shop content to its versioned composition model."""
from pathlib import Path
from typing import Any, Dict

from .data_providers import extract_coffee_data
from .model_adapter import assemble_model


def model(project: Path, mapping_root: Path = Path("figma/importer")) -> Dict[str, Any]:
    return assemble_model(project, "coffee", extract_coffee_data(project, mapping_root), mapping_root)
