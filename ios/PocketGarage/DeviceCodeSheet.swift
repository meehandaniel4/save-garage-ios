// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// The Xbox sign-in's code sheet (Phase 3). engine/xbox_cloud/ios_auth.py calls pocketgarage_show_device_code /
// pocketgarage_hide_device_code (PythonHost.m), which post the notifications observed here. The code and the link are
// shown on screen only: never logged. Cancel sets the flag the Python wait polls (pocketgarage_device_code_cancel).
//
// The sign-in page opens in Safari inside the app (SFSafariViewController): Pocket Garage stays in the foreground, so
// iOS doesn't suspend the engine while it waits for the code, and the app can't see the page (or the password typed
// there).
import SafariServices
import SwiftUI
import UIKit

final class DeviceCodeSheet {
    static let shared = DeviceCodeSheet()

    private var installed = false
    private weak var presented: UIViewController?

    /// Called once at launch (EngineController.start), before the engine can ask for a sign-in.
    func install() {
        guard !installed else { return }
        installed = true
        let center = NotificationCenter.default
        center.addObserver(forName: Notification.Name(PocketGarageDeviceCodeShowNotification), object: nil, queue: .main) { [weak self] note in
            guard let code = note.userInfo?["code"] as? String,
                  let link = note.userInfo?["url"] as? String,
                  let url = URL(string: link), url.scheme == "https" else { return }
            self?.show(code: code, url: url)
        }
        center.addObserver(forName: Notification.Name(PocketGarageDeviceCodeHideNotification), object: nil, queue: .main) { [weak self] _ in
            self?.hide(animated: true)
        }
    }

    private func show(code: String, url: URL) {
        hide(animated: false)
        let view = DeviceCodeView(code: code, onOpen: { [weak self] in
            self?.openPage(url)
        }, onCancel: { [weak self] in
            pocketgarage_device_code_cancel()
            self?.hide(animated: true)
        })
        let host = UIHostingController(rootView: view)
        host.isModalInPresentation = true          // no swipe-away: Cancel is the way out, so Python always hears it
        host.modalPresentationStyle = .formSheet
        guard let top = DeviceCodeSheet.topController() else { return }
        top.present(host, animated: true)
        presented = host
    }

    private func openPage(_ url: URL) {
        guard let sheet = presented, sheet.presentedViewController == nil else { return }
        let safari = SFSafariViewController(url: url)
        safari.dismissButtonStyle = .done
        sheet.present(safari, animated: true)
    }

    private func hide(animated: Bool) {
        guard let sheet = presented else { return }
        presented = nil
        // from the controller under the sheet, so the in-app Safari page on top of it goes too
        if let below = sheet.presentingViewController {
            below.dismiss(animated: animated)
        } else {
            sheet.dismiss(animated: animated)
        }
    }

    private static func topController() -> UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let windows = scenes.flatMap { $0.windows }
        var top = (windows.first { $0.isKeyWindow } ?? windows.first)?.rootViewController
        while let next = top?.presentedViewController, !next.isBeingDismissed { top = next }
        return top
    }
}

struct DeviceCodeView: View {
    let code: String
    let onOpen: () -> Void
    let onCancel: () -> Void
    @State private var copied = false

    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "key.fill")
                .font(.system(size: 34))
                .foregroundColor(.green)
            Text("Sign in to Xbox")
                .font(.title2.bold())
            Text("Open Microsoft's sign-in page, sign in with the account that plays GTA VI, then enter this code.")
                .font(.subheadline)
                .multilineTextAlignment(.center)
                .foregroundColor(.secondary)
            Text(code)
                .font(.system(size: 38, weight: .bold, design: .monospaced))
                .kerning(2)
                .textSelection(.enabled)
                .padding(.vertical, 10)
                .padding(.horizontal, 18)
                .background(RoundedRectangle(cornerRadius: 12).fill(Color.primary.opacity(0.08)))
                .accessibilityLabel("Sign-in code \(code.map { String($0) }.joined(separator: " "))")
            Button {
                // on this device only, and gone after 15 minutes (the code's own life)
                UIPasteboard.general.setItems([["public.utf8-plain-text": code]],
                                              options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(900)])
                copied = true
            } label: {
                Label(copied ? "Copied" : "Copy code", systemImage: copied ? "checkmark" : "doc.on.doc")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
            Button(action: onOpen) {
                Label("Open sign-in page", systemImage: "safari")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            Text("Copy the code, open the page and paste it there. Pocket Garage never sees your password; this closes by itself once you've signed in.")
                .font(.footnote)
                .multilineTextAlignment(.center)
                .foregroundColor(.secondary)
            Button("Cancel", role: .cancel, action: onCancel)
                .padding(.top, 4)
        }
        .padding(28)
        .frame(maxWidth: 460)
    }
}
