"""Versioned inventory, dependency graph and exclusive staging for importer output."""
from contextlib import ExitStack
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat

FORMAT = "figma-to-shorty-output"
VERSION = 1
DIGEST = re.compile(r"[0-9a-f]{64}")
PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
NODE = re.compile(r"(?:I)?\d+:\d+(?:;\d+:\d+)*")
SLUG = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
KINDS = [
    ("page-template", rf"pages/({SLUG})/\1\.tpl"),
    ("page-data", rf"data/pages/{SLUG}/page\.json"),
    ("instance-data", rf"data/pages/{SLUG}/components/{SLUG}\.json"),
    ("component-template", rf"components/({SLUG})/\1\.tpl"),
    ("component-metadata", rf"components/({SLUG})/\1\.json"),
    ("component-javascript", rf"components/({SLUG})/\1\.js"),
    ("component-scss", rf"components/({SLUG})/\1\.scss"),
    # Core allows template fragments within an existing component directory.
    ("component-template", rf"components/{SLUG}/(?!assets/)(?:{PART.pattern}/)*{PART.pattern}\.tpl"),
    ("asset", rf"components/{SLUG}/assets/(?:{PART.pattern}/)*{PART.pattern}\.(?:svg|png|jpg|jpeg|gif|webp|avif|ico|woff|woff2|ttf|otf)"),
    ("layout-template", rf"layouts/(?:{PART.pattern}/)*{PART.pattern}\.tpl"),
    ("project-scss", rf"assets/styles/{PART.pattern}\.scss"),
    ("asset", rf"assets/(?:images|fonts)/{PART.pattern}\.(?:svg|png|jpg|jpeg|woff2)"),
    ("asset", rf"assets/fonts/{PART.pattern}\.(?:ttf|txt)"),
    ("schema", rf"(?:schemas|figma)/{PART.pattern}\.schema\.json"),
    ("model", rf"figma/comparison/{SLUG}/{PART.pattern}\.json"),
]


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def parse_json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    return json.loads(data, object_pairs_hook=unique, parse_constant=reject)


def digest(data):
    return sha256(data).hexdigest()


def parts(path):
    if not isinstance(path, str) or not all(
        PART.fullmatch(part) and not part.endswith(".") for part in path.split("/")
    ):
        raise ValueError(f"Unsafe relative path: {path!r}")
    return path.split("/")


def read_file(root, relative):
    """Read only regular files, rejecting symlinks within the given root."""
    sequence = parts(relative)
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        with ExitStack() as scopes:
            directory = os.open(root, flags | os.O_DIRECTORY)
            scopes.callback(os.close, directory)
            for segment in sequence[:-1]:
                directory = os.open(segment, flags | os.O_DIRECTORY, dir_fd=directory)
                scopes.callback(os.close, directory)
            file = os.open(sequence[-1], flags | os.O_NONBLOCK, dir_fd=directory)
            scopes.callback(os.close, file)
            if not stat.S_ISREG(os.fstat(file).st_mode):
                raise ValueError(f"Unsafe input file: {relative}")
            with os.fdopen(file, "rb", closefd=False) as stream:
                return stream.read()
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise ValueError(f"Unsafe input file or directory: {relative}") from error
        raise


def file_kind(path):
    parts(path)
    for kind, pattern in KINDS:
        if re.fullmatch(pattern, path):
            return kind
    raise ValueError(f"Unsupported Shorty output path: {path}")


def file_set(root):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError(f"Not a real input directory: {root}")
    found = set()
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                pending.append(path)
            elif stat.S_ISREG(mode):
                found.add(path.relative_to(root).as_posix())
            else:
                raise ValueError(f"Unsafe entry in output tree: {path}")
    return found


def records(items, key, label):
    if not isinstance(items, list):
        raise ValueError(f"Expected a list of {label}")
    indexed = {}
    for entry in items:
        name = entry[key]
        if not isinstance(name, str) or not name.strip() or name in indexed:
            raise ValueError(f"Invalid or duplicate {label}: {name!r}")
        indexed[name] = entry
    return indexed


def checksum(entry):
    if not DIGEST.fullmatch(entry["sha256"]):
        raise ValueError("Invalid SHA-256")


def references(values, allowed, label):
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError(f"Expected a list of {label}")
    if len(values) != len(set(values)):
        raise ValueError(f"Duplicate {label}")
    missing = set(values) - allowed
    if missing:
        raise ValueError(f"Missing {label}: {', '.join(sorted(missing))}")


def validate_evidence(items):
    """Shared W evidence structure validation for manifests and optional mappings."""
    evidence = records(items, "id", "evidence ID")
    for entry in evidence.values():
        parts(entry["path"])
        checksum(entry)
        if entry["kind"] == "snapshot":
            figma = entry["figma"]
            if not re.fullmatch(r"[A-Za-z0-9]+", figma["fileKey"]) or not NODE.fullmatch(figma["pageId"]):
                raise ValueError(f"Invalid Figma reference: {entry['id']}")
            revision = figma["revision"]
            status, name = revision["status"], revision["id"]
            if status == "unavailable":
                if name is not None:
                    raise ValueError("Unavailable Figma revision must have a null ID")
            elif status not in ("verified", "unverified") or not isinstance(name, str) or not name.strip():
                raise ValueError("Invalid Figma revision record")
            if set(revision) != {"status", "id"}:
                raise ValueError("Invalid Figma revision fields")
        elif entry["kind"] == "mapping":
            if not isinstance(entry["version"], str) or not entry["version"].strip():
                raise ValueError("Missing mapping version")
        elif entry["kind"] not in ("legacy-manifest", "source-asset"):
            raise ValueError(f"Unsupported evidence kind: {entry['kind']}")
    return evidence


