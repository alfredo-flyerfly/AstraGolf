import AVFoundation
import CoreTransferable
import UniformTypeIdentifiers
import UIKit

struct ImportedMovie: Transferable, Sendable {
    let url: URL
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { movie in
            SentTransferredFile(movie.url)
        } importing: { received in
            let file = received.file
            let size = try file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
            guard size <= 500*1024*1024 else { throw SwingError.message("Select a video smaller than 500 MB, or trim it in Photos first.") }
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("SwingLabImports", isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let destination = folder.appendingPathComponent(UUID().uuidString).appendingPathExtension(file.pathExtension.isEmpty ? "mov" : file.pathExtension)
            try FileManager.default.copyItem(at: file, to: destination)
            return Self(url: destination)
        }
    }
}

struct PreparedVideo: Sendable { let url: URL; let metadata: VideoMetadata; let thumbnail: Data? }

actor VideoProcessingService {
    func metadata(_ url: URL, includeFrameTimes: Bool = true, sampleRange: ClosedRange<Double>? = nil) async throws -> VideoMetadata {
        let asset = AVURLAsset(url: url)
        guard let track = try await asset.loadTracks(withMediaType: .video).first else { throw SwingError.message("This file has no playable video track.") }
        let duration = try await asset.load(.duration).seconds
        guard duration.isFinite, duration >= 0.5, duration <= 120 else { throw SwingError.message("Select a clip between half a second and two minutes, then trim to your swing.") }
        let size = try await track.load(.naturalSize)
        let transform = try await track.load(.preferredTransform)
        let oriented = size.applying(transform)
        let fps = Double(try await track.load(.nominalFrameRate))
        var result = VideoMetadata(duration: duration, width: Int(abs(oriented.width).rounded()), height: Int(abs(oriented.height).rounded()), nominal_fps: fps, effective_fps: fps)
        result.has_audio = !(try await asset.loadTracks(withMediaType: .audio)).isEmpty
        let segments = try await track.load(.segments)
        if segments.contains(where: { segment in
            let sourceDuration = segment.timeMapping.source.duration.seconds
            let targetDuration = segment.timeMapping.target.duration.seconds
            return sourceDuration.isFinite && targetDuration.isFinite && abs(sourceDuration-targetDuration) > 0.01
        }) {
            result.timing_notes.append("A retimed track segment was detected. Playback time does not represent physical swing time.")
        }
        if includeFrameTimes {
            let reader = try AVAssetReader(asset: asset)
            if let sampleRange {
                reader.timeRange = CMTimeRange(start: CMTime(seconds: sampleRange.lowerBound, preferredTimescale: 60000),
                                               end: CMTime(seconds: sampleRange.upperBound, preferredTimescale: 60000))
            }
            // Decoded buffers expose presentation order and edit-list timing consistently,
            // including the first displayed frame of B-frame encoded clips.
            let output = AVAssetReaderTrackOutput(track: track, outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
            output.alwaysCopiesSampleData = false
            guard reader.canAdd(output) else { throw SwingError.message("Unable to read video sample timing.") }
            reader.add(output)
            guard reader.startReading() else { throw reader.error ?? SwingError.message("Unable to decode video timing.") }
            defer { reader.cancelReading() }
            while let sample = output.copyNextSampleBuffer() {
                try Task.checkCancellation()
                let time = CMSampleBufferGetPresentationTimeStamp(sample).seconds
                if time.isFinite && time >= 0 && time <= duration { result.frame_timestamps.append(time) }
                guard result.frame_timestamps.count <= 60000 else { throw SwingError.message("Too many video samples. Trim the source in Photos first.") }
            }
            if reader.status == .failed { throw reader.error ?? SwingError.message("Could not read video.") }
            result.frame_timestamps = Array(Set(result.frame_timestamps)).sorted()
            if result.frame_timestamps.count > 1, let first = result.frame_timestamps.first, let last = result.frame_timestamps.last, last > first {
                result.effective_fps = Double(result.frame_timestamps.count-1)/(last-first)
            }
        }
        return result
    }

    func prepare(_ source: URL, start: Double, end: Double) async throws -> PreparedVideo {
        guard start >= 0, end > start, end-start >= 0.5, end-start <= 12 else { throw SwingError.message("Trim to 0.5–12 seconds. Around three seconds is ideal; include the complete swing.") }
        let input = try await metadata(source, sampleRange: start...end)
        guard end <= input.duration+0.01 else { throw SwingError.message("Trim range exceeds the video.") }
        let destination = FileManager.default.temporaryDirectory.appendingPathComponent("swing-\(UUID()).mp4")
        let asset = AVURLAsset(url: source)
        guard let export = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetHighestQuality) else { throw SwingError.message("This video cannot be exported. Try a MOV or MP4 recording.") }
        export.timeRange = CMTimeRange(start: CMTime(seconds: start, preferredTimescale: 60000), end: CMTime(seconds: end, preferredTimescale: 60000))
        export.shouldOptimizeForNetworkUse = true
        do {
            try await export.export(to: destination, as: .mp4)
            try Task.checkCancellation()
            let output = try await metadata(destination)
            let bytes = try destination.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
            guard bytes <= 50*1024*1024 else { throw SwingError.message("Prepared video is over 50 MB. Shorten the trim or export a lower-resolution copy in Photos.") }
            guard output.width*output.height <= 3840*2160 else { throw SwingError.message("Use footage at 4K resolution or lower.") }
            guard input.effective_fps <= 30 || output.effective_fps >= input.effective_fps*0.9 else { throw SwingError.message("Export reduced the high-frame-rate timing. Export an original-speed MP4 from Photos and retry.") }
            guard abs(output.duration-(end-start)) < 0.1, (output.frame_timestamps.first ?? 0) < 0.1 else { throw SwingError.message("Exported timeline could not be aligned. Adjust the trim and retry.") }
            let thumbnail = try? await frameJPEG(destination, timestamp: 0)
            return PreparedVideo(url: destination, metadata: output, thumbnail: thumbnail)
        } catch {
            export.cancelExport()
            try? FileManager.default.removeItem(at: destination)
            throw error
        }
    }

    func frameJPEG(_ url: URL, timestamp: Double) async throws -> Data? {
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: url))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 720, height: 720)
        let result = try await generator.image(at: CMTime(seconds: timestamp, preferredTimescale: 60000))
        return UIImage(cgImage: result.image).jpegData(compressionQuality: 0.75)
    }
    func removeTemporary(_ url: URL?) {
        guard let url, url.standardizedFileURL.path.hasPrefix(FileManager.default.temporaryDirectory.standardizedFileURL.path) else { return }
        try? FileManager.default.removeItem(at: url)
    }

    func cleanupStaleTemporaryFiles() {
        let root = FileManager.default.temporaryDirectory
        let cutoff = Date().addingTimeInterval(-24*60*60)
        for directory in [root, root.appendingPathComponent("SwingLabImports", isDirectory: true)] {
            let files = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
            for url in files {
                let owned = directory.lastPathComponent == "SwingLabImports" || ["swing-", "upload-", "SwingLab-"].contains(where: { url.lastPathComponent.hasPrefix($0) })
                if owned, let date = try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate, date < cutoff {
                    try? FileManager.default.removeItem(at: url)
                }
            }
        }
    }
}
