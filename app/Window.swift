// The Jarvis window: what he is doing, the phone, what he remembers, and setup.
import AVFoundation
import AppKit
import EventKit
import ServiceManagement
import SwiftUI

enum Page: String, CaseIterable, Identifiable {
    case home, phone, memory, settings, setup
    var id: String { rawValue }
    var title: String { ["home": "Activity", "phone": "Phone", "memory": "Memory", "settings": "Settings", "setup": "Setup"][rawValue]! }
    var symbol: String { ["home": "list.bullet", "phone": "phone", "memory": "brain", "settings": "slider.horizontal.3", "setup": "checklist"][rawValue]! }
}

struct Job: Identifiable, Equatable {
    let id: Int
    var title = "", state = "", step = "", answer = "", steps: [[String]] = [], at = Date(), seconds = 0.0, background = false
    var active: Bool { ["running", "waiting", "cancelling"].contains(state) }
}

final class Model: ObservableObject {
    @Published var page = Page.home
    @Published var state = "idle"
    @Published var paused = false
    @Published var trouble: String?
    @Published var loading = ""  // the first download, and how far it has got
    @Published var loaded = 0.0
    @Published var jobs: [Job] = []
    @Published var calls: [(Date, String)] = []
    // settings
    @Published var name = ""
    @Published var voice = "bm_george"
    @Published var speed = 1.05
    @Published var ownerOnly = true
    @Published var followUp = 10
    @Published var quiet = "auto"
    @Published var facts: [String] = []
    @Published var phone: [String: Any] = [:]
    @Published var phoneStatus = ""
    // setup
    @Published var mic = false
    @Published var accessibility = false
    @Published var screen = false
    @Published var calendar = false
    @Published var login = false
    @Published var claude = false
    @Published var voiceKnown = true
    @Published var enrolling: (line: String, step: Int, of: Int) = ("", 0, 8)
    var send: ([String: Any]) -> Void = { _ in }

    var ready: Bool { mic && accessibility && screen && claude && voiceKnown }

    func load(_ m: [String: Any]) {
        name = m["name"] as? String ?? name
        voice = m["voice"] as? String ?? voice
        speed = m["speed"] as? Double ?? speed
        ownerOnly = m["owner_only"] as? Bool ?? ownerOnly
        followUp = m["follow_up"] as? Int ?? followUp
        quiet = m["quiet"] as? String ?? quiet
        facts = m["facts"] as? [String] ?? facts
        phone = m["phone"] as? [String: Any] ?? phone
    }
    func set(_ key: String, _ value: Any) { send(["event": "set", "key": key, "value": value]) }
    func refresh() {
        mic = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
        accessibility = AXIsProcessTrusted()
        screen = CGPreflightScreenCaptureAccess()
        calendar = EKEventStore.authorizationStatus(for: .event) == .fullAccess
        login = SMAppService.mainApp.status == .enabled
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        claude = ["\(home)/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"].contains(where: FileManager.default.isExecutableFile)
    }
    func update(_ m: [String: Any]) {
        guard let id = m["id"] as? Int, let title = m["title"] as? String, !["Reporting", "Undoing", "Timer"].contains(title) else { return }
        let j = Job(id: id, title: title, state: m["state"] as? String ?? "", step: m["step"] as? String ?? "", answer: m["answer"] as? String ?? "",
                    steps: m["steps"] as? [[String]] ?? [], at: Date(timeIntervalSince1970: m["at"] as? Double ?? 0), seconds: m["seconds"] as? Double ?? 0,
                    background: m["background"] as? Bool ?? false)
        if let i = jobs.firstIndex(where: { $0.id == id }) { jobs[i] = j } else { jobs.insert(j, at: 0) }
        if jobs.count > 100 { jobs.removeLast() }
    }

