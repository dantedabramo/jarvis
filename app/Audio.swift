// Jarvis's sound: the microphone and the speaker, run natively so that nothing the
// rest of Jarvis is doing can make his voice stutter or cost a word of yours.
import AVFoundation
import AppKit
import CoreAudio

private func seconds(_ host: UInt64) -> Double { AVAudioTime.seconds(forHostTime: host) }

/// Samples with a running index, and the clock time of the latest block, so any
/// moment can be looked up later. Written by the audio thread, read by another.
private final class Tape {
    private let size: Int, data: UnsafeMutablePointer<Float>
    private let lock = NSLock()
    private(set) var end = 0  // index after the newest sample
    private var anchor = (time: 0.0, index: 0)
    let rate: Double

    init(seconds: Double, rate: Double) {
        size = Int(seconds * rate)
        self.rate = rate
        data = .allocate(capacity: size)
        data.initialize(repeating: 0, count: size)
    }
    deinit { data.deallocate() }

    func write(_ p: UnsafePointer<Float>, _ n: Int, at time: Double) {
        lock.lock(); defer { lock.unlock() }
        anchor = (time, end)
        for i in 0..<n { data[(end + i) % size] = p[i] }
        end += n
    }
    /// Index of the sample that sounded, or will sound, at a given time.
    func index(at time: Double) -> Double {
        lock.lock(); defer { lock.unlock() }
        return Double(anchor.index) + (time - anchor.time) * rate
    }
    func time(of index: Int) -> Double {
        lock.lock(); defer { lock.unlock() }
        return anchor.time + Double(index - anchor.index) / rate
    }
    func read(_ from: Int, _ n: Int) -> [Float] {
        lock.lock(); defer { lock.unlock() }
        return (from..<from + n).map { $0 >= 0 && $0 < end && $0 >= end - size ? data[$0 % size] : 0 }
    }
}

final class AudioIO {
    static let voiceRate = 24000.0, hearRate = 16000.0
    var onEvent: ([String: Any]) -> Void = { _ in }
    var onClip: (String) -> Void = { _ in }  // a sentence has begun
    var onLevel: (Double) -> Void = { _ in }
    var onTrouble: (String?) -> Void = { _ in }

    // MARK: Speaking

    private struct Clip { let id: Int, text: String, pcm: [Float]; var pos = 0 }
    private let lock = NSLock()
    private var clips: [Clip] = []
    private var began: [Int] = [], ended: [Int] = []
    private var gain: Float = 1, goal: Float = 1, loud: Float = 0
    private var holdUntil = 0.0, holdGain: Float = 1
    private var speaker: AVAudioEngine?
    private var stay = false, quietSince = 0.0
    private let played = Tape(seconds: 3, rate: AudioIO.voiceRate)
    private var outDelay = 0.0
    private var ticker: Timer?
    private(set) var restarts = 0

    func play(id: Int, text: String, pcm: [Float]) {
        lock.lock()
        clips.append(Clip(id: id, text: text, pcm: pcm))
        if id > 0 { starting[id] = text }
        lock.unlock()
        startSpeaker()
        tick(true)
    }
    /// Two soft rising notes: I heard my name.
    func chime() {
        let n = Int(0.16 * Self.voiceRate)
        let pcm = [880.0, 1318.5].flatMap { (f: Double) -> [Float] in
            (0..<n).map { (i: Int) -> Float in
                let t = Double(i) / Self.voiceRate
                let shape: Double = exp(-t * 22) * min(1, t * 400)
                let wave: Double = sin(2 * Double.pi * f * t)
                return Float(0.08 * wave * shape)
            }
        }
        play(id: 0, text: "", pcm: pcm)
    }
    /// Lower the voice, or pause it (level 0), while someone may be speaking.
    func hold(_ s: Double, level: Float) {
        lock.lock(); holdUntil = now() + s; holdGain = level; lock.unlock()
    }
    /// Silence now. A few milliseconds of fade, so it doesn't click.
    func hush() {
        lock.lock()
        if let c = clips.first, c.pos > 0 {
            let tail = min(240, c.pcm.count - c.pos)
            let fade = (0..<tail).map { (i: Int) -> Float in
                let left: Float = 1 - Float(i) / Float(max(1, tail))
                return c.pcm[c.pos + i] * left
            }
            clips = [Clip(id: -1, text: "", pcm: fade)]
        } else { clips = [] }
        holdUntil = 0
        starting = [:]
        lock.unlock()
    }
    /// Keep the speaker running through a conversation, or let it rest.
    func keepOpen(_ on: Bool) {
        stay = on
        if on { startSpeaker() }
        tick(true)
    }

