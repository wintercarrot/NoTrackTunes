import Foundation

/// Finds or starts the NoTrackTunes engine (the local server). If one is already running on the
/// configured port it is used as is; otherwise the app starts one and stops it again on quit.
final class Engine {
    private(set) var port = 8411
    private var process: Process?
    var startedByApp: Bool { process != nil }
    var baseURL: URL { URL(string: "http://127.0.0.1:\(port)/")! }

    init() { port = Engine.configuredPort() ?? 8411 }

    /// `port = 1234` from the config file (same location the engine uses).
    static func configuredPort() -> Int? {
        let env = ProcessInfo.processInfo.environment
        if let p = env["NTT_PORT"], let n = Int(p) { return n }
        let path = env["NTT_CONFIG"].map { URL(fileURLWithPath: $0) } ??
            FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/notracktunes/config.toml")
        guard let text = try? String(contentsOf: path, encoding: .utf8) else { return nil }
        for line in text.split(separator: "\n") {
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("["), !t.hasPrefix("[[") { break }  // only top-level keys
            let parts = t.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            if parts.count == 2, parts[0] == "port", let n = Int(parts[1]) { return n }
        }
        return nil
    }

    func isRunning() async -> Bool {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/status"))
        req.timeoutInterval = 0.5
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return false }
        return obj["version"] != nil
    }

    /// Bundled engine first (NoTrackTunes.app/Contents/Resources/engine/notracktunes), then an installed one.
    private func executable() -> URL? {
        var candidates: [URL] = []
        if let res = Bundle.main.resourceURL { candidates.append(res.appendingPathComponent("engine/notracktunes")) }
        let home = FileManager.default.homeDirectoryForCurrentUser
        candidates += [home.appendingPathComponent(".local/bin/notracktunes"),
                       URL(fileURLWithPath: "/opt/homebrew/bin/notracktunes"),
                       URL(fileURLWithPath: "/usr/local/bin/notracktunes")]
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    enum Failure: Error { case notFound, didNotStart(String) }

    func start() async throws {
        if await isRunning() { return }
        guard let exe = executable() else { throw Failure.notFound }
        let p = Process()
        p.executableURL = exe
        p.arguments = ["serve"]
        let log = Pipe()
        p.standardOutput = log
        p.standardError = log
        try p.run()
        process = p
        for _ in 0..<300 {  // up to ~30 s (first start may migrate the database)
            if await isRunning() { return }
            if !p.isRunning { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        let out = String(data: log.fileHandleForReading.availableData, encoding: .utf8) ?? ""
        stop()
        throw Failure.didNotStart(String(out.suffix(600)))
    }

    func stop() {
        guard let p = process else { return }
        if p.isRunning { p.interrupt() }  // SIGINT: clean shutdown (the engine waits at most 2 s for open connections)
        var deadline = Date().addingTimeInterval(2.5)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { p.terminate() }
        deadline = Date().addingTimeInterval(1)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        process = nil
    }
}
