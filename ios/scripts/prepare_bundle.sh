#!/bin/bash
# Pocket Garage: stage what goes inside the app, for one SDK (iphoneos or iphonesimulator):
#   ios/build/bundle-<sdk>/python/lib/python3.13   the standard library (+ site-packages), pruned and precompiled
#   ios/build/bundle-<sdk>/savegarage/              the Save Garage engine, page and docs, unchanged from the repo
#   ios/build/bundle-<sdk>/app/                     the iOS boot script (ios/PocketGarage/py)
# Xcode's build phase (scripts/install_python.sh) copies it in and turns the .so files into frameworks.
# .pyc files are written with --invalidation-mode unchecked-hash: the app bundle is read-only, so Python can't write
# them on the phone, and their source timestamps don't survive packaging. Needs a Python 3.13 (PYTHON=...).
set -euo pipefail
SDK="${1:?usage: prepare_bundle.sh iphoneos|iphonesimulator}"
IOS="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$(cd "$IOS/.." && pwd)"
PY="${PYTHON:-python3.13}"
"$PY" -c 'import sys; assert sys.version_info[:2] == (3, 13), sys.version' || { echo "PYTHON must be a Python 3.13"; exit 1; }
XC="$IOS/build/Python.xcframework"
OUT="$IOS/build/bundle-$SDK"
rm -rf "$OUT"
LIB="$OUT/python/lib/python3.13"
mkdir -p "$LIB" "$OUT/savegarage" "$OUT/app"

if [ "$SDK" = iphoneos ]; then SLICE=ios-arm64; ARCH=arm64; else SLICE=ios-arm64_x86_64-simulator; ARCH="${SIM_ARCH:-arm64}"; fi
cp -R "$XC/lib/python3.13/." "$LIB/"
cp -R "$XC/$SLICE/lib-$ARCH/python3.13/." "$LIB/"
# not needed on a phone: the test suite (36 MB), IDLE, Tk, pip's bootstrap, the test extension modules
rm -rf "$LIB"/{test,idlelib,tkinter,turtledemo,ensurepip,pydoc_data,__phello__}
rm -f "$LIB"/lib-dynload/_test*.so "$LIB"/lib-dynload/_ctypes_test*.so "$LIB"/lib-dynload/xxlimited*.so \
      "$LIB"/lib-dynload/_xxtestfuzz*.so "$LIB"/lib-dynload/xxsubtype*.so
if [ -d "$IOS/build/app_packages-$SDK" ]; then
  mkdir -p "$LIB/site-packages"
  cp -R "$IOS/build/app_packages-$SDK/." "$LIB/site-packages/"
  rm -rf "$LIB/site-packages/bin"
fi

for f in engine vendor ui docs LICENSE NOTICE CREDITS.md README.md requirements.txt; do
  cp -R "$ROOT/$f" "$OUT/savegarage/"
done
rm -rf "$OUT/savegarage/ui/mm-hq"
cp "$IOS"/PocketGarage/py/*.py "$OUT/app/"
find "$OUT" -name __pycache__ -prune -exec rm -rf {} +
find "$OUT" -name '*.pyc' -delete

"$PY" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$LIB" "$OUT/savegarage/engine" "$OUT/savegarage/vendor" \
  "$OUT/app" > "$IOS/build/compileall-$SDK.log" 2>&1 || { echo "some files didn't compile (they run from source):"; tail -20 "$IOS/build/compileall-$SDK.log"; }
du -sh "$OUT/python" "$OUT/savegarage" "$OUT/app"
