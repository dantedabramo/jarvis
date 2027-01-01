// What Jarvis draws over the screen: the orb, its caption, cards, and his own cursor.
import AppKit
import ApplicationServices
import SwiftUI

let cyan = Color(red: 0.35, green: 0.88, blue: 1.0)
let amber = Color(red: 1.0, green: 0.72, blue: 0.3)


struct Glide {
    var from: CGPoint, to: CGPoint, start: Double, duration: Double
    func at(_ time: Double) -> CGPoint {
        let t = smooth((time - start) / duration)
        // A slight arc looks like a hand, not a ruler.
        let dx = to.x - from.x, dy = to.y - from.y
        let mid = CGPoint(x: (from.x + to.x) / 2 - dy * 0.18, y: (from.y + to.y) / 2 + dx * 0.18)
        let u = 1 - t
        return CGPoint(
            x: u * u * from.x + 2 * u * t * mid.x + t * t * to.x,
            y: u * u * from.y + 2 * u * t * mid.y + t * t * to.y)
    }
}

final class HUD: ObservableObject {
    @Published var state = "idle"
    @Published var caption = ""
    @Published var who = "info"
    var level = 0.0
    var shown = 0.0  // smoothed level
    @Published var orbOn = false  // the view exists only while visible: hidden ones keep animating
    @Published var overlayOn = false
    @Published var glide: Glide?  // in that screen's top-left coordinates
    @Published var pressedAt: Double?
    @Published var card: (title: String, rows: [[String]])?
    @Published var task = TaskInfo()
    @Published var question = ""
    var accent: Color { state == "thinking" ? amber : cyan }
}

