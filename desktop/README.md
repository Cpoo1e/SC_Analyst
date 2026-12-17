# Windows desktop application

The source tree targets `0.2.0-beta.2` for Windows x64. Always match the EXE and checksum to the same release. [Release notes](../CHANGELOG.md) distinguish local builds, drafts and earlier public artifacts.

SC_Analyst bundles its existing interface, Electron and a private Python scientific environment. End users install the setup EXE from [GitHub Releases](https://github.com/Cpoo1e/SC_Analyst/releases); they do not install Docker, Python, Node or scientific packages. Windows 10/11 x64 is the initial target. macOS/Linux installers are not provided yet.

## Download and open

1. Open [Releases](https://github.com/Cpoo1e/SC_Analyst/releases) and look for **v0.2.0-beta.2**. If only beta.1 appears, the new installer has not been published yet.
2. Under **Assets**, download `SC_Analyst-0.2.0-beta.2-windows-x64-setup.exe` and the adjacent `.exe.sha256` file. From that folder, verify the EXE in PowerShell before running it.

   ```powershell
   $file = "SC_Analyst-0.2.0-beta.2-windows-x64-setup.exe"
   $expected = ((Get-Content -LiteralPath "$file.sha256" -Raw) -split "\s+")[0]
   if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $expected) { throw "Checksum mismatch" }
   ```

3. Run the installer, choose the installation folder, and open the Start menu or desktop shortcut.
4. Choose **Browse → Count matrix file** or **10x matrix folder**. Configure QC and start the analysis.

The beta is unsigned. A matching checksum checks file integrity and does not authenticate the publisher. Use only trusted downloads and follow your organisation’s software policy. Check the installed version in the sidebar, window title or Help → About. [Optional advice](../docs/guide.md#optional-local-advice) requires Ollama with cloud features disabled.

## Storage and lifecycle

Projects, history, downloaded datasets and scientific caches live under `%APPDATA%\SC_Analyst`; installation files are separate. Updates and uninstalling preserve this directory. Docker volumes are separate and are not migrated automatically. Back up the complete desktop project directory to preserve checkpoints and history. Checkpoint environment validation still applies across application versions. Close SC_Analyst before copying this directory. Beta.1 checkpoints can transfer to beta.2 when engine, template, recorded Python and scientific dependencies match. Keep a backup of older environments for incompatible runs.

Theme, sidebar, console and pinned-gene preferences are stored in `preferences.json`, independently of the private server's changing port.

Electron starts the bundled Python interpreter on a random loopback port and injects a private token into requests. No server listens on the network interface. The renderer has no Node access; native file selection is exposed through a restricted preload bridge. Repository access runs through the existing downloader mounted inside the authenticated local service. Desktop mode has no Docker network isolation, although QC makes no external requests. External HTTPS links open in the system browser.

Closing during an active analysis/download asks for confirmation. Analysis shutdown preserves completed checkpoints; the unfinished stage is rerun on resume. Interrupted downloads require restarting the download. A second launch focuses the existing window. Core QC and raw-count semantics are unchanged.

## Build and verify

Maintainers need Windows x64, Python with pip and Node 24. Build dependencies and caches stay inside `desktop`; they are not needed on the user's machine.

```powershell
./desktop/build.ps1
node --test tests/test_desktop.js tests/test_desktop_browser.js
```

`-BuildPython 'C:/path/to/python.exe'` selects the build-time interpreter. The script verifies the official Python 3.14.10 embedded ZIP checksum, installs wheels from `requirements-windows.lock`, checks scientific imports/version agreement, and builds the NSIS installer and checksum into `desktop/dist`. Both Python and Node dependency versions are pinned. Update `package.json`, `package-lock.json`, `CITATION.cff` and `sc_analyst/__init__.py` together for a release; regenerate the dependency locks deliberately when upgrading them. Bundled packages retain their distribution metadata and licence files.

The desktop browser regression uses the packaged EXE with Python/Node removed from its search path, keeps test data under ignored `results/desktop-browser`, and checks private API access, QC, exports, shutdown and restored history. It does not install the EXE or write to the normal user profile. The **Windows desktop installer** workflow runs for relevant pull requests and manual dispatch. Only a manual run uploads installer artifacts. Publication is separate.
