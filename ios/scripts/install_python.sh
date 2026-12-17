#!/bin/bash
# Pocket Garage: Xcode build phase (project.yml postBuildScripts). Copies the staged Python, engine and boot script
# (scripts/prepare_bundle.sh) into the app and turns every .so into a framework, as BeeWare's
# Python.xcframework/build/utils.sh does, because iOS only loads binary code from frameworks. The build is unsigned
# (SideStore and AltStore sign it on install), so the frameworks are signed ad hoc here when Xcode has no identity.
set -euo pipefail
APP="$CODESIGNING_FOLDER_PATH"
STAGE="$PROJECT_DIR/build/bundle-${PLATFORM_NAME}"
[ -d "$STAGE" ] || { echo "error: $STAGE is missing: run ios/scripts/prepare_bundle.sh ${PLATFORM_NAME} first"; exit 1; }
mkdir -p "$APP/python" "$APP/savegarage" "$APP/app"
rsync -a --delete "$STAGE/python/" "$APP/python/"
rsync -a --delete "$STAGE/savegarage/" "$APP/savegarage/"
rsync -a --delete "$STAGE/app/" "$APP/app/"

export EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:-}"
[ -n "$EXPANDED_CODE_SIGN_IDENTITY" ] || EXPANDED_CODE_SIGN_IDENTITY="-"
export EXPANDED_CODE_SIGN_IDENTITY_NAME="${EXPANDED_CODE_SIGN_IDENTITY_NAME:-ad hoc}"
# shellcheck disable=SC1091
source "$PROJECT_DIR/build/Python.xcframework/build/utils.sh"
process_dylibs build/Python.xcframework python/lib/python3.13/lib-dynload
if [ -d "$APP/python/lib/python3.13/site-packages" ]; then
  process_dylibs build/Python.xcframework python/lib/python3.13/site-packages
fi
echo "Python and the Save Garage engine are in $APP"
