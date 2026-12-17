import XCTest
@testable import SwingLabCore

final class SwingLabCoreTests: XCTestCase {
    typealias V = SwingMeasurementService.Vector
    func fixture() throws -> SwingReport {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        return try JSONDecoder().decode(SwingReport.self, from: Data(contentsOf: root.appendingPathComponent("shared/fixtures/mock-report.json")))
    }
    func testVisionCoordinateConversion() {
        XCTAssertEqual(SwingMeasurementService.orientedPoint(visionX: 0.25, visionY: 0.8).x, 0.25)
        XCTAssertEqual(SwingMeasurementService.orientedPoint(visionX: 0.25, visionY: 0.8).y, 0.2, accuracy: 1e-9)
    }
    func testAspectAndLetterboxing() {
        let rect = SwingMeasurementService.videoRect(width: 1920, height: 1080, containerWidth: 400, containerHeight: 400)
        XCTAssertEqual(rect.width, 400); XCTAssertEqual(rect.height, 225); XCTAssertEqual(rect.y, 87.5)
        let portrait = SwingMeasurementService.videoRect(width: 1080, height: 1920, containerWidth: 400, containerHeight: 400)
        XCTAssertEqual(portrait.x, 87.5)
        let point = SwingMeasurementService.vector(Landmark(id: "nose", x: 0.5, y: 0.5, confidence: 1), width: 2000, height: 1000)
        XCTAssertEqual(point, V(x: 1, y: 0.5))
    }
    func testGeometry() throws {
        XCTAssertEqual(SwingMeasurementService.distance(V(x: 0,y: 0), V(x: 3,y: 4)), 5)
        XCTAssertEqual(try XCTUnwrap(SwingMeasurementService.jointAngle(V(x: 0,y: 1), V(x: 0,y: 0), V(x: 1,y: 0))), 90, accuracy: 1e-9)
        XCTAssertNil(SwingMeasurementService.jointAngle(V(x: 0,y: 0), V(x: 0,y: 0), V(x: 1,y: 0)))
        XCTAssertEqual(SwingMeasurementService.signedInclination(V(x: 0,y: 0), V(x: 1,y: -1)), -45)
        XCTAssertEqual(SwingMeasurementService.signedInclination(V(x: 0,y: 0), V(x: 1,y: 1)), 45)
        XCTAssertEqual(SwingMeasurementService.normalizedDisplacement(V(x: 0,y: 0), V(x: 3,y: 4), reference: 10), 0.5)
        XCTAssertNil(SwingMeasurementService.normalizedDisplacement(V(x: 0,y: 0), V(x: 3,y: 4), reference: 0))
    }
    func testInterpolationAndDirection() {
        XCTAssertEqual(SwingMeasurementService.interpolate(V(x: 0,y: 0), at: 0, V(x: 1,y: 1), at: 0.05, time: 0.025), V(x: 0.5,y: 0.5))
        XCTAssertNil(SwingMeasurementService.interpolate(V(x: 0,y: 0), at: 0, V(x: 1,y: 1), at: 1, time: 0.5))
        XCTAssertEqual(SwingMeasurementService.movementDirection(V(x: 0,y: 0), V(x: 0,y: 1)), 90)
    }
    func testPoseConfidenceAndAlignment() {
        let frame = PoseFrame(timestamp: 0.5, frame_id: "frame-30", landmarks: [Landmark(id: "nose", x: 0.5, y: 0.2, confidence: 0.4)], quality: "partial")
        let poses = PoseSeries(frames: [frame])
        XCTAssertNotNil(poses.nearest(to: 0.55))
        XCTAssertNil(poses.nearest(to: 0.7))
        XCTAssertNil(frame.point("nose"))
        XCTAssertNotNil(frame.point("nose", threshold: 0.3))
        XCTAssertNil(PoseSeries(frames: [PoseFrame(timestamp: 0, frame_id: "x", landmarks: [], quality: "ambiguous")]).nearest(to: 0))
    }
    func testSharedContractDecodingAndRoundTrip() throws {
        let report = try fixture()
        XCTAssertEqual(report.schema_version, "1.0")
        XCTAssertEqual(report.positions.count, 10)
        XCTAssertNoThrow(try report.validate(duration: 3))
        let decoded = try JSONDecoder().decode(SwingReport.self, from: JSONEncoder().encode(report))
        XCTAssertEqual(decoded.evidence.first?.timestamp, 2.7)
    }
    func testNativeReportDecodingAndBackwardCompatibility() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        var native = try JSONDecoder().decode(SwingReport.self, from: Data(contentsOf: root.appendingPathComponent("shared/fixtures/mock-report-native.json")))
        XCTAssertEqual(native.schema_version, "1.1")
        XCTAssertFalse(try XCTUnwrap(native.native).coach_notes.isEmpty)
        XCTAssertEqual(native.native?.body.items.count, 8)
        XCTAssertNoThrow(try native.validate(duration: 3))
        native.native?.scaleTimes(by: 0.5)
        XCTAssertEqual(native.native?.key_moments.first?.timestamp, 0.75)
        let decoded = try JSONDecoder().decode(SwingReport.self, from: JSONEncoder().encode(native))
        XCTAssertEqual(decoded.native?.capture.filming_tips, native.native?.capture.filming_tips)
        XCTAssertNil(try fixture().native)  // 1.0 reports have no native block.
        native.native = nil
        XCTAssertThrowsError(try native.validate(duration: 3))  // 1.1 requires it.
        // Diagnostics saved before video_execution/rounds existed still decode.
        let old = #"{"model":"m","prompt_version":"p","schema_version":"1.0","mode":"C","reasoning_effort":"high","simulated":false,"latency_seconds":1,"response_ids":[],"input_tokens":0,"cached_input_tokens":0,"output_tokens":0,"reasoning_tokens":0,"video_reads":[],"tool_calls":[],"warnings":[],"validation_issues":[]}"#
        XCTAssertNil(try JSONDecoder().decode(Diagnostics.self, from: Data(old.utf8)).rounds)
    }
    func testEvidenceTimestampValidation() throws {
        var report = try fixture()
        report.evidence[0].timestamp = 9
        XCTAssertThrowsError(try report.validate(duration: 3))
        report = try fixture()
        report.positions[0].timestamp = 2.9
        XCTAssertThrowsError(try report.validate(duration: 3))
    }
    func testLocalPersistenceAndDeletion() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let source = root.appendingPathComponent("source.mp4")
        try Data("synthetic-video-bytes".utf8).write(to: source)
        let store = SwingStore(root: root.appendingPathComponent("history"))
        let saved = try await store.save(video: source, thumbnail: nil, context: SwingContext(), metadata: VideoMetadata(duration: 3, width: 1920, height: 1080, nominal_fps: 60, effective_fps: 60), poses: PoseSeries(), report: fixture(), diagnostics: Diagnostics(model: "mock", mode: "C", reasoning_effort: "high", simulated: true))
        let loaded = try await store.list()
        XCTAssertEqual(loaded.map(\.id), [saved.id])
        let video = await store.videoURL(saved.id)
        XCTAssertEqual(try Data(contentsOf: video), Data("synthetic-video-bytes".utf8))
        let exported = try await store.export(saved)
        defer { try? FileManager.default.removeItem(at: exported) }
        XCTAssertEqual(try JSONDecoder().decode(SavedSwing.self, from: Data(contentsOf: exported)).id, saved.id)
        try await store.delete(saved.id)
        XCTAssertFalse(FileManager.default.fileExists(atPath: video.path))
        let remaining = try await store.list()
        XCTAssertTrue(remaining.isEmpty)
    }
}
