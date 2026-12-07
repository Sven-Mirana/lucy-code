// lucy-audio：Lucy Code的录音放音小程序（只管声音，不做识别、不联网）。
//
// 录音和放音走同一个 AVAudioEngine，并打开系统的“语音处理”（回声消除）：
// 扬声器里露西自己的声音会从麦克风信号里减掉，所以不戴耳机也能一开口就打断她。
//
// 用法：lucy-audio [--no-aec]      正常运行（由 bridge.py 启动，经标准输入输出通信）
//       lucy-audio --status        只打印麦克风授权状态（不弹窗）
//
// 输出（标准输出，分帧）：1 字节类型 + 4 字节小端长度 + 内容
//   'A' 16 kHz 单声道 int16 录音
//   'E' JSON 事件：ready / played / stopped / mic / route / error
// 输入（标准输入，分帧）：
//   'P' 放一段：4 字节编号 + 4 字节采样率（必须 48000）+ int16 单声道 PCM
//   'S' 立刻停掉所有在放和排队的
//   'Q' 退出（标准输入关闭也退出）
import AVFoundation
import Foundation

setvbuf(stdout, nil, _IONBF, 0)
signal(SIGPIPE, SIG_IGN)

let args = CommandLine.arguments
let wantAEC = !args.contains("--no-aec")
let outQ = DispatchQueue(label: "lucy.out")

func writeFrame(_ type: UInt8, _ payload: Data) {
    var hdr = Data([type])
    var n = UInt32(payload.count).littleEndian
    hdr.append(Data(bytes: &n, count: 4))
    outQ.async {
        do {
            try FileHandle.standardOutput.write(contentsOf: hdr + payload)
        } catch {
            exit(0)  // 读端没了：桥已经退出
        }
    }
}

func event(_ obj: [String: Any]) {
    if let d = try? JSONSerialization.data(withJSONObject: obj) { writeFrame(UInt8(ascii: "E"), d) }
}

func micStatusName(_ s: AVAuthorizationStatus) -> String {
    switch s {
    case .authorized: return "authorized"
    case .denied: return "denied"
    case .restricted: return "restricted"
    case .notDetermined: return "notDetermined"
    @unknown default: return "unknown"
    }
}

if args.contains("--status") {
    print(micStatusName(AVCaptureDevice.authorizationStatus(for: .audio)))
    exit(0)
}