    static func sample() -> Model {
        let m = Model()
        (m.mic, m.accessibility, m.claude, m.name) = (true, true, true, "Sam")
        m.facts = ["The user is vegetarian", "The user's sister is called Anna"]
        m.calls = [(Date().addingTimeInterval(36000), "Good morning sir. It's seven o'clock, and you have the dentist at nine.")]
        m.phone = ["jarvis": "jarvis.sam", "me": "sam.phone", "answer": true]
        let t = Date()
        m.jobs = [
            Job(id: 5, title: "Compare three budget microphones for podcasting", state: "running", step: "Reading a web page", steps: [["Searching the web", "done"], ["Reading a web page", "running"]], at: t, seconds: 48, background: true),
            Job(id: 4, title: "text Anna that I'm running ten minutes late", state: "completed", answer: "Sent to Anna.", steps: [["Looking up Anna", "done"], ["Writing a message", "done"]], at: t.addingTimeInterval(-240), seconds: 6.2),
            Job(id: 3, title: "put all the screenshots on my desktop in a folder", state: "completed", answer: "Done, 14 screenshots are in a folder called Screenshots.", steps: [["Looking in ~/Desktop", "done"], ["Moving files", "done"]], at: t.addingTimeInterval(-900), seconds: 4.8),
            Job(id: 2, title: "open Photoshop", state: "failed", step: "Photoshop isn't installed on this Mac", at: t.addingTimeInterval(-1500), seconds: 1.1),
            Job(id: 1, title: "what's on tomorrow", state: "completed", answer: "Dentist at nine, then lunch with Sam at one.", at: t.addingTimeInterval(-4000), seconds: 2.0),
        ]
        return m
    }
}

enum Keychain {
    private static let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "Jarvis calling account", kSecAttrAccount as String: "jarvis"]
    static func read() -> String? {
        var out: CFTypeRef?
        let q = query.merging([kSecReturnData as String: true]) { a, _ in a }
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(decoding: d, as: UTF8.self)
    }
    static func write(_ s: String) {
        SecItemDelete(query as CFDictionary)
        SecItemAdd(query.merging([kSecValueData as String: Data(s.utf8)]) { a, _ in a } as CFDictionary, nil)
    }
}

// MARK: - Window

struct MainView: View {
    @ObservedObject var m: Model
    var body: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: 190)
            Divider()
            Group {
                switch m.page {
                case .home: HomePage(m: m)
                case .phone: PhonePage(m: m)
                case .memory: MemoryPage(m: m)
                case .settings: SettingsPage(m: m)
                case .setup: SetupPage(m: m)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if !m.loading.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(m.loading).font(.callout).monospacedDigit()
                        ProgressView(value: m.loaded)
                    }
                    .padding(.horizontal, 26).padding(.vertical, 14).background(.bar)
                }
            }
        }
        .frame(minWidth: 720, minHeight: 480)
    }
    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 9) {
                Circle().fill(m.trouble != nil ? Color.orange : m.paused ? .secondary : .cyan).frame(width: 9, height: 9)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Jarvis").font(.headline)
                    Text(statusLine).font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 10).padding(.top, 40).padding(.bottom, 16)
            ForEach(Page.allCases) { p in
                Button { m.page = p } label: {
                    HStack {
                        Image(systemName: p.symbol).frame(width: 20)
                        Text(p.title)
                        Spacer()
                        if p == .setup, !m.ready { Circle().fill(.orange).frame(width: 7, height: 7).accessibilityLabel("Needs attention") }
                    }
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(m.page == p ? Color.primary.opacity(0.1) : .clear, in: RoundedRectangle(cornerRadius: 7))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer()
        }
        .padding(.horizontal, 8).padding(.bottom, 12)
        .frame(maxHeight: .infinity)
        .background(Color.primary.opacity(0.03))
    }
    private var statusLine: String {
        if m.trouble != nil { return "Needs attention" }
        if !m.loading.isEmpty { return "Getting ready" }
        if m.paused { return "Microphone off" }
        switch m.state {
        case "listening": return "Listening to you"
        case "thinking", "control": return "Working"
        case "speaking": return "Speaking"
        default: return "Waiting for his name"
        }
    }
}

