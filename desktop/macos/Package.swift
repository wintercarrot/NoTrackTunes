// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "NoTrackTunes",
    platforms: [.macOS(.v13)],
    targets: [.executableTarget(name: "NoTrackTunes", path: "Sources/NoTrackTunes")]
)
