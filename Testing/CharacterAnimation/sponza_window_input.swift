// Opt-in macOS input for the fresh, default-layout editor in e2e_sponza_editor.py.
import AppKit
import CoreGraphics
import Foundation

let args = CommandLine.arguments
let pid = pid_t(args[1])!
let exe = URL(fileURLWithPath: args[2]).resolvingSymlinksInPath().path
guard let app = NSRunningApplication(processIdentifier: pid),
      app.executableURL?.resolvingSymlinksInPath().path == exe else { exit(2) }

func isFront() -> Bool { NSWorkspace.shared.frontmostApplication?.processIdentifier == pid }
if args[3] == "focus" {
    if !isFront() { _ = app.activate(options: [.activateAllWindows]) }
    for _ in 0..<40 {
        if isFront() { exit(0) }
        // NSWorkspace updates the active application on the main run loop.
        RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
    }
    exit(3)
}
guard isFront() else { exit(3) }
if args[3] == "key" {
    let code = CGKeyCode(args[4])!
    let down = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true)!
    let up = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false)!
    down.postToPid(pid)
    Thread.sleep(forTimeInterval: Double(args[5])!)
    up.postToPid(pid)
} else {
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
        as! [[String: Any]]
    let visible = windows.filter { $0[kCGWindowLayer as String] as? Int == 0 }
    guard let target = visible.first(where: { $0[kCGWindowOwnerPID as String] as? Int32 == pid }),
          let bounds = CGRect(dictionaryRepresentation: target[kCGWindowBounds as String] as! CFDictionary)
    else { exit(4) }
    if args[3] == "window" {
        print(target[kCGWindowNumber as String] as! UInt32)
        exit(0)
    }
    guard args[3] == "click" else { exit(5) }
    let point = CGPoint(x: bounds.minX + bounds.width * Double(args[4])!,
                        y: bounds.minY + bounds.height * Double(args[5])!)
    let hit = visible.first {
        CGRect(dictionaryRepresentation: $0[kCGWindowBounds as String] as! CFDictionary)?.contains(point) == true
    }
    guard hit?[kCGWindowNumber as String] as? UInt32 == target[kCGWindowNumber as String] as? UInt32 else { exit(4) }
    for kind in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] {
        guard isFront() else { exit(3) }
        CGEvent(mouseEventSource: nil, mouseType: kind, mouseCursorPosition: point, mouseButton: .left)!
            .post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.12)
    }
}