struct PageTitle: View {
    let text: String, note: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(text).font(.title2.weight(.semibold))
            Text(note).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: Activity

struct HomePage: View {
    @ObservedObject var m: Model
    @State private var text = ""
    @State private var open: Int?
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                TextField("Type a request, or just say “Jarvis…”", text: $text)
                    .textFieldStyle(.plain).font(.system(size: 15)).onSubmit(ask)
                Button("Send", action: ask).disabled(text.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            .padding(.horizontal, 14).padding(.vertical, 11)
            .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
            .padding(.horizontal, 24).padding(.top, 40).padding(.bottom, 14)
            if let t = m.trouble {
                Label(t, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).padding(.horizontal, 26).padding(.bottom, 12)
            }
            if m.jobs.isEmpty {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Nothing yet. Things to try:").foregroundStyle(.secondary)
                    ForEach(["Jarvis, what's on my calendar tomorrow?", "Jarvis, put the screenshots on my desktop in a folder",
                             "Jarvis, text Sam that I'm running late", "Jarvis, research standing desks under $300 and call me when you're done"], id: \.self) { Text($0) }
                }
                .padding(26).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(m.jobs) { j in
                            row(j)
                            Divider().padding(.leading, 52)
                        }
                    }
                    .padding(.horizontal, 12)
                }
            }
        }
    }
    private func ask() {
        let t = text.trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty else { return }
        m.send(["event": "type", "text": t])
        text = ""
    }
    private func row(_ j: Job) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Group {
                if j.active { ProgressView().controlSize(.small) } else {
                    Image(systemName: j.state == "completed" ? "checkmark.circle.fill" : j.state == "failed" ? "exclamationmark.triangle.fill" : "stop.circle")
                        .foregroundStyle(j.state == "completed" ? Color.cyan : j.state == "failed" ? .orange : .secondary)
                }
            }
            .frame(width: 22, height: 20)
            VStack(alignment: .leading, spacing: 4) {
                Text(j.title.prefix(1).uppercased() + j.title.dropFirst()).fontWeight(.medium)
                let line = j.active || j.state == "failed" ? j.step : j.answer.isEmpty ? word(j) : j.answer
                if !line.isEmpty { Text(line).foregroundStyle(.secondary).lineLimit(open == j.id ? nil : 2).textSelection(.enabled) }
                if open == j.id {
                    ForEach(Array(j.steps.enumerated()), id: \.offset) { _, s in
                        Label(s[0], systemImage: s[1] == "done" ? "checkmark" : s[1] == "running" ? "ellipsis" : "xmark").font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
            Spacer(minLength: 12)
            if j.active {
                Button("Stop") { m.send(j.background ? ["event": "stopjob", "id": j.id] : ["event": "cancel"]) }
            } else {
                Text(j.at, format: .dateTime.hour().minute()).font(.callout).foregroundStyle(.secondary).monospacedDigit()
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 12)
        .contentShape(Rectangle())
        .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { open = open == j.id ? nil : j.id } }
    }
    private func word(_ j: Job) -> String { ["completed": "Done", "cancelled": "Stopped", "interrupted": "Set aside"][j.state] ?? "" }
}

// MARK: Phone

