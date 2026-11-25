# Windows desktop application

On `design/dataset-loading`, the rebuilt installer is `SC_Analyst-0.2.0-beta.1-dataset-design-preview-windows-x64-setup.exe` in `desktop/dist`. Use that local preview to review the new loading interface. It retains the current scientific application version and checkpoint compatibility; the published beta download is unchanged. The 2026-11-25 review passed 110 Python checks (one live check skipped), 80 JavaScript unit checks, two Chrome regressions and the packaged desktop workflow.

SC_Analyst bundles its existing interface, Electron and a private Python scientific environment. End users install the setup EXE from [GitHub Releases](https://github.com/Cpoo1e/SC_Analyst/releases); they do not install Docker, Python, Node or scientific packages. Windows 10/11 x64 is the initial target. macOS/Linux installers are not provided yet.

## Download and open

1. Sign into GitHub with access to this private repository and open Releases.
2. Open **v0.2.0-beta.1**, expand **Assets**, and download **SC_Analyst-0.2.0-beta.1-windows-x64-setup.exe**. The source-code ZIP is not the application.
3. Run the installer, choose the installation folder, and open the Start menu or desktop shortcut.
4. Choose **Browse → Count matrix file** or **10x matrix folder**. Configure QC and start the analysis.

The initial beta is unsigned. Its adjacent `.sha256` file records the download checksum; a public signed release needs a publisher certificate. The app shows its version in the sidebar, title and Help → About. No account is required inside SC_Analyst. Local files work offline; public dataset access requires internet. Optional advice uses an existing local Ollama/model and is not part of the bundled QC requirements.

## Storage and lifecycle

Projects, history, downloaded datasets and scientific caches live under `%APPDATA%\SC_Analyst`; installation files are separate. Updates and uninstalling preserve this directory. Docker volumes are separate and are not migrated automatically. Back up the complete desktop project directory to preserve checkpoints and history. Checkpoint environment validation still applies across application versions.

Theme, sidebar, console and pinned-gene preferences are stored in `preferences.json`, independently of the private server's changing port.

Electron starts the bundled Python interpreter on a random loopback port and injects a private token into requests. No server listens on the network interface. The renderer has no Node access; native file selection is exposed through a restricted preload bridge. Repository access runs through the existing downloader mounted inside the authenticated local service. Desktop mode has no Docker network isolation, although QC makes no external requests. External HTTPS links open in the system browser.

Closing during an active analysis/download asks for confirmation. Analysis shutdown preserves completed checkpoints; the unfinished stage is rerun on resume. Interrupted downloads require restarting the download. A second launch focuses the existing window. Core QC and raw-count semantics are unchanged.

## Build and verify

Maintainers need Windows x64, Python with pip and Node 24. Build dependencies and caches stay inside `desktop`; they are not needed on the user's machine.

```powershell
./desktop/build.ps1
node --test tests/test_desktop.js tests/test_desktop_browser.js
```

`-BuildPython 'C:/path/to/python.exe'` selects the build-time interpreter. The script verifies the official Python 3.14.10 embedded ZIP checksum, installs wheels from `requirements-windows.lock`, checks scientific imports/version agreement, and builds the NSIS installer and checksum into `desktop/dist`. Both Python and Node dependency versions are pinned. Update `package.json` and `sc_analyst/__init__.py` together for a release; regenerate the dependency locks deliberately when upgrading them. Bundled packages retain their distribution metadata and licence files.

The desktop browser regression uses the packaged EXE with Python/Node removed from its search path, keeps test data under ignored `results/desktop-browser`, and checks private API access, QC, exports, shutdown and restored history. It does not install the EXE or write to the normal user profile. The manual **Windows desktop installer** GitHub Actions workflow builds and tests the same artifacts; publication is separate.
