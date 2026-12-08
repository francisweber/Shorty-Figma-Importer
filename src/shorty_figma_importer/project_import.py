"""Project defaults and isolated preview orchestration of existing importer operations."""
from html import escape
from pathlib import Path
import shutil
import stat

from .approve import validate_project
from .composition import render
from .output_contract import digest, json_bytes, parse_json, parts, read_bundle, read_file, stage_bundle
from .regenerate import inventory, local_bytes


def render_composition(config, name, project):
    if name not in config.data["compositions"]:
        raise ValueError("Composition is not explicitly selected by the project configuration")
    if config.data["mapping"]["adapter"] == "model-v1":
        model = parse_json(read_file(project, config.data["compositions"][name]["model"]))
    elif name == "coffee":
        from .adapters.coffee_adapter import model as prepare_model
        model = prepare_model(project, config.mapping_root)
    else:
        from .adapters.agency_adapter import model as prepare_model
        model = prepare_model(project, name, config.mapping_root)
    materialization = None
    if "materialization" in config.data["compositions"][name]:
        from .materialize import materialize
        model, materialization = materialize(model, project, config.data["compositions"][name]["materialization"])
    if "frontend" in config.data["compositions"][name]:
        from .frontend_contract import apply_contract
        model = apply_contract(model, project, config.data["compositions"][name]["frontend"])
    if config.preflight is not None:
        from .preflight import bind_preflight
        model = bind_preflight(model, project, config.preflight['path'], config.data, name)
    rendered = render(model, project)
    if materialization is not None:
        rendered[2]["materialization"] = materialization
    return model, rendered


def check_profile(data):
    profile = data.get("import")
    if profile is None:
        return
    names = profile.get("compositions")
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError("import.compositions must select unique configured compositions")
    if any(name not in data["compositions"] for name in names):
        raise ValueError("import.compositions contains an unknown composition")
    output = profile.get("outputDirectory")
    if not isinstance(output, str):
        raise ValueError("import.outputDirectory must define the reserved preview directory")
    if parts(output)[0] in (".git", "components", "pages", "layouts", "data", "assets", "schemas", "node_modules", "dist"):
        raise ValueError("Preview output cannot replace a managed Shorty source directory")
    inputs = ["shorty.figma.json", "shorty.config.json", data["mapping"]["directory"] + "/provider-bindings.json"]
    workflow=data.get('importWorkflow',{})
    if isinstance(workflow,dict):
        inputs.extend(workflow[k] for k in ('capture','contracts','decisions') if k in workflow)
        inputs.extend(workflow.get('supplements',[]))
    if "sectionPreflight" in data:
        inputs.append(data["sectionPreflight"])
    for entry in data["compositions"].values():
        inputs.append(entry["model"])
        if "materialization" in entry:
            inputs.append(entry["materialization"])
    for name, path in profile.get("baselines", {}).items():
        if name not in data["compositions"]:
            raise ValueError("Baseline references an unknown composition")
        parts(path)
        inputs.append(path + "/import-manifest.json")
    if any(path == output or path.startswith(output + "/") for path in inputs):
        raise ValueError("Import output directory overlaps project inputs")
    runtime = profile.get("preview", {})
    if runtime.get("runtime") != "native" or not runtime.get("node") or not runtime.get("dependencies"):
        raise ValueError("Preview requires explicitly configured native node and dependencies")


def source_inventory(root, excluded):
    """Same source/link policy as X, excluding the explicitly reserved preview subtree."""
    result, pending = {}, [root]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            relative = path.relative_to(root)
            if (relative.parts[0] in (".git", "dist", "__pycache__") or path.name == "__pycache__"
                    or relative == excluded):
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


def output_root(config):
    relative = config.data["import"]["outputDirectory"]
    # This is the only intentionally writable subtree inside the customer project.
    directory = config.root
    for part in parts(relative):
        directory = directory / part
        if directory.is_symlink():
            raise ValueError("Symlink in configured preview output path")
        if not directory.exists():
            directory.mkdir()
        if not directory.is_dir():
            raise ValueError("Preview output is not a directory")
    return directory


def reserve_run(config, output):
    if output is not None:
        output = Path(output)
        parent = output.parent.resolve(strict=True)
        destination = parent / output.name
        if destination.is_relative_to(config.root):
            raise ValueError("Explicit output must be outside the project; use its configured preview directory inside")
        destination.mkdir(mode=0o700)
        return destination
    directory = output_root(config)
    for number in range(1, 1000000):
        destination = directory / f"run-{number:03d}"
        try:
            destination.mkdir(mode=0o700)
            return destination
        except FileExistsError:
            continue
    raise ValueError("Preview run directory limit reached")


