import SwiftUI
import PhotosUI

struct ImportView: View {
    @Bindable var model: AppModel
    @State private var item: PhotosPickerItem?
    @State private var playback: PlaybackController?
    @State private var completedURL: URL?
    @State private var disclosureAccepted = false
    @State private var importError: String?
    @State private var importing = false
    var body: some View {
        let pickerTitle = model.source == nil ? "Choose a swing video" : "Choose another video"
        Group {
            if let completed = model.completed, let completedURL {
                ResultsView(saved:completed,videoURL:completedURL,store:model.store) {
                    model.completed = nil; self.completedURL = nil
                }
            } else {
                Form {
                    Section {
                        PhotosPicker(selection:$item,matching:.videos,preferredItemEncoding:.current) {
                            Label(pickerTitle,systemImage:"photo.on.rectangle")
                        }.disabled(model.busy || importing).accessibilityIdentifier("chooseVideo")
                        Text("Aim for about three seconds, from address through finish. Keep the golfer and club visible, with a steady camera.").font(.caption).foregroundStyle(.secondary)
                    }
                    if let metadata = model.sourceMetadata, let playback {
                        Section("Preview & trim") {
                            SwingVideoPlayer(playback:playback,metadata:metadata)
                            Text(String(format:"Selected: %.2f–%.2f s · %.2f seconds",model.trimStart,model.trimEnd,model.trimEnd-model.trimStart)).font(.caption.monospacedDigit())
                            Slider(value:$model.trimStart,in:0...max(0.001,model.trimEnd-0.5)) { Text("Trim start") }.accessibilityLabel("Trim start").disabled(model.busy)
                                .onChange(of:model.trimStart) { _,time in playback.seek(time) }
                            Slider(value:$model.trimEnd,in:min(metadata.duration,model.trimStart+0.5)...max(metadata.duration,model.trimStart+0.5)) { Text("Trim end") }.accessibilityLabel("Trim end").disabled(model.busy)
                                .onChange(of:model.trimEnd) { _,time in playback.seek(time) }
                            Text("Allow 0.5–12 seconds. Original capture speed may differ from playback speed; physical tempo is withheld when unknown.").font(.caption).foregroundStyle(.secondary)
                        }
                        Section("Swing context") {
                            Picker("Camera",selection:$model.context.camera_angle) { options(["unknown","down_the_line","face_on","other"]) }
                            Picker("Handedness",selection:$model.context.handedness) { options(["unknown","right","left"]) }
                            Picker("Club",selection:$model.context.club_type) { options(["unknown","driver","fairway_wood","hybrid","iron","wedge"]) }
                            TextField("Specific club (optional)",text:$model.context.specific_club)
                            TextField("What would you like to improve?",text:$model.context.concern,axis:.vertical)
                            DisclosureGroup("Optional details") {
                                TextField("Handicap",value:$model.context.handicap,format:.number).keyboardType(.numbersAndPunctuation)
                                TextField("Typical miss",text:$model.context.typical_miss)
                                TextField("Observed ball flight",text:$model.context.ball_flight)
                                TextField("Strike quality",text:$model.context.strike_quality)
                                TextField("Additional notes",text:$model.context.notes,axis:.vertical)
                            }
                        }.disabled(model.busy)
                        Section {
                            if model.settings.mock {
                                Label("Simulated analysis runs on this device. The report is an interface example, not an assessment of your swing.",systemImage:"flask").font(.subheadline).foregroundStyle(.orange)
                            } else {
                                Text("Live analysis sends your trimmed video, swing context and body landmarks to your configured backend and OpenAI. API usage may incur charges. Your video is removed from backend temporary storage after processing; OpenAI file deletion is requested on completion or failure.").font(.caption)
                                Toggle("I understand and want a live analysis",isOn:$disclosureAccepted).disabled(model.busy)
                            }
                            if model.busy {
                                HStack { ProgressView(); Text(model.stage) }
                                Button("Cancel analysis",role:.cancel) { model.cancel() }
                            } else {
                                Button(model.error == nil ? "Analyze swing" : "Retry analysis") { playback.player.pause(); model.analyze() }
                                    .disabled(!canAnalyze).accessibilityIdentifier("runAnalysis")
                            }
                        }
                    }
                    if importing { Section { ProgressView("Importing video from Photos") } }
                    if model.busy && model.source == nil { Section { ProgressView(model.stage) } }
                    if let error = model.error ?? importError { Section { Text(error).foregroundStyle(.red) } }
                }.navigationTitle("New swing").navigationBarTitleDisplayMode(.inline).navigationBarBackButtonHidden(model.busy)
            }
        }
        .task(id:item) {
            guard let item else { return }
            importing = true
            defer { importing = false }
            do {
                importError = nil
                guard let movie = try await item.loadTransferable(type:ImportedMovie.self) else { throw SwingError.message("Could not import the video. Download the original in Photos and retry.") }
                await model.importMovie(movie.url)
                if let url = model.source { playback = PlaybackController(url:url) }
            } catch is CancellationError {} catch { importError = error.localizedDescription }
        }
        .task { if let url = model.source { playback = PlaybackController(url:url) } }
        .onChange(of:model.source) { _,url in
            if let url { playback = PlaybackController(url:url) }
        }
        .onChange(of:model.completed?.id) { _,id in
            if let id { Task { completedURL = await model.store.videoURL(id) } }
        }
        .onDisappear { playback?.player.pause() }
    }
    private var canAnalyze: Bool {
        !importing && model.trimEnd-model.trimStart >= 0.5 && model.trimEnd-model.trimStart <= 12 && (model.settings.mock || disclosureAccepted)
    }
    private func options(_ values: [String]) -> some View { ForEach(values,id: \.self) { Text($0.displayName).tag($0) } }
}
