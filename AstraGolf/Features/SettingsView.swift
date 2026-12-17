import SwiftUI

struct SettingsView: View {
    @Bindable var settings: DeveloperSettings
    let diagnostics: Diagnostics?
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        Form {
            Section("Connection") {
                TextField("Backend base URL",text:$settings.backendURL).textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                Text("Simulator: http://localhost:8000. For a physical iPhone, use your Mac’s private LAN address or .local hostname on the same network.").font(.caption).foregroundStyle(.secondary)
                Toggle("Mock Analysis",isOn:$settings.mock)
                Text(settings.mock ? "Local fixture only. No backend or API key required." : "Live analysis sends video to your backend and OpenAI. No API key is stored in the app.").font(.caption).foregroundStyle(.secondary)
            }
            Section("Experiment") {
                Picker("Analysis mode",selection:$settings.mode) {
                    Text("N · Native video only (Astra)").tag("N")
                    Text("A · Native video + timing tools").tag("A")
                    Text("B · Video + measurements").tag("B")
                    Text("C · Full coaching tools").tag("C")
                }
                Picker("Reasoning effort",selection:$settings.reasoning) {
                    ForEach(["low","medium","high","xhigh","max"],id: \.self) { Text($0.capitalized).tag($0) }
                }
                Text(settings.mode == "N" ? "Astra watches the clip with its own video understanding: no measurement tools, skeleton data or coaching library." : "Comparison mode: Astra works with the backend's function tools.").font(.caption).foregroundStyle(.secondary)
                Text("Each live run analyzes one mode only. Reanalysis starts a new request and may incur additional cost.").font(.caption).foregroundStyle(.secondary)
            }
            Section("Last analysis") {
                if let diagnostics { DiagnosticsView(diagnostics:diagnostics) }
                else { Text("No analysis yet.").foregroundStyle(.secondary) }
                Text("Export JSON from any saved swing report to inspect evidence, usage and tool activity.").font(.caption)
            }
        }.navigationTitle("Developer settings").toolbar { Button("Done") { dismiss() } }
    }
}