def write_new(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(content)


def preview_index(models, project):
    lines = ['<!doctype html>', '<html lang="de"><meta charset="utf-8">',
             '<title>Shorty Figma – Importvorschau</title>', '<h1>Unterstützte Figma-Kompositionen</h1>',
             '<p>Isolierte Vorschau, keine Freigabe. Desktop-Referenz: 1728 px. Weitere Viewports sind nicht belegt.</p>', '<ul>']
    for name, model, report in models:
        page = model["page"]["id"]
        if not (project / "dist" / (page + ".html")).is_file():
            raise ValueError(f"Built preview page is missing: {page}.html")
        lines.append(f'<li><a href="{escape(page)}.html">{escape(name)}: {escape(page)}</a>')
        if report["unsupported"]:
            lines.append('<p>Unvollständige Vorschau – offene oder ausgeschlossene Bereiche:</p><ul>')
            for item in report["unsupported"]:
                lines.append('<li>' + escape(item["node"] + ': ' + item["reason"]) + '</li>')
            lines.append('</ul>')
        lines.append('</li>')
    return ("\n".join([*lines, '</ul></html>', ''])).encode()


def import_project(config, composition=None, output=None, validate=validate_project):
    check_profile(config.data)
    profile = config.data.get("import")
    if profile is None:
        raise ValueError("Parameterloser Import benötigt import.compositions und import.outputDirectory in shorty.figma.json")
    names = [composition] if composition else profile["compositions"]
    if any(name not in config.data["compositions"] for name in names):
        raise ValueError("Composition is not explicitly selected by the project configuration")
    excluded = Path(profile["outputDirectory"])
    original = source_inventory(config.root, excluded)
    # Check every selected capture and baseline before reserving an output directory.
    for name in names:
        model, _ = render_composition(config, name, config.root)
        inputs = [entry["path"] for entry in model["evidence"]] + [entry["source"] for entry in model["resources"]]
        if any(path == str(excluded) or path.startswith(str(excluded) + "/") for path in inputs):
            raise ValueError("Preview output overlaps captured input or resource")
        baseline = profile.get("baselines", {}).get(name)
        if baseline:
            read_bundle(config.root / baseline, config.root)
    destination = reserve_run(config, output)
    project = destination / "project"
    def ignore(directory, entries):
        relative = Path(directory).relative_to(config.root)
        return [entry for entry in entries if entry == "__pycache__" or
                (relative == Path('.') and entry in (".git", "dist")) or relative / entry == excluded]
    shutil.copytree(config.root, project, symlinks=True, ignore=ignore)
    if inventory(project) != original or source_inventory(config.root, excluded) != original:
        raise ValueError("Project inputs changed while creating the preview copy")
    runtime = profile["preview"]
    vendor = project / "node_modules/shorty-cli/vendor"
    if not vendor.exists() and runtime.get("vendorDirectory"):
        source = Path(runtime["vendorDirectory"])
        if not (source / "composer/installed.json").is_file():
            raise ValueError("Configured native Twig vendor directory is incomplete")
        shutil.copytree(source, vendor, symlinks=True)
    (destination / "bundles").mkdir()
    payloads, models = {}, []
    for name in names:
        model, (manifest, payload, report) = render_composition(config, name, project)
        stage_bundle(destination / "bundles" / name, project, manifest, payload)
        for path, content in payload.items():
            if path in payloads and payloads[path] != content:
                raise ValueError(f"Selected compositions disagree on preview file: {path}")
            payloads[path] = content
        models.append((name, model, report))
    # Replacements happen only in this newly created, explicitly disposable preview copy.
    for path, content in payloads.items():
        target = project / path
        if target.exists():
            if target.is_symlink() or not target.is_file():
                raise ValueError(f"Unsafe preview target: {path}")
            target.unlink()
        write_new(project, path, content)
    validation = validate(project, "native", Path(runtime["node"]), Path(runtime["dependencies"]), 60)
    write_new(destination, "validation.json", json_bytes(validation))
    if not validation["passed"]:
        raise ValueError(f"Validierung oder Build fehlgeschlagen; siehe {destination / 'validation.log'}. Keine Freigabe.")
    index = project / "dist/index.html"
    if index.exists():
        raise ValueError("Preview landing page would replace an existing index.html")
    write_new(project, "dist/index.html", preview_index(models, project))
    if source_inventory(config.root, excluded) != original:
        raise ValueError("Customer source files changed during preview generation")
    report = {"status": "validated-preview-only", "approval": False,
              "compositions": names, "sourceTreeSha256": digest(json_bytes(original)),
              "bundles": {name: {"manifest": "bundles/" + name + "/import-manifest.json",
                                  "coverage": model["page"]["coverage"], "unsupported": result["unsupported"],
                                  **({"materialization":result["materialization"]} if "materialization" in result else {})}
                          for name, model, result in models},
              "preview": "project/dist/index.html", "validation": "validation.json"}
    write_new(destination, "import-report.json", json_bytes(report))
    return destination
