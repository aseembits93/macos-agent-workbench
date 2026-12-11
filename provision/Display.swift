// Trusted guest setup only. Pin a one-to-one 1440x900 desktop/pixel geometry.
import AppKit
import CoreGraphics
import Foundation

guard FileManager.default.fileExists(atPath: "/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM") else {
    fatalError("This tool is restricted to a disposable AgentWorkbench VM")
}
let display = CGMainDisplayID()
let options = [kCGDisplayShowDuplicateLowResolutionModes as String: true] as CFDictionary
let modes = CGDisplayCopyAllDisplayModes(display, options) as! [CGDisplayMode]
if CommandLine.arguments.contains("--set") {
    guard let mode = modes.first(where: {
        $0.width == 1440 && $0.height == 900 && $0.pixelWidth == 1440 && $0.pixelHeight == 900
    }) else { fatalError("No exact 1440x900 non-Retina mode available") }
    var config: CGDisplayConfigRef?
    guard CGBeginDisplayConfiguration(&config) == .success,
          CGConfigureDisplayWithDisplayMode(config, display, mode, nil) == .success,
          CGCompleteDisplayConfiguration(config, .permanently) == .success else {
        fatalError("Display configuration failed")
    }
}
let current = CGDisplayCopyDisplayMode(display)!
let value: [String: Any] = [
    "current": [current.width, current.height, current.pixelWidth, current.pixelHeight],
    "modes": modes.map { [$0.width, $0.height, $0.pixelWidth, $0.pixelHeight] }
]
print(String(data: try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]), encoding: .utf8)!)
