import SwiftUI
import AVFoundation
import Observation

@MainActor @Observable
final class PlaybackController {
    let player: AVPlayer
    var time = 0.0
    var speed: Float = 0.5
    var playing = false
    // Set only during main-actor initialization, released when the controller dies.
    @ObservationIgnored nonisolated(unsafe) private var observer: Any?
    init(url: URL) {
        player = AVPlayer(url: url)
        observer = player.addPeriodicTimeObserver(forInterval: CMTime(seconds: 1/60, preferredTimescale: 600), queue: .main) { [weak self] time in
            Task { @MainActor in
                guard let self else { return }
                self.time = time.seconds.isFinite ? time.seconds : 0
                self.playing = self.player.rate != 0
            }
        }
    }
    deinit { if let observer { player.removeTimeObserver(observer) } }
    func seek(_ time: Double) {
        player.pause(); playing = false
        player.seek(to: CMTime(seconds: max(0, time), preferredTimescale: 60000), toleranceBefore: .zero, toleranceAfter: .zero)
        self.time = max(0, time)
    }
    func toggle() {
        if player.rate != 0 { player.pause(); playing = false }
        else { player.playImmediately(atRate: speed); playing = true }
    }
    func step(_ direction: Int, timestamps: [Double]) {
        let next = direction > 0 ? timestamps.first(where: { $0 > time+0.0001 }) : timestamps.last(where: { $0 < time-0.0001 })
        if let next { seek(next) }
    }
}

private final class PlayerSurface: UIView {
    override class var layerClass: AnyClass { AVPlayerLayer.self }
    var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
}
private struct PlayerLayerView: UIViewRepresentable {
    let player: AVPlayer
    func makeUIView(context: Context) -> PlayerSurface {
        let view = PlayerSurface(); view.backgroundColor = .black
        view.playerLayer.player = player; view.playerLayer.videoGravity = .resizeAspect
        return view
    }
    func updateUIView(_ view: PlayerSurface, context: Context) { view.playerLayer.player = player }
}

struct SwingVideoPlayer: View {
    @Bindable var playback: PlaybackController
    let metadata: VideoMetadata
    var poses = PoseSeries()
    var cameraAngle = "unknown"
    var addressTime: Double?
    var evidence: Evidence?
    @State private var skeleton = true
    @State private var references = false

    var body: some View {
        VStack(spacing: 10) {
            ZStack {
                PlayerLayerView(player: playback.player)
                PoseOverlay(metadata: metadata, pose: poses.nearest(to: playback.time),
                            address: addressTime.flatMap { poses.nearest(to: $0) }, cameraAngle: cameraAngle,
                            showSkeleton: skeleton, showReferences: references, evidence: activeEvidence)
            }
            .frame(height: 290).clipShape(RoundedRectangle(cornerRadius: 16))
            Slider(value: Binding(get: { min(playback.time, metadata.duration) }, set: { playback.seek($0) }), in: 0...max(0.01, metadata.duration))
                .accessibilityLabel("Video timeline")
            HStack(spacing: 18) {
                Button { playback.step(-1, timestamps: metadata.frame_timestamps) } label: { Image(systemName: "backward.frame.fill") }.accessibilityLabel("Previous captured frame")
                Button { playback.toggle() } label: { Image(systemName: playback.playing ? "pause.fill" : "play.fill").frame(width: 24) }.accessibilityLabel(playback.playing ? "Pause" : "Play")
                Button { playback.step(1, timestamps: metadata.frame_timestamps) } label: { Image(systemName: "forward.frame.fill") }.accessibilityLabel("Next captured frame")
                Text(String(format: "%.3f s", playback.time)).font(.caption.monospacedDigit())
                Spacer(minLength: 0)
                Menu {
                    ForEach([Float(0.25), 0.5, 1], id: \.self) { speed in
                        Button("\(speed.formatted())×") { playback.speed = speed; if playback.playing { playback.player.rate = speed } }
                    }
                } label: { Text("\(playback.speed.formatted())×").font(.subheadline.monospacedDigit()) }
            }
            if !poses.frames.isEmpty {
                HStack {
                    Toggle("Skeleton", isOn: $skeleton)
                    Toggle("Reference lines", isOn: $references)
                }.font(.caption).toggleStyle(.button)
                if skeleton && poses.nearest(to: playback.time) == nil { Text("No reliable pose at this frame").font(.caption).foregroundStyle(.secondary) }
            }
        }
        .onDisappear { playback.player.pause() }
    }
    private var activeEvidence: Evidence? {
        guard references, let evidence else { return nil }
        if let interval = evidence.interval, (interval.start...interval.end).contains(playback.time) { return evidence }
        if let timestamp = evidence.timestamp, abs(playback.time-timestamp) <= 0.075 { return evidence }
        return nil
    }
}

