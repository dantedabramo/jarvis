// Jarvis.app: runs the core (Python), and is its eyes, ears and hands on this Mac.
// The two talk in JSON lines over stdin and stdout.
import AVFoundation
import AppKit
import ApplicationServices
import Carbon.HIToolbox
import EventKit
import SwiftUI

func now() -> Double { Date.timeIntervalSinceReferenceDate }
func smooth(_ x: Double) -> Double { let t = min(1, max(0, x)); return t * t * (3 - 2 * t) }

final class App: NSObject, NSApplicationDelegate {
    typealias Reply = (Bool, String, [String: Any]) -> Void

    let hud = HUD(), model = Model(), audio = AudioIO(), activity = UserActivity(), store = EKEventStore()
    let glow = EdgeGlow(frame: .zero)
    var orb: Panel!, edge: Panel!, overlay: Panel!, pill: PillPanel!, window: NSWindow?, status: NSStatusItem!
    let pauseItem = NSMenuItem(title: "Pause Listening", action: #selector(togglePause), keyEquivalent: "")
    var python = Process(), input = Pipe(), output = Pipe(), buffer = Data()
    let writer = DispatchQueue(label: "jarvis.writer")  // a slow reader must never stall the interface
    var restarts: [Date] = [], paused = false, quitting = false, orbShown = false, glowing = 0.0
    var hide: DispatchWorkItem?, hidePill: DispatchWorkItem?, hideCard: DispatchWorkItem?
    var captions: [String] = []
    var elements: [Element] = [], snapCount = 0, actRun = 0
    var lastTip: CGPoint?  // where his cursor was, in global coordinates from the top left

    static let home: URL = {
        if let p = ProcessInfo.processInfo.environment["JARVIS_HOME"] { return URL(fileURLWithPath: p) }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Jarvis")
    }()

    func applicationDidFinishLaunching(_: Notification) {
        signal(SIGPIPE, SIG_IGN)
        orb = Panel(orbFrame(), Orb(hud: hud))
        edge = Panel(NSScreen.screens[0].frame, EmptyView())
        edge.contentView = glow
        overlay = Panel(NSScreen.screens[0].frame, Overlay(hud: hud))
        pill = PillPanel(hud: hud, stop: { [weak self] in self?.cancelTask() }, answer: { [weak self] yes in
            self?.hud.question = ""
            self?.send(["event": "answer", "yes": yes])
        })
        NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
        ) { [weak self] _ in
            guard let self else { return }
            orb.setFrame(orbFrame(), display: true)
        }
        activity.onEscape = { [weak self] in self?.cancelTask() }
        model.send = { [weak self] m in self?.send(m) }
        audio.onEvent = { [weak self] m in self?.send(m) }
        audio.onLevel = { [weak self] v in if self?.hud.state == "speaking" { self?.hud.level = v } }
        audio.onClip = { [weak self] text in self?.spoke(text) }
        audio.onTrouble = { [weak self] text in self?.model.trouble = text }
        makeMenus()
        listenForShortcut()
        model.refresh()
        if !model.ready { openWindow() }
        AVCaptureDevice.requestAccess(for: .audio) { _ in
            DispatchQueue.main.async { self.model.refresh(); self.launch() }
        }
    }

    // MARK: Menus and window

