import AppKit
import MediaPlayer
import WebKit

/// NoTrackTunes for macOS: the player in a native window, a menu-bar menu, media keys and
/// Now Playing (Control Center / lock screen). Everything stays on this Mac.
var signalSources: [DispatchSourceSignal] = []

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    let engine = Engine()
    var window: NSWindow!
    var web: WKWebView!
    var status: NSStatusItem!
    var nowPlayingTimer: Timer?

    func applicationDidFinishLaunching(_ note: Notification) {
        if offerMoveToApplications() { return }
        buildMenu()
        buildWindow()
        buildStatusItem()
        setupRemoteCommands()
        Task { @MainActor in
            do {
                try await engine.start()
                web.load(URLRequest(url: engine.baseURL))
            } catch Engine.Failure.notFound {
                showMessage("NoTrackTunes engine not found",
                            "Install it with “uv tool install notracktunes” (or use a NoTrackTunes.app that includes it).")
            } catch Engine.Failure.didNotStart(let log) {
                showMessage("The NoTrackTunes engine didn't start", log.isEmpty ? "Check your config file." : log)
            } catch {
                showMessage("The NoTrackTunes engine didn't start", error.localizedDescription)
            }
        }
        nowPlayingTimer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in self?.updateNowPlaying() }
    }

    /// Started straight from Downloads / the zip, macOS runs a hidden temporary copy ("App Translocation")
    /// that can disappear while the app runs (it crashes then). Offer to copy it into Applications and restart
    /// from there. true = we're relaunching, don't start anything here.
    func offerMoveToApplications() -> Bool {
        let here = URL(fileURLWithPath: Bundle.main.bundlePath)
        let path = here.path
        let translocated = path.contains("/AppTranslocation/")
        let inApps = path.hasPrefix("/Applications/") || path.hasPrefix(NSHomeDirectory() + "/Applications/")
        if inApps || !(translocated || path.contains("/Downloads/")) { return false }
        if UserDefaults.standard.bool(forKey: "dontAskMoveToApplications") { return false }
        let alert = NSAlert()
        alert.messageText = "Move NoTrackTunes to Applications?"
        alert.informativeText = "NoTrackTunes is running from your downloads. macOS runs such apps from a temporary copy that can vanish while it plays (the app then quits unexpectedly). Moving it to Applications fixes that. An older NoTrackTunes there goes to the Bin."
        alert.addButton(withTitle: "Move to Applications")
        alert.addButton(withTitle: "Not Now")
        alert.showsSuppressionButton = true
        alert.suppressionButton?.title = "Don't ask again"
        NSApp.activate(ignoringOtherApps: true)
        let answer = alert.runModal()
        if alert.suppressionButton?.state == .on { UserDefaults.standard.set(true, forKey: "dontAskMoveToApplications") }
        guard answer == .alertFirstButtonReturn else { return false }
        let fm = FileManager.default
        var dir = URL(fileURLWithPath: "/Applications")
        if !fm.isWritableFile(atPath: dir.path) {
            dir = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Applications")
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        }
        let dest = dir.appendingPathComponent("NoTrackTunes.app")
        do {
            if fm.fileExists(atPath: dest.path) {
                // Quit a copy that's running from there, then put it in the Bin (recoverable).
                for app in NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
                    where app.bundleURL?.standardizedFileURL == dest.standardizedFileURL { app.terminate() }
                try fm.trashItem(at: dest, resultingItemURL: nil)
            }
            try fm.copyItem(at: here, to: dest)
            let x = Process()
            x.executableURL = URL(fileURLWithPath: "/usr/bin/xattr")
            x.arguments = ["-dr", "com.apple.quarantine", dest.path]   // argv, no shell
            try? x.run(); x.waitUntilExit()
        } catch {
            showMessage("Couldn't move NoTrackTunes", error.localizedDescription + "\n\nDrag NoTrackTunes.app into Applications yourself.")
            return false
        }
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: dest, configuration: cfg) { _, _ in
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window?.makeKeyAndOrderFront(nil); return true
    }
    // Closing the window keeps the music playing (like other music apps); Quit stops everything.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    // Quit quickly: close the page (drops its connections), then stop the engine in the background
    // without freezing the app; the engine gets 2 s, then it's stopped hard.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard engine.startedByApp else { return .terminateNow }
        nowPlayingTimer?.invalidate()
        window.orderOut(nil)
        web.stopLoading()
        web.loadHTMLString("", baseURL: nil)
        DispatchQueue.global().async {
            self.engine.stop()
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    // MARK: window
    func buildWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()  // keeps the login (session cookie)
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.applicationNameForUserAgent = "NoTrackTunesMac"
        cfg.userContentController.add(IconHandler(), name: "appIcon")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.uiDelegate = self
        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 780),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "NoTrackTunes"
        window.isReleasedWhenClosed = false
        window.setFrameAutosaveName("main")
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
        web.loadHTMLString("<body style='font:15px -apple-system;color:#888;display:grid;place-items:center;height:90vh;background:#1b1b1d'>Starting NoTrackTunes…</body>", baseURL: nil)
    }

    func showMessage(_ title: String, _ text: String) {
        let a = NSAlert(); a.messageText = title; a.informativeText = text; a.runModal()
    }

    // MARK: menus
    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About NoTrackTunes", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Settings…", action: #selector(openSettings), keyEquivalent: ",")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide NoTrackTunes", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit NoTrackTunes", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let ctl = NSMenuItem(); main.addItem(ctl)
        let c = NSMenu(title: "Controls")
        c.addItem(withTitle: "Play / Pause", action: #selector(togglePlay), keyEquivalent: "p")
        c.addItem(withTitle: "Next", action: #selector(next), keyEquivalent: String(UnicodeScalar(NSRightArrowFunctionKey)!))
        c.addItem(withTitle: "Previous", action: #selector(previous), keyEquivalent: String(UnicodeScalar(NSLeftArrowFunctionKey)!))
        c.addItem(.separator())
        c.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        ctl.submenu = c

        let winItem = NSMenuItem(); main.addItem(winItem)
        let w = NSMenu(title: "Window")
        w.addItem(withTitle: "Show Player", action: #selector(showWindow), keyEquivalent: "1")
        w.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        w.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = w
        NSApp.mainMenu = main
    }

    func buildStatusItem() {
        status = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        status.button?.title = "♪"
        let m = NSMenu()
        m.addItem(withTitle: "Play / Pause", action: #selector(togglePlay), keyEquivalent: "")
        m.addItem(withTitle: "Next", action: #selector(next), keyEquivalent: "")
        m.addItem(withTitle: "Previous", action: #selector(previous), keyEquivalent: "")
        m.addItem(.separator())
        m.addItem(withTitle: "Show NoTrackTunes", action: #selector(showWindow), keyEquivalent: "")
        m.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        status.menu = m
    }

    // MARK: player control (clicks the web player's own buttons, so behaviour stays identical)
    func click(_ id: String) { web.evaluateJavaScript("document.getElementById('\(id)')?.click()") }
    @objc func togglePlay() { click("play") }
    @objc func next() { click("next") }
    @objc func previous() { click("prev") }
    @objc func reload() { web.reload() }
    @objc func showWindow() { NSApp.activate(ignoringOtherApps: true); window.makeKeyAndOrderFront(nil) }
    @objc func openSettings() { showWindow(); web.evaluateJavaScript("document.getElementById('nav-settings')?.click()") }

    func setupRemoteCommands() {
        let rc = MPRemoteCommandCenter.shared()
        rc.togglePlayPauseCommand.addTarget { [weak self] _ in self?.togglePlay(); return .success }
        rc.playCommand.addTarget { [weak self] _ in self?.web.evaluateJavaScript("document.getElementById('audio').play()"); return .success }
        rc.pauseCommand.addTarget { [weak self] _ in self?.web.evaluateJavaScript("document.getElementById('audio').pause()"); return .success }
        rc.nextTrackCommand.addTarget { [weak self] _ in self?.next(); return .success }
        rc.previousTrackCommand.addTarget { [weak self] _ in self?.previous(); return .success }
        rc.changePlaybackPositionCommand.addTarget { [weak self] e in
            guard let e = e as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            self?.web.evaluateJavaScript("document.getElementById('audio').currentTime = \(e.positionTime)")
            return .success
        }
    }

    func updateNowPlaying() {
        let js = """
        (() => { const a = document.getElementById('audio'); if (!a) return null;
          return { title: document.getElementById('np-title')?.textContent || '', artist: document.getElementById('np-artist')?.textContent || '',
                   paused: a.paused, t: a.currentTime || 0, d: isFinite(a.duration) ? a.duration : 0, src: !!a.currentSrc }; })()
        """
        web.evaluateJavaScript(js) { [weak self] result, _ in
            guard let self, let r = result as? [String: Any], (r["src"] as? Bool) == true else { return }
            let title = r["title"] as? String ?? ""
            let paused = r["paused"] as? Bool ?? true
            var info: [String: Any] = [MPMediaItemPropertyTitle: title,
                                       MPMediaItemPropertyArtist: r["artist"] as? String ?? "",
                                       MPNowPlayingInfoPropertyElapsedPlaybackTime: r["t"] as? Double ?? 0,
                                       MPNowPlayingInfoPropertyPlaybackRate: paused ? 0.0 : 1.0]
            if let d = r["d"] as? Double, d > 0 { info[MPMediaItemPropertyPlaybackDuration] = d }
            MPNowPlayingInfoCenter.default().nowPlayingInfo = info
            MPNowPlayingInfoCenter.default().playbackState = paused ? .paused : .playing
        }
    }

    // MARK: web view: stay on the engine, open other links in the browser
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload { decisionHandler(.download); return }
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        let local = url.host == "127.0.0.1" && url.port == engine.port
        if local || url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { decisionHandler(.allow); return }
        if action.navigationType == .linkActivated || action.targetFrame == nil { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        completionHandler(panel.runModal() == .OK ? panel.url : nil)
    }
    // Links with target=_blank
    func webView(_ webView: WKWebView, createWebViewWith c: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // MARK: JavaScript dialogs (the web UI uses confirm/prompt/alert) and file pickers
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.runModal(); completionHandler()
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24)); field.stringValue = defaultText ?? ""
        a.accessoryView = field; a.window.initialFirstResponder = field
        completionHandler(a.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let p = NSOpenPanel(); p.allowsMultipleSelection = parameters.allowsMultipleSelection
        p.canChooseDirectories = parameters.allowsDirectories
        completionHandler(p.runModal() == .OK ? p.urls : nil)
    }
}

// Quit cleanly (and stop the engine we started) on SIGTERM/SIGINT too, e.g. at logout or from a terminal.
for sig in [SIGTERM, SIGINT] {
    signal(sig, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler { NSApp.terminate(nil) }
    src.resume()
    signalSources.append(src)
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()


/// The page sends its icon in the chosen accent colour (a PNG data URL); show it in the Dock.
final class IconHandler: NSObject, WKScriptMessageHandler {
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        let prefix = "data:image/png;base64,"
        guard let s = message.body as? String, s.hasPrefix(prefix), s.count < 400_000,
              let data = Data(base64Encoded: String(s.dropFirst(prefix.count))),
              let img = NSImage(data: data) else { return }
        NSApp.applicationIconImage = img
    }
}
