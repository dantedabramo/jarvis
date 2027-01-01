// Jarvis's hands: reads the interface, moves its own cursor, and acts.
import AppKit
import ApplicationServices
import Carbon.HIToolbox

/// Marks events Jarvis makes, so they are never mistaken for the user's.
let jarvisTag: Int64 = 0x4A525653

/// Notices the user's own clicks, keys and scrolling while Jarvis is working.
/// Listens only: events are never changed, kept or blocked.
final class UserActivity {
    private var tap: CFMachPort?
    private var source: CFRunLoopSource?
    private(set) var last = 0.0
    var onEscape: () -> Void = {}

    func watch(_ on: Bool) {
        if on, tap == nil {
            let kinds: [CGEventType] = [.leftMouseDown, .rightMouseDown, .keyDown, .scrollWheel]
            let mask = kinds.reduce(CGEventMask(0)) { $0 | (1 << CGEventMask($1.rawValue)) }
            tap = CGEvent.tapCreate(
                tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly, eventsOfInterest: mask,
                callback: { _, type, event, me in
                    Unmanaged<UserActivity>.fromOpaque(me!).takeUnretainedValue().saw(type, event)
                    return Unmanaged.passUnretained(event)
                }, userInfo: Unmanaged.passUnretained(self).toOpaque())
            guard let tap else { return }
            source = CFMachPortCreateRunLoopSource(nil, tap, 0)
            CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
            CGEvent.tapEnable(tap: tap, enable: true)
        } else if !on, let old = tap {
            CGEvent.tapEnable(tap: old, enable: false)
            CFRunLoopRemoveSource(CFRunLoopGetMain(), source, .commonModes)
            CFMachPortInvalidate(old)
            (tap, source) = (nil, nil)
        }
    }
    private func saw(_ type: CGEventType, _ e: CGEvent) {
        if type == .tapDisabledByTimeout, let tap { return CGEvent.tapEnable(tap: tap, enable: true) }
        guard type != .tapDisabledByUserInput, e.getIntegerValueField(.eventSourceUserData) != jarvisTag else { return }
        if type == .keyDown, e.getIntegerValueField(.keyboardEventKeycode) == Int64(kVK_Escape) { return onEscape() }
        last = now()
    }
    var idleFor: Double { now() - last }
}

struct Element {
    let ref: AXUIElement, role: String, name: String, value: String, rect: CGRect
    let enabled: Bool, focused: Bool, on: Bool, secure: Bool
}

enum Interface {
    static let roles: [String: String] = [
        "AXButton": "button", "AXLink": "link", "AXCheckBox": "checkbox", "AXRadioButton": "radio button",
        "AXPopUpButton": "popup", "AXMenuButton": "menu button", "AXMenuBarItem": "menu", "AXMenuItem": "menu item",
        "AXTextField": "field", "AXTextArea": "text area", "AXComboBox": "combo box", "AXSlider": "slider",
        "AXDisclosureTriangle": "disclosure", "AXStaticText": "text", "AXHeading": "heading", "AXImage": "image",
        "AXCell": "cell", "AXRow": "row", "AXIncrementor": "stepper", "AXTab": "tab",
    ]
    static let editable: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox"]

