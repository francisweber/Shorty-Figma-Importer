"""Verify captured Figma assets and resolve independent layout placements."""
from hashlib import sha1, sha256
import json
from math import isfinite
from pathlib import Path
import re
from struct import unpack_from
import xml.etree.ElementTree as ET
from zlib import crc32

IMAGE_FORMATS = {"png", "svg", "jpg", "jpeg"}
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\.(png|svg|jpg|jpeg)")
SCALE_MODES = {"FILL": "cover", "FIT": "contain"}
IDENTITY = [[1, 0, 0], [0, 1, 0]]
PNG = b"\x89PNG\r\n\x1a\n"


def safe_path(root, relative):
    """Resolve a project-relative path without following links below the root."""
    parts = relative.split("/")
    if any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", part) or part in (".", "..") for part in parts):
        raise ValueError(f"Unsafe asset path: {relative}")
    result = Path(root).resolve()
    for part in parts:
        result = result / part
        if result.is_symlink():
            raise ValueError(f"Symlink in asset path: {relative}")
    return result


def png_dimensions(data):
    if len(data) < 33 or data[:8] != PNG or data[8:16] != b"\0\0\0\rIHDR":
        raise ValueError("Invalid PNG signature or IHDR")
    size = list(unpack_from(">II", data, 16))
    offset = 8
    has_data = False
    while offset + 12 <= len(data):
        length, kind = unpack_from(">I4s", data, offset)
        end = offset + 12 + length
        if end > len(data) or crc32(data[offset + 4:end - 4]) != unpack_from(">I", data, end - 4)[0]:
            raise ValueError("Invalid PNG chunk length or checksum")
        if kind == b"IDAT" and length:
            has_data = True
        if kind == b"IEND" and length == 0 and end == len(data) and has_data:
            return size
        offset = end
    raise ValueError("PNG has no complete image data and end chunk")


def verify_dimensions(data, file_format, expected):
    if len(expected) != 2 or any(type(value) is not int or value <= 0 for value in expected):
        raise ValueError("Invalid intrinsic dimensions")
    if file_format == "png":
        if png_dimensions(data) == expected:
            return
    elif file_format in ("jpg", "jpeg"):
        from .jpeg import jpeg_dimensions
        if jpeg_dimensions(data) == expected:
            return
    elif file_format == "svg":
        try:
            svg = ET.fromstring(data)
        except ET.ParseError as exc:
            raise ValueError("Invalid SVG export") from exc
        if (svg.tag == "{http://www.w3.org/2000/svg}svg"
                and [svg.get("width"), svg.get("height")] == [str(value) for value in expected]):
            return
    else:
        raise ValueError(f"Unsupported asset format: {file_format}")
    raise ValueError(f"Intrinsic dimensions differ from capture: {expected}")


class AssetStore:
    """Stage verified originals once. Names from previous imports remain supported."""

    def __init__(self, project):
        self.project = project
        self.files = {}
        self.by_digest = {}

    def stage(self, content, *, file_format, expected_sha256, size, name=None, reuse=False):
        if file_format not in IMAGE_FORMATS:
            raise ValueError(f"Unsupported asset format: {file_format}")
        digest = sha256(content).hexdigest()
        if digest != expected_sha256:
            raise ValueError("Unexpected SHA-256 for asset")
        verify_dimensions(content, file_format, size)
        suffix = "jpg" if file_format in ("jpg", "jpeg") else file_format
        filename = name or f"figma-{digest}.{suffix}"
        endings = (".jpg", ".jpeg") if suffix == "jpg" else ("." + suffix,)
        if not NAME.fullmatch(filename) or not filename.endswith(endings):
            raise ValueError(f"Unsupported asset filename or format: {filename}")
        target = f"assets/images/{filename}"
        existing = safe_path(self.project, target)
        if target in self.files and self.files[target] != content:
            raise ValueError(f"Conflicting export filename: {target}")
        if existing.exists() and (not existing.is_file() or existing.read_bytes() != content):
            raise ValueError(f"Output would replace an existing asset: {target}")
        if reuse and not existing.is_file():
            raise ValueError(f"Reused asset is missing: {target}")
        path = self.by_digest.setdefault(digest, target)
        if not reuse and path == target:
            self.files[target] = content
        return path


