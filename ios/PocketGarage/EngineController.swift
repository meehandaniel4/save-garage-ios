// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// Starts the Save Garage engine (Python, unchanged) on 127.0.0.1 and tells the UI when its page can be loaded.
import Foundation
import SwiftUI
import UIKit
import Security

final class EngineController: ObservableObject {
    static let shared = EngineController()

    enum State: Equatable {
        case starting(String)
        case ready(URL)
        case failed(String)
    }

    @Published private(set) var state: State = .starting("Loading Python…")

    private var started = false
    private(set) var port: Int = 0
    private(set) var token: String = ""
    private var backgroundTask: UIBackgroundTaskIdentifier = .invalid

    let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    var dataFolder: URL { documents.appendingPathComponent("SaveGarage", isDirectory: true) }
    var logFolder: URL { documents.appendingPathComponent("Logs", isDirectory: true) }
    var logURL: URL { logFolder.appendingPathComponent("engine.log") }

    var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }

    func start() {
        guard !started else { return }
        started = true
        DeviceCodeSheet.shared.install()    // the Xbox sign-in's code sheet (Phase 3), before the engine can ask for it
        let bundle = Bundle.main.bundleURL
        let sgRoot = bundle.appendingPathComponent("savegarage", isDirectory: true)
        let pythonHome = bundle.appendingPathComponent("python", isDirectory: true)
        let boot = bundle.appendingPathComponent("app/pg_boot.py")
        guard FileManager.default.fileExists(atPath: boot.path),
              FileManager.default.fileExists(atPath: sgRoot.appendingPathComponent("engine/app.py").path) else {
            state = .failed("The engine files are missing from this build.")
            return
        }
        try? FileManager.default.createDirectory(at: dataFolder, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: logFolder, withIntermediateDirectories: true)
        redirectOutputToLog()

        guard let freePort = EngineController.freeLoopbackPort() else {
            state = .failed("No free local port was found for the editor.")
            return
        }
        port = freePort
        token = EngineController.randomToken()

        let version = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "0"
        let shellVersion = version.filter { $0.isNumber || $0 == "." }
        var env: [String: String] = [
            "SAVEGARAGE_INPROC": "1",
            "SAVEGARAGE_HTTP": "python",
            "SAVEGARAGE_DATA": dataFolder.path,
            "SAVEGARAGE_PORT": String(port),
            "SAVEGARAGE_HOST": "127.0.0.1",
            "SAVEGARAGE_TOKEN": token,
            "SAVEGARAGE_NO_BROWSER": "1",
            "SAVEGARAGE_SHELL": "ios/" + (shellVersion.isEmpty ? "0" : shellVersion),
            "PG_SG_ROOT": sgRoot.path,
            "PYTHONUNBUFFERED": "1",
            "HOME": NSHomeDirectory(),
            "TMPDIR": NSTemporaryDirectory(),
        ]
        let certifi = pythonHome.appendingPathComponent("lib/python3.13/site-packages/certifi/cacert.pem")
        if FileManager.default.fileExists(atPath: certifi.path) {
            env["SSL_CERT_FILE"] = certifi.path
        }
        let appDir = bundle.appendingPathComponent("app", isDirectory: true)
        PythonHost.start(withBootScript: boot.path,
                         pythonHome: pythonHome.path,
                         searchPaths: [appDir.path],
                         environment: env) { [weak self] code in
            DispatchQueue.main.async {
                self?.state = .failed("The engine stopped (exit code \(code)). The engine log says why.")
            }
        }
        waitForEngine(deadline: Date().addingTimeInterval(90))
    }

    /// Polls /api/state with the session token until the engine answers.
    private func waitForEngine(deadline: Date) {
        if case .failed = state { return }
        var req = URLRequest(url: baseURL.appendingPathComponent("api/state"))
        req.setValue(token, forHTTPHeaderField: "X-SaveGarage-Token")
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req) { [weak self] _, response, _ in
            guard let self = self else { return }
            DispatchQueue.main.async {
                if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    var c = URLComponents(url: self.baseURL, resolvingAgainstBaseURL: false)!
                    c.path = "/"
                    c.queryItems = [URLQueryItem(name: "sg_token", value: self.token)]
                    self.state = .ready(c.url!)
                } else if Date() > deadline {
                    self.state = .failed("The engine didn't answer within 90 seconds.")
                } else {
                    if case .starting = self.state { self.state = .starting("Starting the editor engine…") }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.waitForEngine(deadline: deadline) }
                }
            }
        }.resume()
    }

    /// Is the engine still answering? (iOS may close its listening socket while the app is suspended.)
    func checkAlive(_ done: @escaping (Bool) -> Void) {
        guard port != 0 else { return done(false) }
        var req = URLRequest(url: baseURL.appendingPathComponent("api/state"))
        req.setValue(token, forHTTPHeaderField: "X-SaveGarage-Token")
        req.timeoutInterval = 3
        URLSession.shared.dataTask(with: req) { _, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { done(ok) }
        }.resume()
    }

    func scenePhaseChanged(_ phase: ScenePhase) {
        switch phase {
        case .background:
            // Ask iOS for a little time so a job in progress (an Xbox download, an export) can finish instead of
            // freezing part way, and give it back as soon as no job runs (watchJobInBackground).
            if backgroundTask == .invalid {
                backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "engine-job") { [weak self] in
                    self?.endBackgroundTask()       // iOS's time is up: end it now, or iOS ends the app
                }
                watchJobInBackground()
            }
        case .active:
            endBackgroundTask()
            if case .ready = state {
                checkAlive { [weak self] ok in
                    if !ok {
                        self?.state = .failed("iOS stopped the editor engine while the app was in the background.")
                    }
                }
            }
        default:
            break
        }
    }

    private func endBackgroundTask() {
        if backgroundTask != .invalid {
            UIApplication.shared.endBackgroundTask(backgroundTask)
            backgroundTask = .invalid
        }
    }

    /// While the app is in the background with time from iOS: asks the engine every 2 s whether a job is still running
    /// (/api/state's job.status) and ends the background task once none is, so iOS can suspend the app cleanly. A job
    /// that is still running keeps it until iOS's time runs out (the expiration handler) or the app comes back.
    private func watchJobInBackground() {
        guard backgroundTask != .invalid, port != 0 else { return }
        var req = URLRequest(url: baseURL.appendingPathComponent("api/state"))
        req.setValue(token, forHTTPHeaderField: "X-SaveGarage-Token")
        req.timeoutInterval = 3
        URLSession.shared.dataTask(with: req) { [weak self] data, response, _ in
            let answered = (response as? HTTPURLResponse)?.statusCode == 200
            let running = EngineController.jobRunning(data)
            DispatchQueue.main.async {
                guard let self = self, self.backgroundTask != .invalid else { return }
                if answered && !running {
                    self.endBackgroundTask()
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.watchJobInBackground() }
                }
            }
        }.resume()
    }

    /// Whether an /api/state answer says a job is running ({"job": {"status": "running", ...}, ...}).
    static func jobRunning(_ data: Data?) -> Bool {
        guard let data = data,
              let state = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let job = state["job"] as? [String: Any] else { return false }
        return (job["status"] as? String) == "running"
    }

    /// stdout and stderr (the engine's own log lines) go to Documents/Logs/engine.log; the last run's log is kept.
    private func redirectOutputToLog() {
        let fm = FileManager.default
        let previous = logFolder.appendingPathComponent("engine.previous.log")
        if fm.fileExists(atPath: logURL.path) {
            try? fm.removeItem(at: previous)
            try? fm.moveItem(at: logURL, to: previous)
        }
        fm.createFile(atPath: logURL.path, contents: nil)
        freopen(logURL.path, "a", stdout)
        freopen(logURL.path, "a", stderr)
        setvbuf(stdout, nil, _IOLBF, 0)
        setvbuf(stderr, nil, _IONBF, 0)
    }

    static func freeLoopbackPort() -> Int? {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        guard bound == 0 else { return nil }
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        guard named == 0 else { return nil }
        return Int(UInt16(bigEndian: addr.sin_port))
    }

    static func randomToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 36)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
