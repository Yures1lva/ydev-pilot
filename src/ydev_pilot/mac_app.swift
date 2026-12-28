// The icon in Applications. It starts Ydev Pilot without a Terminal and ends together with it.
// macOS asks for permissions in the name of this program, so it stays running as the parent.

import AppKit

final class Starter: NSObject, NSApplicationDelegate {
    private var pilot: Process?
    private let info = Bundle.main.infoDictionary ?? [:]
    private var log: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Ydev Pilot.log")
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        FileManager.default.createFile(
            atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        do {
            let started = try command(output: FileHandle(forWritingTo: log))
            started.terminationHandler = { done in
                let failed = done.terminationReason == .exit && done.terminationStatus != 0
                DispatchQueue.main.async { self.ended(failed) }
            }
            try started.run()
            pilot = started
        } catch {
            ended(true)
        }
    }

    // A second double click brings the bar back.
    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if pilot?.isRunning == true { try? command(output: FileHandle.nullDevice).run() }
        return false
    }

    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        guard let pilot, pilot.isRunning else { return .terminateNow }
        pilot.terminationHandler = { _ in
            DispatchQueue.main.async { app.reply(toApplicationShouldTerminate: true) }
        }
        if !pilot.isRunning { return .terminateNow }
        pilot.terminate()
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
            app.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    private func command(output: FileHandle) throws -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: info["YdevPython"] as? String ?? "")
        process.arguments = ["-m", "ydev_pilot", "up"]
        process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        var values = ProcessInfo.processInfo.environment
        // A program from Finder gets neither a language nor an encoding.
        let locale = Locale.current.identifier.components(separatedBy: "@")[0]
        values["LANG"] = values["LANG"] ?? "\(locale.replacingOccurrences(of: "-", with: "_")).UTF-8"
        values["PYTHONUTF8"] = "1"
        process.environment = values
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = output
        return process
    }

    private func ended(_ failed: Bool) {
        if failed {
            let alert = NSAlert()
            alert.messageText = "O Ydev Pilot não abriu"
            alert.informativeText =
                "Se a pasta do projeto mudou de lugar, crie o ícone de novo. O motivo está em Biblioteca/Logs/Ydev Pilot.log."
            NSApp.activate(ignoringOtherApps: true)
            alert.runModal()
        }
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let starter = Starter()
app.delegate = starter
app.setActivationPolicy(.accessory)
app.run()