    private func startSpeaker() {
        guard speaker == nil, !asleep else { return }
        let e = AVAudioEngine()
        let format = AVAudioFormat(standardFormatWithSampleRate: Self.voiceRate, channels: 1)!
        let node = AVAudioSourceNode(format: format) { [weak self] _, stamp, frames, list in
            let out = UnsafeMutableAudioBufferListPointer(list)[0].mData!.assumingMemoryBound(to: Float.self)
            self?.render(out, Int(frames), stamp.pointee)
            return noErr
        }
        e.attach(node)
        e.connect(node, to: e.mainMixerNode, format: format)
        do {
            e.prepare()
            try e.start()
            speaker = e
            outDelay = e.outputNode.presentationLatency
            watch(e)
        } catch {
            trouble("speaker: \(error.localizedDescription)")
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { if !self.idle { self.startSpeaker() } }
        }
    }
    private func stopSpeaker() {
        if let e = speaker { NotificationCenter.default.removeObserver(self, name: .AVAudioEngineConfigurationChange, object: e); e.stop() }
        speaker = nil
    }
    private var idle: Bool { lock.lock(); defer { lock.unlock() }; return clips.isEmpty }

    /// The audio thread. Short, and never waits on the rest of the app.
    private func render(_ out: UnsafeMutablePointer<Float>, _ n: Int, _ stamp: AudioTimeStamp) {
        lock.lock()
        let held = now() < holdUntil
        goal = held ? holdGain : 1
        var peak: Float = 0
        for i in 0..<n {
            gain += (goal - gain) * 0.0012  // about 35 ms from one level to the other
            var x: Float = 0
            if !clips.isEmpty, !(goal == 0 && gain < 0.02) {  // paused: keep our place
                let c = clips[0]
                if c.pos == 0 { began.append(c.id) }
                if c.pos < c.pcm.count { x = c.pcm[c.pos] * gain }
                clips[0].pos += 1
                if clips[0].pos >= c.pcm.count { ended.append(c.id); clips.removeFirst() }
            }
            out[i] = x
            peak = max(peak, abs(x))
        }
        loud = max(peak, loud * 0.85)
        lock.unlock()
        let host = stamp.mFlags.contains(.hostTimeValid) ? seconds(stamp.mHostTime) : seconds(mach_absolute_time())
        played.write(out, n, at: host)
    }

    /// While speaking, report progress and drive the orb, about 30 times a second.
    private func tick(_ on: Bool) {
        if on, ticker == nil {
            let t = Timer(timeInterval: 1 / 30, repeats: true) { [weak self] _ in self?.progress() }
            RunLoop.main.add(t, forMode: .common)
            ticker = t
        } else if !on { ticker?.invalidate(); ticker = nil }
    }
    private func progress() {
        lock.lock()
        let (b, d, level, left) = (began, ended, loud, clips.count)
        (began, ended) = ([], [])
        lock.unlock()
        for id in b where id > 0 {
            lock.lock(); let text = starting.removeValue(forKey: id); lock.unlock()
            if let text { onClip(text) }
            onEvent(["event": "playing", "id": id])
        }
        for id in d where id >= 0 { onEvent(["event": "played", "id": id]) }
        onLevel(Double(min(1, level * 2.2)))
        if left > 0 { quietSince = now() } else if !stay, now() - quietSince > 1.5 { stopSpeaker(); tick(false) } else if stay, now() - quietSince > 0.5 { tick(false) }
    }
    private var starting: [Int: String] = [:]

    // MARK: Hearing

    private var mic: AVAudioEngine?
    private var wanted = false, asleep = false
    private var heard: Tape?
    private var taken = 0
    private var converter: AVAudioConverter?
    private let worker = DispatchQueue(label: "jarvis.hearing", qos: .userInitiated)
    private var pump: DispatchSourceTimer?
    private var lastFrames = 0.0, backoff = 1.0, refAt: Double?
    private var left: [Float] = []

    func listen(_ on: Bool) {
        wanted = on
        on ? startMic() : stopMic()
    }

