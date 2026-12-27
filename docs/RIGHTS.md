# Rights and distribution inventory

| Included material | Basis / scope |
| --- | --- |
| Runtime source and checkout launcher | Owner-authorized MIT grant, including the binding corrections and 0.2.0 build and browser integration. |
| One retained mapping-preparation test file | Own software, MIT; constructs its data in temporary directories, without captured assets. |
| Binding, bundle, security and conflict tests | Original MIT code with synthetic text, geometry and mapping inputs. |
| Public Core integration and browser tests | Original MIT code with synthetic project trees, scripts, SVG animation, local media and an in-memory TrueType font with a rectangular glyph. No third-party font or browser binary included. |
| PNG/SVG tests | Original MIT code constructs a 1px PNG and elementary path in memory. No third-party artwork. |
| Synthetic demo, generator and documentation | Newly authored MIT content. SyntheticDemo and numeric IDs are fictional contract fixtures, not a real Figma source. System font only in the demo; no font files. |
| Package metadata | Explicit MIT license file and metadata, English README. |

Excluded entirely: old captures, reference projects, visual screenshots, third-party
logos, photographs, avatars, map images, fonts, original fixture/baseline outputs,
private audits and historical reports, IDE/configuration files and prior Git
objects. No original font license is needed here because no font binary is shipped.
Historical adapter code remains own software, not a grant to redistribute its
missing external input datasets. Nominal source IDs/role names in software are
not credentials or included source designs. No claim of rights to user inputs.

Shorty Core is separately distributed under its own license and excluded from this source distribution. Python's standard library
and setuptools are external tooling, not vendored implementation. The importer
has no declared Python runtime dependencies. Browser-assisted checks may require
an external browser/Node; native HTML validation/build requires a separate Shorty Core installation.
The source distribution excludes prior Git history, runtime installations,
generated bundles and virtual environments.

[Source inventory](source-inventory.json) lists SHA-256 digests of the intended
0.2.0 source files, excluding the inventory itself. Paths are relative to the
checkout root. The public base identifies the parent source tree. Changed and
new paths distinguish this update from inherited public files. The embedded
0.1.1 record preserves earlier provenance only. Its identifiers and exclusion
list do not describe the current distribution or impose installation requirements.
The MIT grant covers project-owned software and synthetic examples. Supply your
own authorized captures and licensed project assets.
