"""AppKit entry point. All AppKit operations stay on the main thread."""

from pathlib import Path
import sys
from threading import Thread

import objc
from AppKit import (
    NSAlert, NSAlertFirstButtonReturn, NSAlertSecondButtonReturn, NSApplication,
    NSApplicationActivateIgnoringOtherApps, NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered, NSButton, NSColor, NSFont, NSMenu, NSMenuItem, NSPasteboard,
    NSPasteboardTypeString, NSRunningApplication,
    NSControlStateValueOn, NSSwitch, NSTerminateLater, NSTerminateNow, NSTextField, NSWindow, NSWindowStyleMaskClosable,
    NSWindowStyleMaskTitled, NSWorkspace, NSWorkspaceOpenConfiguration,
)
from Foundation import NSObject, NSBundle, NSURL
from PyObjCTools import AppHelper

from browser_session import BrowserSession
from device_id import reset_local
from guard_cli import main as cli_main
from ip_guard import enabled as ip_guard_enabled, read_settings, save_settings, set_enabled
from ip_location import ip_location, public_ip
from native_guard import ORIGIN, extension_installed, main as native_host_main, stage_extension


CHROME = "com.google.Chrome"
SAFARI = "com.apple.Safari"
DOWNLOAD = "https://www.google.com/chrome/"
CHECK = "https://whoer.net/"
DESKTOP_SETTINGS = "x-apple.systempreferences:com.apple.Desktop-Settings.extension"


