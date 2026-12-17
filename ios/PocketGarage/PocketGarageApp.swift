// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
import SwiftUI

@main
struct PocketGarageApp: App {
    @StateObject private var engine = EngineController.shared
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(engine)
                .onAppear { engine.start() }
        }
        .onChange(of: scenePhase) { phase in
            engine.scenePhaseChanged(phase)
        }
    }
}

struct RootView: View {
    @EnvironmentObject var engine: EngineController

    var body: some View {
        ZStack {
            Color(red: 0x10 / 255, green: 0x0f / 255, blue: 0x27 / 255).ignoresSafeArea()
            switch engine.state {
            case .starting(let note):
                VStack(spacing: 16) {
                    ProgressView().tint(.white).scaleEffect(1.3)
                    Text("Starting Pocket Garage").font(.headline).foregroundColor(.white)
                    Text(note).font(.footnote).foregroundColor(.white.opacity(0.7))
                }
            case .ready(let url):
                EngineWebView(startURL: url)
            case .failed(let message):
                FailureView(message: message)
            }
        }
        .preferredColorScheme(.dark)
    }
}

struct FailureView: View {
    let message: String
    @State private var sharing = false

    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 44)).foregroundColor(.yellow)
            Text("The editor couldn't start").font(.title3.bold()).foregroundColor(.white)
            Text(message).font(.footnote).foregroundColor(.white.opacity(0.8)).multilineTextAlignment(.center)
            Button("Share the engine log") { sharing = true }
                .buttonStyle(.borderedProminent)
            Text("Close the app fully (swipe it away) and open it again to retry.")
                .font(.caption).foregroundColor(.white.opacity(0.6)).multilineTextAlignment(.center)
        }
        .padding(28)
        .sheet(isPresented: $sharing) {
            ActivitySheet(items: [EngineController.shared.logURL])
        }
    }
}

struct ActivitySheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}
