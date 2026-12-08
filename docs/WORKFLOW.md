# Agent-assisted production workflow

1. Inventory source pages, responsive views, reusable components, original media,
   fonts and rights. Distinguish observed facts from proposed project decisions.
2. Establish project tokens, typography, flexible layout and breakpoints.
3. Build reusable UI/content/section components using explicit schemas and data;
   use the real component helper for children. Keep layout separate from content.
4. Review the rendered component page, example variants and Inspector when Core
   access is available. Use native HTML; local controls should function without
   invented business logic. Label unknown link targets, preserve native semantics
   and prevent navigation only for marked placeholders.
5. Compose pages using explicit mappings and existing renderer contracts. Inspect
   preflight diagnostics; do not fabricate approvals or overwrite client files.
6. Validate, build, review responsive and accessible behavior, image transfer and
   deterministic output. Only an explicit reviewed decision may approve updates.

The CLI workflow begins with prepared local inputs, not a URL. An agent is not
a special trusted runtime. The public demo exercises an existing v1 reference
composition, not a confirmed responsive design. More advanced layout, capture,
asset and approval modules are shipped unchanged; their private examples and
historical test evidence are not redistributed. The strict frontend checker can
still reject unresolved interactive elements; never disguise these as confirmed.

Core image optimization (when authorized) is opt-in WebP with layout-owned sizes;
source assets remain unchanged. Do not implement a second encoder. Core Inspector
persistence and its packaged conventions belong to the separately installed Core.
No new schema, algorithm, framework or Core dependency is introduced here.

## Build the synthetic example with Shorty Core

Generate and verify the bundle using the [Importer Quick Start](../README.md#quick-start).
The example inputs are original synthetic data. The importer creates a bundle in a
new destination and leaves existing destinations untouched. To regenerate the
shipped fixtures, use `python3 tools/create_demo.py` from the importer checkout.
Run the generator only against the bundled example inputs.

Set `SHORTY_CORE_COMMIT` to the pin in the importer README and follow the
[Core Quick Start](https://github.com/francisweber/Shorty-Core#quick-start-shorty-200)
in a clean, disposable website project. Complete initialization and `npm ci`, set
`site.url` in `shorty.config.json`, and build the Docker Runtime image. Keep the
`RUN_PARENT` variable from the import step. From the website project directory,
copy the verified payload and build:

```sh
cp -R "$RUN_PARENT/bundle/payload/." .
npm exec -- shorty validate
npm exec -- shorty build
```

The copy replaces the disposable project's default base layout with the example
layout. For an existing site, review and integrate the bundle explicitly. In the
example, open `dist/demo.html` to inspect the rendered greeting. Use the same
host Node.js and npm as for the Core Quick Start.

## Tooling notes

The importer has no Python runtime dependencies. Installing with pip may fetch
setuptools to build the package. From a source checkout, `bin/shorty-figma` also
runs the CLI directly. The separate native preview path requires explicit paths
to Node.js with AJV and Sass and to PHP with the Twig autoloader. The example
above uses the standard Docker workflow.