/// Appears in the middle of the screen when Jarvis is called, and leaves when he's done.
struct Orb: View {
    @ObservedObject var hud: HUD
    var body: some View {
        if hud.orbOn { content }
    }
    var content: some View {
        ZStack {
            if !hud.caption.isEmpty {
                Text(hud.caption)
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(hud.who == "you" ? Color.white.opacity(0.75) : .white)
                    .multilineTextAlignment(.center).lineLimit(5)
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.black.opacity(0.78), in: RoundedRectangle(cornerRadius: 14))
                    .frame(maxWidth: 520).fixedSize(horizontal: false, vertical: true)
                    .frame(height: 130, alignment: .top)
                    .offset(y: 165)
            }
            TimelineView(.animation(minimumInterval: 1 / 60)) { tl in
                Canvas { ctx, size in draw(ctx, size, tl.date.timeIntervalSinceReferenceDate) }
            }
            .frame(width: 180, height: 180)
            .accessibilityLabel("Jarvis is \(hud.state)")
        }
        .overlay {
            if let card = hud.card {
                CardView(title: card.title, rows: card.rows, accent: hud.accent)
                    .offset(x: 300).transition(.opacity)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .transition(.scale(scale: 0.6).combined(with: .opacity))
    }

    func draw(_ base: GraphicsContext, _ full: CGSize, _ t: Double) {
        var ctx = base  // drawn on a 170-point grid
        ctx.scaleBy(x: full.width / 170, y: full.height / 170)
        let size = CGSize(width: 170, height: 170)
        hud.shown += (hud.level - hud.shown) * 0.25
        let c = CGPoint(x: size.width / 2, y: size.height / 2)
        let still = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        let spin = still ? 0 : t * (hud.state == "thinking" ? 2.6 : 0.6)
        let breathe = still ? 0 : sin(t * 1.8) * 0.03
        let energy = min(1, hud.shown)
        let color = hud.accent
        func circle(_ r: Double) -> Path {
            Path(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
        }
        ctx.fill(circle(84), with: .radialGradient(
            Gradient(colors: [color.opacity(0.30 + energy * 0.3), color.opacity(0)]),
            center: c, startRadius: 8, endRadius: 84))
        ctx.fill(circle(62), with: .color(.black.opacity(0.6)))
        // Voice ring: a waveform wrapped round a circle.
        var wave = Path()
        for i in 0...120 {
            let a = Double(i) / 120 * 2 * .pi
            let wobble = sin(a * 5 + t * 6) * 0.6 + sin(a * 9 - t * 8) * 0.4
            let r = 45 + breathe * 45 + wobble * energy * 13
            let p = CGPoint(x: c.x + cos(a) * r, y: c.y + sin(a) * r)
            i == 0 ? wave.move(to: p) : wave.addLine(to: p)
        }
        wave.closeSubpath()
        ctx.stroke(wave, with: .color(color), lineWidth: 2)
        // Segmented rings turning against each other.
        for (r, n, gap, dir, w) in [(59.0, 3, 0.35, 1.0, 3.0), (67.0, 8, 0.25, -0.7, 1.5)] {
            for i in 0..<n {
                let step = 2 * Double.pi / Double(n)
                let a = Double(i) * step + spin * dir
                var arc = Path()
                arc.addArc(center: c, radius: r, startAngle: .radians(a),
                           endAngle: .radians(a + step * (1 - gap)), clockwise: false)
                ctx.stroke(arc, with: .color(color.opacity(0.75)),
                           style: StrokeStyle(lineWidth: w, lineCap: .round))
            }
        }
        for i in 0..<48 {
            let a = Double(i) / 48 * 2 * .pi
            var tick = Path()
            tick.move(to: CGPoint(x: c.x + cos(a) * 73, y: c.y + sin(a) * 73))
            let r = i % 4 == 0 ? 79.0 : 76.0
            tick.addLine(to: CGPoint(x: c.x + cos(a) * r, y: c.y + sin(a) * r))
            ctx.stroke(tick, with: .color(color.opacity(0.4)), lineWidth: 1)
        }
        // Motes drifting round the rings, drawn inwards while thinking.
        if !still {
            for i in 0..<26 {
                let k = Double(i)
                let pull = hud.state == "thinking" ? (t * 0.55 + k * 0.13).truncatingRemainder(dividingBy: 1) : 0
                let a = k * 2.399 + t * (0.15 + 0.05 * Double(i % 5))
                let r = (70 + 12 * sin(t * 0.7 + k * 1.7)) * (1 - pull * 0.65)
                let d = max(0.4, 0.9 + 0.7 * sin(k * 4.1 + t))
                let spot = CGRect(x: c.x + cos(a) * r - d / 2, y: c.y + sin(a) * r - d / 2, width: d, height: d)
                ctx.fill(Path(ellipseIn: spot), with: .color(color.opacity(0.85 * (1 - pull))))
            }
        }
        let core = 17 + energy * 13 + breathe * 30
        ctx.fill(circle(core + 9), with: .radialGradient(
            Gradient(colors: [.white, color, color.opacity(0)]),
            center: c, startRadius: 0, endRadius: core + 9))
    }
}

/// A soft light round the edge of the screen while Jarvis is awake. Core Animation
/// turns it on the GPU, so it costs the app nothing per frame.
final class EdgeGlow: NSView {
    let sweep = CAGradientLayer(), shape = CALayer()
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        sweep.type = .conic
        sweep.startPoint = CGPoint(x: 0.5, y: 0.5)
        sweep.endPoint = CGPoint(x: 0.5, y: 0)
        layer!.addSublayer(sweep)
        layer!.mask = shape
        tint(thinking: false)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func layout() {
        super.layout()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        let d = hypot(bounds.width, bounds.height)
        sweep.bounds = CGRect(x: 0, y: 0, width: d, height: d)
        sweep.position = CGPoint(x: bounds.midX, y: bounds.midY)
        shape.frame = bounds
        shape.contents = border(bounds.size)
        CATransaction.commit()
    }
    /// Alpha mask, drawn once: opaque at the edge, fading inwards.
    func border(_ size: CGSize) -> CGImage? {
        guard size.width > 1, size.height > 1, let c = CGContext(
            data: nil, width: Int(size.width), height: Int(size.height), bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return nil }
        for i in 0..<30 {
            let a = pow(1 - Double(i) / 30, 2.2) * (i < 2 ? 1 : 0.75)
            c.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: a))
            c.stroke(CGRect(origin: .zero, size: size).insetBy(dx: Double(i) + 0.5, dy: Double(i) + 0.5), width: 1)
        }
        return c.makeImage()
    }
    func tint(thinking: Bool) {
        let a = NSColor(thinking ? amber : cyan)
        let b = thinking ? NSColor.systemPink : NSColor(red: 0.3, green: 0.45, blue: 1, alpha: 1)
        sweep.colors = [a, a.withAlphaComponent(0.2), b, a.withAlphaComponent(0.2), a].map(\.cgColor)
    }
    func run(_ on: Bool) {
        sweep.removeAnimation(forKey: "turn")
        guard on, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        let turn = CABasicAnimation(keyPath: "transform.rotation.z")
        turn.fromValue = 0
        turn.toValue = -2 * Double.pi
        turn.duration = 7
        turn.repeatCount = .infinity
        sweep.add(turn, forKey: "turn")
    }
}

struct CardView: View {
    let title: String, rows: [[String]], accent: Color
    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            Text(title).font(.system(size: 15, weight: .semibold)).foregroundStyle(accent)
            Rectangle().fill(accent.opacity(0.35)).frame(height: 1)
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                VStack(alignment: .leading, spacing: 2) {
                    if let label = row.first, !label.isEmpty {
                        Text(label).font(.system(size: 12)).foregroundStyle(.white.opacity(0.6))
                    }
                    Text(row.last ?? "").font(.system(size: 14, weight: .medium)).foregroundStyle(.white)
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(18)
        .frame(width: 320, alignment: .leading)
        .background(.black.opacity(0.78), in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(accent.opacity(0.4)))
    }
}