def placement_for(node):
    """Map one fully visible, unrotated image rectangle to a centered CSS object."""
    node_id = node["id"]
    if (node["type"] != "RECTANGLE" or not node["visible"] or node["rotation"] != 0
            or node["opacity"] != 1 or node["paintCount"] != 1 or len(node["images"]) != 1
            or node["strokes"] or node["effects"] or node["isMask"] or node["cornerSmoothing"] != 0
            or node["blendMode"] != "PASS_THROUGH"):
        raise ValueError(f"{node_id}: unsupported image layer structure")
    paint = node["images"][0]
    mode = paint["scaleMode"]
    if (mode not in SCALE_MODES or paint["type"] != "IMAGE" or not paint["visible"]
            or paint["index"] != 0 or paint["opacity"] != 1 or paint["blendMode"] != "NORMAL"
            or paint["rotation"] != 0 or paint["imageTransform"] != IDENTITY
            or not paint["filters"] or any(paint["filters"].values())):
        raise ValueError(f"{node_id}: unsupported image paint or scale mode: {mode}")
    width, height, radius = (node[key] for key in ("width", "height", "radius"))
    if (any(type(value) not in (int, float) or not isfinite(value) for value in (width, height, radius))
            or width <= 0 or height <= 0 or radius < 0):
        raise ValueError(f"{node_id}: invalid image placement dimensions")
    return paint, {
        "nodeId": node_id,
        "parentId": node["ancestors"][0]["id"],
        "offsetPx": [node["x"], node["y"]],
        "sizePx": [width, height],
        "cornerBindings": node["boundVariables"],
        "cornerRadiusPx": radius,
        "figmaScaleMode": mode,
        "figmaImageTransform": paint["imageTransform"],
        "css": {"objectFit": SCALE_MODES[mode], "objectPosition": "50% 50%"},
    }