    private func startMic() {
        guard wanted, !asleep, mic == nil else { return }
        let e = AVAudioEngine()
        if let id = Devices.betterMicrophone(), let unit = e.inputNode.audioUnit {
            var dev = id
            AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &dev, UInt32(MemoryLayout<AudioDeviceID>.size))
        }
        let hw = e.inputNode.inputFormat(forBus: 0)
        guard hw.sampleRate > 0, hw.channelCount > 0 else { return retry("no microphone is available") }
        let tape = Tape(seconds: 3, rate: hw.sampleRate)
        var mono = [Float](repeating: 0, count: 8192)
        let sink = AVAudioSinkNode { stamp, frames, list in
            let bufs = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: list))
            let n = min(Int(frames), 8192)
            guard let first = bufs[0].mData?.assumingMemoryBound(to: Float.self) else { return noErr }
            let step = bufs.count == 1 ? max(1, Int(bufs[0].mNumberChannels)) : 1
            for i in 0..<n { mono[i] = first[i * step] }
            let t = stamp.pointee.mFlags.contains(.hostTimeValid) ? seconds(stamp.pointee.mHostTime) : seconds(mach_absolute_time())
            tape.write(mono, n, at: t)
            return noErr
        }
        e.attach(sink)
        e.connect(e.inputNode, to: sink, format: hw)
        do {
            e.prepare()
            try e.start()
        } catch { return retry(error.localizedDescription) }
        mic = e
        watch(e)
        worker.async {
            self.heard = tape
            self.taken = 0
            self.refAt = nil
            self.left = []
            self.lastFrames = now()
            self.converter = AVAudioConverter(
                from: AVAudioFormat(standardFormatWithSampleRate: hw.sampleRate, channels: 1)!,
                to: AVAudioFormat(standardFormatWithSampleRate: Self.hearRate, channels: 1)!)
            self.converter?.sampleRateConverterQuality = AVAudioQuality.medium.rawValue
            let t = DispatchSource.makeTimerSource(queue: self.worker)
            t.schedule(deadline: .now() + 0.06, repeating: 0.06, leeway: .milliseconds(10))
            t.setEventHandler { [weak self] in self?.deliver() }
            self.pump = t
            t.resume()
        }
    }
    private func stopMic() {
        worker.sync { pump?.cancel(); pump = nil; heard = nil }
        if let e = mic { NotificationCenter.default.removeObserver(self, name: .AVAudioEngineConfigurationChange, object: e); e.stop() }
        mic = nil
    }

    /// Sends what was heard, with what was playing at the same instant beside it.
    private func deliver() {
        guard let tape = heard, let converter else { return }
        let n = tape.end - taken
        guard n > 0 else {
            if now() - lastFrames > 2.5 { DispatchQueue.main.async { self.restartMic("it went silent") } }
            return
        }
        lastFrames = now()
        if backoff > 1 { backoff = 1; DispatchQueue.main.async { self.onTrouble(nil) } }
        let raw = tape.read(taken, n), started = tape.time(of: taken)
        taken += n
        let input = AVAudioPCMBuffer(pcmFormat: converter.inputFormat, frameCapacity: AVAudioFrameCount(n))!
        input.frameLength = AVAudioFrameCount(n)
        raw.withUnsafeBufferPointer { input.floatChannelData![0].update(from: $0.baseAddress!, count: n) }
        let out = AVAudioPCMBuffer(pcmFormat: converter.outputFormat, frameCapacity: AVAudioFrameCount(Double(n) * Self.hearRate / tape.rate) + 64)!
        var given = false
        converter.convert(to: out, error: nil) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true
            status.pointee = .haveData
            return input
        }
        let count = Int(out.frameLength)
        guard count > 0 else { return }
        let samples = Array(UnsafeBufferPointer(start: out.floatChannelData![0], count: count))
        var message: [String: Any] = ["event": "mic", "pcm": Self.pack(samples)]
        // The echo arrives after the sound is made; the canceller wants the original
        // slightly early, at an offset that never changes.
        let first = played.index(at: started - outDelay + 0.06)
        if played.end > 0, first < Double(played.end), now() - quietSince < 3 || stay {
            let step = Self.voiceRate / Self.hearRate
            let from = refAt.map { abs($0 - first) < 60 ? $0 : first } ?? first
            message["ref"] = Self.pack(resample(from, count, step))
            refAt = from + Double(count) * step
        } else { refAt = nil }
        onEvent(message)
    }
    /// 24 to 16 kHz with a small low-pass filter.
    private func resample(_ from: Double, _ n: Int, _ step: Double) -> [Float] {
        let base = Int(from.rounded(.down)) - 16
        let x = played.read(base, Int(Double(n) * step) + 40)
        return (0..<n).map { i in
            let c = from - Double(base) + Double(i) * step, k0 = Int(c.rounded(.down)) - 11
            var sum: Float = 0
            for k in k0..<k0 + 24 where k >= 0 && k < x.count {
                let d = Double(k) - c, a = d * .pi * 0.62
                let w = 0.5 + 0.5 * cos(.pi * d / 12.5)
                sum += x[k] * Float((abs(a) < 1e-6 ? 1 : sin(a) / a) * 0.62 * w)
            }
            return sum
        }
    }
    static func pack(_ x: [Float]) -> String {
        x.map { Int16(max(-1, min(1, $0)) * 32767) }.withUnsafeBytes { Data($0) }.base64EncodedString()
    }
    static func unpack(_ s: String) -> [Float] {
        guard let d = Data(base64Encoded: s) else { return [] }
        return d.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }.map { Float($0) / 32768 }
    }

    // MARK: Staying alive

    private var pending: DispatchWorkItem?

    init() {
        let ws = NSWorkspace.shared.notificationCenter
        ws.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { [weak self] _ in
            guard let self else { return }
            asleep = true
            hush(); stopSpeaker(); stopMic()
            onEvent(["event": "sleep"])
        }
        ws.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            self?.asleep = false
            self?.changed("the Mac woke up", after: 1.2)
        }
        Devices.onChange { [weak self] in self?.changed("a sound device changed", after: 0.6) }
    }
    private func watch(_ e: AVAudioEngine) {
        NotificationCenter.default.addObserver(self, selector: #selector(reconfigured), name: .AVAudioEngineConfigurationChange, object: e)
    }
    @objc private func reconfigured(_: Notification) { DispatchQueue.main.async { self.changed("the sound setup changed", after: 0.4) } }

    /// Changes come in bursts; rebuild once, when they settle. What was being said
    /// carries on from the same place.
    private func changed(_ why: String, after delay: Double) {
        pending?.cancel()
        let w = DispatchWorkItem { [weak self] in
            guard let self, !asleep else { return }
            restarts += 1
            onEvent(["event": "note", "text": "audio restarted: \(why)"])
            stopMic(); startMic()
            let was = speaker != nil
            stopSpeaker()
            if was || !idle || stay { startSpeaker() }
        }
        pending = w
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: w)
    }
    private func restartMic(_ why: String) {
        guard wanted, !asleep else { return }
        stopMic()
        retry(why)
    }
    private func retry(_ why: String) {
        trouble("microphone: \(why)")
        backoff = min(30, backoff * 2)
        if backoff >= 8 { onTrouble("I can't hear the microphone. Check that it's connected and allowed in Settings.") }
        DispatchQueue.main.asyncAfter(deadline: .now() + backoff / 2) { [weak self] in self?.startMic() }
    }
    private func trouble(_ text: String) { onEvent(["event": "note", "text": text]) }
}

