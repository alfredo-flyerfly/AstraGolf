// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "SwingLabCore",
    platforms: [.macOS(.v14), .iOS(.v18)],
    products: [.library(name: "SwingLabCore", targets: ["SwingLabCore"])],
    targets: [
        .target(name: "SwingLabCore", path: "AstraGolf", exclude: ["AstraGolfApp.swift", "ContentView.swift", "Assets.xcassets", "Components", "Features", "Resources", "Services/Video", "Services/Pose", "Services/Networking", "Services/MockAnalysisService.swift"], sources: ["Models", "Services/Persistence"]),
        .testTarget(name: "SwingLabCoreTests", dependencies: ["SwingLabCore"], path: "SwiftTests")
    ]
)
