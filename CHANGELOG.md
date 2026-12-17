# Changelog

## 0.2.0-beta.2

Windows x64 research preview. Check [GitHub Releases](https://github.com/Cpoo1e/SC_Analyst/releases) for published assets.

- Guided setup, one sample checklist, editable exceptions, rename and confirmed removal of saved runs. The report opens after QC rules are built.
- Reduced sparse-matrix copying, preserved cell IDs and added source fingerprints and checkpoint recovery safeguards. [Historical validation](benchmarks/README.md) describes the measured workloads.
- Automatic dataset preparation now limits cumulative extraction, archive entries and nesting, checks free space, and attempts cleanup after cancellation or failure.
- The optional adviser now requires Ollama to confirm local-only mode. Restart Ollama with cloud features disabled. Older runtimes without status support cannot supply advice.
- Separate scientific compatibility from display versions. Back up projects before upgrading. Beta.1 reuse requires matching engine, template, Python and recorded scientific dependencies.
- Adopt Apache-2.0 for SC_Analyst and include third-party notices in packaging. See [security notes](SECURITY.md) for unsigned builds and remaining packaging advisories.

## 0.2.0-beta.1

[First Windows desktop prerelease](https://github.com/Cpoo1e/SC_Analyst/releases/tag/v0.2.0-beta.1) with a bundled Python runtime, local history and optional Ollama advice. Earlier development previews also used this version label. Use the release tag and installer checksum to identify the published build.
