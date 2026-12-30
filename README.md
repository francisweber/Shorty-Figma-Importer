# Shorty Figma Importer

**From Figma designs to responsive websites.**

![Shorty Figma Importer takes the nordost design from Figma to editable sources for a responsive Shorty Core website.](docs/assets/shorty-figma-overview.svg)

## Overview

Shorty Figma Importer 0.2.0 turns prepared Figma captures and reviewed mappings into reusable Shorty components and page compositions. A developer works with an AI agent to interpret the design and decide how it maps to the project. The importer generates editable source files, and [Shorty Core](https://github.com/francisweber/Shorty-Core) validates and builds the website.

## Key Features

- Generate Twig templates, SCSS, component metadata, and instance data from explicit mappings.
- Resolve declared assets and record their provenance in a verifiable bundle.
- Generate into a separate directory for review and regenerate selected sources before approving an update.
- Read Core build results, inspect production pages over loopback HTTP and flag screenshots that need human review.

## Workflow

![A developer and AI agent prepare the Figma capture and mappings. The Importer generates and verifies a source bundle, the developer reviews and integrates it, and Shorty Core validates the project and builds HTML.](docs/assets/shorty-figma-workflow.svg)

The developer decides which components, variants, and assets represent the design and reviews the rendered result. The importer starts from prepared local files. A Figma URL alone is insufficient. See the [production steps and binding limits](docs/WORKFLOW.md).

## Quick Start

You need Git, Python 3.9 or later, and pip. The bundled synthetic example generates a source bundle without a Figma account or a Shorty Core installation.

Start at the root of a **0.2.0 source checkout** of [Shorty Figma Importer](https://github.com/francisweber/Shorty-Figma-Importer). Check the version before continuing. A previous release or an older main branch will install its own version. No Node.js, Docker or browser is needed for these steps.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
shorty-figma --version

cd examples/synthetic
DEMO="$PWD"
RUN_PARENT="$(mktemp -d)"
shorty-figma import --composition demo --output "$RUN_PARENT/bundle"
shorty-figma verify --bundle "$RUN_PARENT/bundle"
printf '%s\n' "$RUN_PARENT/bundle"
```

Open `payload/pages/demo/demo.tpl` inside the bundle to see the generated page template. The bundle also includes component source, example data, and an `import-manifest.json`.

To render the example as HTML, follow [Build the synthetic example with Shorty Core](docs/WORKFLOW.md#build-the-synthetic-example-with-shorty-core). Use the public Shorty Core 2.2.0 installation commit `cf8ce51e8b3c9bf7b135e9b4502effd531ccb7e5`.

HTML builds require Node.js 24+, npm 10.2.0+ and Docker. HTTP browser checks also require local Chrome and permission to bind a temporary loopback port. Keep the review directory private. Only Core's production directory is deployable.

Existing 0.1.2 projects keep their version lock. Follow the [manual upgrade](docs/WORKFLOW.md#upgrade-from-012) in a disposable copy.

## Documentation

- [Production workflow and HTML build guide](docs/WORKFLOW.md)
- [Rights and distribution](docs/RIGHTS.md)
- [Release checks and historical review](docs/RELEASE_REVIEW.md)

## Related Projects

- [Shorty Core](https://github.com/francisweber/Shorty-Core) provides the CLI, Docker runtime, component contracts, and static build for Shorty projects.

## License

Shorty Figma Importer is licensed under the [MIT License](LICENSE). Use designs and assets you have permission to reproduce.
