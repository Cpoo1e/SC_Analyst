# Third-party software

SC_Analyst's [Apache-2.0 licence](LICENSE) covers its own code. Bundled components retain their respective licences. Keep their notices with redistributed copies.

| Component | Notices and versions |
| --- | --- |
| Electron and Chromium | See the [Electron licence](https://github.com/electron/electron/blob/v45.4.1/LICENSE) and notices distributed with the runtime. |
| CPython | Windows uses the Python.org embedded runtime. macOS and Linux use [Python Build Standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215). See the [Python licence](https://docs.python.org/3/license.html) and bundled runtime notices. |
| Python packages, including AnnData, NumPy, SciPy, Pandas, h5py and Scanpy | See the [version inventory](desktop/requirements-desktop.lock) and the distribution metadata under the bundled Python environment's `site-packages` directory. |

See the [desktop lockfile](desktop/package-lock.json) for the packaging toolchain. Ollama, model weights, user inputs and downloaded studies are separate from the installer. Check their own licences and data-use terms.

## array-api-compat

The Windows wheel declares MIT but omits the standalone notice. The [upstream licence](https://github.com/data-apis/array-api-compat/blob/main/LICENSE) follows.

MIT License

Copyright (c) 2022 Consortium for Python Data API Standards

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
