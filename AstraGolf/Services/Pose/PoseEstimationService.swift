import AVFoundation
import Vision

actor PoseEstimationService {
    func estimate(video: URL, metadata: VideoMetadata, targetFPS: Double = 30) async throws -> PoseSeries {
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 1280, height: 1280)
        generator.requestedTimeToleranceBefore = .zero
        generator.requestedTimeToleranceAfter = .zero
        defer { generator.cancelAllCGImageGeneration() }
        var series = PoseSeries()
        var nextTime = 0.0
        var lastCenter: Landmark?
        var lastTime = -1.0
        var consecutiveFailures = 0
        let joints: [(VNHumanBodyPoseObservation.JointName, String)] = [
            (.nose,"nose"), (.neck,"neck"), (.leftShoulder,"left_shoulder"), (.rightShoulder,"right_shoulder"),
            (.leftElbow,"left_elbow"), (.rightElbow,"right_elbow"), (.leftWrist,"left_wrist"), (.rightWrist,"right_wrist"),
            (.leftHip,"left_hip"), (.rightHip,"right_hip"), (.leftKnee,"left_knee"), (.rightKnee,"right_knee"),
            (.leftAnkle,"left_ankle"), (.rightAnkle,"right_ankle")]
        for (index, time) in metadata.frame_timestamps.enumerated() where time+0.0001 >= nextTime {
            try Task.checkCancellation()
            nextTime = time + 1/max(1, targetFPS)
            do {
                let decoded = try await generator.image(at: CMTime(seconds: time, preferredTimescale: 60000))
                let actual = decoded.actualTime.seconds
                guard actual > lastTime else { continue }
                let frame = try autoreleasepool { () throws -> PoseFrame in
                    let request = VNDetectHumanBodyPoseRequest()
                    try VNImageRequestHandler(cgImage: decoded.image, orientation: .up).perform([request])
                    let observations = request.results ?? []
                    guard observations.count == 1, let person = observations.first else {
                        return PoseFrame(timestamp: actual, frame_id: "frame-\(index)", landmarks: [], quality: observations.isEmpty ? "missing" : "ambiguous")
                    }
                    let detected = try person.recognizedPoints(.all)
                    var points: [Landmark] = joints.compactMap { joint, name in
                        guard let p = detected[joint], p.confidence > 0, (0...1).contains(p.location.x), (0...1).contains(p.location.y) else { return nil }
                        let oriented = SwingMeasurementService.orientedPoint(visionX: p.location.x, visionY: p.location.y)
                        return Landmark(id: name, x: oriented.x, y: oriented.y, confidence: Double(p.confidence))
                    }
                    for (name, left, right) in [("shoulder_center","left_shoulder","right_shoulder"),("pelvis_center","left_hip","right_hip"),("hand_center","left_wrist","right_wrist")] {
                        if let a = points.first(where: { $0.id == left }), let b = points.first(where: { $0.id == right }) {
                            points.append(Landmark(id: name, x: (a.x+b.x)/2, y: (a.y+b.y)/2, confidence: min(a.confidence,b.confidence)))
                        }
                    }
                    let reliable = points.filter { $0.confidence >= 0.5 }
                    var quality = reliable.count >= 13 ? "good" : "partial"
                    if let center = reliable.first(where: { $0.id == "pelvis_center" }) {
                        if let lastCenter, actual-lastTime < 0.15, hypot(center.x-lastCenter.x, center.y-lastCenter.y) > 0.2 { quality = "ambiguous" }
                        if quality != "ambiguous" { lastCenter = center }
                    }
                    return PoseFrame(timestamp: actual, frame_id: "frame-\(index)", landmarks: points, quality: quality)
                }
                series.frames.append(frame)
                lastTime = actual
                consecutiveFailures = 0
            } catch is CancellationError { throw CancellationError() }
            catch {
                consecutiveFailures += 1
                if series.warnings.isEmpty { series.warnings.append("Some frames could not be decoded or measured. Missing intervals are not interpolated.") }
                if consecutiveFailures >= 3 {
                    series.warnings.append("Pose estimation stopped after repeated decoder/Vision failures. Native video analysis can continue.")
                    break
                }
            }
        }
        if series.frames.contains(where: { $0.quality == "ambiguous" }) { series.warnings.append("Multiple people or abrupt subject movement detected; ambiguous samples are excluded from measurements and overlays.") }
        if !series.frames.contains(where: { $0.quality == "good" || $0.quality == "partial" }) { series.warnings.append("No reliable body pose found. Native video analysis remains available.") }
        return series
    }
}
