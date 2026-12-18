#!/bin/sh
# Builds NoTrackTunes.app (needs only the Xcode Command Line Tools).
#   ./build.sh                 app that uses an installed `notracktunes` engine
#   ./build.sh --with-engine   also bundles the engine (PyInstaller), so nothing else needs to be installed
set -eu
cd "$(dirname "$0")"
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' ../../pyproject.toml | head -1)
# Universal (Apple Silicon + Intel) if possible; the binary's folder depends on the flags, so ask with the same ones.
if swift build -c release --arch arm64 --arch x86_64 2>/dev/null; then
  BIN=$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/NoTrackTunes
else
  swift build -c release
  BIN=$(swift build -c release --show-bin-path)/NoTrackTunes
fi
APP=build/NoTrackTunes.app
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/NoTrackTunes"
sed "s/@VERSION@/$VERSION/g" Info.plist > "$APP/Contents/Info.plist"
[ -f AppIcon.icns ] && cp AppIcon.icns "$APP/Contents/Resources/"
if [ "${1:-}" = "--with-engine" ]; then
  (cd ../.. && uv run --with pyinstaller pyinstaller --noconfirm --clean --onedir --name notracktunes \
      --distpath desktop/macos/build/engine-dist --workpath desktop/macos/build/engine-work \
      --collect-data notracktunes --collect-submodules notracktunes --collect-submodules uvicorn \
      --collect-submodules mutagen --collect-submodules pycrdt --collect-all pycrdt --collect-submodules websockets --collect-all yt_dlp --collect-all imageio_ffmpeg \
      packaging/engine_entry.py)
  cp -R build/engine-dist/notracktunes "$APP/Contents/Resources/engine"
fi
codesign --force --deep -s - "$APP"   # ad-hoc signature (not notarized)
echo "Built $APP"
