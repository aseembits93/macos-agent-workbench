// Native event oracle used only for certification, removed from rollout goldens.
import AppKit
import Foundation

let resultPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "/tmp/hm-event-probe.json"
var keyDownCount = 0
var mouseDownCount = 0
var clicks = 0
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x: 100, y: 200, width: 700, height: 430),
                      styleMask: [.titled, .closable], backing: .buffered, defer: false)
window.title = "AgentWorkbench Event Probe"
let field = NSTextField(frame: NSRect(x: 70, y: 250, width: 520, height: 40))
field.font = .systemFont(ofSize: 24)
field.placeholderString = "Keyboard event input"
window.contentView!.addSubview(field)
let button = NSButton(frame: NSRect(x: 70, y: 145, width: 260, height: 60))
button.title = "Increment native counter"
button.bezelStyle = .rounded
class Counter: NSObject {
    @objc func increment(_ sender: Any?) { clicks += 1 }
}
let counter = Counter()
button.target = counter
button.action = #selector(Counter.increment(_:))
window.contentView!.addSubview(button)
let monitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .leftMouseDown]) { event in
    if event.type == .keyDown { keyDownCount += 1 }
    else { mouseDownCount += 1 }
    return event
}
let timer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { _ in
    let value: [String: Any] = ["text": field.stringValue, "key_down": keyDownCount,
        "mouse_down": mouseDownCount, "clicks": clicks,
        "window": [window.frame.origin.x, window.frame.origin.y, window.frame.width, window.frame.height]]
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]) {
        try? data.write(to: URL(fileURLWithPath: resultPath), options: .atomic)
    }
}
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
window.makeFirstResponder(field)
app.run()