struct Overlay: View {
    @ObservedObject var hud: HUD
    var body: some View {
        if hud.overlayOn {
            // Numbers alone don't move, so they don't need redrawing.
            TimelineView(.animation(minimumInterval: nil, paused: hud.glide == nil)) { tl in
                Canvas { ctx, _ in draw(ctx, tl.date.timeIntervalSinceReferenceDate) }
            }
            .ignoresSafeArea()
        }
    }

    func draw(_ ctx: GraphicsContext, _ t: Double) {
        guard let g = hud.glide else { return }
        for i in stride(from: 14, to: 0, by: -1) {
            let q = g.at(t - Double(i) * 0.014)
            let r = 7 * (1 - Double(i) / 15)
            ctx.fill(Path(ellipseIn: CGRect(x: q.x - r, y: q.y - r, width: 2 * r, height: 2 * r)),
                     with: .color(cyan.opacity(0.20 * (1 - Double(i) / 15))))
        }
        let p = g.at(t)
        if let press = hud.pressedAt {
            let k = (t - press) / 0.5
            if k >= 0, k < 1 {
                let r = 8 + 38 * smooth(k)
                ctx.stroke(Path(ellipseIn: CGRect(x: p.x - r, y: p.y - r, width: 2 * r, height: 2 * r)),
                           with: .color(cyan.opacity(1 - k)), lineWidth: 3)
            }
        }
        ctx.fill(Path(ellipseIn: CGRect(x: p.x - 26, y: p.y - 26, width: 52, height: 52)),
                 with: .radialGradient(Gradient(colors: [cyan.opacity(0.55), cyan.opacity(0)]),
                                       center: p, startRadius: 0, endRadius: 26))
        var arrow = Path()
        arrow.move(to: p)
        for (x, y) in [(0.0, 23.0), (6.0, 17.5), (15.5, 17.0)] {
            arrow.addLine(to: CGPoint(x: p.x + x, y: p.y + y))
        }
        arrow.closeSubpath()
        ctx.fill(arrow, with: .color(cyan))
        ctx.stroke(arrow, with: .color(.white), style: StrokeStyle(lineWidth: 1.5, lineJoin: .round))
        let tag = ctx.resolve(Text("Jarvis").font(.system(size: 11, weight: .semibold)).foregroundStyle(.black))
        let s = tag.measure(in: CGSize(width: 100, height: 30))
        let box = CGRect(x: p.x + 15, y: p.y + 21, width: s.width + 12, height: s.height + 5)
        ctx.fill(Path(roundedRect: box, cornerRadius: 7), with: .color(cyan))
        ctx.draw(tag, at: CGPoint(x: box.midX, y: box.midY))
    }
}

enum Finder {
    static func get(_ e: AXUIElement, _ key: String) -> CFTypeRef? {
        var v: CFTypeRef?
        return AXUIElementCopyAttributeValue(e, key as CFString, &v) == .success ? v : nil
    }
    static func rect(_ e: AXUIElement) -> CGRect? {
        guard let p = get(e, kAXPositionAttribute), let s = get(e, kAXSizeAttribute),
              CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID()
        else { return nil }
        var o = CGPoint.zero, z = CGSize.zero
        AXValueGetValue(p as! AXValue, .cgPoint, &o)
        AXValueGetValue(s as! AXValue, .cgSize, &z)
        return CGRect(origin: o, size: z)
    }
    static func name(_ e: AXUIElement, _ role: String) -> String {
        var keys = [kAXTitleAttribute, kAXDescriptionAttribute, "AXPlaceholderValue", kAXHelpAttribute]
        // The contents of text fields are private; only fixed labels are read.
        if role == "AXStaticText" { keys.insert(kAXValueAttribute, at: 0) }
        for k in keys {
            if let s = get(e, k) as? String, !s.trimmingCharacters(in: .whitespaces).isEmpty { return s }
        }
        return ""
    }

}

final class Panel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    init(_ frame: CGRect, _ view: some View) {
        super.init(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = true
        hidesOnDeactivate = false
        level = .screenSaver
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        // By default a hosting view resizes its window to fit, which moves the orb.
        let host = NSHostingView(rootView: view)
        host.sizingOptions = []
        host.frame = CGRect(origin: .zero, size: frame.size)
        host.autoresizingMask = [.width, .height]
        let box = NSView(frame: host.frame)
        box.addSubview(host)
        contentView = box
        setFrame(frame, display: false)
    }
}

