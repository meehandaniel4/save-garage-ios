// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// The full-screen WKWebView that shows the engine's page, with the iOS download bridge (ios-shell.js):
// a file the page offers goes to the share sheet, where "Save to Files" keeps it. Opening a save uses the page's own
// file inputs, which WKWebView answers with the system document picker.
import SwiftUI
import UIKit
import WebKit

struct EngineWebView: UIViewRepresentable {
    let startURL: URL

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let ucc = WKUserContentController()
        var prelude = ""
        if let url = Bundle.main.url(forResource: "ios-mobile", withExtension: "css"),
           let css = try? String(contentsOf: url, encoding: .utf8),
           let json = try? JSONSerialization.data(withJSONObject: [css]),
           let arr = String(data: json, encoding: .utf8) {
            prelude = "window.__pgMobileCSS = \(arr)[0];\n"
        }
        if let every = Self.tourSeconds {
            prelude += "window.__pgTour = {every: \(every)};\n"
        }
        // Page diagnostics: script errors and console errors go to Documents/Logs/page.log (no tokens).
        let diag = """
        (function(){
          function post(m){ try { window.webkit.messageHandlers.pocketGarage.postMessage({kind:'log', msg:String(m).slice(0,2000)}); } catch(e){} }
          window.addEventListener('error', function(e){ post('error: ' + e.message + ' @ ' + (e.filename||'') + ':' + (e.lineno||0)); }, true);
          window.addEventListener('unhandledrejection', function(e){ post('unhandled rejection: ' + (e.reason && (e.reason.stack || e.reason.message) || e.reason)); });
          var ce = console.error; console.error = function(){ post('console.error: ' + Array.prototype.join.call(arguments, ' ')); return ce.apply(console, arguments); };
          var cw = console.warn; console.warn = function(){ post('console.warn: ' + Array.prototype.join.call(arguments, ' ')); return cw.apply(console, arguments); };
        })();
        """
        ucc.addUserScript(WKUserScript(source: diag, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        if let url = Bundle.main.url(forResource: "ios-shell", withExtension: "js"),
           let js = try? String(contentsOf: url, encoding: .utf8) {
            ucc.addUserScript(WKUserScript(source: prelude + js, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        ucc.add(context.coordinator, name: "pocketGarage")

        let cfg = WKWebViewConfiguration()
        cfg.userContentController = ucc
        cfg.allowsInlineMediaPlayback = true
        cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
        cfg.websiteDataStore = .default()
        let version = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "0"
        cfg.applicationNameForUserAgent = "PocketGarage/" + version

        let web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.allowsLinkPreview = false
        web.allowsBackForwardNavigationGestures = false
        web.isOpaque = false
        web.backgroundColor = UIColor(red: 0x10 / 255, green: 0x0f / 255, blue: 0x27 / 255, alpha: 1)
        web.scrollView.contentInsetAdjustmentBehavior = .automatic
        if #available(iOS 16.4, *) { web.isInspectable = true }
        context.coordinator.webView = web
        web.load(URLRequest(url: startURL))
        return web
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    /// CI screenshots (ios/scripts/sim_smoke.sh): `xcrun simctl launch <device> <bundle> -PGTour 1` turns on a short tour
    /// of the page (ios-shell.js), one stop every few seconds (`-PGTourEvery <seconds>`, 8 by default). Launch arguments
    /// land in UserDefaults' argument domain for that launch only, so a normal launch never runs it.
    static var tourSeconds: Int? {
        let defaults = UserDefaults.standard
        guard defaults.bool(forKey: "PGTour") else { return nil }
        let every = defaults.integer(forKey: "PGTourEvery")
        return every > 0 ? min(max(every, 3), 60) : 8
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
        weak var webView: WKWebView?
        private var downloads: [ObjectIdentifier: URL] = [:]

        private var engineHost: String { "127.0.0.1" }
        private var enginePort: Int { EngineController.shared.port }

        private func isEngine(_ url: URL?) -> Bool {
            guard let url = url else { return false }
            if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { return true }
            return url.host == engineHost && (url.port ?? 80) == enginePort
        }

        // MARK: the page's messages (ios-shell.js)
        func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any], let kind = body["kind"] as? String else { return }
            switch kind {
            case "save":
                let name = (body["name"] as? String) ?? "download"
                let b64 = (body["b64"] as? String) ?? ""
                guard let data = Data(base64Encoded: b64) else {
                    showAlert("Couldn't export", "The file \(name) arrived damaged.")
                    return
                }
                saveAndShare(data: data, name: name)
            case "saveFailed":
                showAlert("Couldn't export", "The page couldn't hand over \((body["name"] as? String) ?? "the file").")
            case "log":
                PageLog.write((body["msg"] as? String) ?? "")
            case "openExternal":
                if let s = body["url"] as? String, let url = URL(string: s), ["https", "http", "mailto"].contains(url.scheme ?? "") {
                    UIApplication.shared.open(url)
                }
            default:
                break
            }
        }

        private func exportFolder() -> URL {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("Exports", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            return dir
        }

        private func safeName(_ name: String) -> String {
            let bad = CharacterSet(charactersIn: "/\\:?%*|\"<>\0")
            let cleaned = name.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespaces)
            return cleaned.isEmpty || cleaned == "." || cleaned == ".." ? "download" : cleaned
        }

        private func saveAndShare(data: Data, name: String) {
            let dir = exportFolder().appendingPathComponent(UUID().uuidString, isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let file = dir.appendingPathComponent(safeName(name))
            do {
                try data.write(to: file, options: .atomic)
                share(file)
            } catch {
                showAlert("Couldn't export", error.localizedDescription)
            }
        }

        private func share(_ file: URL) {
            DispatchQueue.main.async {
                guard let top = Self.topViewController(), let web = self.webView else { return }
                let vc = UIActivityViewController(activityItems: [file], applicationActivities: nil)
                if let pop = vc.popoverPresentationController {
                    pop.sourceView = web
                    pop.sourceRect = CGRect(x: web.bounds.midX, y: web.bounds.midY, width: 1, height: 1)
                    pop.permittedArrowDirections = []
                }
                top.present(vc, animated: true)
            }
        }

        /// CI tour, stepped by ios/scripts/sim_smoke.sh: each time the script creates Documents/Logs/tour-next (a host
        /// path on the simulator), the page takes its next stop. The script then waits for that stop's page.log line
        /// before its screenshot, so a slow screenshot can't fall behind the tour. Only runs with -PGTour 1.
        private var tourTimer: Timer?
        private func startTourWatch(_ webView: WKWebView) {
            guard tourTimer == nil else { return }
            let next = EngineController.shared.logFolder.appendingPathComponent("tour-next")
            tourTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak webView] _ in
                guard let webView = webView, FileManager.default.fileExists(atPath: next.path) else { return }
                try? FileManager.default.removeItem(at: next)
                webView.evaluateJavaScript("window.__pgTourNext && window.__pgTourNext()", completionHandler: nil)
            }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            PageLog.write("loaded \(PageLog.scrub(webView.url?.absoluteString ?? "?"))")
            if EngineWebView.tourSeconds != nil { startTourWatch(webView) }
            for delay in [2.0, 15.0] {
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                    webView.evaluateJavaScript("[document.readyState, document.title, (document.body && document.body.innerText || '').length, document.querySelectorAll('*').length, innerWidth + 'x' + innerHeight].join(' | ')") { result, error in
                        PageLog.write("after \(Int(delay))s: " + ((result as? String) ?? "js error \(error?.localizedDescription ?? "?")"))
                    }
                }
            }
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            PageLog.write("navigation failed: \(error.localizedDescription)")
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            PageLog.write("page didn't load: \(error.localizedDescription)")
        }

        // MARK: navigation: the engine's page stays here, anything else opens in Safari
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if action.shouldPerformDownload {
                decisionHandler(.download)
                return
            }
            if isEngine(action.request.url) {
                decisionHandler(.allow)
            } else {
                if let url = action.request.url, ["https", "http", "mailto"].contains(url.scheme ?? "") {
                    UIApplication.shared.open(url)
                }
                decisionHandler(.cancel)
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            let http = response.response as? HTTPURLResponse
            let disposition = (http?.value(forHTTPHeaderField: "Content-Disposition") ?? "").lowercased()
            if disposition.hasPrefix("attachment") || !response.canShowMIMEType {
                decisionHandler(.download)
            } else {
                decisionHandler(.allow)
            }
        }

        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            download.delegate = self
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            download.delegate = self
        }

        func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                      completionHandler: @escaping (URL?) -> Void) {
            let dir = exportFolder().appendingPathComponent(UUID().uuidString, isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let file = dir.appendingPathComponent(safeName(suggestedFilename))
            downloads[ObjectIdentifier(download)] = file
            completionHandler(file)
        }

        func downloadDidFinish(_ download: WKDownload) {
            if let file = downloads.removeValue(forKey: ObjectIdentifier(download)) { share(file) }
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            downloads.removeValue(forKey: ObjectIdentifier(download))
            showAlert("Download failed", error.localizedDescription)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            PageLog.write("web content process ended; reloading")
            webView.reload()
        }

        // MARK: window.open, alert(), confirm() and prompt()
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url {
                if isEngine(url) { webView.load(action.request) }
                else if ["https", "http", "mailto"].contains(url.scheme ?? "") { UIApplication.shared.open(url) }
            }
            return nil
        }

        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let a = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            a.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            present(a, orElse: completionHandler)
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let a = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            a.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
            a.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
            present(a, orElse: { completionHandler(false) })
        }

        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
            let a = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
            a.addTextField { $0.text = defaultText }
            a.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(nil) })
            a.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(a.textFields?.first?.text) })
            present(a, orElse: { completionHandler(nil) })
        }

        private func present(_ vc: UIViewController, orElse fallback: @escaping () -> Void) {
            guard let top = Self.topViewController() else { return fallback() }
            top.present(vc, animated: true)
        }

        private func showAlert(_ title: String, _ message: String) {
            DispatchQueue.main.async {
                let a = UIAlertController(title: title, message: message, preferredStyle: .alert)
                a.addAction(UIAlertAction(title: "OK", style: .default))
                Self.topViewController()?.present(a, animated: true)
            }
        }

        static func topViewController() -> UIViewController? {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            let window = scenes.flatMap { $0.windows }.first { $0.isKeyWindow } ?? scenes.first?.windows.first
            var top = window?.rootViewController
            while let next = top?.presentedViewController { top = next }
            return top
        }
    }
}

/// Documents/Logs/page.log: what the page reports (script errors, load state), with the session token removed.
enum PageLog {
    private static let queue = DispatchQueue(label: "pocketgarage.pagelog")
    private static var started = false

    static func scrub(_ s: String) -> String {
        s.replacingOccurrences(of: "sg_token=[^&\\s]+", with: "sg_token=…", options: .regularExpression)
    }

    static func write(_ message: String) {
        let line = "\(ISO8601DateFormatter().string(from: Date())) \(scrub(message))\n"
        queue.async {
            let url = EngineController.shared.logFolder.appendingPathComponent("page.log")
            let fm = FileManager.default
            if !started {
                started = true
                try? fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try? fm.removeItem(at: url)
            }
            if !fm.fileExists(atPath: url.path) { fm.createFile(atPath: url.path, contents: nil) }
            if let h = try? FileHandle(forWritingTo: url) {
                h.seekToEndOfFile()
                h.write(Data(line.utf8))
                try? h.close()
            }
        }
    }
}