private struct PoseOverlay: View {
    let metadata: VideoMetadata
    let pose: PoseFrame?
    let address: PoseFrame?
    let cameraAngle: String
    let showSkeleton: Bool
    let showReferences: Bool
    let evidence: Evidence?
    private let bones = [("nose","neck"),("neck","left_shoulder"),("neck","right_shoulder"),
                         ("left_shoulder","left_elbow"),("left_elbow","left_wrist"),("right_shoulder","right_elbow"),("right_elbow","right_wrist"),
                         ("left_shoulder","left_hip"),("right_shoulder","right_hip"),("left_hip","right_hip"),
                         ("left_hip","left_knee"),("left_knee","left_ankle"),("right_hip","right_knee"),("right_knee","right_ankle")]
    var body: some View {
        Canvas { context, size in
            let rect = SwingMeasurementService.videoRect(width: Double(metadata.width), height: Double(metadata.height), containerWidth: size.width, containerHeight: size.height)
            func point(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: rect.x+x*rect.width, y: rect.y+y*rect.height) }
            func location(_ p: Landmark) -> CGPoint { point(p.x, p.y) }
            func line(_ a: CGPoint, _ b: CGPoint, color: Color, dashed: Bool = false) {
                var path = Path(); path.move(to: a); path.addLine(to: b)
                context.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: 2, dash: dashed ? [5,4] : []))
            }
            if showSkeleton, let pose {
                for (a,b) in bones {
                    if let left = pose.point(a), let right = pose.point(b) { line(location(left), location(right), color: .mint) }
                }
                for p in pose.landmarks where p.confidence >= 0.5 {
                    let center = location(p)
                    context.fill(Path(ellipseIn: CGRect(x: center.x-3, y: center.y-3, width: 6, height: 6)), with: .color(.white))
                }
            }
            if showReferences {
                if let pose, ["down_the_line","face_on"].contains(cameraAngle) {
                    for (a,b) in [("pelvis_center","shoulder_center"),("left_shoulder","right_shoulder"),("left_hip","right_hip")] {
                        if let a = pose.point(a), let b = pose.point(b) { line(location(a),location(b),color:.orange) }
                    }
                }
                if let address, ["down_the_line","face_on"].contains(cameraAngle), let head = address.point("nose") {
                    let p = location(head)
                    context.stroke(Path(ellipseIn: CGRect(x: p.x-10,y: p.y-10,width:20,height:20)), with: .color(.yellow), lineWidth: 2)
                }
                if cameraAngle == "down_the_line", let hip = address?.point("pelvis_center") {
                    line(point(hip.x,0.25), point(hip.x,0.95),color:.yellow,dashed:true)
                }
                for annotation in evidence?.annotations ?? [] {
                    let locations = annotation.points.isEmpty ? annotation.landmarks.compactMap { pose?.point($0) }.map(location) : annotation.points.map { point($0.x,$0.y) }
                    if annotation.kind == "point" || annotation.kind == "landmark" {
                        for p in locations { context.stroke(Path(ellipseIn: CGRect(x:p.x-5,y:p.y-5,width:10,height:10)),with:.color(.yellow),lineWidth:2) }
                    } else {
                        for pair in zip(locations, locations.dropFirst()) { line(pair.0,pair.1,color:.yellow) }
                    }
                    if let first = locations.first, !annotation.label.isEmpty {
                        context.draw(Text(annotation.label).font(.caption).foregroundColor(.yellow),at:first,anchor:.bottomLeading)
                    }
                }
            }
        }.allowsHitTesting(false)
    }
}
