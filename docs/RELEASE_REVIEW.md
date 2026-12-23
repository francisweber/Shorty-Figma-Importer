# Historical 0.1.1 public-candidate review — 2026-12-07

This record and the accompanying source inventory describe the earlier release.
The historical installation pin was `d8945c69f9a0f3283aefbf5a23a39e92377c3747`.
For current installations see the [README](../README.md).

## Recommendation

Suitable for a separate public MIT source release as an agent-assisted importer
with a separately installed Core build runtime. The synthetic bundle can be generated without Core. Repository and pin references below refer to that review date.

A separate allowlisted copy was simpler and safer than rewriting the private
history. All runtime code is unchanged; only packaging metadata, documentation,
original tests and the synthetic demo were prepared. A code-only release without
an executable example would be smaller but would not provide a useful onboarding
check. No architecture, algorithms, features or dependencies were added.

## Checks

- Fresh Python 3.9 virtual environment: pip install . built and installed the wheel.
  Installed license metadata is MIT; no Requires-Dist runtime packages.
- 27 public tests pass: mapping proposals, provenance/ambiguity, deterministic
  output, bundle roundtrip/tampering, path/symlink safety, no overwrites, duplicate
  instances, JSON validation, X local-conflict blocking, synthetic PNG/SVG assets.
- Installed CLI ran outside this checkout against a copy of the demo inputs.
  Two imports and verification passed: 9 payload files plus manifest, all 10 files
  byte-identical between runs. No private captures or local source imports needed.
- Additional authorized native-Core smoke in a disposable directory validated the
  one generated component/project and built demo.html with the expected content.
  This used locally available private tooling; it is NOT a public dependency-free
  HTML build, a fresh Core installation, Docker-E2E or a new visual-design audit.
- Local release acceptance with the prepared public Core copy verified the nine-file demo bundle, validated its component and built demo.html with the expected text and CSS.
- All 55 copied source/test files match their accepted source SHA-256 values.
  No prior reference dataset or Git directory included. Credential, personal-path
  and email pattern scan of the candidate found no matches before this report;
  the final deliverable is checked again after documentation completion.

## Run the public test suite

From the importer checkout:

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```

The suite uses synthetic inputs and Python's standard library.

## Remaining limits

Only the synthetic regression set ships; the private fixture-heavy 604-test suite
is intentionally not redistributed. W/X runtime implementation is preserved, but
full approval/native validation across every historical output type is not newly
qualified by this public test set. Real Figma capture and component semantics still
need an agent/developer. Legacy-specific adapters require separately authorized
inputs. No automatic URL capture or automatic general responsive inference.

Python packaging build tools are not locked; fresh installation can download
setuptools. Runtime outputs are deterministic for the tested fixed inputs, not
claimed bit-identical wheel archives across build-tool versions. General diagnostics
still include German text. HTML preview requires a separate Core installation. The published HTTPS workflow was verified with the Core pin documented in the importer README.

README, LICENSE, RIGHTS.md, WORKFLOW.md, source-inventory.json, tools/create_demo.py,
the synthetic inputs and tests are the intended public source. Test environments,
logs and generated builds were placed outside this directory. The private
repository and its existing history/working tree were left unchanged.