def validate_manifest(manifest):
    """Validate structure and links before reading or writing an artifact."""
    if (manifest["format"] != FORMAT or type(manifest["version"]) is not int
            or manifest["version"] != VERSION):
        raise ValueError("Unsupported output manifest version")
    for key in ("generator", "adapter"):
        if not isinstance(manifest["producer"][key], str) or not manifest["producer"][key]:
            raise ValueError(f"Missing producer {key}")
    if manifest["legacyManifest"] is not None:
        parts(manifest["legacyManifest"]["path"])
        checksum(manifest["legacyManifest"])

    evidence = validate_evidence(manifest["evidence"])
    snapshots = {key for key, entry in evidence.items() if entry["kind"] == "snapshot"}
    mappings = {key for key, entry in evidence.items() if entry["kind"] == "mapping"}
    files = records(manifest["files"], "path", "target path")
    if not files or not any(entry["state"] == "generated" for entry in files.values()):
        raise ValueError("An output manifest must have generated files")

    folded = {}
    for path, entry in files.items():
        if entry["kind"] != file_kind(path) or entry["state"] not in ("generated", "reused"):
            raise ValueError(f"Invalid artifact kind or state: {path}")
        checksum(entry)
        segments = parts(path)
        for step in range(1, len(segments) + 1):
            prefix = "/".join(segments[:step])
            canonical = prefix.casefold()
            if canonical in folded and folded[canonical] != prefix:
                raise ValueError(f"Case collision: {folded[canonical]}, {prefix}")
            folded[canonical] = prefix
            if prefix != path and prefix in files:
                raise ValueError(f"File/directory collision: {prefix}, {path}")
        origins = records(entry["origins"], "snapshot", "origin snapshot")
        for source, origin in origins.items():
            if source not in snapshots or not origin["nodes"]:
                raise ValueError(f"Missing snapshot or nodes for {path}: {source}")
            if any(not isinstance(node, str) or not NODE.fullmatch(node) for node in origin["nodes"]):
                raise ValueError(f"Invalid Figma node ID: {path}")
            references(origin["nodes"], set(origin["nodes"]), "Figma node ID")
        if entry["state"] == "generated" and (not origins or not entry["mappings"]):
            raise ValueError(f"Generated file lacks provenance: {path}")
        references(entry["mappings"], mappings, "mapping")
        references(entry["evidence"], evidence.keys(), "evidence")
        references(entry["requires"], files.keys(), f"dependency of {path}")

    seen, active = set(), set()

    def visit(path):
        if path in active:
            raise ValueError(f"Cyclic artifact dependency at {path}")
        if path not in seen:
            active.add(path)
            for dependency in files[path]["requires"]:
                visit(dependency)
            active.remove(path)
            seen.add(path)

    for path in files:
        visit(path)
    return files


def verify_inputs(manifest, project, legacy):
    baseline = manifest["legacyManifest"]
    if (legacy is None) != (baseline is None) or legacy is not None and digest(legacy) != baseline["sha256"]:
        raise ValueError("Legacy manifest checksum mismatch")
    for record in manifest["evidence"]:
        checked(read_file(project, record["path"]), record)
    for record in manifest["files"]:
        if record["state"] == "reused":
            checked(read_file(project, record["path"]), record)


def checked(content, record):
    if digest(content) != record["sha256"]:
        raise ValueError(f"SHA-256 mismatch: {record['path']}")
    return content


def verify_payload(manifest, payload):
    files = validate_manifest(manifest)
    generated = {path for path, record in files.items() if record["state"] == "generated"}
    if generated != payload.keys():
        raise ValueError(f"Payload differs from manifest: missing {sorted(generated - payload.keys())}, "
                         f"extra {sorted(payload.keys() - generated)}")
    for path, content in payload.items():
        checked(content, files[path])


def read_bundle(directory, project):
    """Verify an existing bundle and return its manifest and exact payload bytes."""
    directory = Path(directory)
    manifest = parse_json(read_file(directory, "import-manifest.json"))
    files = validate_manifest(manifest)
    legacy = None
    if manifest["legacyManifest"] is not None:
        legacy = read_file(directory, "legacy-manifest.json")
    expected = {"import-manifest.json"} | ({"legacy-manifest.json"} if legacy is not None else set())
    expected |= {"payload/" + path for path, record in files.items() if record["state"] == "generated"}
    if file_set(directory) != expected:
        raise ValueError("Bundle contains missing or unexpected files")
    payload = {path[8:]: read_file(directory, path) for path in sorted(expected) if path.startswith("payload/")}
    verify_payload(manifest, payload)
    verify_inputs(manifest, project, legacy)
    return manifest, payload


def stage_bundle(directory, project, manifest, payload, legacy=None, protected=()):
    """Publish a fresh isolated directory. Never merge into an input tree."""
    verify_payload(manifest, payload)
    verify_inputs(manifest, project, legacy)
    output = Path(directory)
    parent = output.parent.resolve(strict=True)
    destination = parent / output.name
    if not output.name or output.name in (".", "..") or any(
        destination == root or root in destination.parents
        for root in (Path(path).resolve() for path in (project, *protected))
    ):
        raise ValueError("Output must be a new directory outside the inputs")
    destination.mkdir(mode=0o700)
    try:
        content = {"payload/" + path: data for path, data in payload.items()}
        if legacy is not None:
            content["legacy-manifest.json"] = legacy
        # The manifest appears last so an incomplete directory cannot be read as a valid bundle.
        content["import-manifest.json"] = json_bytes(manifest)
        for path, data in content.items():
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
    except Exception:
        shutil.rmtree(destination)
        raise
