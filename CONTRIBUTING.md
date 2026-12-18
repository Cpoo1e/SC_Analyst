# Contributing to SC_Analyst

Start from `main` and submit focused pull requests. Keep sample identifiers, paths and private files out of commits. Use a small synthetic matrix for reproductions. Report security concerns through [SECURITY.md](SECURITY.md).

For changes to QC, explain the units, reference population, input representation and order of operations. Show the expected retained IDs and count values. Flag any change to scientific behaviour and assess older checkpoints before changing the engine, template or file format. Include applicable regression checks and state exactly what ran.

See the [technical handover](handover.md), [desktop build guide](desktop/README.md) and [validation notes](benchmarks/README.md). Development agents must follow [AGENTS.md](AGENTS.md). Contributions are licensed under [Apache-2.0](LICENSE).

## Release checklist

1. Review history, release assets and workflow logs for sensitive content. Audit Python and desktop dependencies and preserve third-party notices.
2. Synchronise the application, package, lockfile and citation versions. Update the changelog, download links and migration notes.
3. Run **Desktop installers** on the intended commit. Verify offline QC, export and history on each architecture. Document any remaining gaps in clean installation, upgrade and scientific coverage.
4. Once the tested commit is on `main`, run **Stage desktop prerelease** with the successful run ID within one day. This checks the five package hashes and creates a draft. Add release notes and verify the digests, target commit and download links before publishing. Never move a published tag.
5. On a public repository enable private vulnerability reporting and protect `main` against deletion and force pushes. Check the anonymous README and download links.