struct PhonePage: View {
    @ObservedObject var m: Model
    @State private var his = ""
    @State private var mine = ""
    @State private var password = ""
    @State private var answer = true
    @State private var ring = true
    @State private var checking = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                PageTitle(text: "Phone", note: "Jarvis can ring your phone for a real conversation, and you can ring him. Calls go over the internet between two free Linphone accounts, so they cost nothing.")
                VStack(alignment: .leading, spacing: 12) {
                    step(1, "Make two free accounts, one for you and one for Jarvis.", "Each needs its own email address.")
                    Button("Open the Sign-Up Page") { NSWorkspace.shared.open(URL(string: "https://subscribe.linphone.org/register/email")!) }.padding(.leading, 34)
                    step(2, "Install Linphone on your phone and sign in with your account.", "Allow notifications, so that it rings when it's closed.")
                    step(3, "Enter the accounts here.", "The password is kept in your Mac's keychain.")
                }
                Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 10) {
                    GridRow { Text("Your username"); TextField("sam.phone", text: $mine) }
                    GridRow { Text("Jarvis's username"); TextField("jarvis.sam", text: $his) }
                    GridRow { Text("Jarvis's password"); SecureField(Keychain.read() == nil ? "" : "Saved", text: $password) }
                }
                .textFieldStyle(.roundedBorder).frame(maxWidth: 440)
                VStack(alignment: .leading, spacing: 8) {
                    Toggle("Let Jarvis ring me when he needs an answer and I'm not at the Mac", isOn: $ring)
                    Toggle("Let me ring Jarvis (keeps a connection open)", isOn: $answer)
                }
                HStack(spacing: 12) {
                    Button("Save and Check") { save() }.keyboardShortcut(.defaultAction).disabled(his.isEmpty || mine.isEmpty)
                    Button("Ring Me Now") { m.send(["event": "testcall"]) }.disabled(m.phoneStatus != "ok")
                    if checking, m.phoneStatus.isEmpty { ProgressView().controlSize(.small) }
                    if m.phoneStatus == "ok" { Label("Jarvis is signed in", systemImage: "checkmark.circle.fill").foregroundStyle(.green) }
                    else if !m.phoneStatus.isEmpty { Text(m.phoneStatus.prefix(1).uppercased() + m.phoneStatus.dropFirst()).foregroundStyle(.orange) }
                }
                if !m.calls.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Planned calls").font(.headline)
                        ForEach(Array(m.calls.enumerated()), id: \.offset) { _, c in
                            HStack(alignment: .top, spacing: 14) {
                                Text(c.0, format: .dateTime.weekday().hour().minute()).monospacedDigit().frame(width: 110, alignment: .leading)
                                Text(c.1).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 26).padding(.top, 40).padding(.bottom, 26)
        }
        .onAppear {
            his = m.phone["jarvis"] as? String ?? ""
            mine = m.phone["me"] as? String ?? ""
            answer = m.phone["answer"] as? Bool ?? true
            ring = m.phone["ring"] as? Bool ?? true
        }
    }
    private func save() {
        if !password.isEmpty { Keychain.write(password) }
        m.phoneStatus = ""
        checking = true
        var e: [String: Any] = ["event": "phone", "jarvis": his, "me": mine, "answer": answer, "ring": ring, "check": true]
        if let p = Keychain.read() { e["password"] = p }
        m.phone = ["jarvis": his, "me": mine, "answer": answer, "ring": ring]
        m.send(e)
        password = ""
    }
    private func step(_ n: Int, _ what: String, _ why: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Text("\(n)").font(.callout.weight(.semibold)).frame(width: 22, height: 22).background(Color.primary.opacity(0.1), in: Circle())
            VStack(alignment: .leading, spacing: 2) { Text(what); Text(why).font(.callout).foregroundStyle(.secondary) }
        }
    }
}

// MARK: Memory

