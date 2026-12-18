#!/usr/bin/env bash
# Build on the target OS and architecture. Use a clean desktop/build directory.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p .cache/tmp build
export TMPDIR="$PWD/.cache/tmp" PIP_CACHE_DIR="$PWD/.cache/pip" npm_config_cache="$PWD/.cache/npm"
export ELECTRON_CACHE="$PWD/.cache/electron" ELECTRON_BUILDER_CACHE="$PWD/.cache/electron-builder"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 NUMBA_CACHE_DIR="$PWD/.cache/numba" MPLCONFIGDIR="$PWD/.cache/matplotlib"
version=3.14.11
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)
    triple=aarch64-apple-darwin
    digest=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c ;;
  Darwin-x86_64)
    version=3.13.18
    triple=x86_64-apple-darwin
    digest=f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0 ;;
  Linux-x86_64)
    triple=x86_64-unknown-linux-gnu
    digest=af8720bd1e0d71d84f3da6cbf0d8ac93fc1bc381e868f173c880a3f134bd0b19 ;;
  *) echo "Unsupported desktop build platform" >&2; exit 1 ;;
esac
if [[ -e build/python ]]; then
  echo "Use a fresh checkout or empty desktop/build before packaging." >&2
  exit 1
fi
archive="cpython-$version+20261215-$triple-install_only_stripped.tar.gz"
curl -fsSL --retry 3 "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/$archive" -o ".cache/$archive"
echo "$digest  .cache/$archive" | shasum -a 256 -c -
tar -xzf ".cache/$archive" -C build
python=build/python/bin/python3
"$python" -m pip install --disable-pip-version-check --only-binary=:all: --no-compile -r requirements-desktop.lock
"$python" -m pip check
site=$("$python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp -R ../sc_analyst "$site/"
cp requirements-desktop.lock build/python/
"$python" -I -B -c 'import json, scanpy, sc_analyst.api, sc_analyst; assert sc_analyst.__version__ == json.load(open("package.json"))["version"]'
npm ci --no-audit --no-fund
if [[ $(uname -s) == Darwin ]]; then
  mkdir -p build/icon.iconset
  for size in 16 32 128 256 512; do
    sips -z "$size" "$size" icon.png --out "build/icon.iconset/icon_${size}x${size}.png" >/dev/null
    sips -z "$((size*2))" "$((size*2))" icon.png --out "build/icon.iconset/icon_${size}x${size}@2x.png" >/dev/null
  done
  iconutil -c icns build/icon.iconset
  ./node_modules/.bin/electron-builder --mac dmg --publish never
else
  ./node_modules/.bin/electron-builder --linux AppImage deb --publish never
fi
cd dist
for file in *.AppImage *.deb *.dmg; do
  if [[ -f "$file" ]]; then shasum -a 256 "$file" > "$file.sha256"; fi
done
