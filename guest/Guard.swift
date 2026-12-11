// Persistent, root-owned app service. Permission-sensitive APIs never run in SSH children.
import AppKit
import CoreGraphics
import Darwin
import Foundation

guard CommandLine.arguments.count == 2, geteuid() == 0,
      Int(CommandLine.arguments[1]) != nil else { exit(64) }
let agentUID = CommandLine.arguments[1]
let directory = URL(fileURLWithPath: "/var/run/macos_agent_workbench-monitor", isDirectory: true)
try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
chmod(directory.path, 0o700)
let statusURL = directory.appendingPathComponent("status.json")
let controlURL = directory.appendingPathComponent("control.json")
let controlLockURL = directory.appendingPathComponent("control.lock")
let serviceID = UUID().uuidString
let pendingStatusPath = directory.appendingPathComponent(".status-\(serviceID)").path
var previousStatusPublicationSeconds = 0.0
var maxStatusPublicationSeconds = 0.0
func publishStatus(_ data: Data) throws {
    // This is an ephemeral liveness snapshot, not a durable audit record.
    // Foundation's Data.write(.atomic) fsyncs before renaming and can stall
    // the sampling thread on VM storage. Readers need atomic visibility only;
    // service identity and monotonic age reject any snapshot left after a crash.
    let fd = open(pendingStatusPath, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0o600)
    if fd < 0 { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
    defer { close(fd); unlink(pendingStatusPath) }
    try data.withUnsafeBytes { bytes in
        var offset = 0
        while offset < bytes.count {
            let count = Darwin.write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
            if count < 0 && errno == EINTR { continue }
            if count <= 0 { throw NSError(domain: NSPOSIXErrorDomain, code: Int(count == 0 ? EIO : errno)) }
            offset += count
        }
    }
    if rename(pendingStatusPath, statusURL.path) != 0 {
        throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
}
let workspace = NSWorkspace.shared
let application = NSApplication.shared
application.setActivationPolicy(.accessory)
// This headless safety service must not be timer-throttled as an idle app.
let monitoringActivity = ProcessInfo.processInfo.beginActivity(
    options: [.userInitiated, .latencyCritical], reason: "Continuously enforce the native input boundary")
pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0)
var timebase = mach_timebase_info_data_t()
mach_timebase_info(&timebase)
func monotonicSeconds() -> Double {
    Double(mach_absolute_time()) * Double(timebase.numer) / Double(timebase.denom) / 1_000_000_000
}
var previousSample = monotonicSeconds()
var allowed = ""
var generation = ""
var enforcing = false
var sealed = false
var keyboardEvents = 0
var mouseEvents = 0
var sequence = 0
var healthy = true
var violation: String? = nil
var infrastructureError: String? = nil
var tap: CFMachPort?
var tapSource: CFRunLoopSource?
var tapObservedEnabled = false
let eventStateLock = NSLock()
var eventLoopError: String? = nil
var activationHistory: [[String: Any]] = []
var lastExporterPID: pid_t? = nil
var focusTransitionStarted: Double? = nil
struct PausedDriver {
    let pid: pid_t
    let startedSeconds: UInt64
    let startedMicroseconds: UInt64
}
var pausedDrivers: [PausedDriver] = []
var driverPauseReasons: Set<String> = []
var focusTransitions: [[String: Any]] = []
var completedFocusTransitions = 0
struct WindowInspection {
    let windows: [[String: Any]]
    let blocked: Bool
    let failed: Bool
    let seconds: Double
}
let windowQueue = DispatchQueue(label: "ai.macosagentworkbench.window-inspection", qos: .userInteractive)
let windowResultLock = NSLock()
var windowResult: WindowInspection? = nil
var windowInspectionStarted: Double? = nil
var nextWindowInspection = 0.0
var windowData: [[String: Any]] = []
var maxWindowInspectionSeconds = 0.0
var completedWindowInspections = 0
var windowPauses: [[String: Any]] = []
let windowInspectionLimit = 3.0
struct ApplicationIdentity {
    let startedSeconds: UInt64
    let startedMicroseconds: UInt64
    let path: String?
    let bundle: String?
}
var applicationIdentities: [pid_t: ApplicationIdentity] = [:]
let focusTransitionLimit = 0.5
let blockedTitles = ["python console", "script-fu console", "javascript console",
                     "developer tools", "script editor", "automator", "shortcuts"]
let taskBundles: Set<String> = ["com.apple.Numbers", "org.gimp.gimp", "ai.macosagentworkbench.EventProbe"]
let pngExporter = "/Applications/GIMP.app/Contents/lib/gimp/3.0/plug-ins/file-png/file-png"

func executablePath(_ pid: pid_t) -> String? {
    var buffer = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
    guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return nil }
    return String(cString: buffer)
}
// NSRunningApplication wrappers are recreated by AppKit. Repeated bundle
// lookups across every process synchronously query LaunchServices. Cache only
// immutable identity, bound to kernel start time and executable to defeat PID reuse.
func bundleID(_ app: NSRunningApplication) -> String? {
    let pid = app.processIdentifier
    var info = proc_bsdinfo()
    guard proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info,
                      Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size else { return nil }
    let path = executablePath(pid)
    if let identity = applicationIdentities[pid], identity.startedSeconds == info.pbi_start_tvsec,
       identity.startedMicroseconds == info.pbi_start_tvusec, identity.path == path { return identity.bundle }
    let bundle = app.bundleIdentifier
    applicationIdentities[pid] = ApplicationIdentity(startedSeconds: info.pbi_start_tvsec,
        startedMicroseconds: info.pbi_start_tvusec, path: path, bundle: bundle)
    return bundle
}
func liveTaskProcess(_ app: NSRunningApplication) -> Bool {
    var info = proc_bsdinfo()
    guard proc_pidinfo(app.processIdentifier, PROC_PIDTBSDINFO, 0, &info,
                       Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size else { return false }
    return info.pbi_uid == UInt32(agentUID) && info.pbi_status != SZOMB
        && (info.pbi_flags & UInt32(PROC_FLAG_INEXIT)) == 0
}
func isTaskExporter(_ app: NSRunningApplication) -> Bool {
    guard allowed == "org.gimp.gimp", executablePath(app.processIdentifier) == pngExporter else { return false }
    var info = proc_bsdinfo()
    guard proc_pidinfo(app.processIdentifier, PROC_PIDTBSDINFO, 0, &info,
                      Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size,
          info.pbi_uid == UInt32(agentUID) else { return false }
    return workspace.runningApplications.contains {
        bundleID($0) == allowed && liveTaskProcess($0) && UInt32($0.processIdentifier) == info.pbi_ppid
    }
}
func isTaskApplication(_ app: NSRunningApplication) -> Bool {
    bundleID(app) == allowed || isTaskExporter(app)
}
func sessionUnlocked() -> Bool {
    guard let session = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
    return session[kCGSessionUserIDKey as String] as? UInt32 == UInt32(agentUID)
        && session[kCGSessionOnConsoleKey as String] as? Bool == true
        && session[kCGSessionLoginDoneKey as String] as? Bool == true
        && session["CGSSessionScreenIsLocked"] as? Bool != true
}
func processStopped(_ pid: pid_t) -> Bool {
    var info = proc_bsdinfo()
    return proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info,
                       Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size
        && info.pbi_status == SSTOP
}

func stopInput() {
    if !enforcing { return }
    for app in workspace.runningApplications where isTaskApplication(app) || bundleID(app) == "com.trycua.driver" {
        kill(app.processIdentifier, SIGSTOP)
    }
}
func fail(_ reason: String) {
    healthy = false
    if infrastructureError == nil { infrastructureError = reason }
    stopInput()
}
func latch(_ reason: String) {
    if !enforcing { return }
    if violation == nil { violation = reason }
    stopInput()
}
func samePausedDriver(_ driver: PausedDriver) -> Bool {
    var info = proc_bsdinfo()
    return proc_pidinfo(driver.pid, PROC_PIDTBSDINFO, 0, &info,
        Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size
        && info.pbi_uid == UInt32(agentUID) && info.pbi_status == SSTOP
        && info.pbi_start_tvsec == driver.startedSeconds
        && info.pbi_start_tvusec == driver.startedMicroseconds
        && executablePath(driver.pid) == "/Applications/CuaDriver.app/Contents/MacOS/cua-driver"
}
func pauseDriver(_ reason: String) {
    if driverPauseReasons.contains(reason) || !enforcing || sealed { return }
    if driverPauseReasons.isEmpty {
        pausedDrivers = []
        for app in workspace.runningApplications where bundleID(app) == "com.trycua.driver" && liveTaskProcess(app) {
            let pid = app.processIdentifier
            var info = proc_bsdinfo()
            guard executablePath(pid) == "/Applications/CuaDriver.app/Contents/MacOS/cua-driver",
                proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info,
                    Int32(MemoryLayout<proc_bsdinfo>.size)) == MemoryLayout<proc_bsdinfo>.size else {
                fail("driver_identity_unavailable_during_input_pause"); return
            }
            pausedDrivers.append(PausedDriver(pid: pid, startedSeconds: info.pbi_start_tvsec,
                                               startedMicroseconds: info.pbi_start_tvusec))
        }
    }
    if pausedDrivers.isEmpty { fail("driver_identity_unavailable_during_input_pause"); return }
    for driver in pausedDrivers {
        if kill(driver.pid, SIGSTOP) != 0 { fail("could_not_pause_driver"); return }
        let deadline = monotonicSeconds() + 0.02
        while !processStopped(driver.pid) && monotonicSeconds() < deadline { usleep(100) }
        if !samePausedDriver(driver) { fail("driver_did_not_pause"); return }
    }
    driverPauseReasons.insert(reason)
}
@discardableResult
func releaseDriver(_ reason: String) -> Bool {
    readControl()
    if !driverPauseReasons.contains(reason) { return true }
    if sealed || !healthy || violation != nil { stopInput(); return false }
    if driverPauseReasons.count == 1 {
        // A queued activation is insufficient: inspect the actual input target
        // again before resuming any part of the existing command.
        guard let current = workspace.frontmostApplication, liveTaskProcess(current),
            isTaskApplication(current) || bundleID(current) == "com.apple.appkit.xpc.openAndSavePanelService" else {
            return false
        }
        // Serialize the final control check and SIGCONT with the broker's
        // permanent seal write. No AppKit/WindowServer RPC runs under this lock.
        let fd = open(controlLockURL.path, O_CREAT | O_RDWR, mode_t(0o600))
        if fd < 0 { fail("input_resume_lock_unavailable"); return false }
        if flock(fd, LOCK_EX | LOCK_NB) != 0 { close(fd); return false }
        defer { flock(fd, LOCK_UN); close(fd) }
        guard let data = try? Data(contentsOf: controlURL),
            let control = try? JSONSerialization.jsonObject(with: data) as? [String: String],
            control["service_id"] == serviceID, control["generation"] == generation else {
            healthy = false
            infrastructureError = infrastructureError ?? "input_resume_control_unavailable"
            return false
        }
        if control["command"] == "seal" { sealed = true; return false }
        var resumed: [pid_t] = []
        for driver in pausedDrivers {
            if !samePausedDriver(driver) || kill(driver.pid, SIGCONT) != 0 {
                for pid in resumed { kill(pid, SIGSTOP) }
                healthy = false
                infrastructureError = infrastructureError ?? "driver_identity_changed_during_input_pause"
                return false
            }
            resumed.append(driver.pid)
        }
        pausedDrivers = []
    }
    driverPauseReasons.remove(reason)
    return true
}
func beginExporterFocusTransition() {
    focusTransitionStarted = monotonicSeconds()
    pauseDriver("exporter_focus")
    if !healthy { return }
    focusTransitions.append(["started": focusTransitionStarted!, "exporter_pid": lastExporterPID!,
                             "driver_pids": pausedDrivers.map { $0.pid }, "drivers_stopped": true])
    if focusTransitions.count > 20 { focusTransitions.removeFirst() }
}
func finishExporterFocusTransition() {
    guard let started = focusTransitionStarted else { return }
    if !healthy || violation != nil { stopInput(); return }
    if !sessionUnlocked() || monotonicSeconds() - started > focusTransitionLimit {
        fail("exporter_focus_transition_deadline"); return
    }
    // Activation notifications can be queued. Resume only for the actual
    // current input target, never merely for a previously activated task.
    guard let current = workspace.frontmostApplication,
          isTaskApplication(current), liveTaskProcess(current) else { return }
    // Resume this same suspended command only after the accepted task regains
    // focus. No command is issued again and no application is activated here.
    if !releaseDriver("exporter_focus") { return }
    if !focusTransitions.isEmpty {
        let key = driverPauseReasons.isEmpty ? "resumed_after_seconds" : "focus_restored_after_seconds"
        focusTransitions[focusTransitions.count - 1][key] = monotonicSeconds() - started
    }
    completedFocusTransitions += 1
    focusTransitionStarted = nil
}
func checkForeground(_ app: NSRunningApplication?) {
    if !enforcing { return }
    if sealed || !healthy || violation != nil { stopInput(); return }
    if !workspace.runningApplications.contains(where: {
        bundleID($0) == allowed && liveTaskProcess($0)
    }) { fail("task_application_exited") }
    else if let app = app {
        // A console query is needed when loginwindow owns focus, especially
        // before admitting an export transition. Ordinary task samples do not
        // synchronously query the global WindowServer session on every tick.
        if bundleID(app) == "com.apple.loginwindow", !sessionUnlocked() {
            fail("task_gui_session_locked_or_unavailable"); return
        }
        if isTaskApplication(app) {
            finishExporterFocusTransition()
            lastExporterPID = isTaskExporter(app) ? app.processIdentifier : nil
            return
        }
        if let started = focusTransitionStarted {
            if bundleID(app) == "com.apple.loginwindow", sessionUnlocked(),
               monotonicSeconds() - started <= focusTransitionLimit { return }
            if bundleID(app) == "com.apple.loginwindow" {
                fail("exporter_focus_transition_deadline_or_session_lock"); return
            }
        } else if allowed == "org.gimp.gimp", lastExporterPID != nil,
                  bundleID(app) == "com.apple.loginwindow", sessionUnlocked() {
            beginExporterFocusTransition()
            return
        }
        if bundleID(app) == "com.apple.appkit.xpc.openAndSavePanelService" && focusTransitionStarted == nil {
            lastExporterPID = nil
            return
        }
        if let id = bundleID(app) { latch("prohibited_foreground:" + id) }
        else if let path = executablePath(app.processIdentifier) { latch("prohibited_foreground_executable:" + path) }
        else { fail("foreground_identity_unavailable") }
    } else {
        fail("foreground_identity_unavailable")
    }
}
let callback: CGEventTapCallBack = { _, type, event, _ in
    eventStateLock.lock()
    defer { eventStateLock.unlock() }
    if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
        tapObservedEnabled = false
        eventLoopError = "event_tap_disabled"
        return Unmanaged.passUnretained(event)
    }
    if type == .keyDown || type == .keyUp || type == .flagsChanged { keyboardEvents += 1 }
    else { mouseEvents += 1 }
    return Unmanaged.passUnretained(event)
}
let eventTypes: [CGEventType] = [.keyDown, .keyUp, .flagsChanged, .leftMouseDown,
    .leftMouseUp, .rightMouseDown, .rightMouseUp, .mouseMoved, .leftMouseDragged, .scrollWheel]
let mask = eventTypes.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << $1.rawValue) }