enum Devices {
    private static func address(_ s: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: s, mScope: scope, mElement: kAudioObjectPropertyElementMain)
    }
    private static func number(_ id: AudioObjectID, _ s: AudioObjectPropertySelector) -> UInt32 {
        var a = address(s), v: UInt32 = 0, n = UInt32(4)
        return AudioObjectGetPropertyData(id, &a, 0, nil, &n, &v) == noErr ? v : 0
    }
    private static func all() -> [AudioDeviceID] {
        var a = address(kAudioHardwarePropertyDevices), n: UInt32 = 0
        let sys = AudioObjectID(kAudioObjectSystemObject)
        guard AudioObjectGetPropertyDataSize(sys, &a, 0, nil, &n) == noErr else { return [] }
        var ids = [AudioDeviceID](repeating: 0, count: Int(n) / 4)
        return AudioObjectGetPropertyData(sys, &a, 0, nil, &n, &ids) == noErr ? ids : []
    }
    private static func hasInput(_ id: AudioDeviceID) -> Bool {
        var a = address(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeInput), n: UInt32 = 0
        return AudioObjectGetPropertyDataSize(id, &a, 0, nil, &n) == noErr && n > 0
    }
    /// Listening through Bluetooth headphones drops all their sound to call quality,
    /// so the Mac's own microphone is used instead. Nil means use the default.
    static func betterMicrophone() -> AudioDeviceID? {
        let now = number(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice)
        let wireless = [kAudioDeviceTransportTypeBluetooth, kAudioDeviceTransportTypeBluetoothLE]
        guard wireless.contains(number(now, kAudioDevicePropertyTransportType)) else { return nil }
        return all().first { number($0, kAudioDevicePropertyTransportType) == kAudioDeviceTransportTypeBuiltIn && hasInput($0) }
    }
    /// Only the devices in use matter; others coming and going are ignored.
    static func onChange(_ f: @escaping () -> Void) {
        for s in [kAudioHardwarePropertyDefaultInputDevice, kAudioHardwarePropertyDefaultOutputDevice] {
            var a = address(s)
            AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &a, .main) { _, _ in f() }
        }
    }
}
