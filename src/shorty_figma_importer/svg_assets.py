"""Phase-T adapter for original Figma SVG exports."""
from .asset_resolver import AssetStore, NAME, safe_path


class SvgAssets:
    def __init__(self, exports_dir, project):
        self.exports_dir = exports_dir
        self.project = project
        self.store = AssetStore(project)
        self.files = self.store.files

    def map(self, reference, size):
        filename = reference["filename"]
        if reference["format"] != "svg" or not NAME.fullmatch(filename) or not filename.endswith(".svg"):
            raise ValueError(f"Unsupported asset filename or format: {filename}")
        reuse = reference.get("reuse")
        if reuse is not None and reuse != f"assets/images/{filename}":
            raise ValueError(f"Invalid reuse path: {reuse}")
        path = safe_path(self.project, reuse) if reuse else safe_path(self.exports_dir, filename)
        digest = reference["sha256"]
        output = self.store.stage(path.read_bytes(), file_format="svg", expected_sha256=digest,
                                  size=size, name=filename, reuse=bool(reuse))
        return output, {**reference, "output": output, "dimensionsPx": size,
                        "storedSha256": digest, "method": "original Figma MCP SVG export"}
