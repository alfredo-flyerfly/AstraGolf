import SwiftUI

struct ContentView: View {
    @State private var model = AppModel()
    @State private var settingsOpen = false
    @State private var selected: HistorySelection?
    var body: some View {
        NavigationStack {
            List {
                Section {
                    VStack(alignment:.leading,spacing:12) {
                        Label("SEE YOUR SWING CLEARLY",systemImage:"figure.golf").font(.caption.weight(.semibold)).foregroundStyle(.teal)
                        Text("A closer look.\nA clearer next step.").font(.largeTitle.bold())
                        Text("Review your swing with video evidence, body movement and focused practice.").foregroundStyle(.secondary)
                        Button { model.beginNew() } label: { Label("Analyze a Swing",systemImage:"plus.circle.fill").frame(maxWidth:.infinity).padding(.vertical,6) }
                            .buttonStyle(.borderedProminent).tint(.teal).accessibilityIdentifier("analyzeSwing")
                        if model.settings.mock { Label("Mock mode · no video leaves this device",systemImage:"flask").font(.caption).foregroundStyle(.secondary) }
                    }.padding(.vertical,12)
                }.listRowBackground(Color.clear)
                Section("Recent swings") {
                    if model.history.isEmpty {
                        ContentUnavailableView("Your swing library starts here",systemImage:"play.rectangle",description:Text("Choose a short video to explore your first report."))
                    }
                    ForEach(model.history) { saved in
                        Button {
                            Task { selected = HistorySelection(saved: saved, videoURL: await model.store.videoURL(saved.id)) }
                        } label: {
                            HStack(spacing:12) {
                                if let url = model.thumbnails[saved.id], let image = UIImage(contentsOfFile:url.path) {
                                    Image(uiImage:image).resizable().scaledToFill().frame(width:72,height:80).clipped().clipShape(RoundedRectangle(cornerRadius:10))
                                } else { Image(systemName:"figure.golf").frame(width:72,height:80).background(.teal.opacity(0.1),in:RoundedRectangle(cornerRadius:10)) }
                                VStack(alignment:.leading,spacing:5) {
                                    Text(saved.createdAt,format:.dateTime.month().day().hour().minute()).font(.subheadline.bold())
                                    Text("\(saved.context.club_type.displayName) · \(saved.context.camera_angle.displayName)").font(.caption).foregroundStyle(.secondary)
                                    Text(saved.report.findings.first(where: { $0.id == saved.report.primary_improvement })?.title ?? "Swing review").font(.subheadline).lineLimit(2)
                                    if saved.diagnostics.simulated { Text("SIMULATED").font(.caption2.bold()).foregroundStyle(.orange) }
                                }
                            }.foregroundStyle(.primary)
                        }.accessibilityIdentifier("history-\(saved.id)")
                            .swipeActions { Button("Delete",role:.destructive) { Task { await model.delete(saved) } } }
                    }
                }
                if let error = model.error { Section { Text(error).foregroundStyle(.red) } }
            }
            .navigationTitle(AppIdentity.name)
            .toolbar { Button { settingsOpen = true } label: { Image(systemName:"gearshape") }.accessibilityLabel("Developer settings") }
            .navigationDestination(isPresented:$model.showImport) { ImportView(model:model) }
            .sheet(isPresented:$settingsOpen) { NavigationStack { SettingsView(settings:model.settings,diagnostics:model.lastDiagnostics) } }
            .sheet(item:$selected) { selection in
                    NavigationStack {
                        ResultsView(saved:selection.saved,videoURL:selection.videoURL,store:model.store) {
                            selected = nil
                            Task { await model.reanalyze(selection.saved) }
                        }.toolbar { ToolbarItem(placement:.topBarTrailing) { Button("Done") { selected = nil } } }
                    }
            }
            .task {
                await model.refresh()
                #if DEBUG
                if ProcessInfo.processInfo.arguments.contains("--ui-test-video"),
                   let fixture = Bundle.main.url(forResource:"test-video",withExtension:"mp4") {
                    await model.importMovie(fixture)
                }
                #endif
            }
        }.tint(.teal)
    }
}

private struct HistorySelection: Identifiable {
    let saved: SavedSwing
    let videoURL: URL
    var id: UUID { saved.id }
}

extension String {
    var displayName: String { replacingOccurrences(of:"_",with:" ").capitalized }
}
