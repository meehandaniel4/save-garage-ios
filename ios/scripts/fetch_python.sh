#!/bin/bash
# Pocket Garage: fetch CPython for iOS (BeeWare Python-Apple-support) and the few iOS wheels the engine uses.
#   ios/build/Python.xcframework
#   ios/build/app_packages-iphoneos/         certifi + cryptography for devices
#   ios/build/app_packages-iphonesimulator/  the same for the simulator (the CI smoke test)
# Python on iOS has no CA store, so certifi's bundle is passed as SSL_CERT_FILE. cryptography is only needed for
# Xbox saves (AES-CTR in engine/xboxsave.py) and the Xbox sign-in (ECDSA P-256); its iOS wheels come from BeeWare's
# package index, because PyPI has none.
set -euo pipefail
cd "$(dirname "$0")/.."
PAS_TAG="${PAS_TAG:-3.13-b19}"
PAS_BUILD="${PAS_TAG#*-}"
B=build
mkdir -p "$B/cache"
TGZ="$B/cache/Python-3.13-iOS-support.$PAS_BUILD.tar.gz"
if [ ! -f "$TGZ" ]; then
  curl -fsSL -o "$TGZ" "https://github.com/beeware/Python-Apple-support/releases/download/$PAS_TAG/Python-3.13-iOS-support.$PAS_BUILD.tar.gz"
fi
rm -rf "$B/Python.xcframework" "$B/pas"
mkdir -p "$B/pas"
tar -xzf "$TGZ" -C "$B/pas"
mv "$B/pas/Python.xcframework" "$B/Python.xcframework"
cat "$B/pas/VERSIONS"
rm -rf "$B/pas"

PY="${PYTHON:-python3}"
for SDK in iphoneos iphonesimulator; do
  OUT="$B/app_packages-$SDK"
  rm -rf "$OUT"
  mkdir -p "$OUT"
  "$PY" -m pip install -q --disable-pip-version-check --no-deps --target "$OUT" certifi
  if [ "$SDK" = iphoneos ]; then PLATS=(--platform ios_13_0_arm64_iphoneos); else
    PLATS=(--platform "ios_13_0_${SIM_ARCH:-$(uname -m)}_iphonesimulator"); fi
  # BeeWare publishes cryptography 47.0.0 (abi3) and cffi 2.0.0 for cp313 on iOS (checked 17 Dec 2026)
  if "$PY" -m pip install --disable-pip-version-check --target "$OUT" --only-binary=:all: --implementation cp \
       --python-version 3.13 "${PLATS[@]}" --extra-index-url https://pypi.anaconda.org/beeware/simple \
       "cryptography==${CRYPTOGRAPHY_VERSION:-47.0.0}" > "$B/pip-$SDK.log" 2>&1; then
    echo "cryptography for $SDK:"; ls "$OUT" | grep -i -E "cryptography|cffi" || true
  else
    tail -20 "$B/pip-$SDK.log"
    tail -3 "$B/pip-$SDK.log" | while IFS= read -r line; do echo "::error title=pip $SDK::${line:0:300}"; done
    echo "::error::No iOS cryptography wheel for $SDK: Xbox sign-in and Xbox saves need it"
    exit 1
  fi
done
