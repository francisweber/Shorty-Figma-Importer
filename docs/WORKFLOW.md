# Agent-assisted production workflow

The developer owns design choices, rights, integration and approval. An AI agent
can inspect permitted sources, prepare inputs, propose reusable structures and
help implement and test the project. The CLI works deterministically from local
files. It cannot infer an entire website or its business rules from a Figma URL.

## From design to review

1. **Inventory.** Record the file key, selected page and root IDs, node order,
   responsive views, text runs, component instances and media rights. Save the
   local capture, original licensed assets and source evidence in the project.
   Keep missing data distinct from explicit nulls. A file hash establishes local
   identity, not a verified server revision.
2. **Foundation.** Initialize the website with the pinned Core below. Follow
   its installed `CONVENTIONS.md` and `docs/03-component-system.md` under
   `node_modules/shorty-cli/`. Map observed styles to the project's SCSS tokens,
   typography and Grid Foundation. Where a design state is missing, prefer
   existing project patterns and record significant choices at acceptance.
3. **Component contracts.** Map reusable functions to components, internal
   fragments to partials and placement to layout. Reuse suitable definitions.
   Call actual children through `component()` for validation and resource
   registration. Keep site-wide assets separate from component-owned assets.
   Define the smallest useful content, justify required fields, and agree on
   optional groups, dependencies, defaults and omission behavior. A populated
   design shows one supported instance. It cannot establish required fields.
4. **Component acceptance.** Use the Component Page, Inspector, grid and sample
   data. Compare full and minimum content, omitted groups, dependent fields,
   blank or whitespace-only strings, nulls and zero, one or several list items.
   Check representative narrow and wide placements for empty wrappers and gaps.
   Compare parent and child schemas with rendered Twig. Keep native controls
   functional without inventing destinations or backend actions. Mark unresolved
   links and suppress navigation only for placeholders.
5. **Composition.** In `shorty.figma.json`, pin the importer and contracts,
   identify the file and frames, and reference reviewed composition models.
   Map node IDs to instances, fields, resources and hashes. See
   [the example](../examples/synthetic/) for the file structure. Its v1 model
   demonstrates bundle generation, not responsive approval. Review preflight
   findings and verify each new bundle before integration.
6. **Delivery.** Run Core validation and both production builds. Inspect HTML,
   keyboard interaction, layout, image transfers and production isolation.
   Use Core's opt-in WebP processing and layout-specific `sizes` where appropriate.
   Compare repeated output and record unresolved decisions. Source verification
   alone does not grant visual acceptance or permission to replace local work.

## Binding review and compiler limits

For projects with a formatted capture and mapping library, use
`shorty-figma workflow --capture <capture> --contracts <library> --output <new-dir>`.
Review `mapping-proposals.json`, `decisions.json` and `workflow-summary.txt`.
Supply reviewed project decisions via `--decisions` on a new run. The synthetic
Quick Start uses direct import of a prepared model and needs no mapping library.

- Schema `required` describes content. Section `requiredBindings` identifies
  mappings needed for an area. A mandatory refresh can block an area even if
  the target has a value. It never authorizes an automatic overwrite.
- Opt-in `--auto-confirm` can fill a missing direct required text field only
  with a compatible derivable proposal, matching source evidence, a unique
  target and a simple parent schema. Existing values and explicit bindings
  take precedence. Review optional fields, nested or conditional requirements,
  ambiguous proposals and styling separately. Do not infer editorial intent.
- A bound leaf may carry `default`. The importer neither inserts that value
  nor substitutes it for invalid input. Unsupported leaf constraints still fail
  validation. Core validates complete instances during rendering.
- The Section Compiler requires generated section properties except mapped
  root attributes. Every declared row field is required and the repeated
  collection has `minItems: 1`. For optional groups, empty collections or
  conditional output, use a project-local component with its own `dataSchema`
  and guarded Twig, referenced as a resource in the composition.

## Build the synthetic example with Shorty Core

