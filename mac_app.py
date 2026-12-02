"""AppKit entry point. All AppKit operations stay on the main thread."""

from pathlib import Path
import sys

import objc
from AppKit import (
    NSAlert, NSAlertFirstButtonReturn, NSAlertSecondButtonReturn, NSApplication,
    NSApplicationActivateIgnoringOtherApps, NSApplicationActivationPolicyRegular,
    NSMenu, NSMenuItem, NSRunningApplication, NSTerminateLater, NSTerminateNow,
    NSWorkspace, NSWorkspaceOpenConfiguration,
)
from Foundation import NSObject, NSBundle, NSURL, NSUserDefaults
from PyObjCTools import AppHelper

from browser_session import BrowserSession
from device_id import reset_local
from guard_cli import main as cli_main


CHROME = "com.google.Chrome"
SAFARI = "com.apple.Safari"
DOWNLOAD = "https://www.google.com/chrome/"
CHECK = "https://whoer.net/"
DESKTOP_SETTINGS = "x-apple.systempreferences:com.apple.Desktop-Settings.extension"


class BrowserApp(NSObject, protocols=[objc.protocolNamed("NSApplicationDelegate")]):
    def applicationWillFinishLaunching_(self, _notification):
        self.app = NSApplication.sharedApplication()
        self.workspace = NSWorkspace.sharedWorkspace()
        self.preferences = NSUserDefaults.standardUserDefaults()
        self.session = None
        self.chrome_pid = None
        self.starting = False
        self.quitting = False
        self.waiting_urls = []

        menu = NSMenu.alloc().init()
        app_item = NSMenuItem.alloc().init()
        menu.addItem_(app_item)
        app_menu = NSMenu.alloc().init()
        app_item.setSubmenu_(app_menu)
        for title, selector, key in (
            ("Открыть AI Browser", "openBrowser:", "n"),
            ("Проверить IP и часовой пояс", "verify:", ""),
            ("Настроить открытие ссылок…", "showBrowserSettings:", ""),
            ("Завершить AI Browser", "terminate:", "q"),
        ):
            item = app_menu.addItemWithTitle_action_keyEquivalent_(title, selector, key)
            item.setTarget_(self.app if selector == "terminate:" else self)
        self.app.setMainMenu_(menu)

    def applicationOpenUntitledFile_(self, _app):
        self.start_browser()
        return True

    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _visible):
        self.start_browser()
        return False

    def application_openURLs_(self, _app, urls):
        for url in urls:
            if url.scheme() not in ("http", "https") or not url.host():
                continue
            if self.session and self.session.send("open", str(url.absoluteString())):
                self.focus_chrome()
            elif self.starting:
                self.waiting_urls.append(url)
            else:
                self.open_in_regular_chrome(url)

    def applicationShouldTerminate_(self, _app):
        if self.session:
            self.quitting = True
            self.session.send("quit")
            return NSTerminateLater
        return NSTerminateNow

    def openBrowser_(self, _sender):
        self.start_browser()

    def verify_(self, _sender):
        if self.session:
            self.session.send("verify", CHECK)
            self.focus_chrome()
        else:
            self.start_browser(verify=True)

    def showBrowserSettings_(self, _sender):
        self.offer_browser_settings()

    @objc.python_method
    def start_browser(self, verify=False):
        if self.session:
            self.session.send("focus")
            self.focus_chrome()
            return
        if self.starting:
            return
        self.starting = True
        try:
            chrome = self.require_chrome()
            if not chrome:
                return
            first_run = not self.preferences.boolForKey_("FinishedSetup")
            if first_run:
                self.offer_claude_reset()
            executable = NSBundle.bundleWithURL_(chrome).executablePath()
            self.session = BrowserSession(str(executable), self.dispatch_session_event)
            if verify or first_run:
                self.session.send("verify", CHECK)
            for url in self.waiting_urls:
                self.session.send("open", str(url.absoluteString()))
            self.session.start()
        finally:
            urls, self.waiting_urls = self.waiting_urls, []
            self.starting = False
            if not self.session and urls:
                for url in urls:
                    self.open_in_regular_chrome(url)

    @objc.python_method
    def dispatch_session_event(self, kind, detail):
        AppHelper.callAfter(self.session_event, kind, detail)

    @objc.python_method
    def session_event(self, kind, detail):
        if kind == "ready":
            self.chrome_pid, _, _ = detail
            self.focus_chrome()
            if not self.quitting and not self.preferences.boolForKey_("FinishedSetup"):
                self.preferences.setBool_forKey_(True, "FinishedSetup")
                AppHelper.callAfter(self.offer_browser_settings)
        elif kind == "closed":
            self.session = None
            self.chrome_pid = None
            if self.quitting:
                self.app.replyToApplicationShouldTerminate_(True)
        elif kind == "fallback" and not self.quitting:
            self.open_in_regular_chrome(NSURL.URLWithString_(detail))
        elif kind == "error" and not self.quitting:
            self.alert("Не удалось открыть AI Browser", detail, ("OK",))
        elif kind == "navigation-error" and not self.quitting:
            self.alert("Не удалось открыть страницу", "Проверьте подключение и повторите.", ("OK",))

    @objc.python_method
    def focus_chrome(self):
        if self.chrome_pid:
            chrome = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.chrome_pid)
            if chrome:
                if self.app.respondsToSelector_("yieldActivationToApplication:"):
                    self.app.yieldActivationToApplication_(chrome)
                chrome.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)

    @objc.python_method
    def find_chrome(self):
        url = self.workspace.URLForApplicationWithBundleIdentifier_(CHROME)
        bundle = NSBundle.bundleWithURL_(url) if url else None
        executable = bundle.executablePath() if bundle else None
        return url if executable and Path(executable).is_file() else None

    @objc.python_method
    def open_in_regular_chrome(self, url):
        chrome = self.require_chrome()
        if chrome:
            self.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_(
                [url], chrome, NSWorkspaceOpenConfiguration.configuration(), None,
            )

    @objc.python_method
    def require_chrome(self):
        while not (chrome := self.find_chrome()):
            choice = self.alert(
                "Установите Google Chrome",
                "AI Browser использует установленный Chrome. После установки нажмите «Проверить снова».",
                ("Скачать Chrome", "Проверить снова", "Позже"),
            )
            if choice == NSAlertFirstButtonReturn:
                url = NSURL.URLWithString_(DOWNLOAD)
                browser = self.workspace.URLForApplicationToOpenURL_(url)
                if not browser or browser == NSBundle.mainBundle().bundleURL():
                    browser = self.workspace.URLForApplicationWithBundleIdentifier_(SAFARI)
                if browser:
                    self.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_(
                        [url], browser, NSWorkspaceOpenConfiguration.configuration(), None,
                    )
                else:
                    self.alert("Скачать Chrome", DOWNLOAD, ("OK",))
            elif choice != NSAlertSecondButtonReturn:
                return None
        return chrome

    @objc.python_method
    def offer_claude_reset(self):
        if self.preferences.boolForKey_("OfferedClaudeReset") or not (Path.home() / ".claude.json").is_file():
            return
        choice = self.alert(
            "Сбросить ID Claude Code?",
            "Если хотите сбросить ID, сначала закройте Claude Code. AI Browser сохранит резервную копию и отчёт.",
            ("Пропустить", "Сбросить ID"),
        )
        self.preferences.setBool_forKey_(True, "OfferedClaudeReset")
        if choice == NSAlertSecondButtonReturn:
            try:
                path, report = reset_local(keep_machine_id=False)
                detail = report.get("error") or "Отчёт и резервная копия доступны в папке отчёта."
                self.alert("Сброс ID Claude Code", f"{detail}\n{path}", ("OK",))
            except OSError as error:
                self.alert("Не удалось сбросить ID Claude Code", str(error), ("OK",))

    @objc.python_method
    def offer_browser_settings(self):
        choice = self.alert(
            "Открывать ссылки через AI Browser?",
            "Выберите AI Browser браузером по умолчанию в разделе «Рабочий стол и Dock». "
            "Пока окно AI Browser открыто, ссылки из других приложений будут открываться в нём. "
            "Если окно закрыто, ссылки откроются в обычном Chrome.",
            ("Позже", "Открыть настройки macOS"),
        )
        if choice == NSAlertSecondButtonReturn:
            self.workspace.openURL_(NSURL.URLWithString_(DESKTOP_SETTINGS))
        else:
            self.focus_chrome()

    @objc.python_method
    def alert(self, title, message, buttons):
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(message)
        for title in buttons:
            alert.addButtonWithTitle_(title)
        self.app.activateIgnoringOtherApps_(True)
        return alert.runModal()


def main():
    arguments = [arg for arg in sys.argv[1:] if not arg.startswith("-psn_")]
    if arguments:
        return cli_main(arguments)
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    delegate = BrowserApp.alloc().init()
    app.setDelegate_(delegate)
    AppHelper.runEventLoop(installInterrupt=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