class ImageFillResolver:
    """Resolve image uses by node ID and check source bytes against captured evidence."""

    def __init__(self, source_dir, project, contract_path):
        self.source_dir = source_dir
        self.store = AssetStore(project)
        contract_bytes = contract_path.read_bytes()
        self.contract = json.loads(contract_bytes)
        if self.contract["version"] not in (1, 2):
            raise ValueError("Unsupported asset contract version")
        source = self.contract["capture"]
        payload = safe_path(source_dir, source["path"]).read_bytes()
        if sha256(payload).hexdigest() != source["sha256"]:
            raise ValueError("Image capture SHA-256 differs from the asset contract")
        capture = json.loads(payload)
        if capture["source"] != source["figma"]:
            raise ValueError("Image capture Figma identity differs from the asset contract")
        self.nodes = {node["id"]: node for node in capture["nodes"]}
        if len(self.nodes) != len(capture["nodes"]):
            raise ValueError("Duplicate node in Figma asset capture")
        self.proof = {"capture": source, "contractSha256": sha256(contract_bytes).hexdigest(),
                      "sources": {}, "placements": {}}

    def resolve_background(self, node_id):
        """v2: project a verified original image paint on a content container.

        This only supplies the background paint. Children/layout and effects are
        interpreted separately; no node screenshot replaces live content.
        """
        if self.contract['version'] != 2:
            raise ValueError('Background image uses require explicit asset contract v2')
        node=self.nodes[node_id];use=self.contract['placements'][node_id]
        if use.get('role')!='background' or node['type'] not in ('FRAME','RECTANGLE','INSTANCE','COMPONENT'):
            raise ValueError('Explicit background role on supported node required')
        at=use['paintIndex']
        if type(at)is not int or at<0:raise ValueError('Invalid background paint index')
        paint=node['fills'][at]
        if (paint['type']!='IMAGE' or paint.get('visible')is not True or paint.get('opacity')!=1
                or paint.get('blendMode')!='NORMAL' or paint.get('rotation')!=0
                or paint.get('imageTransform')!=IDENTITY or paint.get('scaleMode')not in SCALE_MODES
                or not isinstance(paint.get('filters'),dict)or any(paint['filters'].values())):
            raise ValueError('Unsupported background crop, transform, filter or blend')
        source_id=use['source'];source=self.contract['sources'][source_id]
        if source['type']!='image-fill-original' or source['imageHash']!=paint['imageHash']:
            raise ValueError('Background source differs from captured image reference')
        if source['format']not in ('png','jpg','jpeg'):raise ValueError('Unsupported background format')
        content=safe_path(self.source_dir,source['file']).read_bytes()
        if sha1(content).hexdigest()!=paint['imageHash']:raise ValueError('Background bytes differ from captured Figma image hash')
        target=self.store.stage(content,file_format=source['format'],expected_sha256=source['sha256'],size=source['intrinsicPx'])
        fit=SCALE_MODES[paint['scaleMode']]
        css='url("../images/'+Path(target).name+'") 50% 50% / '+fit+' no-repeat'
        placement={'nodeId':node_id,'source':source_id,'paintIndex':at,'role':'background',
                   'figmaScaleMode':paint['scaleMode'],'css':{'background':css}}
        self.proof['sources'][source_id]={**source,'target':target}
        self.proof['placements'][node_id]=placement
        return {'src':target,'width':source['intrinsicPx'][0],'height':source['intrinsicPx'][1],'alt':''},placement

    def resolve(self, node_id):
        if node_id not in self.nodes or node_id not in self.contract["placements"]:
            raise ValueError(f"No mapped image placement for {node_id}")
        use = self.contract["placements"][node_id]
        source_id = use["source"]
        if source_id not in self.contract["sources"]:
            raise ValueError(f"No mapped asset source for {node_id}: {source_id}")
        source = self.contract["sources"][source_id]
        node = self.nodes[node_id]
        paint, placement = placement_for(node)
        image_ref = paint["imageHash"]
        size = [paint["sourceSize"][key] for key in ("width", "height")]
        if (source["type"] != "image-fill-original" or source["imageHash"] != image_ref
                or source["intrinsicPx"] != size):
            raise ValueError(f"{node_id}: mapped source does not match the Figma image reference")
        if source["format"] not in ("png", "jpg", "jpeg"):
            raise ValueError(f"{node_id}: unsupported image fill format: {source['format']}")
        alt = use["alt"]
        if not isinstance(alt, str) or use["altOrigin"] != "project-preview":
            raise ValueError(f"{node_id}: missing project alternative text decision")
        scale = (max if paint["scaleMode"] == "FILL" else min)(
            placement["sizePx"][i] / size[i] for i in range(2)
        )
        placement["derivedClippedPxPerEdge"] = [
            round(max(0, size[i] * scale - placement["sizePx"][i]) / 2, 6)
            for i in range(2)
        ]
        if source_id not in self.proof["sources"]:
            try:
                content = safe_path(self.source_dir, source["file"]).read_bytes()
            except OSError as exc:
                raise ValueError(f"{node_id}: missing or unreadable source: {source['file']}") from exc
            if sha1(content).hexdigest() != image_ref or len(content) != node["sourceBytes"]:
                raise ValueError(f"{node_id}: bytes do not match the captured Figma image hash or size")
            target = self.store.stage(content, file_format=source["format"],
                                      expected_sha256=source["sha256"], size=size)
            self.proof["sources"][source_id] = {**source, "target": target}
        target = self.proof["sources"][source_id]["target"]
        self.proof["placements"][node_id] = {
            **placement, "source": source_id, "alt": alt, "altOrigin": use["altOrigin"],
        }
        return {"src": target, "alt": alt, "width": size[0], "height": size[1]}, placement
