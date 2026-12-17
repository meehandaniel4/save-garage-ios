# Pocket Garage (unofficial iOS version of Save Garage)

Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage)
If you like Save Garage, you can support the original at https://savegarage.dev/support

Pocket Garage is a **modified, unofficial** iOS version of Save Garage. NotHGM doesn't make, check or support it, so
please don't report Pocket Garage problems to the Save Garage project. Report them at
https://github.com/meehandaniel4/save-garage-ios/issues instead.

It runs the unchanged Save Garage engine (Python 3.13, embedded with BeeWare's Python-Apple-support) inside a
SwiftUI app and shows the Save Garage page in a WebView, with a layout tuned for iPhone screens.

Credits: Save Garage by NotHGM and contributors (see `CREDITS.md`), Xbox cloud saves on Windows by LotteWS.
The iOS Xbox sign-in (`engine/xbox_cloud/ios_auth.py`) adapts code from
[xbox-cloud-save-downloader](https://github.com/ardax12/xbox-cloud-save-downloader) by Arda Günaydın (MIT License;
the notice is kept in that file).
License: GPL-3.0 with the additional terms in `NOTICE`, same as Save Garage.

## Install
1. Download the `.ipa` from the newest release on this repo's Releases page.
2. Sideload it with SideStore or AltStore (they sign it with your own Apple ID).
3. Open Pocket Garage. Your saves, backups and logs live in Files > On My iPhone > Pocket Garage.

## What works
- Open a save from Files, edit it, export it through the share sheet.
- Xbox cloud saves: in progress. Check Xbox account signs in with a Microsoft code (shown in the app; you enter it
  on microsoft.com/link in Safari, so Pocket Garage never sees your password). The sign-in is kept in the iOS
  Keychain on this iPhone only. Download lists GTA VI's cloud saves and opens them in the editor (tested offline
  against a stand-in for Xbox Live, not yet against the real service). Sign out of Xbox (next to Check Xbox account)
  forgets the Keychain sign-in.
- Send to Xbox (experimental, untested against the real service): only when you press it. It backs up all your
  cloud saves first (kept in Files under xbox-cloud/transfers), sends only the saves you edited, then reads them
  back byte for byte. Restore backup and Restore an older save put a backup back and check it the same way. If Xbox
  refuses an upload, or what it reads back differs, uploads stop until you reopen Pocket Garage, nothing is retried
  by itself, and the Send back step shows Xbox's exact answer (status, service code, XErr, message).

## Known limits
- Folder pickers don't work on iOS; pick single files instead.
- iOS stops the engine a while after the app goes to the background. A running job (such as an Xbox download) gets
  the short time iOS allows (often about 30 seconds) to finish; keep the app open for longer ones.

## Building
See `.github/workflows/ios.yml`. In short: `ios/scripts/fetch_python.sh`, `ios/scripts/prepare_bundle.sh iphoneos`,
`cd ios && xcodegen generate`, then build the `PocketGarage` scheme. The app icon is drawn by `ios/tools/make_icon.py`.
