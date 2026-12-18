# SC_Analyst desktop

## Download and open

Choose **one** application from the [beta.3 downloads](https://github.com/Cpoo1e/SC_Analyst/releases/tag/v0.2.0-beta.3). Ignore GitHub's source archives. Close the previous version and back up your project folder before upgrading. No separate Python, Node.js, Docker or AI installation is needed.

| Computer | Download | How to open |
| --- | --- | --- |
| Windows 10/11 x64 | [Setup EXE](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-windows-x64-setup.exe) | Run setup, choose the install folder and launch from Start. Windows may warn about an unknown publisher. |
| Mac with Apple M-series chip | [Apple silicon DMG](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-macOS-arm64.dmg) | Open the image, drag SC_Analyst to Applications, eject the disk image and open SC_Analyst from Applications. |
| Mac with Intel processor | [Intel DMG](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-macOS-x64.dmg) | Follow the same steps. Check **Apple menu → About This Mac** to identify your processor. |
| Ubuntu or Debian x64 | [DEB](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-linux-x64.deb) | Open in the software installer or use `sudo apt install ./SC_Analyst-0.2.0-beta.3-linux-x64.deb` in Downloads. Open SC_Analyst from the application menu. |
| Other Linux x64 desktops | [AppImage](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-linux-x64.AppImage) | Save in a permanent folder, enable execution under file permissions or run `chmod +x SC_Analyst-0.2.0-beta.3-linux-x64.AppImage`, then double-click. |

**Mac security** — These builds are ad hoc signed and lack Apple notarisation. macOS may prevent first launch. If you trust the verified download and local policy permits, follow [Apple's guidance for unidentified developers](https://support.apple.com/en-us/102445). Managed Macs may require IT approval. Stop if macOS reports malware or damage.

**Linux compatibility** — The AppImage requires [FUSE support](https://docs.appimage.org/user-guide/troubleshooting/fuse.html) and a desktop that permits the Chromium sandbox. On Ubuntu or Debian prefer the DEB if the AppImage fails to mount or start. Keep the sandbox enabled. Linux ARM builds are unavailable.

**Verify the download** — Compare its SHA-256 with the matching filename in [SHA256SUMS.txt](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SHA256SUMS.txt). From the download folder, replace `FILE` with the full filename in `Get-FileHash "FILE" -Algorithm SHA256` (Windows PowerShell), `shasum -a 256 "FILE"` (macOS) or `sha256sum "FILE"` (Linux). Stop if they differ. A checksum verifies integrity only. Use trusted downloads and follow your organisation's policy.

Check **Help → About SC_Analyst** for the installed version. Start with the [example analysis](../README.md#try-one-analysis). [Optional advice](../docs/guide.md#optional-local-advice) requires Ollama with cloud features disabled.

## Storage and lifecycle

Close SC_Analyst and copy the complete user data folder before upgrading. **Help → About SC_Analyst** shows its exact path. Default locations are `%APPDATA%\SC_Analyst` on Windows, `~/Library/Application Support/SC_Analyst` on macOS and `~/.config/SC_Analyst` on Linux unless XDG configuration overrides it. Docker volumes are independent. Reopening checkpoints requires compatible Python, scientific packages and QC engine versions. Keep your original environment for incompatible runs.

Theme, sidebar, console and pinned-gene preferences are stored in `preferences.json`, independently of the private server's changing port.

Electron starts the bundled Python interpreter on a random loopback port and injects a private token into requests. No server listens on the network interface. The renderer has no Node access; native file selection is exposed through a restricted preload bridge. Repository access runs through the existing downloader mounted inside the authenticated local service. Desktop mode has no Docker network isolation, although QC makes no external requests. External HTTPS links open in the system browser.

Closing during an active analysis/download asks for confirmation. Analysis shutdown preserves completed checkpoints; the unfinished stage is rerun on resume. Interrupted downloads require restarting the download. A second launch focuses the existing window. Core QC and raw-count semantics are unchanged.

## Build and verify

Use a clean checkout on the target architecture with Node 24. Windows builds also require Python with pip. Mac builds require Apple's command-line tools. Linux builds use a glibc x64 desktop environment. Run the appropriate command from the repository root.

| Platform | Command |
| --- | --- |
| Windows x64 (PowerShell) | `./desktop/build.ps1` |
| macOS arm64 or x64, Linux x64 | `bash desktop/build.sh` |

The build verifies the Python archive digest, installs binary wheels from [requirements-desktop.lock](requirements-desktop.lock) and packages the app under `desktop/dist`. Windows uses embedded CPython 3.14.10. Apple silicon and Linux use Python Build Standalone 3.14.11. Intel Mac uses 3.13.18 with compatible NumPy, Numba and llvmlite pins. Checkpoint portability across these environments is limited.

The [Desktop installers workflow](../.github/workflows/desktop.yml) runs backend, interface and packaged application checks on standard native runners. Manual runs upload short-lived packages and checksums. See the [release checklist](../CONTRIBUTING.md#release-checklist) before publishing.