    static func read(_ pid: pid_t, screens: [CGRect]) -> (window: String, elements: [Element]) {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.5)
        AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue)
        var queue: [(AXUIElement, CGRect)] = [], title = ""
        let everywhere = CGRect.infinite
        func element(_ v: CFTypeRef?) -> AXUIElement? {
            guard let v, CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
            return (v as! AXUIElement)
        }
        let window = element(Finder.get(app, kAXFocusedWindowAttribute)) ?? element(Finder.get(app, kAXMainWindowAttribute))
        if let window {
            title = Finder.get(window, kAXTitleAttribute) as? String ?? ""
            queue.append((window, Finder.rect(window) ?? everywhere))
        }
        if let bar = element(Finder.get(app, kAXMenuBarAttribute)) { queue.append((bar, everywhere)) }
        let focus = element(Finder.get(app, kAXFocusedUIElementAttribute))
        // Context menus and pop-ups hang off the app itself.
        for kid in Finder.get(app, kAXChildrenAttribute) as? [AXUIElement] ?? []
        where Finder.get(kid, kAXRoleAttribute) as? String == "AXMenu" { queue.append((kid, everywhere)) }

        var out: [Element] = [], i = 0
        let deadline = now() + 2.5
        while i < queue.count, i < 7000, now() < deadline {
            let (e, clip) = queue[i]; i += 1
            let role = Finder.get(e, kAXRoleAttribute) as? String ?? ""
            let r = Finder.rect(e)
            if let kind = roles[role], let r, r.width > 3, r.height > 3,
               clip.intersects(r), screens.contains(where: { $0.contains(CGPoint(x: r.midX, y: r.midY)) }) {
                let secure = Finder.get(e, kAXSubroleAttribute) as? String == "AXSecureTextField"
                var value = ""
                if editable.contains(role), !secure { value = Finder.get(e, kAXValueAttribute) as? String ?? "" }
                if role == "AXPopUpButton" || role == "AXSlider" { value = (Finder.get(e, kAXValueAttribute)).map { "\($0)" } ?? "" }
                let number = (Finder.get(e, kAXValueAttribute) as? NSNumber)?.intValue
                let on = (role == "AXCheckBox" || role == "AXRadioButton") ? number == 1
                    : Finder.get(e, kAXSelectedAttribute) as? Bool ?? false
                out.append(Element(
                    ref: e, role: secure ? "password field" : kind, name: clean(Finder.name(e, role), 90), value: clean(value, 120),
                    rect: r, enabled: Finder.get(e, kAXEnabledAttribute) as? Bool ?? true,
                    focused: focus.map { CFEqual($0, e) } ?? false, on: on, secure: secure))
            }
            if role == "AXMenuBarItem", Finder.get(e, kAXSelectedAttribute) as? Bool != true { continue }
            // Skip whatever has scrolled out of its container: it can't be clicked.
            if let r, r.width > 1, r.height > 1, !clip.intersects(r) { continue }
            let inner = role == "AXScrollArea" || role == "AXWebArea" ? (r.map { clip.intersection($0) } ?? clip) : clip
            for kid in Finder.get(e, kAXChildrenAttribute) as? [AXUIElement] ?? [] { queue.append((kid, inner)) }
        }
        out.sort { abs($0.rect.midY - $1.rect.midY) > 8 ? $0.rect.midY < $1.rect.midY : $0.rect.minX < $1.rect.minX }
        return (title, out)
    }
    static func clean(_ s: String, _ n: Int) -> String {
        String(s.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(n))
    }
}

enum Input {
    static func send(_ e: CGEvent?) {
        e?.setIntegerValueField(.eventSourceUserData, value: jarvisTag)
        e?.post(tap: .cghidEventTap)
    }
    static func mouse(_ t: CGEventType, _ p: CGPoint, _ b: CGMouseButton = .left, clicks: Int = 1) {
        let e = CGEvent(mouseEventSource: nil, mouseType: t, mouseCursorPosition: p, mouseButton: b)
        e?.setIntegerValueField(.mouseEventClickState, value: Int64(clicks))
        send(e)
    }
    static let codes: [String: Int] = [
        "return": kVK_Return, "enter": kVK_Return, "tab": kVK_Tab, "space": kVK_Space, "delete": kVK_Delete,
        "backspace": kVK_Delete, "escape": kVK_Escape, "esc": kVK_Escape, "left": kVK_LeftArrow, "right": kVK_RightArrow,
        "up": kVK_UpArrow, "down": kVK_DownArrow, "home": kVK_Home, "end": kVK_End, "pageup": kVK_PageUp,
        "pagedown": kVK_PageDown, "forwarddelete": kVK_ForwardDelete,
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
        "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
        "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
        "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    ]
    static let flags: [String: CGEventFlags] = [
        "cmd": .maskCommand, "command": .maskCommand, "shift": .maskShift, "option": .maskAlternate,
        "alt": .maskAlternate, "ctrl": .maskControl, "control": .maskControl,
    ]
    /// "cmd+shift+t". Returns false for a key it doesn't know.
    static func press(_ combo: String) -> Bool {
        var f: CGEventFlags = [], code: Int?
        for part in combo.lowercased().split(separator: "+").map({ $0.trimmingCharacters(in: .whitespaces) }) {
            if let m = flags[part] { f.insert(m) } else if code == nil, let c = codes[part] { code = c } else { return false }
        }
        guard let code else { return false }
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: down)
            e?.flags = f
            send(e)
        }
        return true
    }
    static func type(_ piece: String) {
        let u = Array(piece.utf16)
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down)
            e?.keyboardSetUnicodeString(stringLength: u.count, unicodeString: u)
            e?.flags = []
            send(e)
        }
    }
}

