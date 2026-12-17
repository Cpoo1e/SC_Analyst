# Third-party software

SC_Analyst's [Apache-2.0 licence](LICENSE) covers its own code. Bundled components retain their respective licences. Keep their notices with redistributed copies.

| Component | Notice in the Windows installation |
| --- | --- |
| Electron and Chromium | `LICENSE.electron.txt` and `LICENSES.chromium.html` beside the application |
| CPython | `resources/python/LICENSE.txt` |
| Python packages, including AnnData, NumPy, SciPy, Pandas, h5py and Scanpy | Distribution metadata and licence files under `resources/python/Lib/site-packages`. The [version inventory](desktop/requirements-windows.lock) is also in `resources/python`. |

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