class BrowserApp(NSObject, protocols=[objc.protocolNamed("NSApplicationDelegate")]):
    def applicationWillFinishLaunching_(self, _notification):
        self.app = NSApplication.sharedApplication()
        self.workspace = NSWorkspace.sharedWorkspace()
        self.session = None
        self.chrome_pid = None
        self.starting = False
        self.quitting = False
        self.waiting_urls = []
        self.window = None
        self.status = "Браузер закрыт"
        self.detail = ""
        self.location_summary = "Определяем IP и часовой пояс…"
        self.loading_settings = False
        self.launch_error = False
        self.settings_pending = False
        self.checking_connection = False
        self.relaunch_requested = False

        menu = NSMenu.alloc().init()
        app_item = NSMenuItem.alloc().init()
        menu.addItem_(app_item)
        app_menu = NSMenu.alloc().init()
        app_item.setSubmenu_(app_menu)
        for title, selector, key in (
            ("Показать окно AI Browser", "showDashboard:", ""),
            ("Открыть браузер", "openBrowser:", "n"),
            ("Проверить IP и часовой пояс", "verify:", ""),
            ("Настройки защиты…", "showIPGuardSettings:", ","),
            ("Установить расширение защиты…", "installGuardExtension:", ""),
            ("Настроить открытие ссылок…", "showBrowserSettings:", ""),
            ("Сбросить ID Claude Code…", "showClaudeReset:", ""),
            ("Завершить AI Browser", "terminate:", "q"),
        ):
            item = app_menu.addItemWithTitle_action_keyEquivalent_(title, selector, key)
            item.setTarget_(self.app if selector == "terminate:" else self)
        self.app.setMainMenu_(menu)

    def applicationOpenUntitledFile_(self, _app):
        self.show_dashboard()
        return True

    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _visible):
        self.show_dashboard()
        return False

    def application_openURLs_(self, _app, urls):
        if self.quitting:
            return
        for url in urls:
            if url.scheme() not in ("http", "https") or not url.host():
                continue
            if self.session and self.session.send("open", str(url.absoluteString())):
                self.focus_chrome()
            elif self.starting or ip_guard_enabled():
                self.waiting_urls.append(url)
            else:
                self.open_in_regular_chrome(url)
        if self.waiting_urls and not self.session and not self.starting:
            self.start_browser()

    def applicationShouldTerminate_(self, _app):
        if self.session:
            self.quitting = True
            self.session.send("quit")
            return NSTerminateLater
        return NSTerminateNow

    def openBrowser_(self, _sender):
        if self.session and self.settings_pending:
            self.relaunch_requested = True
            self.checking_connection = True
            self.update_status("Перезапускаем браузер…", "Применяем настройки защиты по IP.")
            self.session.send("quit")
            return
        self.start_browser()

    def showDashboard_(self, _sender):
        self.show_dashboard()

    def verify_(self, _sender):
        if self.session:
            self.session.send("verify", CHECK)
            self.focus_chrome()
        else:
            self.start_browser(verify=True)

    def showBrowserSettings_(self, _sender):
        self.offer_browser_settings()

    def showIPGuardSettings_(self, _sender):
        if not extension_installed():
            self.installGuardExtension_(None)
            return
        if self.loading_settings:
            return
        try:
            _, saved = read_settings()
        except OSError:
            saved = True
        if saved:
            self.configure_ip_guard()
            return
        self.loading_settings = True
        self.refresh_dashboard()
        Thread(target=self.find_setup_ip, daemon=True).start()

    def installGuardExtension_(self, _sender):
        choice = self.alert(
            "Установите расширение защиты один раз",
            "В Chrome включите «Режим разработчика» и нажмите «Загрузить распакованное расширение». "
            "В диалоге нажмите ⌘⇧G, вставьте скопированный путь и выберите папку.",
            ("Скопировать путь и открыть Chrome", "Отмена"),
        )
        if choice != NSAlertFirstButtonReturn:
            self.refresh_dashboard()
            return
        try:
            folder = stage_extension()
        except OSError as error:
            self.alert("Не удалось подготовить расширение", str(error), ("OK",))
            self.refresh_dashboard()
            return
        clipboard = NSPasteboard.generalPasteboard()
        clipboard.clearContents()
        clipboard.setString_forType_(str(folder), NSPasteboardTypeString)
        if self.session:
            self.session.send("verify", "chrome://extensions/")
            self.focus_chrome()
        elif ip_guard_enabled():
            self.alert(
                "Сначала выключите защиту",
                "Выключите защиту на главном экране, чтобы открыть Chrome для установки расширения.",
                ("OK",),
            )
        else:
            self.start_browser(initial_url="chrome://extensions/")
        self.refresh_dashboard()

    def toggleIPGuard_(self, sender):
        active = sender.state() == NSControlStateValueOn
        if active and not extension_installed():
            self.installGuardExtension_(sender)
            return
        try:
            configured = set_enabled(active)
        except OSError as error:
            self.refresh_dashboard()
            self.alert("Не удалось изменить защиту по IP", str(error), ("OK",))
            return
        if active and not configured:
            self.showIPGuardSettings_(sender)
        else:
            self.settings_pending = bool(self.session)
            self.refresh_dashboard()

    @objc.python_method
    def find_setup_ip(self):
        try:
            address = str(public_ip())
        except OSError:
            address = ""
        AppHelper.callAfter(self.show_ip_settings, address)

    @objc.python_method
    def show_ip_settings(self, address):
        self.loading_settings = False
        if not self.quitting:
            self.refresh_dashboard()
            self.configure_ip_guard(address)

    @objc.python_method
    def find_connection(self):
        try:
            address, timezone = ip_location()
            summary = f"IP: {address}  ·  Часовой пояс: {timezone}"
        except OSError:
            summary = "Не удалось определить IP и часовой пояс."
        AppHelper.callAfter(self.show_connection, summary)

    @objc.python_method
    def show_connection(self, summary):
        if not self.session and not self.launch_error:
            self.location_summary = summary
            self.refresh_dashboard()

    def showClaudeReset_(self, _sender):
        self.offer_claude_reset()

    @objc.python_method
    def make_dashboard(self):
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (480, 216)), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered, False,
        )
        window.setReleasedWhenClosed_(False)
        window.setTitle_("AI Browser")
        window.center()
        content = window.contentView()

        def label(frame, *, font_size=None, bold=False, wrap=False):
            field = NSTextField.wrappingLabelWithString_("") if wrap else NSTextField.labelWithString_("")
            field.setFrame_(frame)
            if font_size:
                font = NSFont.boldSystemFontOfSize_ if bold else NSFont.systemFontOfSize_
                field.setFont_(font(font_size))
            content.addSubview_(field)
            return field

        self.status_label = label(((24, 160), (432, 34)), font_size=24, bold=True)
        self.detail_label = label(((24, 85), (432, 63)), wrap=True)
        self.guard_switch = NSSwitch.alloc().initWithFrame_(((24, 25), (40, 25)))
        self.guard_switch.setTarget_(self)
        self.guard_switch.setAction_("toggleIPGuard:")
        self.guard_switch.setAccessibilityLabel_("Защита по IP")
        content.addSubview_(self.guard_switch)
        self.guard_label = label(((76, 20), (167, 45)), wrap=True)
        self.guard_label.setTextColor_(NSColor.secondaryLabelColor())
        self.open_button = NSButton.buttonWithTitle_target_action_("Открыть браузер", self, "openBrowser:")
        self.open_button.setFrame_(((252, 22), (208, 34)))
        self.open_button.setKeyEquivalent_("\r")
        content.addSubview_(self.open_button)
        return window

    @objc.python_method
    def show_dashboard(self):
        if self.window is None:
            self.window = self.make_dashboard()
            if not self.session and not self.launch_error:
                Thread(target=self.find_connection, daemon=True).start()
        self.refresh_dashboard()
        self.app.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    @objc.python_method
    def refresh_dashboard(self):
        if self.window is None:
            return
        self.status_label.setStringValue_(self.status)
        self.detail_label.setStringValue_(self.detail or self.location_summary)
        active = ip_guard_enabled()
        self.guard_switch.setState_(int(active))
        self.guard_switch.setEnabled_(not (self.loading_settings or self.checking_connection))
        if self.loading_settings:
            guard_status = "Определяем текущий IP…"
        elif self.settings_pending:
            guard_status = "Применится после перезапуска"
        elif active:
            guard_status = "Защита по IP включена"
        else:
            guard_status = "Защита по IP выключена"
        self.guard_label.setStringValue_(guard_status)
        self.open_button.setEnabled_(not self.checking_connection)
        if self.settings_pending and self.session:
            title = "Перезапустить браузер"
        elif self.session and not self.checking_connection:
            title = "Вернуться в браузер"
        else:
            title = "Открыть браузер"
        self.open_button.setTitle_(title)

    @objc.python_method
    def update_status(self, status, detail):
        self.status = status
        self.detail = detail
        self.refresh_dashboard()

    @objc.python_method
    def configure_ip_guard(self, detected_address=""):
        addresses = detected_address
        enabled = False
        message = "Текущий IP определить не удалось. Подключитесь к VPN или введите разрешённый IP вручную."
        if detected_address:
            message = f"Текущий IP: {detected_address}. Если это адрес нужного VPN, нажмите «Включить»."
        try:
            enabled, saved = read_settings()
            if saved:
                addresses = " ".join(sorted(saved))
                message = "Укажите разрешённые публичные IP через пробел."
        except OSError:
            message = "Список разрешённых IP повреждён. Введите адреса заново."
        buttons = ("Сохранить", "Отмена") if enabled else ("Включить", "Отмена")
        while True:
            alert = self.make_alert("Проверка IP для всех сайтов", message, buttons)
            field = NSTextField.alloc().initWithFrame_(((0, 0), (340, 24)))
            field.setPlaceholderString_("Разрешённые публичные IP")
            field.setStringValue_(addresses)
            alert.setAccessoryView_(field)
            alert.window().setInitialFirstResponder_(field)
            self.app.activateIgnoringOtherApps_(True)
            choice = alert.runModal()
            if choice == NSAlertSecondButtonReturn:
                return
            try:
                if choice == NSAlertFirstButtonReturn:
                    addresses = str(field.stringValue())
                    save_settings(addresses.split())
                else:
                    return
            except ValueError as error:
                message = str(error)
                continue
            except OSError as error:
                self.alert("Не удалось сохранить проверку IP", str(error), ("OK",))
                return
            self.settings_pending = bool(self.session)
            self.show_dashboard()
            return

    @objc.python_method
    def start_browser(self, verify=False, initial_url=None):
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
                self.update_status("Нужен Google Chrome", "Установите Chrome и нажмите «Открыть браузер» снова.")
                self.show_dashboard()
                return
            self.launch_error = False
            self.settings_pending = False
            executable = NSBundle.bundleWithURL_(chrome).executablePath()
            self.session = BrowserSession(str(executable), self.dispatch_session_event)
            self.checking_connection = True
            self.update_status("Запускаем браузер…", "Определяем внешний IP и часовой пояс.")
            if verify:
                self.session.send("verify", CHECK)
            if initial_url:
                self.session.send("verify", initial_url)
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
            self.chrome_pid, address, timezone, guarded = detail
            self.checking_connection = False
            self.location_summary = f"IP: {address}  ·  Часовой пояс: {timezone}"
            self.update_status(
                "Браузер открыт",
                f"{'Расширение защиты подключено' if guarded else 'Chrome запущен напрямую'}\n"
                f"{self.location_summary} при запуске",
            )
            self.focus_chrome()
        elif kind == "closed":
            self.session = None
            self.chrome_pid = None
            relaunch, self.relaunch_requested = self.relaunch_requested, False
            self.settings_pending = False
            self.checking_connection = False
            if self.launch_error:
                self.refresh_dashboard()
            else:
                self.update_status("Браузер закрыт", "")
            if self.quitting:
                self.app.replyToApplicationShouldTerminate_(True)
            elif relaunch or self.waiting_urls:
                self.start_browser()
        elif kind == "fallback" and not self.quitting:
            self.open_in_regular_chrome(NSURL.URLWithString_(detail))
        elif kind == "error" and not self.quitting:
            self.launch_error = True
            self.update_status("Браузер не открылся", detail)
            self.show_dashboard()
        elif kind == "navigation-error" and not self.quitting:
            self.update_status("Страница не открылась", "Браузер открыт. Проверьте подключение и повторите попытку.")
            self.show_dashboard()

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
        if ip_guard_enabled():
            return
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
        if not (Path.home() / ".claude.json").is_file():
            self.alert("Claude Code", "Файл настроек Claude Code не найден.", ("OK",))
            return
        choice = self.alert(
            "Сбросить ID Claude Code?",
            "Если хотите сбросить ID, сначала закройте Claude Code. AI Browser сохранит резервную копию и отчёт.",
            ("Пропустить", "Сбросить ID"),
        )
        if choice == NSAlertSecondButtonReturn:
            try:
                path, report = reset_local(keep_machine_id=False)
                detail = report.get("error") or "Отчёт и резервная копия доступны в папке отчёта."
                self.alert("Сброс ID Claude Code", f"{detail}\n{path}", ("OK",))
            except OSError as error:
                self.alert("Не удалось сбросить ID Claude Code", str(error), ("OK",))

    @objc.python_method
    def offer_browser_settings(self):
        closed_window = (
            "При включённой проверке IP внешние ссылки будут открывать AI Browser."
            if ip_guard_enabled()
            else "Если окно закрыто, ссылки откроются в обычном Chrome."
        )
        choice = self.alert(
            "Открывать ссылки через AI Browser?",
            "Выберите AI Browser браузером по умолчанию в разделе «Рабочий стол и Dock». "
            "Пока окно AI Browser открыто, ссылки из других приложений будут открываться в нём. "
            + closed_window,
            ("Позже", "Открыть настройки macOS"),
        )
        if choice == NSAlertSecondButtonReturn:
            self.workspace.openURL_(NSURL.URLWithString_(DESKTOP_SETTINGS))
        else:
            self.focus_chrome()

    @objc.python_method
    def make_alert(self, title, message, buttons):
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(message)
        for title in buttons:
            alert.addButtonWithTitle_(title)
        return alert

    @objc.python_method
    def alert(self, title, message, buttons):
        alert = self.make_alert(title, message, buttons)
        self.app.activateIgnoringOtherApps_(True)
        return alert.runModal()


def main():
    arguments = [arg for arg in sys.argv[1:] if not arg.startswith("-psn_")]
    if arguments and arguments[0] == ORIGIN:
        return native_host_main()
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