extension App {
    /// Everything on screen in the front app that can be read or used.
    func snapshot(_ reply: @escaping Reply) {
        guard let app = NSWorkspace.shared.frontmostApplication else { return reply(false, "no app is in front", [:]) }
        let all = screens().map(\.1), main = all[0]
        DispatchQueue.global(qos: .userInitiated).async {
            var (title, found) = Interface.read(app.processIdentifier, screens: all)
            if found.filter({ $0.role != "menu" }).count < 4 {
                Thread.sleep(forTimeInterval: 0.6)  // some apps build the list on first request
                (title, found) = Interface.read(app.processIdentifier, screens: all)
            }
            DispatchQueue.main.async {
                self.snapCount += 1
                self.elements = found
                let list = found.map { e in
                    ["role": e.role, "name": e.name, "value": e.value, "x": e.rect.midX - main.minX, "y": e.rect.midY - main.minY,
                     "enabled": e.enabled, "focused": e.focused, "on": e.on] as [String: Any]
                }
                reply(true, "", ["app": app.localizedName ?? "", "window": title, "elements": list, "snap": self.snapCount,
                                 "width": main.width, "height": main.height])
            }
        }
    }

    /// Name of whatever is at a point, for judging whether clicking it is risky.
    func whatsAt(_ p: CGPoint, _ reply: Reply) {
        var hit: AXUIElement?
        AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &hit)
        var names: [String] = []
        for _ in 0..<3 {  // an icon or label often sits inside the real button
            guard let e = hit else { break }
            let n = Finder.name(e, Finder.get(e, kAXRoleAttribute) as? String ?? "")
            if !n.isEmpty { names.append(Interface.clean(n, 80)) }
            guard let up = Finder.get(e, kAXParentAttribute), CFGetTypeID(up) == AXUIElementGetTypeID() else { break }
            hit = (up as! AXUIElement)
        }
        reply(true, names.joined(separator: " / "), [:])
    }

    func act(_ m: [String: Any], _ reply: @escaping Reply) {
        let began = now(), run = actRun
        let finish: Reply = { ok, text, _ in
            reply(ok, text, ["user": self.activity.last > began])
        }
        // Never fight the user for the keyboard and mouse: wait for a pause.
        func whenFree(_ go: @escaping () -> Void) {
            if run != actRun { return finish(false, "it was stopped", [:]) }
            if activity.idleFor > 0.8 { return go() }
            if now() - began > 10 { return finish(false, "the user is busy with the mouse or keyboard", [:]) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { whenFree(go) }
        }
        let kind = m["kind"] as? String ?? ""
        var target: Element?, point: CGPoint?
        if let i = m["index"] as? Int {
            guard m["snap"] as? Int == snapCount, elements.indices.contains(i) else {
                return finish(false, "the screen has changed; look again", [:])
            }
            let e = elements[i]
            guard let r = Finder.rect(e.ref), abs(r.midX - e.rect.midX) < 6, abs(r.midY - e.rect.midY) < 6 else {
                return finish(false, "\(e.name) has moved; look again", [:])
            }
            guard e.enabled || kind == "scroll" else { return finish(false, "\(e.name) is disabled", [:]) }
            target = e
            point = CGPoint(x: r.midX, y: r.midY)
        } else if let x = m["x"] as? Double, let y = m["y"] as? Double {
            point = CGPoint(x: x, y: y)
        }
        let text = m["text"] as? String ?? ""
        let go = { self.perform(kind, target, point, text, m, run, finish) }
        guard let point else { return whenFree(go) }
        fly(to: point, target: target?.rect) { whenFree(go) }
    }

    private func perform(_ kind: String, _ e: Element?, _ p: CGPoint?, _ text: String, _ m: [String: Any], _ run: Int, _ done: @escaping Reply) {
        guard run == actRun else { return done(false, "it was stopped", [:]) }
        func later(_ s: Double, _ f: @escaping () -> Void) { DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: f) }
        func real(_ button: CGMouseButton, _ clicks: Int) {
            guard let p else { return done(false, "there is nowhere to click", [:]) }
            let old = CGEvent(source: nil)?.location
            let (down, up): (CGEventType, CGEventType) = button == .left ? (.leftMouseDown, .leftMouseUp) : (.rightMouseDown, .rightMouseUp)
            for n in 1...clicks { Input.mouse(down, p, button, clicks: n); Input.mouse(up, p, button, clicks: n) }
            later(0.08) {
                if let old { CGWarpMouseCursorPosition(old) }  // the user's pointer goes back where it was
                done(true, "", [:])
            }
        }
        hud.pressedAt = p == nil ? nil : now()
        switch kind {
        case "click":
            if let e {
                if ["field", "text area", "combo box", "password field"].contains(e.role),
                   AXUIElementSetAttributeValue(e.ref, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success {
                    return later(0.05) { done(true, "", [:]) }
                }
                if !["text", "image", "cell", "row", "heading"].contains(e.role),
                   AXUIElementPerformAction(e.ref, kAXPressAction as CFString) == .success {
                    return later(0.05) { done(true, "", [:]) }
                }
            }
            real(.left, 1)
        case "double_click": real(.left, 2)
        case "right_click":
            if let e, AXUIElementPerformAction(e.ref, kAXShowMenuAction as CFString) == .success { return later(0.1) { done(true, "", [:]) } }
            real(.right, 1)
        case "type":
            if let e { AXUIElementSetAttributeValue(e.ref, kAXFocusedAttribute as CFString, kCFBooleanTrue) }
            later(0.12) {
                if let app = NSWorkspace.shared.frontmostApplication,
                   let f = Finder.get(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedUIElementAttribute),
                   CFGetTypeID(f) == AXUIElementGetTypeID(),
                   Finder.get(f as! AXUIElement, kAXSubroleAttribute) as? String == "AXSecureTextField" {
                    return done(false, "that's a password field; I don't type passwords", [:])
                }
                let chars = Array(text)
                func next(_ i: Int) {
                    guard run == self.actRun else { return done(false, "typing was stopped partway", [:]) }
                    guard i < chars.count else { return done(true, "", [:]) }
                    if chars[i].isNewline {  // a line break that can't submit a form or send a message
                        _ = Input.press("shift+return")
                        return later(0.02) { next(i + 1) }
                    }
                    var j = i
                    while j < chars.count, j < i + 8, !chars[j].isNewline { j += 1 }
                    Input.type(String(chars[i..<j]))
                    later(0.02) { next(j) }
                }
                next(0)
            }
        case "press":
            Input.press(text) ? later(0.05) { done(true, "", [:]) } : done(false, "I don't know the key \(text)", [:])
        case "scroll":
            let f = screens()[0].1, at = p ?? CGPoint(x: f.midX, y: f.midY)
            let up = text.hasPrefix("up")
            for i in 0..<14 {
                later(Double(i) * 0.016) {
                    let e = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1, wheel1: up ? 45 : -45, wheel2: 0, wheel3: 0)
                    e?.location = at
                    Input.send(e)
                }
            }
            later(0.4) { done(true, "", [:]) }
        case "drag":
            guard let p, let x = m["tx"] as? Double, let y = m["ty"] as? Double else { return done(false, "nowhere to drag to", [:]) }
            let end = CGPoint(x: x, y: y), old = CGEvent(source: nil)?.location
            Input.mouse(.leftMouseDown, p)
            fly(to: end, target: nil) {}
            for i in 1...20 {
                later(0.1 + Double(i) * 0.03) {
                    let t = smooth(Double(i) / 20)
                    Input.mouse(.leftMouseDragged, CGPoint(x: p.x + (x - p.x) * t, y: p.y + (y - p.y) * t))
                }
            }
            later(0.85) {
                Input.mouse(.leftMouseUp, end)
                if let old { CGWarpMouseCursorPosition(old) }
                done(true, "", [:])
            }
        default: done(false, "unknown action", [:])
        }
    }

    /// Jarvis's cursor travels to a point and locks on.
    func fly(to p: CGPoint, target: CGRect?, then: @escaping () -> Void) {
        let all = screens()
        let (screen, frame) = all.first { $0.1.contains(p) } ?? all[0]
        func local(_ q: CGPoint) -> CGPoint { CGPoint(x: q.x - frame.minX, y: q.y - frame.minY) }
        let main = all[0].1
        let from = lastTip ?? CGPoint(x: main.midX, y: main.minY + 60)
        show(on: screen)
        hud.pressedAt = nil
        let far = hypot(p.x - from.x, p.y - from.y)
        let d = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion ? 0.01 : 0.22 + min(0.4, far / 2600)
        hud.glide = Glide(from: local(from), to: local(p), start: now(), duration: d)
        lastTip = p
        DispatchQueue.main.asyncAfter(deadline: .now() + d + 0.1, execute: then)
    }

    /// Stop any action in flight; the next step of it will see the new number.
    func stopActing() {
        actRun += 1
        scheduleHide(0.6)
    }
}
