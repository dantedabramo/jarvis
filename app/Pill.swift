// The pill shown while Jarvis is using the Mac, with its Stop button.
import AppKit
import SwiftUI

struct TaskInfo: Equatable {
    var title = "", state = "", step = "", done = 0, control = false
    var active: Bool { ["running", "waiting", "cancelling"].contains(state) }
    var headline: String {
        switch state {
        case "waiting": "Waiting for your answer"
        case "cancelling": "Stopping"
        case "cancelled": "Stopped"
        case "interrupted": "Set aside"
        case "failed": "Couldn't finish"
        case "completed": "Done"
        default: control ? "Using your Mac" : "Working"
        }
    }
    var symbol: String {
        switch state {
        case "waiting": "questionmark.circle.fill"
        case "cancelled", "interrupted": "stop.circle.fill"
        case "failed": "exclamationmark.triangle.fill"
        case "completed": "checkmark.circle.fill"
        default: "cursorarrow.motionlines"
        }
    }
}

struct Spinner: View {
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30)) { tl in
            Circle().trim(from: 0, to: 0.7)
                .stroke(cyan, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                .rotationEffect(.degrees(tl.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1) * 360))
        }
        .frame(width: 17, height: 17)
        .accessibilityLabel("Working")
    }
}

struct TaskPill: View {
    @ObservedObject var hud: HUD
    let stop: () -> Void
    let answer: (Bool) -> Void
    var body: some View {
        Group { hud.question.isEmpty ? AnyView(progress) : AnyView(question) }
            .padding(.leading, 16).padding(.trailing, 10).padding(.vertical, 10)
            .frame(width: 430)
            .background(.black.opacity(0.88), in: RoundedRectangle(cornerRadius: 24))
            .overlay(RoundedRectangle(cornerRadius: 24).stroke(.white.opacity(0.14)))
            .accessibilityElement(children: .contain)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
    }
    private var question: some View {
        HStack(spacing: 10) {
            Text(hud.question).font(.system(size: 13, weight: .medium)).foregroundStyle(.white)
                .lineLimit(4).fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
            choice("No", filled: false) { answer(false) }
            choice("Yes", filled: true) { answer(true) }
        }
    }
    private func choice(_ t: String, filled: Bool, _ act: @escaping () -> Void) -> some View {
        Button(action: act) {
            Text(t).font(.system(size: 12, weight: .semibold)).padding(.horizontal, 14).padding(.vertical, 7)
                .foregroundStyle(filled ? .black : .white).background(filled ? cyan : .white.opacity(0.14), in: Capsule())
        }
        .buttonStyle(.plain)
    }
    private var progress: some View {
        let t = hud.task
        return HStack(spacing: 12) {
            if t.state == "running" || t.state == "cancelling" {
                Spinner()
            } else {
                Image(systemName: t.symbol).foregroundStyle(t.state == "failed" || t.state == "waiting" ? amber : cyan).font(.system(size: 17))
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(t.headline).font(.system(size: 13, weight: .semibold)).foregroundStyle(.white)
                Text(t.step.isEmpty ? t.title : t.step)
                    .font(.system(size: 12)).foregroundStyle(.white.opacity(0.7)).lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 8)
            if t.active {
                Button(action: stop) {
                    HStack(spacing: 6) {
                        Text("Stop").font(.system(size: 12, weight: .semibold))
                        Text("esc").font(.system(size: 11)).foregroundStyle(.white.opacity(0.6))
                    }
                    .padding(.horizontal, 12).padding(.vertical, 7)
                    .background(.white.opacity(0.14), in: Capsule())
                }
                .buttonStyle(.plain).foregroundStyle(.white)
                .disabled(t.state == "cancelling")
                .accessibilityLabel("Stop Jarvis")
            }
        }
    }
}

/// Its buttons work on the first click, though the window never becomes active.
final class FirstClickView<V: View>: NSHostingView<V> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// Unlike the other panels this one takes clicks, for its Stop button, without
/// pulling focus from the app Jarvis is using.
final class PillPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    private let hud: HUD, stop: () -> Void
    /// A safety control, so it doesn't depend on SwiftUI noticing the click.
    override func sendEvent(_ e: NSEvent) {
        if e.type == .leftMouseDown, hud.question.isEmpty, hud.task.active, e.locationInWindow.x > frame.width - 105 { return stop() }
        super.sendEvent(e)
    }
    init(hud: HUD, stop: @escaping () -> Void, answer: @escaping (Bool) -> Void) {
        (self.hud, self.stop) = (hud, stop)
        super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false; backgroundColor = .clear; hasShadow = false; hidesOnDeactivate = false
        level = .screenSaver
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        let host = FirstClickView(rootView: TaskPill(hud: hud, stop: stop, answer: answer))
        host.sizingOptions = []
        contentView = host
    }
    private var wanted = false
    func appear() { fade(true) }
    func vanish() { fade(false) }
    private func fade(_ on: Bool) {
        guard on != wanted else { return }
        wanted = on
        if on {
            let v = NSScreen.screens[0].visibleFrame
            setFrame(CGRect(x: v.midX - 220, y: v.maxY - 130, width: 440, height: 120), display: true)
            if !isVisible { alphaValue = 0 }
            orderFrontRegardless()
        }
        // Animating towards the new value replaces any fade still running the other way.
        NSAnimationContext.runAnimationGroup({ c in
            c.duration = on ? 0.12 : 0.25
            animator().alphaValue = on ? 1 : 0
        }, completionHandler: { if !self.wanted { self.orderOut(nil) } })
    }
}

