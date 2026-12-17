import Foundation

actor AnalysisAPI {
    private let session: URLSession
    init(session: URLSession = .shared) { self.session = session }

    func analyze(baseURL: String, video: PreparedVideo, poses: PoseSeries, context: SwingContext, configuration: AnalysisConfiguration,
                 stage: @escaping @Sendable (String) async -> Void) async throws -> JobSnapshot {
        let base = try Self.validateBaseURL(baseURL)
        let boundary = "SwingLab-\(UUID())"
        let multipart = FileManager.default.temporaryDirectory.appendingPathComponent("upload-\(UUID()).multipart")
        defer { try? FileManager.default.removeItem(at: multipart) }
        try writeMultipart(to: multipart, video: video, poses: poses, context: context, configuration: configuration, boundary: boundary)
        var request = URLRequest(url: base.appendingPathComponent("v1/analyses"))
        request.httpMethod = "POST"
        request.timeoutInterval = 180
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        await stage("Uploading swing")
        var jobID: String?
        do {
            let (data, response) = try await session.upload(for: request, fromFile: multipart)
            var job = try decode(data, response)
            jobID = job.analysis_id
            let deadline = Date().addingTimeInterval(900)  // Beyond the backend's own analysis timeout.
            while !["completed", "failed", "cancelled"].contains(job.status) {
                try Task.checkCancellation()
                guard Date() < deadline else { throw SwingError.message("The backend is taking too long. Your video is still selected; retry when it is available.") }
                await stage(job.stage)
                try await Task.sleep(for: .seconds(1))
                let (data, response) = try await session.data(from: base.appendingPathComponent("v1/analyses/\(job.analysis_id)"))
                job = try decode(data, response)
            }
            if job.status == "cancelled" { throw CancellationError() }
            guard job.status == "completed", let report = job.report else { throw SwingError.message(job.error?.message ?? "The backend returned no report. Please retry.") }
            try report.validate(duration: video.metadata.duration)
            return job
        } catch {
            if let jobID {
                let cleanup = Task.detached { await self.cancel(base: base, id: jobID) }
                await cleanup.value
            }
            throw error
        }
    }

    private func cancel(base: URL, id: String) async {
        var request = URLRequest(url: base.appendingPathComponent("v1/analyses/\(id)"))
        request.httpMethod = "DELETE"
        request.timeoutInterval = 15
        _ = try? await session.data(for: request)
    }
    static func validateBaseURL(_ text: String) throws -> URL {
        guard let url = URL(string: text), let host = url.host, url.user == nil, url.password == nil,
              ["http", "https"].contains(url.scheme), url.query == nil, url.fragment == nil else { throw SwingError.message("Enter a backend URL such as http://localhost:8000 or an HTTPS address.") }
        if url.scheme == "http" {
            #if DEBUG
            let parts = host.split(separator: ".").compactMap { Int($0) }
            let privateIPv4 = parts.count == 4 && parts.allSatisfy { (0...255).contains($0) } &&
                (parts[0] == 10 || parts[0] == 127 || (parts[0] == 192 && parts[1] == 168) || (parts[0] == 172 && (16...31).contains(parts[1])))
            guard host == "localhost" || host == "::1" || host.hasSuffix(".local") || privateIPv4 else { throw SwingError.message("Debug HTTP is limited to localhost and private LAN addresses. Use HTTPS for other hosts.") }
            #else
            throw SwingError.message("Release builds require an HTTPS backend.")
            #endif
        }
        return url
    }
    private func decode(_ data: Data, _ response: URLResponse) throws -> JobSnapshot {
        guard let response = response as? HTTPURLResponse else { throw SwingError.message("No backend response.") }
        guard (200..<300).contains(response.statusCode) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
            throw SwingError.message(detail ?? "Backend request failed (HTTP \(response.statusCode)). Verify the server URL and retry.")
        }
        return try JSONDecoder().decode(JobSnapshot.self, from: data)
    }
    private func writeMultipart(to url: URL, video: PreparedVideo, poses: PoseSeries, context: SwingContext, configuration: AnalysisConfiguration, boundary: String) throws {
        FileManager.default.createFile(atPath: url.path, contents: nil)
        let output = try FileHandle(forWritingTo: url)
        defer { try? output.close() }
        func write(_ text: String) throws { try output.write(contentsOf: Data(text.utf8)) }
        let encoder = JSONEncoder()
        let fields = [("context", try encoder.encode(context)), ("poses", try encoder.encode(poses)),
                      ("metadata", try encoder.encode(video.metadata)), ("configuration", try encoder.encode(configuration))]
        for (name, data) in fields {
            try write("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\nContent-Type: application/json\r\n\r\n")
            try output.write(contentsOf: data)
            try write("\r\n")
        }
        try write("--\(boundary)\r\nContent-Disposition: form-data; name=\"video\"; filename=\"swing.mp4\"\r\nContent-Type: video/mp4\r\n\r\n")
        let input = try FileHandle(forReadingFrom: video.url)
        defer { try? input.close() }
        while let data = try input.read(upToCount: 1024*1024), !data.isEmpty {
            try Task.checkCancellation()
            try output.write(contentsOf: data)
        }
        try write("\r\n--\(boundary)--\r\n")
    }
}
