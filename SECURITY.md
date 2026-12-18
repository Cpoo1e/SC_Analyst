# Security policy

Security fixes target the latest development source on `main` and the newest published desktop beta. Older previews do not receive separate fixes.

## Reporting a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/Cpoo1e/SC_Analyst/security/advisories/new) when available. If GitHub does not offer that option, open a [contact request](https://github.com/Cpoo1e/SC_Analyst/issues/new) with only the words “Private security contact requested”. Wait for a private channel before disclosing details.

In private, include the app version, operating system, relevant component, impact and minimal reproduction using synthetic data. Never send patient records, access tokens or unredacted logs. Confirmed fixes and upgrade recommendations will be described in release notes.

## Operating boundaries

- Run on a trusted personal workstation. Keep the Docker gateway on loopback. Do not expose the UI or API as a shared service.
- Install only from the project's [GitHub Releases](https://github.com/Cpoo1e/SC_Analyst/releases) and check the published SHA-256. Windows and Linux downloads are unsigned. Mac builds use ad hoc signatures without Apple notarisation. A checksum cannot establish publisher identity. Follow local software policies and keep operating system protections enabled.
- Only open datasets you trust. Archive checks reduce extraction risks. They do not sandbox native file readers or guarantee sufficient memory.
- The optional adviser requires a trusted service reporting local-only mode. Review the [privacy guide](PRIVACY.md) before using it.

## Packaging dependencies

The beta.2 packaging audit reported [a glob advisory](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g) through Electron Builder’s ASAR and Squirrel tooling. The affected build-only dependency is outside the packaged app’s runtime dependency tree. Build from a trusted checkout in a simple path without braces. Recheck the lockfile when upstream tools support a compatible fix.
