import XCTest
@testable import AstraGolf

final class MediaPipelineTests: XCTestCase {
    func source() throws -> URL { try XCTUnwrap(Bundle.main.url(forResource: "test-video", withExtension: "mp4")) }
    func testHighFrameRateTrimAndPoseTimeline() async throws {
        let service = VideoProcessingService()
        let original = try await service.metadata(source())
        XCTAssertEqual(original.nominal_fps, 60, accuracy: 0.1)
        XCTAssertEqual(original.frame_timestamps.count, 180)
        let video = try await service.prepare(source(), start: 0.5, end: 2.5)
        let poses = try await PoseEstimationService().estimate(video: video.url, metadata: video.metadata)
        XCTAssertEqual(video.metadata.duration, 2, accuracy: 0.05)
        XCTAssertGreaterThan(video.metadata.effective_fps, 55)
        XCTAssertLessThan(video.metadata.frame_timestamps.first ?? 1, 0.05)
        XCTAssertNotNil(video.thumbnail)
        // Some simulator runtimes do not ship Vision's body-pose weights.
        // Missing inference must be explicit and must not break the video pipeline.
        XCTAssertTrue(!poses.frames.isEmpty || !poses.warnings.isEmpty)
        XCTAssertTrue(poses.frames.allSatisfy { frame in
            frame.timestamp >= 0 && frame.timestamp <= video.metadata.duration &&
            video.metadata.frame_timestamps.contains(where: { abs($0-frame.timestamp) < 0.002 })
        })
        XCTAssertEqual(poses.coordinate_system, "oriented_top_left_normalized")
        await service.removeTemporary(video.url)
        XCTAssertFalse(FileManager.default.fileExists(atPath: video.url.path))
    }
    func testMockFixtureAndValidation() throws {
        let metadata = VideoMetadata(duration: 2, width: 320, height: 240, nominal_fps: 60, effective_fps: 60)
        let result = try MockAnalysisService().analyze(metadata: metadata, context: SwingContext(), configuration: AnalysisConfiguration())
        XCTAssertTrue(result.diagnostics.simulated)
        XCTAssertNoThrow(try result.report?.validate(duration: 2))
        XCTAssertEqual(result.report?.positions.last?.timestamp ?? 0, 1.8, accuracy: 1e-6)
    }
    func testVariableFrameRatePreservation() async throws {
        let url = try XCTUnwrap(Bundle.main.url(forResource: "test-vfr", withExtension: "mp4"))
        let service = VideoProcessingService()
        let source = try await service.metadata(url)
        let sourceGaps = zip(source.frame_timestamps, source.frame_timestamps.dropFirst()).map { $1-$0 }
        XCTAssertGreaterThan(try XCTUnwrap(sourceGaps.max()), try XCTUnwrap(sourceGaps.min())*2)
        let prepared = try await service.prepare(url, start: 0, end: source.duration)
        XCTAssertGreaterThanOrEqual(prepared.metadata.frame_timestamps.count, source.frame_timestamps.count-2)
        let gaps = zip(prepared.metadata.frame_timestamps, prepared.metadata.frame_timestamps.dropFirst()).map { $1-$0 }
        XCTAssertGreaterThan(try XCTUnwrap(gaps.max()), try XCTUnwrap(gaps.min())*2)
        await service.removeTemporary(prepared.url)
    }
    func testPortraitOrientation() async throws {
        let url = try XCTUnwrap(Bundle.main.url(forResource: "test-portrait", withExtension: "mp4"))
        let service = VideoProcessingService()
        let source = try await service.metadata(url)
        XCTAssertEqual(source.width, 240)
        XCTAssertEqual(source.height, 320)
        let prepared = try await service.prepare(url, start: 0, end: 2)
        XCTAssertEqual(prepared.metadata.width, 240)
        XCTAssertEqual(prepared.metadata.height, 320)
        await service.removeTemporary(prepared.url)
    }
    func testBackendURLPrivacyBoundary() throws {
        XCTAssertNoThrow(try AnalysisAPI.validateBaseURL("http://localhost:8000"))
        XCTAssertNoThrow(try AnalysisAPI.validateBaseURL("http://192.168.1.20:8000"))
        XCTAssertThrowsError(try AnalysisAPI.validateBaseURL("http://example.com"))
        XCTAssertThrowsError(try AnalysisAPI.validateBaseURL("https://secret@example.com"))
        XCTAssertThrowsError(try AnalysisAPI.validateBaseURL("file:///tmp/video"))
    }
    func testURLSessionMultipartAgainstLocalBackend() async throws {
        guard let backend = ProcessInfo.processInfo.environment["SWINGLAB_TEST_BACKEND"], backend.hasPrefix("http://localhost:") else {
            throw XCTSkip("Set SWINGLAB_TEST_BACKEND to a running local backend to exercise networking.")
        }
        let service = VideoProcessingService()
        let video = try await service.prepare(source(), start: 0, end: 3)
        let result = try await AnalysisAPI().analyze(baseURL: backend, video: video, poses: PoseSeries(), context: SwingContext(), configuration: AnalysisConfiguration(mock: true)) { _ in }
        XCTAssertEqual(result.status, "completed")
        XCTAssertTrue(result.diagnostics.simulated)
        XCTAssertNotNil(result.report)
        await service.removeTemporary(video.url)
    }
}
