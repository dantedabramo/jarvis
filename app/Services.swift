// Calendar, window arranging and selected text, done natively for the core.
import AppKit
import ApplicationServices
import Carbon.HIToolbox
import EventKit

extension App {
    // MARK: Calendar

    func withCalendar(_ reply: @escaping Reply, _ body: @escaping () -> Void) {
        store.requestFullAccessToEvents { ok, _ in
            DispatchQueue.main.async {
                ok ? body() : reply(false, "macOS needs permission: turn on Jarvis in System Settings, Privacy and Security, Calendars", [:])
            }
        }
    }
    static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()
    func listEvents(days: Int, _ reply: Reply) {
        let start = Date(), day = Calendar.current.startOfDay(for: start)
        guard let end = Calendar.current.date(byAdding: .day, value: days, to: day) else { return }
        let found = store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: nil))
            .sorted { $0.startDate < $1.startDate }.prefix(60)
            .map { ["title": $0.title ?? "Untitled", "start": Self.stamp.string(from: $0.startDate), "allday": $0.isAllDay] as [String: Any] }
        let data = (try? JSONSerialization.data(withJSONObject: Array(found))) ?? Data("[]".utf8)
        reply(true, String(decoding: data, as: UTF8.self), [:])
    }
    func dropEvent(_ m: [String: Any], _ reply: Reply) {
        guard let e = store.event(withIdentifier: m["key"] as? String ?? ""), (try? store.remove(e, span: .thisEvent)) != nil
        else { return reply(false, "that event is no longer there", [:]) }
        reply(true, "\(e.title ?? "the event") is off your calendar", [:])
    }
    func addEvent(_ m: [String: Any], _ reply: Reply) {
        guard let start = Self.stamp.date(from: m["start"] as? String ?? ""), let cal = store.defaultCalendarForNewEvents
        else { return reply(false, "there is no calendar to add to", [:]) }
        let e = EKEvent(eventStore: store)
        e.title = m["title"] as? String ?? "Event"
        e.startDate = start
        e.endDate = start.addingTimeInterval(Double(max(5, m["minutes"] as? Int ?? 60)) * 60)
        e.calendar = cal
        do { try store.save(e, span: .thisEvent); reply(true, e.eventIdentifier ?? "", [:]) } catch { reply(false, error.localizedDescription, [:]) }
    }

    // MARK: Windows

    func arrange(_ action: String, _ reply: Reply) {
        guard let app = NSWorkspace.shared.frontmostApplication,
              let v = Finder.get(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute),
              CFGetTypeID(v) == AXUIElementGetTypeID()
        else { return reply(false, "there is no window in front", [:]) }
        let win = v as! AXUIElement
        if action == "minimize" {
            let ok = AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanTrue) == .success
            return reply(ok, ok ? "minimized" : "that window can't be minimized", [:])
        }
        guard let r = Finder.rect(win) else { return reply(false, "that window can't be moved", [:]) }
        let all = screens(), mid = CGPoint(x: r.midX, y: r.midY)
        let (screen, full) = all.first { $0.1.contains(mid) } ?? all[0]
        let f = screen.frame, u = screen.visibleFrame  // leaves room for the Dock and menu bar
        let area = CGRect(x: full.minX + u.minX - f.minX, y: full.minY + f.maxY - u.maxY, width: u.width, height: u.height)
        var to = area
        switch action {
        case "left": to.size.width = area.width / 2
        case "right": to.size.width = area.width / 2; to.origin.x = area.midX
        case "maximize": break
        case "center":
            to.size = CGSize(width: min(r.width, area.width), height: min(r.height, area.height))
            to.origin = CGPoint(x: area.midX - to.width / 2, y: area.midY - to.height / 2)
        default: return reply(false, "unknown position", [:])
        }
        var size = to.size, origin = to.origin
        let s = AXValueCreate(.cgSize, &size)!, o = AXValueCreate(.cgPoint, &origin)!
        // Size, place, size again: a window near an edge refuses to grow at first.
        AXUIElementSetAttributeValue(win, kAXSizeAttribute as CFString, s)
        let ok = AXUIElementSetAttributeValue(win, kAXPositionAttribute as CFString, o) == .success
        AXUIElementSetAttributeValue(win, kAXSizeAttribute as CFString, s)
        let end = Finder.rect(win) ?? r
        let there = ok && abs(end.minX - to.minX) < 40 && abs(end.minY - to.minY) < 40
        reply(there, there ? "the \(app.localizedName ?? "") window is now: \(action)" : "that window wouldn't move there", [:])
    }

    // MARK: Selected text

    func key(_ code: Int) {
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: down)
            e?.flags = .maskCommand
            Input.send(e)
        }
    }
    /// Everything on the clipboard, so it can be put back afterwards.
    func clipboard() -> [NSPasteboardItem] {
        (NSPasteboard.general.pasteboardItems ?? []).map { old in
            let copy = NSPasteboardItem()
            for t in old.types { if let d = old.data(forType: t) { copy.setData(d, forType: t) } }
            return copy
        }
    }
    func restore(_ items: [NSPasteboardItem]) {
        NSPasteboard.general.clearContents()
        if !items.isEmpty { NSPasteboard.general.writeObjects(items) }
    }
    func readSelection(_ reply: @escaping Reply) {
        if let app = NSWorkspace.shared.frontmostApplication,
           let f = Finder.get(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedUIElementAttribute),
           CFGetTypeID(f) == AXUIElementGetTypeID(),
           let t = Finder.get(f as! AXUIElement, kAXSelectedTextAttribute) as? String, !t.isEmpty {
            return reply(true, t, [:])
        }
        let saved = clipboard(), before = NSPasteboard.general.changeCount
        key(kVK_ANSI_C)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
            guard NSPasteboard.general.changeCount != before else { return reply(true, "", [:]) }
            let t = NSPasteboard.general.string(forType: .string) ?? ""
            self.restore(saved)
            reply(true, t, [:])
        }
    }
    func paste(_ text: String, _ reply: @escaping Reply) {
        let id = NSWorkspace.shared.frontmostApplication?.bundleIdentifier?.lowercased() ?? ""
        // In a terminal, pasted text can run as commands.
        if ["terminal", "iterm", "warp", "ghostty", "kitty", "alacritty", "wezterm"].contains(where: id.contains) {
            return reply(false, "I don't paste into terminal windows", [:])
        }
        let saved = clipboard()
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        key(kVK_ANSI_V)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) {
            self.restore(saved)
            reply(true, "replaced", [:])
        }
    }
}