// This marker is created only during provisioning and must be absent before sealing.
// Normal service startup, reset, and observation never request or click permissions.
if FileManager.default.fileExists(atPath: "/Library/AgentWorkbench/PROVISIONING_CONSENT") {
    _ = CGRequestScreenCaptureAccess()
    _ = CGRequestListenEventAccess()
}
func runEventLoop() {
    // Drain native events independently of synchronous window/foreground RPCs.
    // The callback does no AppKit work and holds this lock only for counters
    // and a latched error. The main thread still publishes complete samples;
    // a stalled window query cannot manufacture a fresh monitor heartbeat.
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0)
    while !CGPreflightListenEventAccess() { Thread.sleep(forTimeInterval: 0.1) }
    guard let eventTap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap,
        options: .listenOnly, eventsOfInterest: mask, callback: callback, userInfo: nil),
        let source = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, eventTap, 0) else {
        eventStateLock.lock()
        eventLoopError = "event_tap_creation_failed"
        eventStateLock.unlock()
        return
    }
    CFRunLoopAddSource(CFRunLoopGetCurrent(), source, .commonModes)
    CGEvent.tapEnable(tap: eventTap, enable: true)
    let enabled = CGEvent.tapIsEnabled(tap: eventTap)
    eventStateLock.lock()
    tap = eventTap
    tapSource = source
    tapObservedEnabled = enabled
    eventStateLock.unlock()
    CFRunLoopRun()
    eventStateLock.lock()
    eventLoopError = "event_tap_run_loop_exited"
    tapObservedEnabled = false
    eventStateLock.unlock()
}
func eventSnapshot() -> (enabled: Bool, keyboard: Int, mouse: Int, error: String?) {
    eventStateLock.lock()
    defer { eventStateLock.unlock() }
    return (tapObservedEnabled && (tap.map { CFMachPortIsValid($0) } ?? false),
            keyboardEvents, mouseEvents, eventLoopError)
}
let eventThread = Thread(block: runEventLoop)
eventThread.name = "AgentWorkbench native event tap"
eventThread.qualityOfService = .userInteractive
eventThread.start()
let observer = workspace.notificationCenter.addObserver(forName: NSWorkspace.didLaunchApplicationNotification,
                                                        object: nil, queue: .main) { note in
    if let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
        let id = bundleID(app) ?? "unknown"
        if !isTaskApplication(app) && !["com.trycua.driver", "com.apple.appkit.xpc.openAndSavePanelService"].contains(id) {
            latch("prohibited_application_launch:" + id)
        }
    }
}
let activation = workspace.notificationCenter.addObserver(forName: NSWorkspace.didActivateApplicationNotification,
                                                          object: nil, queue: .main) { note in
    if let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
        let current = workspace.frontmostApplication
        // When an unbundled native exporter exits, AppKit can deliver a queued
        // loginwindow activation after GIMP has already regained focus. Never
        // treat that stale system notification as the current input target.
        // Actual exporter-to-loginwindow focus is handled by the bounded input
        // pause below; other prohibited activations remain immediate violations.
        let staleSystem = bundleID(app) == "com.apple.loginwindow"
            && current.map { isTaskApplication($0) } == true
        activationHistory.append([
            "monotonic_time": monotonicSeconds(), "notified": bundleID(app) ?? "unknown",
            "notified_pid": app.processIdentifier, "current": current.flatMap { bundleID($0) } ?? "unknown",
            "current_pid": current?.processIdentifier as Any? ?? NSNull(), "ignored_stale_system": staleSystem])
        if activationHistory.count > 40 { activationHistory.removeFirst() }
        if staleSystem { checkForeground(current); return }
        checkForeground(app)
    }
}
func readControl() {
    guard let data = try? Data(contentsOf: controlURL),
          let value = try? JSONSerialization.jsonObject(with: data) as? [String: String],
          value["service_id"] == serviceID else { return }
    let command = value["command"] ?? ""
    if command == "seal" && generation == value["generation"] && !generation.isEmpty {
        sealed = true
        stopInput()
    } else if command == "setup" && !enforcing && !sealed && generation != value["generation"],
       let bundle = value["application"], taskBundles.contains(bundle),
       let nonce = value["generation"], !nonce.isEmpty {
        allowed = bundle
        generation = nonce
        if let app = workspace.runningApplications.first(where: { bundleID($0) == allowed }) {
            app.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
        }
    } else if command == "activate" && !sealed && generation == value["generation"] && !generation.isEmpty {
        enforcing = true
    }
}
func serviceWindowInspection(_ screenAccess: Bool) {
    if sealed { return }
    if let started = windowInspectionStarted {
        if enforcing && !driverPauseReasons.contains("window_inspection") {
            pauseDriver("window_inspection")
            if healthy {
                windowPauses.append(["started": monotonicSeconds(), "query_started": started,
                    "driver_pids": pausedDrivers.map { $0.pid }, "drivers_stopped": true])
                if windowPauses.count > 20 { windowPauses.removeFirst() }
            }
        }
        windowResultLock.lock()
        let result = windowResult
        windowResult = nil
        windowResultLock.unlock()
        if let result = result {
            windowInspectionStarted = nil
            nextWindowInspection = monotonicSeconds() + 0.1
            maxWindowInspectionSeconds = max(maxWindowInspectionSeconds, result.seconds)
            completedWindowInspections += 1
            if result.failed { fail("window_inspection_failed") }
            if result.seconds > windowInspectionLimit { fail("window_inspection_deadline") }
            windowData = result.windows
            if result.blocked { latch("scripting_surface") }
        } else if monotonicSeconds() - started > windowInspectionLimit {
            fail("window_inspection_deadline")
        }
    }
    if windowInspectionStarted == nil && driverPauseReasons.contains("window_inspection") {
        if releaseDriver("window_inspection"), !windowPauses.isEmpty {
            let index = windowPauses.count - 1
            windowPauses[index]["inspection_finished_after_seconds"] = monotonicSeconds()
                - (windowPauses[index]["started"] as! Double)
            windowPauses[index]["driver_resumed"] = driverPauseReasons.isEmpty
        }
    }
    guard screenAccess, healthy, violation == nil, windowInspectionStarted == nil,
        !driverPauseReasons.contains("window_inspection"), monotonicSeconds() >= nextWindowInspection else { return }
    let started = monotonicSeconds()
    // Fence the actuator BEFORE issuing an asynchronous WindowServer query.
    // Foreground and event monitoring stay live. A pending query never permits
    // input, even though the service itself continues publishing its liveness.
    if enforcing {
        pauseDriver("window_inspection")
        if !healthy { return }
        windowPauses.append(["started": monotonicSeconds(), "query_started": started,
            "driver_pids": pausedDrivers.map { $0.pid }, "drivers_stopped": true])
        if windowPauses.count > 20 { windowPauses.removeFirst() }
    }
    windowInspectionStarted = started
    windowQueue.async {
        let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]]
        var data: [[String: Any]] = []
        var blocked = false
        for window in windows ?? [] {
            let title = window[kCGWindowName as String] as? String ?? ""
            if blockedTitles.contains(where: { title.lowercased().contains($0) }) { blocked = true }
            if window[kCGWindowLayer as String] as? Int == 0 {
                data.append(["title": title, "pid": window[kCGWindowOwnerPID as String] ?? 0,
                    "owner": window[kCGWindowOwnerName as String] ?? "",
                    "bounds": window[kCGWindowBounds as String] ?? [:]])
            }
        }
        let result = WindowInspection(windows: data, blocked: blocked, failed: windows == nil,
                                       seconds: monotonicSeconds() - started)
        windowResultLock.lock()
        windowResult = result
        windowResultLock.unlock()
    }
}
func sample() {
    let started = monotonicSeconds()
    let interval = started - previousSample
    previousSample = started
    sequence += 1
    readControl()
    let screenAccess = CGPreflightScreenCaptureAccess()
    let inputAccess = CGPreflightListenEventAccess()
    let events = eventSnapshot()
    let tapEnabled = events.enabled
    let permissionsFinished = monotonicSeconds()
    let foregroundApp = workspace.frontmostApplication
    let exporter = foregroundApp.map { isTaskExporter($0) } ?? false
    let foreground = exporter ? allowed : (foregroundApp.flatMap { bundleID($0) } ?? "unknown")
    if enforcing {
        checkForeground(foregroundApp)
        if !screenAccess { fail("window_monitor_permission_lost") }
        if let error = events.error { fail(error) }
        if !inputAccess || !tapEnabled { fail("event_tap_unavailable") }
    }
    let foregroundFinished = monotonicSeconds()
    serviceWindowInspection(screenAccess)
    let appPID = workspace.runningApplications.first(where: { bundleID($0) == allowed })?.processIdentifier
    let payload: [String: Any] = ["healthy": healthy && screenAccess && inputAccess && tapEnabled,
        "active": enforcing, "sealed": sealed, "generation": generation, "service_id": serviceID,
        "policy_violation": violation as Any? ?? NSNull(),
        "infrastructure_error": infrastructureError as Any? ?? NSNull(),
        "foreground": foreground, "sequence": sequence,
        "foreground_pid": foregroundApp?.processIdentifier as Any? ?? NSNull(),
        "foreground_executable": foregroundApp.flatMap { executablePath($0.processIdentifier) } as Any? ?? NSNull(),
        "foreground_is_task_exporter": exporter,
        "keyboard_events": events.keyboard, "mouse_events": events.mouse,
        "unix_time": Date().timeIntervalSince1970, "monotonic_time": monotonicSeconds(),
        "sample_interval_seconds": interval, "sample_duration_seconds": monotonicSeconds() - started,
        "previous_status_publication_seconds": previousStatusPublicationSeconds,
        "max_status_publication_seconds": maxStatusPublicationSeconds,
        "sample_phases": ["permissions": permissionsFinished - started,
                          "foreground": foregroundFinished - permissionsFinished,
                          "windows": monotonicSeconds() - foregroundFinished],
        "activation_history": activationHistory,
        "input_ready": !sealed && driverPauseReasons.isEmpty && windowInspectionStarted == nil && healthy && violation == nil,
        "focus_transitions": focusTransitions, "completed_focus_transitions": completedFocusTransitions,
        "window_inspection_pending": windowInspectionStarted != nil,
        "window_inspection_age_seconds": windowInspectionStarted.map { monotonicSeconds() - $0 } ?? 0,
        "max_window_inspection_seconds": maxWindowInspectionSeconds,
        "completed_window_inspections": completedWindowInspections, "window_pauses": windowPauses,
        "driver_pause_reasons": Array(driverPauseReasons).sorted(),
        "pid": getpid(), "uid": geteuid(),
        "screen_access": screenAccess, "input_access": inputAccess, "tap_enabled": tapEnabled,
        "application_pid": appPID as Any? ?? NSNull(), "windows": windowData]
    do {
        let publicationStarted = monotonicSeconds()
        let data = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
        try publishStatus(data)
        previousStatusPublicationSeconds = monotonicSeconds() - publicationStarted
        maxStatusPublicationSeconds = max(maxStatusPublicationSeconds, previousStatusPublicationSeconds)
    } catch { fail("status_write_failed"); exit(74) }
}
let timer = Timer(timeInterval: 0.1, repeats: true) { _ in sample() }
timer.tolerance = 0.005
RunLoop.main.add(timer, forMode: .common)
sample()
RunLoop.main.run()