    func makeMenus() {
        status = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        setIcon("idle")
        let menu = NSMenu()
        menu.addItem(withTitle: "Open Jarvis", action: #selector(openWindow), keyEquivalent: "")
        menu.addItem(withTitle: "Talk to Jarvis (⌃⌥J)", action: #selector(summon), keyEquivalent: "")
        menu.addItem(pauseItem)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Jarvis", action: #selector(quit), keyEquivalent: "q")
        for i in menu.items { i.target = self }
        status.menu = menu
        // So that copy, paste and closing work in the window
        let bar = NSMenu(), app = NSMenuItem(), edit = NSMenuItem()
        app.submenu = NSMenu(); edit.submenu = NSMenu(title: "Edit")
        app.submenu!.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        app.submenu!.addItem(withTitle: "Quit Jarvis", action: #selector(quit), keyEquivalent: "q").target = self
        for (t, a, k) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.submenu!.addItem(withTitle: t, action: Selector((a)), keyEquivalent: k)
        }
        bar.items = [app, edit]
        NSApp.mainMenu = bar
    }
    func setIcon(_ state: String) {
        let name = state == "paused" ? "mic.slash" : state == "idle" ? "circle.hexagongrid" : "circle.hexagongrid.fill"
        status.button?.image = NSImage(systemSymbolName: name, accessibilityDescription: "Jarvis, \(state)")
    }
    @objc func openWindow() {
        model.refresh()
        if window == nil {
            let w = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 860, height: 600),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
            w.title = "Jarvis"
            w.titlebarAppearsTransparent = true
            w.contentView = NSHostingView(rootView: MainView(m: model))
            w.contentMinSize = NSSize(width: 720, height: 480)
            w.isReleasedWhenClosed = false
            w.center()
            w.setFrameAutosaveName("main")
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
    func applicationDidBecomeActive(_: Notification) { model.refresh() }
    func applicationShouldHandleReopen(_: NSApplication, hasVisibleWindows: Bool) -> Bool { openWindow(); return false }
    func applicationWillTerminate(_: Notification) {
        quitting = true
        if python.isRunning { python.terminate() }
    }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func togglePause() {
        paused.toggle()
        model.paused = paused
        pauseItem.title = paused ? "Resume Listening" : "Pause Listening"
        send(["event": "pause", "on": paused])
    }
    @objc func summon() {
        if paused { togglePause() }
        send(["event": "summon"])
    }
    /// Control-Option-J: talk without saying his name, or cut him off.
    func listenForShortcut() {
        var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, me in
            Unmanaged<App>.fromOpaque(me!).takeUnretainedValue().summon()
            return noErr
        }, 1, &kind, Unmanaged.passUnretained(self).toOpaque(), nil)
        var ref: EventHotKeyRef?
        RegisterEventHotKey(UInt32(kVK_ANSI_J), UInt32(controlKey | optionKey),
                            EventHotKeyID(signature: 0x4A525653, id: 1), GetApplicationEventTarget(), 0, &ref)
    }

    // MARK: The core

    func launch() {
        python = Process(); input = Pipe(); output = Pipe(); buffer = Data()
        let home = Self.home
        try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        // The downloaded app carries its own Python; one built by install.sh uses the one it set up.
        let inside = Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3.13")
        let whole = inside.map { FileManager.default.isExecutableFile(atPath: $0.path) } ?? false
        python.executableURL = whole ? inside! : home.appendingPathComponent("venv/bin/python")
        python.arguments = [(whole ? Bundle.main.resourceURL! : home).appendingPathComponent("core/jarvis.py").path]
        var env = ProcessInfo.processInfo.environment
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PATH"] = (env["PATH"] ?? "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"
        python.environment = env
        python.standardInput = input
        python.standardOutput = output
        let log = home.appendingPathComponent("jarvis.log")
        let size = (try? FileManager.default.attributesOfItem(atPath: log.path)[.size]) as? Int
        if size == nil || size! > 500_000 {
            FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        let handle = try? FileHandle(forWritingTo: log)
        _ = try? handle?.seekToEnd()
        python.standardError = handle
        output.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            DispatchQueue.main.async { self.feed(d) }
        }
        python.terminationHandler = { p in
            DispatchQueue.main.async {
                self.audio.listen(false); self.audio.hush(); self.audio.keepOpen(false)
                if self.quitting { return }
                if p.terminationStatus == 0 { NSApp.terminate(nil) }
                self.setState("idle")
                self.restarts = self.restarts.filter { $0.timeIntervalSinceNow > -120 } + [Date()]
                if self.restarts.count <= 3 { return self.launch() }
                self.model.trouble = "Jarvis keeps stopping. Details are in jarvis.log, in his Library folder."
                self.openWindow()
            }
        }
        do { try python.run() } catch {
            model.trouble = "Jarvis isn't fully installed. Download it again, or run install.sh."
            return openWindow()
        }
        if let secret = Keychain.read() { send(["event": "phone", "password": secret]) }
    }
    func send(_ o: [String: Any]) {
        guard var d = try? JSONSerialization.data(withJSONObject: o) else { return }
        d.append(10)
        writer.async { [pipe = input] in try? pipe.fileHandleForWriting.write(contentsOf: d) }
    }
    func feed(_ d: Data) {
        buffer.append(d)
        while let nl = buffer.firstIndex(of: 10) {
            let line = buffer[buffer.startIndex..<nl]
            if let m = try? JSONSerialization.jsonObject(with: line) as? [String: Any] { handle(m) }
            buffer.removeSubrange(buffer.startIndex...nl)
        }
    }

    func handle(_ m: [String: Any]) {
        let id = m["id"] as? Int ?? 0
        func reply(_ ok: Bool, _ text: String, _ extra: [String: Any] = [:]) {
            send(["id": id, "ok": ok, "text": text].merging(extra) { a, _ in a })
        }
        let on = m["on"] as? Bool ?? false
        switch m["cmd"] as? String {
        case "state": setState(m["state"] as? String ?? "idle")
        case "caption":
            hud.who = m["who"] as? String ?? "info"
            hud.caption = m["text"] as? String ?? ""
        case "level": hud.level = m["v"] as? Double ?? 0
        case "veil":
            orb.alphaValue = on ? 0 : orbShown ? 1 : 0
            edge.alphaValue = on ? 0 : glowing
        case "card": showCard(m)
        case "play": audio.play(id: id, text: m["text"] as? String ?? "", pcm: AudioIO.unpack(m["pcm"] as? String ?? ""))
        case "chime": audio.chime()
        case "hush": audio.hush()
        case "hold": audio.hold(m["seconds"] as? Double ?? 0, level: Float(m["level"] as? Double ?? 0))
        case "speaker": audio.keepOpen(on)
        case "mic": audio.listen(on)
        case "task": showTask(m)
        case "stopacting": stopActing()
        case "ask":
            hud.question = m["text"] as? String ?? ""
            hidePill?.cancel()
            if hud.question.isEmpty { if !hud.task.control { pill.vanish() } } else { pill.appear() }
        case "settings": model.load(m)
        case "voiceknown":
            model.voiceKnown = on
            if !on { openWindow() }
        case "enroll":
            model.enrolling = (m["line"] as? String ?? "", m["step"] as? Int ?? 0, m["of"] as? Int ?? 8)
            if model.enrolling.step > model.enrolling.of { model.voiceKnown = true }
        case "setup":
            (model.loading, model.loaded) = (m["text"] as? String ?? "", m["done"] as? Double ?? 0)
            if !model.loading.isEmpty, window?.isVisible != true { openWindow() }
        case "calls": model.calls = (m["calls"] as? [[String: Any]] ?? []).map { (Date(timeIntervalSince1970: $0["at"] as? Double ?? 0), $0["message"] as? String ?? "") }
        case "phonestatus": model.phoneStatus = m["text"] as? String ?? ""
        case "openphone": model.page = .phone; openWindow()
        case "opensettings": model.page = .settings; openWindow()
        case "calendar": withCalendar(reply) { self.listEvents(days: m["days"] as? Int ?? 7, reply) }
        case "dropevent": withCalendar(reply) { self.dropEvent(m, reply) }
        case "addevent": withCalendar(reply) { self.addEvent(m, reply) }
        case "snapshot", "whatsat", "act", "window", "selection", "replace":
            guard AXIsProcessTrusted() else {
                model.page = .setup
                openWindow()
                return reply(false, "macOS needs a permission first: Accessibility, for Jarvis, in the setup window that just opened")
            }
            switch m["cmd"] as! String {
            case "snapshot": snapshot(reply)
            case "act": act(m, reply)
            case "whatsat": whatsAt(CGPoint(x: m["x"] as? Double ?? 0, y: m["y"] as? Double ?? 0), reply)
            case "window": arrange(m["action"] as? String ?? "", reply)
            case "selection": readSelection(reply)
            default: paste(m["text"] as? String ?? "", reply)
            }
        default: break
        }
    }

    // MARK: On screen

    /// Screens in Accessibility coordinates (origin at the top left of the main display).
    func screens() -> [(NSScreen, CGRect)] {
        let h = NSScreen.screens[0].frame.height
        return NSScreen.screens.map { s in
            (s, CGRect(x: s.frame.minX, y: h - s.frame.maxY, width: s.frame.width, height: s.frame.height))
        }
    }
    func orbFrame() -> CGRect {
        let f = NSScreen.screens[0].frame
        return CGRect(x: f.midX - 480, y: f.midY - 300, width: 960, height: 600)
    }
    func setState(_ name: String) {
        hud.state = name
        model.state = name
        setIcon(name)
        glow.tint(thinking: name == "thinking")
        showGlow(["listening", "thinking", "speaking"].contains(name) ? 1 : name == "control" ? 0.45 : 0)
        showOrb(["listening", "thinking", "speaking"].contains(name))
    }
    /// The light round the screen: on while he is with you, fainter while he works.
    func showGlow(_ strength: Double) {
        guard strength != glowing else { return }
        if glowing == 0 {
            edge.setFrame(NSScreen.screens[0].frame, display: true)
            edge.alphaValue = 0
            edge.orderFrontRegardless()
            glow.run(true)
        }
        glowing = strength
        NSAnimationContext.runAnimationGroup({ c in
            c.duration = strength > 0 ? 0.18 : 0.4
            edge.animator().alphaValue = strength
        }, completionHandler: {
            if self.glowing == 0 { self.edge.orderOut(nil); self.glow.run(false) }
        })
    }
    /// Gone means gone: nothing on screen, so nothing is drawn either.
    func showOrb(_ on: Bool) {
        guard on != orbShown else { return }
        orbShown = on
        if on {
            orb.setFrame(orbFrame(), display: true)
            orb.orderFrontRegardless()
        }
        withAnimation(on ? .spring(duration: 0.35, bounce: 0.2) : .easeIn(duration: 0.2)) { hud.orbOn = on }
        NSAnimationContext.runAnimationGroup({ c in
            c.duration = on ? 0.1 : 0.25
            orb.animator().alphaValue = on ? 1 : 0
        }, completionHandler: {
            if !self.orbShown { self.orb.orderOut(nil); self.hud.card = nil }
        })
    }
    /// The caption follows the voice: the sentence being spoken and the one before.
    func spoke(_ text: String) {
        if hud.state != "speaking" { captions = [] }
        captions = (captions + [text]).suffix(2)
        setState("speaking")
        (hud.who, hud.caption) = ("jarvis", captions.joined(separator: " "))
    }
    func showCard(_ m: [String: Any]) {
        let rows = (m["rows"] as? [[String]] ?? []).prefix(9)
        withAnimation(.easeOut(duration: 0.2)) { hud.card = rows.isEmpty ? nil : (m["title"] as? String ?? "", Array(rows)) }
        hideCard?.cancel()
        let w = DispatchWorkItem { withAnimation(.easeIn(duration: 0.2)) { self.hud.card = nil } }
        hideCard = w
        DispatchQueue.main.asyncAfter(deadline: .now() + (m["seconds"] as? Double ?? 14), execute: w)
    }
    func cancelTask() {
        guard hud.task.active else { return }
        stopActing()
        send(["event": "cancel"])
    }
    func showTask(_ m: [String: Any]) {
        model.update(m)
        if m["background"] as? Bool ?? false { return }
        let t = TaskInfo(title: m["title"] as? String ?? "", state: m["state"] as? String ?? "", step: m["step"] as? String ?? "",
                         done: 0, control: m["control"] as? Bool ?? false)
        hud.task = t
        activity.watch(t.active)
        if t.state == "cancelling" { stopActing() }
        hidePill?.cancel()
        guard t.control || !hud.question.isEmpty else { return pill.vanish() }
        pill.appear()
        if !t.active {
            let w = DispatchWorkItem { self.pill.vanish() }
            hidePill = w
            DispatchQueue.main.asyncAfter(deadline: .now() + 2, execute: w)
            scheduleHide(1)
        }
    }
    func show(on screen: NSScreen) {
        hide?.cancel()
        hud.overlayOn = true
        overlay.setFrame(screen.frame, display: true)
        overlay.orderFrontRegardless()
        scheduleHide(14)
    }
    func scheduleHide(_ s: Double) {
        hide?.cancel()
        let w = DispatchWorkItem {
            self.overlay.orderOut(nil)
            (self.hud.overlayOn, self.hud.glide) = (false, nil)
        }
        hide = w
        DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: w)
    }
}

