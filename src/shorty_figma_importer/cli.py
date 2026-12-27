"""Expose existing importer operations; all imports still create new isolated bundles."""
import argparse
from pathlib import Path
import sys
from . import __version__
from .project_import import preview_path
from .config import git_revision, load_project
from .output_contract import read_bundle, stage_bundle


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--version"]:
        print(f"shorty-figma {__version__} ({git_revision() or 'revision unavailable'})")
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("import", "verify", "regenerate", "approve", "preflight", "prepare-mappings", "workflow"))
    args, rest = parser.parse_known_args(argv)
    try:
        if args.command == 'workflow':
            command = argparse.ArgumentParser(prog='shorty-figma workflow')
            command.add_argument('--capture')
            command.add_argument('--contracts')
            command.add_argument('--supplement', action='append', default=None)
            command.add_argument('--output', type=Path, required=True)
            command.add_argument('--auto-confirm', action='store_true')
            command.add_argument('--decisions')
            options = command.parse_args(rest)
            from .import_workflow import run_workflow
            destination, result = run_workflow(Path.cwd(), options.output, capture=options.capture,
                contracts=options.contracts, supplements=options.supplement,
                auto_confirm=options.auto_confirm, decisions=options.decisions)
            print((destination/'workflow-summary.txt').read_text(), end='')
            print(f"Bericht: {destination / 'workflow-report.json'}")
            if result['status'] in ('blocked','open-decisions'): raise SystemExit(2)
            return
        if args.command == 'prepare-mappings':
            command = argparse.ArgumentParser(prog='shorty-figma prepare-mappings')
            command.add_argument('--capture', required=True)
            command.add_argument('--contracts', required=True)
            command.add_argument('--supplement', action='append', default=[])
            command.add_argument('--output', type=Path, required=True)
            command.add_argument('--with-confirmed', action='store_true')
            options = command.parse_args(rest)
            from .mapping_preparation import run_mapping_preparation
            destination, result = run_mapping_preparation(Path.cwd(), options.capture, options.contracts, options.output, with_confirmed=options.with_confirmed, supplements=options.supplement)
            print(f"Mapping proposals: {destination / 'mapping-proposals.json'}")
            if result.get('preflight',{}).get('status')=='failed': raise SystemExit(2)
            return
        if args.command == 'preflight' and '--sections' in rest:
            command = argparse.ArgumentParser(prog='shorty-figma preflight --sections')
            command.add_argument('--sections', action='store_true')
            command.add_argument('--output', type=Path, required=True)
            options = command.parse_args(rest)
            from .section_preflight import run_section_preflight
            destination, result = run_section_preflight(Path.cwd(), options.output)
            print((destination/'preflight-summary.txt').read_text(), end='')
            print(f"Bericht: {destination / 'preflight-report.json'}")
            if result['status'] == 'failed':
                raise SystemExit(2)
            return
        config = load_project(Path.cwd())
        if args.command in ("regenerate", "approve"):
            from . import regenerate, approve
            # Preserve the established command arguments and explicit approval semantics.
            saved = sys.argv
            try:
                sys.argv = ["shorty-figma " + args.command, *rest]
                (regenerate.main if args.command == "regenerate" else approve.main)()
            finally:
                sys.argv = saved
            return
        command = argparse.ArgumentParser(prog="shorty-figma " + args.command)
        if args.command == "verify":
            command.add_argument("--bundle", type=Path, required=True)
            options = command.parse_args(rest)
            manifest, payload = read_bundle(options.bundle, config.root)
            print(f"Verified {len(payload)} generated files, manifest version {manifest['version']}")
            return
        command.add_argument("--composition")
        command.add_argument("--output", type=Path)
        options = command.parse_args(rest)
        if args.command == 'preflight':
            from .responsive_preflight import run_preflight
            destination=run_preflight(config,options.composition,options.output)
            print((destination/'preflight-summary.txt').read_text(),end='')
            print(f"Bericht: {destination / 'preflight-report.json'}")
            print(f"Vorschau: {preview_path(destination)}")
            return
        from .project_import import import_project, render_composition
        if "import" in config.data:
            destination = import_project(config, options.composition, options.output)
            print(f"Vorschau: {preview_path(destination)}")
            print(f"Bericht: {destination / 'import-report.json'}")
            return
        if not options.composition or not options.output:
            raise ValueError("Für parameterlosen Import fehlen import.compositions und import.outputDirectory in shorty.figma.json; alternativ --composition und --output angeben")
        _, (manifest, payload, report) = render_composition(config, options.composition, config.root)
        stage_bundle(options.output, config.root, manifest, payload,
                     protected=[config.root / config.mapping_root])
        print(f"{len(payload)} generated files; order: {', '.join(report['instanceOrder'])}")
    except FileNotFoundError as error:
        parser.error(f"Konfiguration oder Eingabedatei fehlt: {error.filename or error}. Im Shorty-Projekt mit shorty.figma.json arbeiten.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
