// Hears and speaks for Ydev Pilot with what macOS already has. Nothing is downloaded.
//
// A program of its own, so that macOS asks for the microphone in its name. It connects to the
// socket of Ydev Pilot and exchanges one JSON object per line. The microphone is only open between
// "listen" and "finish" or "cancel". Sound is never kept and never leaves this computer.

import AVFoundation
import AppKit
import Network
import Speech

final class Voice: NSObject, AVSpeechSynthesizerDelegate {
    private let connection: NWConnection
    // Not the main thread: the sound system can block that one, and leaving has to work always.
    private let line = DispatchQueue(label: "line")
    private let recognizer: SFSpeechRecognizer?
    private let locale: String
    private let engine = AVAudioEngine()
    private let speaker = AVSpeechSynthesizer()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var turn = 0
    private var text = ""
    private var changed = Date()
    private var levelAt = Date.distantPast
    private var handsFree = false
    private var wanted = false
    private var tapped = false
    private var speaking: [ObjectIdentifier: Int] = [:]
    private var pending = Data()

    init(path: String, locale: String) {
        connection = NWConnection(to: .unix(path: path), using: .tcp)
        self.locale = locale
        recognizer = SFSpeechRecognizer(locale: Locale(identifier: locale))
        super.init()
        speaker.delegate = self
    }

