# Shorty Figma Importer

An agent-assisted, component-first Figma-to-Shorty toolchain. It validates local
captures and explicit project mappings, renders Twig/SCSS/JSON bundles, resolves
assets, tracks provenance, and supports isolated regeneration and review.
It is **not** an autonomous Figma-URL-to-website service. A developer or agent
must capture the design and prepare meaningful component/layout mappings.

## Requirements and installation

Python 3.9+ and pip. There are no Python runtime dependencies. Setuptools is
needed to build/install the package; no Figma account or Core access is needed
for the synthetic example. Clone the public source and install it in a virtual environment:

```sh
git clone https://github.com/francisweber/shorty-figma-importer-public.git
cd shorty-figma-importer-public
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
shorty-figma --version
```

A normal package installation may download build tooling. No API credentials
are embedded. The executable bin/shorty-figma also works from a source checkout.

## Reproducible offline import example

The committed example is original synthetic data, **not an export from Figma**.
No external images, logos or fonts are needed. From the repository root:

```sh
cd examples/synthetic
RUN_PARENT=$(mktemp -d)
shorty-figma import --composition demo --output "$RUN_PARENT/bundle"
shorty-figma verify --bundle "$RUN_PARENT/bundle"
```

Inspect `$RUN_PARENT/bundle/payload/pages/demo/demo.tpl`, component source,
instance JSON and SCSS, plus import-manifest.json. The destination must be new;
existing destinations are not overwritten. This produces a **source bundle**,
not built HTML. `python tools/create_demo.py` deterministically recreates only
the owned example inputs; do not run it over customized project data.

## HTML preview with Shorty Core

Shorty Core is a separate installation. For validation, SCSS compilation and
HTML builds, follow the
[Core Quick Start](https://github.com/francisweber/Shorty-2.0-public#quick-start-shorty-200)
and set `SHORTY_CORE_COMMIT` to `cd7af283b73963103128e2fa0f9c80b6de30b0c1`. This is the intended
Core pin for this importer release. The Git install commands become available
once the respective candidates are pushed to their public repositories.

The importer generates a source bundle. To build the synthetic example, use a
disposable initialized Core project, add the verified bundle's `payload/`
contents, including its example base layout, and run `shorty validate` and
`shorty build` through the installed Core. The native preview workflow has
separate Node/AJV/Sass and PHP/Twig prerequisites.

## Tests

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```

Tests use only synthetic inputs and Python's standard library. See
[scope and rights](docs/RIGHTS.md) and [production workflow](docs/WORKFLOW.md).
Legacy project adapters remain in the unchanged software for compatibility, but
the proprietary/unverified captures they expect are deliberately not distributed.
This public test set is not the private project's 604-test fixture suite.

## License

Own software, new documentation and synthetic examples: MIT (LICENSE).
No captured designs, third-party media, fonts, internal audits, private project
files or prior Git history are included. Users must obtain rights for their own
inputs.

CLI diagnostics currently include German messages. This candidate keeps the existing runtime behavior rather than adding a translation layer.
