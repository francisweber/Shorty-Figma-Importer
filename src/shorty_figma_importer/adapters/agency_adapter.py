"""Bind O/P/S content providers to their existing versioned composition models."""
from pathlib import Path
from typing import Any, Dict

from .data_providers import extract_o_data, extract_p_data, extract_s_data
from .model_adapter import assemble_model


def model(project: Path, phase: str, mapping_root: Path = Path("figma/importer")) -> Dict[str, Any]:
    providers = {"o": extract_o_data, "p": extract_p_data, "s": extract_s_data}
    if phase not in providers:
        raise ValueError(f"Unknown explicit composition mapping: {phase}")
    return assemble_model(project, phase, providers[phase](project, mapping_root), mapping_root)
