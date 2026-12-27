"""Explicit group approval into a new project copy with a proposed Phase-W baseline."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import signal
import subprocess

from .build_result import LEGACY, legacy_data, output_dir, parse_build, project_ignore
from .regenerate import (
    fresh_directory, inventory, load_state, plan, project_references,
    read_moves, shared_arguments,
)
from .output_contract import (
    digest, file_set, json_bytes, parse_json, read_file, stage_bundle,
)


def checked_review(basis, basis_project, incoming, incoming_project, local, directory, report_sha256, moves):
    report_bytes = read_file(directory, "report.json")
    if digest(report_bytes) != report_sha256:
        raise ValueError("Reviewed report SHA-256 mismatch")
    report, writes, deletes = plan(basis, basis_project, incoming, incoming_project, local, moves)
    if report_bytes != json_bytes(report):
        raise ValueError("Stale review: inputs, graph or local files changed")
    expected = {"report.json"} | {"candidate/" + path for path in writes}
    if file_set(Path(directory)) != expected:
        raise ValueError("Unexpected or missing candidate file")
    for path, content in writes.items():
        if read_file(directory, "candidate/" + path) != content:
            raise ValueError(f"Candidate SHA-256 mismatch: {path}")
    return report, writes, deletes


def validate_project(project, runtime, node, dependencies, timeout):
    if runtime == "native":
        if node is None or dependencies is None:
            raise ValueError("Native validation requires explicit node and dependency paths")
        version = subprocess.check_output([str(node), "--version"], text=True).strip()
        if int(version.lstrip("v").split(".")[0]) < 24:
            raise ValueError("Shorty requires Node >=24")
        command = [str(node), str(project / "node_modules/shorty-cli/bin/shorty-container.js")]
        env = {**os.environ, "NODE_PATH": str(dependencies)}
        metadata = {"runtime": "native", "node": version, "nodeBinary": str(node),
                    "nodeDependencies": str(dependencies),
                    "php": subprocess.check_output([env.get("PHP_BINARY", "php"), "-r", "echo PHP_VERSION;"],
                                                   text=True).strip()}
    elif runtime == "docker":
        command = [str(project / "node_modules/.bin/shorty")]
        # Browser checks run on the host, like the Docker CLI launcher.
        node = node or "node"
        env = os.environ.copy()
        metadata = {"runtime": "docker"}
    else:
        raise ValueError(f"Unsupported runtime: {runtime}")
    package = parse_json(read_file(project, "package.json"))
    metadata["shortyCommit"] = package["shorty"]["commit"]
    if runtime == "native":
        metadata["libraries"] = {
            name: parse_json(read_file(dependencies, name + "/package.json"))["version"]
            for name in ("ajv", "sass")
        }
        # Match Core's Twig autoloader: runtime installation first, legacy fallback.
        installed_path = "node_modules/shorty-cli/docker/runtime/vendor/composer/installed.json"
        try:
            installed_bytes = read_file(project, installed_path)
        except FileNotFoundError:
            installed_bytes = read_file(project, "node_modules/shorty-cli/vendor/composer/installed.json")
        installed = parse_json(installed_bytes)
        metadata["twig"] = next(entry["version"] for entry in installed["packages"] if entry["name"] == "twig/twig")
    components = sorted(path.name for path in (project / "components").iterdir() if path.is_dir())
    output_dir(project)
    legacy = metadata["shortyCommit"] in LEGACY
    build = ("build",) if legacy else ("build", "--format", "json")
    commands = [("component:validate", name) for name in components] + [("validate",), build]
    metadata["steps"] = []
    with (project.parent / "validation.log").open("x") as stream:
        for arguments in commands:
            stream.write("\n$ shorty " + " ".join(arguments) + "\n")
            stream.flush()
            capture = arguments == build and not legacy
            with subprocess.Popen([*command, *arguments], cwd=project, env=env,
                                  stdout=subprocess.PIPE if capture else stream,
                                  stderr=stream, start_new_session=True) as process:
                try:
                    raw, _ = process.communicate(timeout=timeout)
                    result = process.returncode
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                    result = "timeout"
            metadata["steps"].append({"command": list(arguments), "result": result})
            if arguments == build and result != "timeout":
                try:
                    if capture:
                        stream.write(raw.decode(errors="replace") + "\n")
                        data = parse_build(project, raw, result, metadata)
                    elif result == 0:
                        data = legacy_data(project)
                        metadata["build"] = {"legacy": True, "data": data}
                except (ValueError, OSError) as exc:
                    metadata.update(passed=False, error=str(exc))
                    if legacy:
                        metadata.update(routing="not-verified", build={"legacy": True, "data": None})
                    return metadata
            if result != 0:
                metadata["passed"] = False
                return metadata
    from .frontend import review_project
    frontend = review_project(project, node, timeout, production=data)
    if frontend is not None:
        metadata["frontend"] = frontend
        metadata["passed"] = frontend["passed"]
    else:
        metadata["passed"] = True
    return metadata


def baseline_proposal(destination, states, chosen):
    """Preserve generated truth separately from retained developer bytes."""
    input_root = destination / "proposed-baseline/inputs"
    input_root.mkdir(parents=True)
    files, evidence, payload = [], {}, {}
    for path, (side, record) in sorted(chosen.items()):
        manifest, _, content, project, bundle = states[side]
        translated = deepcopy(record)
        dependencies = [*record["mappings"], *record["evidence"],
                        *(origin["snapshot"] for origin in record["origins"])]
        source_evidence = {entry["id"]: entry for entry in manifest["evidence"]}
        for key in dependencies:
            item = deepcopy(source_evidence[key])
            item["id"] = side + ":" + key
            original_path = item["path"]
            item["path"] = "evidence/" + side + "/" + original_path
            evidence[item["id"]] = item
            target = input_root / item["path"]
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(read_file(project, original_path))
        translated["mappings"] = [side + ":" + key for key in record["mappings"]]
        translated["evidence"] = [side + ":" + key for key in record["evidence"]]
        translated["origins"] = [{**origin, "snapshot": side + ":" + origin["snapshot"]}
                                 for origin in record["origins"]]
        files.append(translated)
        if record["state"] == "generated":
            payload[path] = content[path]
        else:
            target = input_root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(content[path])
    # Keep both reviewed manifest bytes as provenance evidence.
    for side, (_, _, _, _, bundle) in states.items():
        raw = read_file(bundle, "import-manifest.json")
        relative = f"evidence/{side}/reviewed-manifest.json"
        target = input_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(raw)
        evidence[side + ":reviewed-manifest"] = {
            "id": side + ":reviewed-manifest", "kind": "legacy-manifest", "path": relative, "sha256": digest(raw),
        }
    proposal = {"format": "figma-to-shorty-output", "version": 1,
                "producer": {"generator": "reviewed-generated-baseline", "adapter": "phase-x-v1"},
                "legacyManifest": None, "evidence": [evidence[key] for key in sorted(evidence)],
                "files": files}
    stage_bundle(destination / "proposed-baseline/bundle", input_root, proposal, payload,
                 protected=[state[4] for state in states.values()])
    return proposal


def approve(basis, basis_project, incoming, incoming_project, local, directory, report_sha256,
            selected, output, moves=(), runtime="docker", node=None, dependencies=None,
            timeout=30, validate=validate_project):
    if not selected or len(set(selected)) != len(selected):
        raise ValueError("Select unique explicit group IDs")
    report, writes, deletes = checked_review(
        basis, basis_project, incoming, incoming_project, local, directory, report_sha256, moves
    )
    groups = {group["id"]: group for group in report["groups"]}
    if any(group not in groups or groups[group]["status"] != "candidate" for group in selected):
        raise ValueError("Selection includes an unknown, unchanged or blocked group")
    if report["unmanagedReferenceIssues"]:
        raise ValueError("Unmanaged references require review")
    selected_paths = set().union(*(groups[group]["paths"] for group in selected))
    bm, old, base = load_state(basis, basis_project)
    nm, new, generated = load_state(incoming, incoming_project)
    chosen = {path: ("incoming", new[path]) if path in selected_paths else ("basis", old[path])
              for path in old.keys() | new.keys()
              if path in (new if path in selected_paths else old)}
    # Dependency closure follows the union graph, so no selected dependency can leave a dangling edge.
    for path, (_, record) in chosen.items():
        if any(dependency not in chosen for dependency in record["requires"]):
            raise ValueError(f"Selection leaves a dangling dependency: {path}")

    destination = fresh_directory(output, (basis, basis_project, incoming, incoming_project, local, directory))
    original = inventory(local)
    project = destination / "project"
    shutil.copytree(local, project, symlinks=True, ignore=project_ignore(local))
    if inventory(project) != original:
        raise ValueError("Project changed while making the isolated copy")
    checked_review(basis, basis_project, incoming, incoming_project, project, directory, report_sha256, moves)

    approved_writes = {path: content for path, content in writes.items() if path in selected_paths}
    approved_deletes = set(deletes) & selected_paths
    for path in sorted(approved_deletes | approved_writes.keys()):
        file = project / path
        expected = report["files"][path]["localSha256"]
        if expected is not None:
            if digest(read_file(project, path)) != expected:
                raise ValueError(f"Local file changed before isolated replacement: {path}")
            file.unlink()
        elif file.exists() or file.is_symlink():
            raise ValueError(f"New target became occupied: {path}")
    for path, content in approved_writes.items():
        target = project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(content)

    expected_tree = deepcopy(original)
    for path in approved_deletes:
        expected_tree.pop(path)
    for path, content in approved_writes.items():
        expected_tree[path] = {"sha256": digest(content)}
    if inventory(project) != expected_tree:
        raise ValueError("Unselected or manual files changed")
    issues = project_references(project, {}, set())
    for path, (_, record) in chosen.items():
        for dependency in record["requires"]:
            try:
                read_file(project, dependency)
            except FileNotFoundError:
                issues.append({"file": path, "target": dependency})
    validation = {"passed": False}
    try:
        if issues:
            raise ValueError("Missing resulting project dependencies: " + str(issues))
        validation = validate(project, runtime, node, dependencies, timeout)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as error:
        validation = {"passed": False, "runtime": runtime, "error": str(error)}
    with (destination / "validation.json").open("xb") as stream:
        stream.write(json_bytes(validation))
    if not validation["passed"]:
        raise ValueError("Validation or build failed; no baseline proposal created. " + validation.get("error", ""))
    if "frontend" in validation:
        pages = validation["frontend"].get("pages", [])
        if not pages or not all(page.get("baselineEligible") is True for page in pages):
            raise ValueError("Manual visual review required; no baseline proposal created. See validation.json")
    checked_review(basis, basis_project, incoming, incoming_project, local, directory, report_sha256, moves)
    if inventory(local) != original or inventory(project) != expected_tree:
        raise ValueError("Inputs or validated project source changed during approval")

    states = {"basis": (bm, old, base, basis_project, basis),
              "incoming": (nm, new, generated, incoming_project, incoming)}
    baseline_proposal(destination, states, chosen)
    try:
        checked_review(basis, basis_project, incoming, incoming_project, local, directory, report_sha256, moves)
        if inventory(project) != expected_tree:
            raise ValueError("Validated project changed while creating the proposal")
    except (OSError, ValueError):
        shutil.rmtree(destination / "proposed-baseline")
        raise
    result = {"status": "validated-isolated-proposal", "reportSha256": report_sha256,
              "selectedGroups": sorted(selected),
              "writes": {path: digest(content) for path, content in sorted(approved_writes.items())},
              "deletes": sorted(approved_deletes), "localTreeSha256": report["localTreeSha256"],
              "validatedTreeSha256": digest(json_bytes(expected_tree)), "validation": validation,
              "localDeviations": {
                  path: report["files"][path] for path in sorted(selected_paths)
                  if report["files"][path]["localSha256"] != report["files"][path]["baseSha256"]
              },
              "baselineSemantics": "generated truth; retained developer changes remain local deviations"}
    with (destination / "approval.json").open("xb") as stream:
        stream.write(json_bytes(result))
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    shared_arguments(parser)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--approve-sha256", required=True)
    parser.add_argument("--select-group", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime", choices=("docker", "native"), default="docker")
    parser.add_argument("--node", type=Path)
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()
    if args.timeout < 1 or (args.runtime == "native") != bool(args.node and args.dependencies):
        parser.error("Use explicit node/dependency paths for native validation and a positive timeout")
    try:
        result = approve(args.basis, args.basis_project, args.incoming, args.incoming_project, args.local,
                         args.review, args.approve_sha256, args.select_group, args.output,
                         read_moves(args.move), args.runtime, args.node, args.dependencies, args.timeout)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(result["status"])


if __name__ == "__main__":
    main()