    func start() {
        connection.stateUpdateHandler = { state in
            switch state {
            case .failed, .cancelled: exit(0)
            default: break
            }
        }
        connection.start(queue: line)
        send(["kind": "ready", "here": recognizer?.supportsOnDeviceRecognition ?? false])
        receive()
        NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] _ in
            // Headphones were plugged in or out. The sentence is lost, the next one is not.
            guard let self, self.request != nil else { return }
            self.end(with: self.text)
            if self.wanted { self.listen() }
        }
        Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in self?.tick() }
    }

    private func send(_ message: [String: Any]) {
        guard var line = try? JSONSerialization.data(withJSONObject: message) else { return }
        line.append(10)
        connection.send(content: line, completion: .contentProcessed { _ in })
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, over, error in
            guard let self else { return }
            if let data { self.pending.append(data) }
            while let end = self.pending.firstIndex(of: 10) {
                let line = self.pending.subdata(in: self.pending.startIndex..<end)
                self.pending.removeSubrange(self.pending.startIndex...end)
                if let message = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                    if message["do"] as? String == "quit" { exit(0) }
                    DispatchQueue.main.async { self.obey(message) }
                }
            }
            // Ydev Pilot is gone, so nobody listens any more.
            if over || error != nil { exit(0) }
            self.receive()
        }
    }

    private func obey(_ message: [String: Any]) {
        switch message["do"] as? String {
        case "listen":
            handsFree = message["hands_free"] as? Bool ?? false
            wanted = true
            allowed { self.listen() }
        case "finish":
            wanted = false
            finish()
        case "cancel":
            wanted = false
            drop()
        case "speak":
            speak(message["text"] as? String ?? "", message["id"] as? Int ?? 0)
        case "hush":
            speaker.stopSpeaking(at: .immediate)
        default:
            break
        }
    }

    // Listening

    private func allowed(_ go: @escaping () -> Void) {
        AVCaptureDevice.requestAccess(for: .audio) { microphone in
            SFSpeechRecognizer.requestAuthorization { speech in
                DispatchQueue.main.async {
                    if !microphone {
                        self.fail("microphone_denied")
                    } else if speech != .authorized {
                        self.fail("speech_denied")
                    } else if self.wanted {
                        go()
                    }
                }
            }
        }
    }

    private func fail(_ reason: String) {
        wanted = false
        drop()
        send(["kind": "error", "text": reason])
    }

    private func listen() {
        guard request == nil, speaking.isEmpty else { return }
        // Without this the sound would go to Apple.
        guard let recognizer, recognizer.supportsOnDeviceRecognition else {
            return fail("language_missing")
        }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { return fail("no_microphone") }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.requiresOnDeviceRecognition = true
        request.taskHint = handsFree ? .search : .dictation
        turn += 1
        let mine = turn
        text = ""
        changed = Date()
        self.request = request
        tapped = true
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            request.append(buffer)
            self?.loudness(buffer)
        }
        engine.prepare()
        do { try engine.start() } catch { return fail("no_microphone") }
        task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self, self.turn == mine, self.request != nil else { return }
                if let result {
                    let heard = result.bestTranscription.formattedString
                    if !heard.isEmpty, heard != self.text {
                        self.text = heard
                        self.changed = Date()
                        self.send(["kind": "partial", "text": heard])
                    }
                    if result.isFinal { self.done() }
                } else if error != nil {
                    self.done()
                }
            }
        }
        send(["kind": "open"])
    }

    private func loudness(_ buffer: AVAudioPCMBuffer) {
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
        var sum: Float = 0
        for index in 0..<Int(buffer.frameLength) { sum += samples[index] * samples[index] }
        let level = (sum / Float(buffer.frameLength)).squareRoot()
        DispatchQueue.main.async {
            guard self.request != nil, Date().timeIntervalSince(self.levelAt) > 0.08 else { return }
            self.levelAt = Date()
            self.send(["kind": "level", "value": Double(level)])
        }
    }

    private func tick() {
        guard handsFree, request != nil else { return }
        let quiet = Date().timeIntervalSince(changed)
        // A pause ends the sentence. A long silence starts over, so that nothing piles up.
        if !text.isEmpty, quiet > 0.9 { done() } else if text.isEmpty, quiet > 45 { done() }
    }

    private func finish() {
        guard request != nil else { return send(["kind": "final", "text": ""]) }
        let mine = turn
        stopMicrophone()
        request?.endAudio()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            // The last words normally arrive much sooner. What was heard so far is not lost.
            if self.turn == mine, self.request != nil { self.done() }
        }
    }

    private func done() {
        end(with: text)
        if wanted, handsFree { listen() }
    }

    private func end(with heard: String) {
        drop()
        send(["kind": "final", "text": heard])
    }

    private func drop() {
        turn += 1
        stopMicrophone()
        task?.cancel()
        task = nil
        request = nil
    }

    private func stopMicrophone() {
        // Even asking for the microphone can block, so it stays alone unless it was opened.
        guard tapped else { return }
        tapped = false
        engine.inputNode.removeTap(onBus: 0)
        if engine.isRunning { engine.stop() }
    }

    // Speaking

    private func speak(_ words: String, _ id: Int) {
        // It must not hear itself.
        if request != nil { drop(); send(["kind": "final", "text": ""]) }
        let utterance = AVSpeechUtterance(string: words)
        let voices = AVSpeechSynthesisVoice.speechVoices().filter { $0.language == locale }
        utterance.voice = voices.max { $0.quality.rawValue < $1.quality.rawValue }.flatMap { best in
            best.quality == .default ? AVSpeechSynthesisVoice(language: locale) : best
        }
        speaking[ObjectIdentifier(utterance)] = id
        speaker.speak(utterance)
    }

    private func spoken(_ utterance: AVSpeechUtterance) {
        DispatchQueue.main.async {
            guard let id = self.speaking.removeValue(forKey: ObjectIdentifier(utterance)) else { return }
            self.send(["kind": "spoken", "id": id])
            if self.wanted, self.handsFree, self.speaking.isEmpty { self.listen() }
        }
    }

    func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) { spoken(u) }
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel u: AVSpeechUtterance) { spoken(u) }
}

let arguments = CommandLine.arguments
if arguments.count == 3, arguments[1] == "--check" {
    let recognizer = SFSpeechRecognizer(locale: Locale(identifier: arguments[2]))
    print(recognizer?.supportsOnDeviceRecognition ?? false ? "yes" : "no")
    exit(0)
}
guard arguments.count == 3 else { exit(2) }
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let voice = Voice(path: arguments[1], locale: arguments[2])
voice.start()
app.run()
