"""Review two Phase-W bundles against local files without changing the project."""
from contextlib import ExitStack
import argparse
import os
from pathlib import Path
import re
import stat

from .output_contract import (
    digest, json_bytes, read_bundle, read_file, validate_manifest,
)
from . import comparison as legacy
from .build_result import output_dir

BLOCKED = {"conflict", "blocked"}
MISSING = None


def local_bytes(root, relative):
    """Inventory ordinary developer filenames as well as generated target names."""
    path = Path(relative)
    if path.is_absolute() or any(part in (".", "..") for part in path.parts):
        raise ValueError("Unsafe local path")
    with ExitStack() as scope:
        directory = os.open(root, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        scope.callback(os.close, directory)
        for segment in path.parts[:-1]:
            directory = os.open(segment, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=directory)
            scope.callback(os.close, directory)
        file = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        scope.callback(os.close, file)
        if not stat.S_ISREG(os.fstat(file).st_mode):
            raise ValueError("Unsafe local file")
        with os.fdopen(file, "rb", closefd=False) as stream:
            return stream.read()


def inventory(directory, reserved=None):
    """Bind review to project sources and runtime bytes, preserving safe dependency links."""
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Local project must be a real directory")
    excluded = {".git", output_dir(root), "__pycache__"}
    result = {}
    pending = [root]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            relative = path.relative_to(root)
            if relative == reserved or relative.parts[0] in excluded or path.name == "__pycache__":
                continue
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                target = path.readlink()
                if (relative.parts[0] != "node_modules" or target.is_absolute()
                        or not path.resolve().is_relative_to(root.resolve() / "node_modules")):
                    raise ValueError(f"Unsupported local symlink: {relative}")
                result[relative.as_posix()] = {"link": str(target)}
            elif stat.S_ISDIR(mode):
                pending.append(path)
            elif stat.S_ISREG(mode):
                result[relative.as_posix()] = {"sha256": digest(local_bytes(root, relative.as_posix()))}
            else:
                raise ValueError(f"Unsupported local file: {relative}")
    return dict(sorted(result.items()))


def optional_file(directory, path):
    try:
        return read_file(directory, path)
    except FileNotFoundError:
        return MISSING


def hash_of(content):
    return None if content is None else digest(content)


def load_state(bundle, project):
    manifest, payload = read_bundle(bundle, project)
    files = validate_manifest(manifest)
    content = {path: payload[path] if item["state"] == "generated" else read_file(project, path)
               for path, item in files.items()}
    return manifest, files, content


def file_change(kind, base, incoming, local):
    """H semantics for instance JSON and exact values blocks, bytes for every other type."""
    if base is None:
        if local is None:
            return "added", [], incoming
        return ("converged", [], None) if local == incoming else ("conflict", [{"reason": "New target is locally occupied"}], None)
    if incoming is None:
        if local is None:
            return "removed-already", [], None
        return ("removed", [], None) if local == base else ("conflict", [{"reason": "Removal overlaps a local edit"}], None)
    if local is None:
        return ("local-deleted", [], None) if incoming == base else ("conflict", [{"reason": "Generated edit overlaps local deletion"}], None)
    if incoming == local:
        return ("unchanged" if base == local else "converged"), [], None
    if incoming == base:
        return "local-preserved", [], None
    if local == base:
        return "generated-only", [], incoming
    mergeable = kind == "instance-data"
    if kind == "project-scss":
        try:
            for value in (base, incoming, local):
                legacy.parse_scss(value)
            mergeable = True
        except (ValueError, UnicodeError):
            pass
    if mergeable:
        status, changes, candidate = legacy.compare(
            "instance.json" if kind == "instance-data" else "values.scss", base, incoming, local
        )
        return ("combined" if candidate is not None else status), changes, candidate
    return "conflict", [{"reason": "Both versions changed the whole file"}], None


def groups_for(old, new, moves=()):
    """Connected components in the undirected union of old/new dependency graphs."""
    graph = {path: set() for path in old.keys() | new.keys()}
    for files in (old, new):
        for path, entry in files.items():
            for dependency in entry["requires"]:
                graph[path].add(dependency)
                graph[dependency].add(path)
    for move in moves:
        graph[move["from"]].add(move["to"])
        graph[move["to"]].add(move["from"])
    result = []
    remaining = set(graph)
    while remaining:
        pending = [min(remaining)]
        members = set()
        while pending:
            path = pending.pop()
            if path not in members:
                members.add(path)
                pending.extend(graph[path] - members)
        remaining -= members
        paths = sorted(members)
        result.append({"id": "group-" + digest(json_bytes(paths)), "paths": paths})
    return result


def identity(record, manifest):
    evidence = {entry["id"]: entry for entry in manifest["evidence"]}
    return {(evidence[origin["snapshot"]]["figma"]["fileKey"], node)
            for origin in record["origins"] for node in origin["nodes"]}


def check_moves(moves, old, new, old_manifest, new_manifest):
    result = []
    used = set()
    for before, after in sorted(moves):
        if (before == after or before in used or after in used or before not in old or before in new
                or after in old or after not in new or old[before]["state"] != "generated"
                or new[after]["state"] != "generated" or old[before]["kind"] != new[after]["kind"]
                or not identity(old[before], old_manifest) & identity(new[after], new_manifest)):
            raise ValueError(f"Invalid or ambiguous explicit move: {before} -> {after}")
        used.update((before, after))
        result.append({"from": before, "to": after, "identity": "explicit-project-mapping"})
    return result


def project_references(local, writes, deletes):
    """Check literal asset references across project data, templates and styles."""
    import posixpath
    inputs = {path for path in inventory(local)
              if path.split("/")[0] in ("pages", "layouts", "components", "data", "assets")
              and path.endswith((".tpl", ".json", ".scss", ".css"))}
    issues = []
    for path in sorted((inputs | writes.keys()) - deletes):
        if not path.endswith((".tpl", ".json", ".scss", ".css")):
            continue
        content = writes.get(path)
        if content is None:
            content = local_bytes(local, path)
        text = content.decode("utf-8")
        refs = set(re.findall(r"""["'](assets/[A-Za-z0-9_./-]+)["']""", text))
        for url in re.findall(r"""url\(\s*["']?([A-Za-z0-9_./-]+)["']?\s*\)""", text):
            relative = url if url.startswith("assets/") else posixpath.normpath(posixpath.join(posixpath.dirname(path), url))
            refs.add(relative)
        for target in sorted(refs):
            if target in deletes or target not in writes and optional_file(local, target) is None:
                issues.append({"file": path, "target": target, "reason": "Missing literal asset dependency"})
    return issues


def metadata_signature(record, evidence):
    """Compare proof content independently of bundle-local evidence IDs and storage paths."""
    def proof(key):
        return {name: value for name, value in evidence[key].items() if name not in ("id", "path")}

    value = {key: item for key, item in record.items() if key not in ("origins", "mappings", "evidence")}
    value["requires"] = sorted(value["requires"])
    for key in ("mappings", "evidence"):
        value[key] = sorted(digest(json_bytes(proof(ref))) for ref in record[key])
    value["origins"] = sorted(
        digest(json_bytes({"proof": proof(origin["snapshot"]), "nodes": sorted(origin["nodes"])}))
        for origin in record["origins"]
    )
    return value


def plan(basis, basis_project, incoming, incoming_project, local, moves=()):
    before = inventory(local)
    bm, old, base = load_state(basis, basis_project)
    nm, new, design = load_state(incoming, incoming_project)
    moves = check_moves(moves, old, new, bm, nm)
    spellings = {}
    for path in sorted(old.keys() | new.keys()):
        if path.casefold() in spellings and spellings[path.casefold()] != path:
            raise ValueError("Case-only path changes require an unambiguous target")
        spellings[path.casefold()] = path
        actual = next((name for name in before if name.casefold() == path.casefold()), None)
        if actual is not None and actual != path:
            raise ValueError(f"Local target has different casing: {actual}, {path}")
    evidence = [{entry["id"]: entry for entry in manifest["evidence"]} for manifest in (bm, nm)]
    report = {
        "format": "shorty-regeneration-review", "version": 1,
        "basisManifestSha256": digest(read_file(basis, "import-manifest.json")),
        "incomingManifestSha256": digest(read_file(incoming, "import-manifest.json")),
        "snapshotChecksumsAreFigmaRevisions": False,
        "localTreeSha256": digest(json_bytes(before)), "files": {}, "groups": [], "moves": moves,
    }
    writes, deletes = {}, set()
    for path in sorted(old.keys() | new.keys()):
        previous, proposed = old.get(path), new.get(path)
        current = optional_file(local, path)
        kind = (proposed or previous)["kind"]
        changes = []
        operation = None
        candidate = None
        old_generated = previous is not None and previous["state"] == "generated"
        new_generated = proposed is not None and proposed["state"] == "generated"
        if previous and proposed and (previous["kind"], previous["state"]) != (proposed["kind"], proposed["state"]):
            status = "blocked"
            changes = [{"reason": "Artifact ownership or kind changed"}]
        elif not old_generated and not new_generated:
            if current is None:
                status, changes = "blocked", [{"reason": "Reused project dependency is missing"}]
            elif proposed and previous and design[path] != base[path] and current != design[path]:
                status, changes = "blocked", [{"reason": "Reused dependency changed and is not installed locally"}]
            else:
                status = "unchanged" if current == (design[path] if path in design else base[path]) else "local-preserved"
        else:
            status, changes, candidate = file_change(kind, base.get(path), design.get(path), current)
            if status == "removed":
                deletes.add(path)
                operation = "delete"
            elif candidate is not None:
                writes[path] = candidate
                operation = "write"
        metadata_changed = previous is None or proposed is None
        if previous and proposed:
            metadata_changed = metadata_signature(previous, evidence[0]) != metadata_signature(proposed, evidence[1])
        report["files"][path] = {
            "kind": kind, "status": status, "operation": operation, "changes": changes,
            "baseSha256": hash_of(base.get(path)), "incomingSha256": hash_of(design.get(path)),
            "localSha256": hash_of(current), "candidateSha256": hash_of(candidate),
            "manifestChanged": metadata_changed,
        }
    graph_issues = []
    for path, record in new.items():
        for dependency in record["requires"]:
            if dependency in deletes or dependency not in writes and optional_file(local, dependency) is None:
                graph_issues.append({"file": path, "target": dependency, "reason": "Dependency missing from resulting project"})
    graph_issues += project_references(local, writes, deletes)
    for group in groups_for(old, new, moves):
        paths = group["paths"]
        members = {path: report["files"][path] for path in paths}
        active = any(item["manifestChanged"] or item["operation"] for item in members.values())
        issues = [item for item in graph_issues if item["file"] in members or item["target"] in members]
        statuses = {item["status"] for item in members.values()}
        group.update(status="blocked" if statuses & BLOCKED or issues else "candidate" if active else "unchanged",
                     changes=[path for path in paths if members[path]["manifestChanged"] or members[path]["operation"]],
                     issues=issues)
        if active or statuses & BLOCKED or issues:
            report["groups"].append(group)
    report["unmanagedReferenceIssues"] = [issue for issue in graph_issues
                                          if issue["file"] not in report["files"] and issue["target"] not in report["files"]]
    if inventory(local) != before:
        raise ValueError("Local project changed during review")
    return report, writes, sorted(deletes)


def fresh_directory(output, protected):
    destination = Path(output).parent.resolve(strict=True) / Path(output).name
    if any(destination == root or root in destination.parents
           for root in (Path(path).resolve() for path in protected)):
        raise ValueError("Destination must be outside all inputs")
    destination.mkdir(mode=0o700)
    return destination


def review(basis, basis_project, incoming, incoming_project, local, output, moves=()):
    report, writes, _ = plan(basis, basis_project, incoming, incoming_project, local, moves)
    destination = fresh_directory(output, (basis, basis_project, incoming, incoming_project, local))
    for path, content in writes.items():
        target = destination / "candidate" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(content)
    with (destination / "report.json").open("xb") as stream:
        stream.write(json_bytes(report))
    return report


def shared_arguments(parser):
    for name in ("basis", "basis-project", "incoming", "incoming-project", "local"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--move", action="append", default=[], metavar="OLD=NEW")


def read_moves(values):
    pairs = []
    for value in values:
        if value.count("=") != 1:
            raise ValueError("Moves require OLD=NEW")
        pairs.append(tuple(value.split("=")))
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    shared_arguments(parser)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = review(args.basis, args.basis_project, args.incoming, args.incoming_project, args.local,
                        args.output, read_moves(args.move))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(digest(json_bytes(report)))
    for group in report["groups"]:
        print(group["id"], group["status"], len(group["paths"]))
    if any(group["status"] == "blocked" for group in report["groups"]) or report["unmanagedReferenceIssues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
