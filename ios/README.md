# Pocket Garage (unofficial iOS version of Save Garage)

Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)
If you like Save Garage, you can support the original at https://savegarage.dev/support

Pocket Garage is a **modified, unofficial** iOS version of Save Garage. NotHGM doesn't make, check or support it, so
please don't report Pocket Garage problems to the Save Garage project. Report them at
https://github.com/meehandaniel4/save-garage-ios/issues instead.

It runs the unchanged Save Garage engine (Python 3.13, embedded with BeeWare's Python-Apple-support) inside a
SwiftUI app and shows the Save Garage page in a WebView, with a layout tuned for iPhone screens.

Credits: Save Garage by NotHGM and contributors (see `CREDITS.md`), Xbox cloud saves on Windows by LotteWS.
License: GPL-3.0 with the additional terms in `NOTICE`, same as Save Garage.

## Install
1. Download the `.ipa` from the newest release on this repo's Releases page.
2. Sideload it with SideStore or AltStore (they sign it with your own Apple ID).
3. Open Pocket Garage. Your saves, backups and logs live in Files > On My iPhone > Pocket Garage.

## What works
- Open a save from Files, edit it, export it through the share sheet.
- Xbox cloud saves: in progress (sign-in with a Microsoft device code; download first, upload experimental).

## Known limits
- Folder pickers don't work on iOS; pick single files instead.
- iOS stops the engine a while after the app goes to the background. Reopen it to continue.

## Building
See `.github/workflows/ios.yml`. In short: `ios/scripts/fetch_python.sh`, `ios/scripts/prepare_bundle.sh iphoneos`,
`cd ios && xcodegen generate`, then build the `PocketGarage` scheme. The app icon is drawn by `ios/tools/make_icon.py`.
