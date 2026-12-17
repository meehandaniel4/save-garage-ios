#!/bin/bash
# Pocket Garage: wrap the built .app into an unsigned .ipa (Payload/PocketGarage.app, zipped) for SideStore/AltStore.
# Everything is signed ad hoc first so the bundle is well formed; the sideloading tool re-signs it with your Apple ID.
set -euo pipefail
APP="${1:?usage: package_ipa.sh <path to PocketGarage.app> <output .ipa>}"
IPA="${2:?usage: package_ipa.sh <path to PocketGarage.app> <output .ipa>}"
WORK="$(mktemp -d)"
mkdir -p "$WORK/Payload"
cp -R "$APP" "$WORK/Payload/"
APPDIR="$WORK/Payload/$(basename "$APP")"
find "$APPDIR/Frameworks" -maxdepth 1 -name '*.framework' -print0 | while IFS= read -r -d '' fw; do
  codesign --force --sign - --timestamp=none "$fw"
done
codesign --force --sign - --timestamp=none "$APPDIR"
mkdir -p "$(dirname "$IPA")"
rm -f "$IPA"
(cd "$WORK" && /usr/bin/zip -qry "$OLDPWD/$IPA.tmp" Payload) 2>/dev/null || (cd "$WORK" && zip -qry "$IPA.tmp" Payload && mv "$IPA.tmp" "$OLDPWD/$IPA.tmp")
mv "$IPA.tmp" "$IPA"
rm -rf "$WORK"
ls -la "$IPA"
