# Rights and distribution inventory

| Included material | Basis / scope |
| --- | --- |
| Runtime source and checkout launcher | Owner-authorized MIT grant; byte-identical to the accepted private software snapshot. See source-inventory.json for hashes. No old Git history. |
| One retained mapping-preparation test file | Own software, MIT; constructs its data in temporary directories, without captured assets. |
| New bundle/security/conflict tests | Original MIT code with synthetic text, geometry and mapping inputs. |
| New PNG/SVG tests | Original MIT code constructs a 1px PNG and elementary path in memory. No third-party artwork. |
| Synthetic demo, generator and documentation | Newly authored MIT content. SyntheticDemo and numeric IDs are fictional contract fixtures, not a real Figma source. System font only in the demo; no font files. |
| Package metadata | Explicit MIT license file and metadata, English README; original runtime version retained. |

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

The local source-inventory.json is a new software-integrity record, not a copy
of internal audit data. The private snapshot's hash is an identifier only, not
a dependency on its history or access. Original code rights are licensed under
the project owner's explicit MIT instruction for this publication candidate.
