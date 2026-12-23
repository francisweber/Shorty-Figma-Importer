# Shorty Figma Importer

## Overview

Shorty Figma Importer 0.1.2 turns prepared Figma captures and reviewed mappings into reusable Shorty components and page compositions. A developer works with an AI agent to interpret the design and decide how it maps to the project. The importer generates editable source files, and [Shorty Core](https://github.com/francisweber/Shorty-Core) validates and builds the website.

## Key Features

- Generate Twig templates, SCSS, component metadata, and instance data from explicit mappings.
- Resolve declared assets and record their provenance in a verifiable bundle.
- Generate into a separate directory for review and regenerate selected sources before approving an update.

## Workflow

![A developer and AI agent prepare the Figma capture and mappings. The Importer generates and verifies a source bundle, the developer reviews and integrates it, and Shorty Core validates the project and builds HTML.](docs/assets/shorty-figma-workflow.svg)

The developer decides which components, variants, and assets represent the design and reviews the rendered result. The importer starts from prepared local files. A Figma URL alone is insufficient. See the [production steps and binding limits](docs/WORKFLOW.md).

## Quick Start

You need Git, Python 3.9 or later, and pip. The bundled synthetic example generates a source bundle without a Figma account or a Shorty Core installation.

```sh
git clone https://github.com/francisweber/Shorty-Figma-Importer.git
cd Shorty-Figma-Importer
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .

cd examples/synthetic
RUN_PARENT="$(mktemp -d)"
shorty-figma import --composition demo --output "$RUN_PARENT/bundle"
shorty-figma verify --bundle "$RUN_PARENT/bundle"
printf '%s\n' "$RUN_PARENT/bundle"
```

Open `payload/pages/demo/demo.tpl` inside the bundle to see the generated page template. The bundle also includes component source, example data, and an `import-manifest.json`.

To render the example as HTML, follow [Build the synthetic example with Shorty Core](docs/WORKFLOW.md#build-the-synthetic-example-with-shorty-core). Use the public Shorty Core 2.1.0 installation commit `a3749d58821ec74871874a7ce1436e56e9e65e0e`.

For projects pinned to 0.1.1, keep the matching importer until you have reviewed the upgrade in a copy. Explicitly update the importer version and any Git revision pin there. Compare regenerated bundles and outstanding decisions before integration. No data contract versions change.

## Documentation

- [Production workflow and HTML build guide](docs/WORKFLOW.md)
- [Rights and distribution](docs/RIGHTS.md)
- [Historical 0.1.1 review and test instructions](docs/RELEASE_REVIEW.md)

## Related Projects

- [Shorty Core](https://github.com/francisweber/Shorty-Core) provides the CLI, Docker runtime, component contracts, and static build for Shorty projects.

## License

Shorty Figma Importer is licensed under the [MIT License](LICENSE). Use designs and assets you have permission to reproduce.