struct MemoryPage: View {
    @ObservedObject var m: Model
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            PageTitle(text: "Memory", note: "What you've asked Jarvis to remember. Say “Jarvis, remember that…” to add something.")
            if m.facts.isEmpty { Text("Nothing yet.").foregroundStyle(.secondary) }
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(m.facts, id: \.self) { f in
                        HStack {
                            Text(f).textSelection(.enabled)
                            Spacer()
                            Button { m.facts.removeAll { $0 == f }; m.send(["event": "forget", "fact": f]) } label: { Image(systemName: "trash") }
                                .buttonStyle(.borderless).accessibilityLabel("Forget this")
                        }
                        .padding(.vertical, 10)
                        Divider()
                    }
                }
            }
        }
        .padding(.horizontal, 26).padding(.top, 40).padding(.bottom, 20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

// MARK: Settings

struct SettingsPage: View {
    @ObservedObject var m: Model
    private func bind<T>(_ path: ReferenceWritableKeyPath<Model, T>, _ key: String) -> Binding<T> {
        Binding(get: { m[keyPath: path] }, set: { m[keyPath: path] = $0; m.set(key, $0) })
    }
    var body: some View {
        Form {
            Section("Listening") {
                Toggle("Only answer my voice", isOn: bind(\.ownerOnly, "owner_only"))
                LabeledContent("Your voice") { Button("Teach It Again") { m.page = .setup; m.voiceKnown = false; m.send(["event": "retrain"]) } }
                Picker("After a reply, keep listening without his name", selection: bind(\.followUp, "follow_up")) {
                    Text("Never").tag(0); Text("10 seconds").tag(10); Text("20 seconds").tag(20)
                }
                LabeledContent("Talk without his name", value: "⌃⌥J")
                LabeledContent("Stop him", value: "say “stop”, or esc while he uses the Mac")
            }
            Section("Speaking") {
                Picker("Speak aloud", selection: bind(\.quiet, "quiet")) {
                    Text("Always").tag("off"); Text("Not during music or calls").tag("auto"); Text("Never, show replies").tag("on")
                }
                Picker("Voice", selection: bind(\.voice, "voice")) {
                    Text("British man").tag("bm_george"); Text("Deep British man").tag("bm_lewis"); Text("British woman").tag("bf_emma")
                    Text("American man").tag("am_michael"); Text("American woman").tag("af_heart")
                }
                Picker("Speed", selection: bind(\.speed, "speed")) { Text("Relaxed").tag(0.95); Text("Normal").tag(1.05); Text("Quick").tag(1.2) }
            }
            Section("You") {
                TextField("What he calls you", text: $m.name).onSubmit { m.set("name", m.name) }
                Toggle("Open at login", isOn: Binding(get: { m.login }, set: { on in
                    try? on ? SMAppService.mainApp.register() : SMAppService.mainApp.unregister()
                    m.refresh()
                }))
            }
            Section("Privacy") {
                Text("Your voice never leaves this Mac and is never saved. What you ask goes to Claude as text, with files, app contents or a picture of the screen when a request needs them. Simple commands stay here.")
                    .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .formStyle(.grouped).padding(.top, 20)
    }
}

// MARK: Setup

struct SetupPage: View {
    @ObservedObject var m: Model
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageTitle(text: m.ready ? "All set" : "Setup", note: m.ready ? "Everything Jarvis needs is in place." : "A few one-time steps. Jarvis can't do much for you until these are done.")
                item("Claude", "Does the thinking. Install Claude Code, then open Terminal, type claude, and sign in.", m.claude) { NSWorkspace.shared.open(URL(string: "https://claude.com/claude-code")!) }
                item("Microphone", "To hear you. Nothing is recorded.", m.mic) { pane("Privacy_Microphone") }
                item("Accessibility", "To click, type and arrange windows.", m.accessibility) {
                    AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
                    pane("Privacy_Accessibility")
                }
                item("Screen Recording", "To see what's on screen when you ask about it. Reopen Jarvis afterwards.", m.screen) {
                    CGRequestScreenCaptureAccess()
                    pane("Privacy_ScreenCapture")
                }
                voice
            }
            .padding(.horizontal, 26).padding(.top, 40).padding(.bottom, 26)
        }
        .onReceive(Timer.publish(every: 2, on: .main, in: .common).autoconnect()) { _ in if !m.ready { m.refresh() } }
    }
    @ViewBuilder private var voice: some View {
        let e = m.enrolling
        item("Your voice", "So that he answers only to you. Takes half a minute, somewhere quiet.", m.voiceKnown, button: "Start") { m.send(["event": "retrain"]) }.disabled(!m.loading.isEmpty)
        if !m.voiceKnown, e.step >= 1, e.step <= e.of {
            VStack(alignment: .leading, spacing: 10) {
                Text("Read this aloud, the way you normally talk (\(e.step) of \(e.of))").foregroundStyle(.secondary)
                Text(e.line).font(.title3.weight(.medium))
                ProgressView(value: Double(e.step - 1), total: Double(e.of))
            }
            .padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.cyan.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
        }
    }
    private func item(_ name: String, _ why: String, _ ok: Bool, button: String = "Allow…", act: @escaping () -> Void) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: ok ? "checkmark.circle.fill" : "circle").foregroundStyle(ok ? Color.green : .secondary)
            VStack(alignment: .leading, spacing: 2) { Text(name).fontWeight(.medium); Text(why).font(.callout).foregroundStyle(.secondary) }
            Spacer()
            if !ok { Button(name == "Claude" ? "Get It…" : button, action: act) }
        }
    }
    private func pane(_ p: String) { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?\(p)")!) }
}