/// `Jarvis --render <folder>` draws the interface to pictures, for checking the design.
@MainActor func render(_ folder: String) {
    func save(_ v: some View, _ size: CGSize, _ name: String, dark: Bool = true) {
        let w = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: [.borderless], backing: .buffered, defer: false)
        w.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        let h = NSHostingView(rootView: v.frame(width: size.width, height: size.height).background(Color(nsColor: .windowBackgroundColor)))
        w.contentView = h
        h.frame = CGRect(origin: .zero, size: size)
        h.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        guard let rep = h.bitmapImageRepForCachingDisplay(in: h.bounds) else { return }
        h.cacheDisplay(in: h.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "\(folder)/\(name).png"))
    }
    let h = HUD(); h.question = "Shall I send Anna this: I'm running about ten minutes late, order without me"
    save(TaskPill(hud: h, stop: {}, answer: { _ in }), CGSize(width: 440, height: 120), "window-ask")
    let m = Model.sample()
    for p in Page.allCases { m.page = p; save(MainView(m: m), CGSize(width: 860, height: 600), "window-\(p.rawValue)") }
    m.page = .home; save(MainView(m: m), CGSize(width: 860, height: 600), "window-home-light", dark: false)
    m.voiceKnown = false; m.enrolling = ("Hey Jarvis, turn the volume down a little.", 2, 8); m.page = .setup
    save(MainView(m: m), CGSize(width: 860, height: 600), "window-teach")
}

let app = NSApplication.shared
if let i = CommandLine.arguments.firstIndex(of: "--render"), CommandLine.arguments.count > i + 1 {
    MainActor.assumeIsolated { render(CommandLine.arguments[i + 1]) }
    exit(0)
}
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