Complete the [Quick Start](../README.md#quick-start) first. Use the same shell
and keep `RUN_PARENT` and `DEMO`. You need Git, Node.js 24+, npm 10.2.0+ and Docker Engine.
The following commands use a new disposable site and replace only its starter
layout with the reviewed demo layout. Use the actual canonical URL for real sites.

```sh
export SHORTY_CORE_COMMIT=cf8ce51e8b3c9bf7b135e9b4502effd531ccb7e5
git clone --no-checkout https://github.com/francisweber/Shorty-Core.git "$RUN_PARENT/core"
git -C "$RUN_PARENT/core" checkout --detach "$SHORTY_CORE_COMMIT"
mkdir "$RUN_PARENT/site"
node "$RUN_PARENT/core/bin/shorty.js" init "$RUN_PARENT/site"
cd "$RUN_PARENT/site"
node -e 'let c=require("./shorty.config.json");c.site.url="https://example.org/";require("fs").writeFileSync("shorty.config.json",JSON.stringify(c,null,2)+"\n")'
npm ci
npm exec -- shorty image build
cp -R "$RUN_PARENT/bundle/payload/." .
npm exec -- shorty validate
npm exec -- shorty build --format json > "$RUN_PARENT/build.json"
npm exec -- shorty build --component-css --format json > "$RUN_PARENT/component-build.json"
```

Check the greeting in `dist/demo.html`, the shared stylesheet and the extra
component stylesheet. The initialized home page remains separate. Never copy
the payload blindly into an existing project. Review conflicts and explicitly
approve changes using the existing regeneration process.

## Tooling notes

The importer has no Python runtime dependencies. Installing with pip may fetch
setuptools. The checkout launcher is `bin/shorty-figma`. To regenerate the
synthetic inputs in a disposable checkout, run `python3 tools/create_demo.py`.
The separate native preview path requires explicit paths to Node.js with AJV
and Sass and to PHP with the Twig autoloader. The example uses Docker.

## Preview and production boundaries

To try project import after the two builds above, stay in the disposable site.
Copy the synthetic inputs and add an import profile to the **copy**.

```sh
cp -R "$DEMO/figma" .
cp "$DEMO/shorty.figma.json" .
node -e 'let c=require("./shorty.figma.json");c.import={compositions:["demo"],outputDirectory:"previews",preview:{runtime:"docker"}};require("fs").writeFileSync("shorty.figma.json",JSON.stringify(c,null,2)+"\n")'
shorty-figma import --output "$RUN_PARENT/preview"
```

Open `preview/index.html` locally for the list of selected pages. The adjacent
`import-report.json`, `validation.json`, logs, bundles and `project/` copy are
review material. Only `preview/project/dist/` (or Core's configured output)
contains deployable files. Never host the whole run directory. The overview
links to files, so use HTTP review to check actual routes and asset resolution.
For a configured `workflow`, follow `workflow-report.json` to `preview/index.html`
or the separate `partial/<composition>/index.html` entries. Check the report for
excluded areas even when the command succeeds.

Core owns routing. The importer validates the build v1 JSON envelope, exit
status, diagnostics, deployment path, page inventory, filenames, public paths,
asset bases and component lists. A failed or malformed result stops verification.
The two build commands above exercise the same contract. Component CSS export
is a Core option. The importer uses the regular JSON build. Newly initialized
Core 2.2.0 sites keep their own `index.html` and `404.html`. Existing project
routes are preserved and conflicting explicit routes require review. Use standard
`pages` and `data` directories and a safe single-directory output name.

## HTTP and visual review

Browser checks require Chrome on the host and Node.js on PATH, including for
Docker builds. Set `SHORTY_CHROME` to the browser executable if Chrome is
outside the default macOS location. Without a frontend review contract the
demo requires no browser. To exercise HTTP review on the disposable example
after the previous step, add this synthetic fragment policy and use a new run:

```sh
python - <<'PY'
from pathlib import Path
import hashlib, json
mapping = Path("figma/mapping.json")
policy = {
    "format": "shorty-frontend-quality", "version": 1, "pageId": "demo",
    "mapping": {"path": str(mapping), "sha256": hashlib.sha256(mapping.read_bytes()).hexdigest()},
    "page": {"type": "fragment", "mode": "static-reference", "referenceViewport": 1440,
             "viewports": [390, 768, 1200, 1440], "requiredLandmarks": ["main"]},
    "interactions": [], "semantics": []
}
target = Path("figma/comparison/frontend/demo.json")
target.parent.mkdir(parents=True, exist_ok=True)
with target.open("x") as stream:
    json.dump(policy, stream, indent=2)
PY
shorty-figma import --output "$RUN_PARENT/browser-preview"
```

The temporary read-only HTTP server binds to 127.0.0.1 on an assigned port
and serves only Core output under the deployment path. It rejects unsafe paths
and symlinks. The browser check restricts requests to the review origin and
local data/blob resources. Use trusted project inputs. It cannot verify live
external services. Review route statuses, error documents, missing assets,
browser errors and layout findings in `validation.json` under `frontend`.
The static review flags scripts without a supported interaction contract.

- Technical results and screenshot stability are separate. A missing resource,
  exception or incomplete browser run cannot be cleared by a good screenshot.
- Each viewport gets up to four attempts for two consecutive identical PNGs.
  Inspect `frontend-captures/` alongside the per-viewport screenshot status
  (`stable`, `unstable`, `failed`), attempts and saved flag. A stable pair can
  miss later changes. Motion or heavy parallel load can prevent a match.
- For `visualReviewRequired`, review the live state and any saved frame manually.
  Missing or unstable evidence cannot qualify a page for a baseline. A passing
  technical check alone cannot create a baseline proposal. Resolve the cause and
  obtain valid evidence before approval. Even `baselineEligible` does not grant
  design approval or overwrite permission.

## Upgrade from 0.1.2

1. Preserve the existing environment, sources, approval evidence and lockfiles.
   Work in a separate project copy with a fresh 0.2.0 installation.
2. In `shorty.figma.json` explicitly change `importer.version` to `0.2.0`.
   If `importer.gitRevision` is set, update it to the full reviewed importer
   commit and run from that exact Git checkout. An installed wheel alone cannot
   attest a source revision. Mismatches and unavailable revisions are rejected.
3. For new routing use the public 2.2.0 installation pin above. Follow Core's
   installation process separately. No version, route or data migration runs
   automatically. Keep the existing contract versions.
4. Regenerate into a new directory. Compare payloads, manifests, mapping
   decisions, validation, links and browser evidence before integration. Update
   any scripts that previously expected an importer overview in production.

The previous public Core 2.1.0 pin
`a3749d58821ec74871874a7ce1436e56e9e65e0e` supports only the classic verified
`<pageId>.html` workflow. Explicit home, error or custom public paths cannot be
verified there. The importer only selects legacy mode for recognized historical
commits. A failed modern build never triggers a legacy retry.