final class Audio {
    let engine = AVAudioEngine()
    let player = AVAudioPlayerNode()
    let playFormat = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1)!
    let outFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    var converter: AVAudioConverter?
    var monoFormat: AVAudioFormat?
    var aec = false
    var generation = 0          // 每次 stop 加一：stop 之前排队的段，播完回调不再报 played

    func start() throws {
        let input = engine.inputNode
        aec = false
        if wantAEC {
            do {
                try input.setVoiceProcessingEnabled(true)
                aec = true
                if #available(macOS 14.0, *) {
                    input.voiceProcessingOtherAudioDuckingConfiguration =
                        AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
                }
            } catch {
                event(["ev": "error", "msg": "回声消除打不开（\(error.localizedDescription)），改用普通录音"])
            }
        }
        engine.attach(player)
        if aec {
            // 语音处理打开时，输出必须是单声道（立体声会在初始化输出时报 -10875）
            engine.connect(engine.mainMixerNode, to: engine.outputNode, format: playFormat)
        }
        engine.connect(player, to: engine.mainMixerNode, format: playFormat)
        try installTap()
        engine.prepare()
        try engine.start()
        player.play()
        let inF = input.outputFormat(forBus: 0)
        event(["ev": "ready", "aec": aec, "in_sr": inF.sampleRate, "in_ch": inF.channelCount,
               "out_sr": engine.outputNode.outputFormat(forBus: 0).sampleRate])
    }

    func installTap() throws {
        let input = engine.inputNode
        let inF = input.outputFormat(forBus: 0)
        guard inF.sampleRate > 0, inF.channelCount > 0 else {
            throw NSError(domain: "lucy", code: 1, userInfo: [NSLocalizedDescriptionKey: "没有可用的麦克风"])
        }
        let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: inF.sampleRate, channels: 1, interleaved: false)!
        monoFormat = mono
        converter = AVAudioConverter(from: mono, to: outFormat)
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: inF) { [weak self] buf, _ in
            self?.onInput(buf)
        }
    }

    func onInput(_ buf: AVAudioPCMBuffer) {
        guard let mono = monoFormat, let conv = converter, let src = buf.floatChannelData else { return }
        let n = Int(buf.frameLength)
        if n == 0 { return }
        // 只取第 0 声道（语音处理打开时有的机器会报多声道，第 0 声道是处理后的）
        guard let m = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: AVAudioFrameCount(n)) else { return }
        m.frameLength = AVAudioFrameCount(n)
        m.floatChannelData![0].update(from: src[0], count: n)
        let cap = AVAudioFrameCount(Double(n) * 16000.0 / mono.sampleRate + 32)
        guard let o = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: cap) else { return }
        var fed = false
        var err: NSError?
        conv.convert(to: o, error: &err) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true
            status.pointee = .haveData
            return m
        }
        if err != nil || o.frameLength == 0 { return }
        let bytes = Int(o.frameLength) * 2
        writeFrame(UInt8(ascii: "A"), Data(bytes: o.int16ChannelData![0], count: bytes))
    }

    func play(id: UInt32, pcm: Data) {
        let frames = pcm.count / 2
        guard frames > 0, let b = AVAudioPCMBuffer(pcmFormat: playFormat, frameCapacity: AVAudioFrameCount(frames)) else {
            event(["ev": "played", "id": id]); return
        }
        b.frameLength = AVAudioFrameCount(frames)
        let dst = b.floatChannelData![0]
        pcm.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            let s = raw.bindMemory(to: Int16.self)
            for i in 0..<frames { dst[i] = Float(Int16(littleEndian: s[i])) / 32768.0 }
        }
        let gen = generation
        if !engine.isRunning { try? engine.start() }
        if !player.isPlaying { player.play() }
        player.scheduleBuffer(b, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, gen == self.generation else { return }
                event(["ev": "played", "id": id])
            }
        }
    }

    func stopAll() {
        generation += 1
        player.stop()
        player.play()
        event(["ev": "stopped"])
    }

    func restartAfterRouteChange() {
        engine.stop()
        do {
            try installTap()
            engine.prepare()
            try engine.start()
            player.play()
            let inF = engine.inputNode.outputFormat(forBus: 0)
            event(["ev": "route", "in_sr": inF.sampleRate, "in_ch": inF.channelCount, "aec": aec])
        } catch {
            event(["ev": "error", "msg": "换了声音设备以后重启录音失败：\(error.localizedDescription)"])
        }
    }
}

func readExact(_ n: Int) -> Data? {
    var d = Data()
    while d.count < n {
        let chunk = FileHandle.standardInput.readData(ofLength: n - d.count)
        if chunk.isEmpty { return nil }
        d.append(chunk)
    }
    return d
}

let audio = Audio()

func run() {
    do {
        try audio.start()
    } catch {
        event(["ev": "error", "fatal": true, "msg": "录音放音起不来：\(error.localizedDescription)"])
        outQ.sync {}
        exit(3)
    }
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: audio.engine, queue: .main) { _ in
        audio.restartAfterRouteChange()
    }
    Thread.detachNewThread {
        while true {
            guard let hdr = readExact(5) else { break }
            let type = hdr[0]
            let len = Int(UInt32(littleEndian: hdr.subdata(in: 1..<5).withUnsafeBytes { $0.load(as: UInt32.self) }))
            guard let body = len > 0 ? readExact(len) : Data() else { break }
            switch type {
            case UInt8(ascii: "P"):
                guard body.count >= 8 else { continue }
                let id = UInt32(littleEndian: body.subdata(in: 0..<4).withUnsafeBytes { $0.load(as: UInt32.self) })
                let pcm = body.subdata(in: 8..<body.count)
                DispatchQueue.main.async { audio.play(id: id, pcm: pcm) }
            case UInt8(ascii: "S"):
                DispatchQueue.main.async { audio.stopAll() }
            case UInt8(ascii: "Q"):
                DispatchQueue.main.async { outQ.sync {}; exit(0) }
            default:
                continue
            }
        }
        DispatchQueue.main.async { outQ.sync {}; exit(0) }
    }
}

switch AVCaptureDevice.authorizationStatus(for: .audio) {
case .authorized:
    event(["ev": "mic", "status": "authorized"])
    run()
case .notDetermined:
    event(["ev": "mic", "status": "asking"])
    AVCaptureDevice.requestAccess(for: .audio) { ok in
        DispatchQueue.main.async {
            event(["ev": "mic", "status": ok ? "authorized" : "denied"])
            if ok { run() } else { outQ.sync {}; exit(2) }
        }
    }
default:
    event(["ev": "mic", "status": micStatusName(AVCaptureDevice.authorizationStatus(for: .audio))])
    outQ.sync {}
    exit(2)
}
dispatchMain()
