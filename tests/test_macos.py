import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from Foundation import NSURL

import mac_app
import ip_guard
from chrome_profile import LOCK_NAME, lock_profile


class BrowserAppTests(unittest.TestCase):
    def setUp(self):
        guard = patch.object(mac_app, "ip_guard_enabled", return_value=False)
        self.guard_enabled = guard.start()
        self.addCleanup(guard.stop)
        settings = patch.object(mac_app, "read_settings", return_value=(False, frozenset()))
        settings.start()
        self.addCleanup(settings.stop)
        extension = patch.object(mac_app, "extension_installed", return_value=True)
        extension.start()
        self.addCleanup(extension.stop)
        self.delegate = mac_app.BrowserApp.alloc().init()
        self.delegate.app = Mock()
        self.delegate.workspace = Mock()
        self.delegate.session = None
        self.delegate.chrome_pid = None
        self.delegate.starting = False
        self.delegate.quitting = False
        self.delegate.waiting_urls = []
        self.delegate.window = None
        self.delegate.launch_error = False
        self.delegate.settings_pending = False
        self.delegate.checking_connection = False
        self.delegate.loading_settings = False
        self.delegate.relaunch_requested = False
        self.chrome = NSURL.fileURLWithPath_("/Applications/Google Chrome.app")
        self.login = NSURL.URLWithString_("https://example.test/login?code=fixture")

    def test_appkit_exposes_url_and_reopen_events(self):
        for selector in (
            "application:openURLs:",
            "applicationOpenUntitledFile:",
            "applicationShouldHandleReopen:hasVisibleWindows:",
            "showIPGuardSettings:",
            "toggleIPGuard:",
        ):
            self.assertTrue(self.delegate.respondsToSelector_(selector))

    def test_missing_chrome_offers_download_and_continues_on_retry(self):
        self.delegate.workspace.URLForApplicationToOpenURL_.return_value = self.chrome
        self.delegate.find_chrome = Mock(side_effect=[None, None, self.chrome])
        self.delegate.alert = Mock(side_effect=[mac_app.NSAlertFirstButtonReturn, mac_app.NSAlertSecondButtonReturn])
        self.assertEqual(self.delegate.require_chrome(), self.chrome)
        self.assertEqual(self.delegate.alert.call_args.args[-1], ("Скачать Chrome", "Проверить снова", "Позже"))
        url, app, *_ = self.delegate.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_.call_args.args
        self.assertEqual(str(url[0].absoluteString()), mac_app.DOWNLOAD)
        self.assertEqual(app, self.chrome)

    def test_external_login_uses_live_session_and_then_regular_chrome(self):
        session = self.delegate.session = Mock()
        session.send.return_value = True
        self.delegate.require_chrome = Mock(return_value=self.chrome)
        self.delegate.application_openURLs_(None, [self.login])
        session.send.assert_called_once_with("open", str(self.login.absoluteString()))
        self.delegate.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_.assert_not_called()
        self.delegate.session_event("closed", None)
        self.delegate.application_openURLs_(None, [self.login])
        urls, app, *_ = self.delegate.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_.call_args.args
        self.assertEqual(urls, [self.login])
        self.assertEqual(app, self.chrome)

    def test_launch_shows_dashboard_and_explicit_browser_launch_reuses_session(self):
        self.delegate.require_chrome = Mock(return_value=self.chrome)
        self.delegate.show_dashboard = Mock()
        self.delegate.offer_claude_reset = Mock()
        self.delegate.configure_ip_guard = Mock()
        bundle = Mock()
        bundle.executablePath.return_value = "/fixture/Google Chrome"
        with (
            patch.object(mac_app, "NSBundle") as nsbundle,
            patch.object(mac_app, "BrowserSession") as sessions,
        ):
            nsbundle.bundleWithURL_.return_value = bundle
            self.delegate.applicationOpenUntitledFile_(None)
            self.delegate.show_dashboard.assert_called_once_with()
            sessions.assert_not_called()
            self.delegate.verify_(None)
            session = sessions.return_value
            session.send.assert_called_once_with("verify", mac_app.CHECK)
            session.start.assert_called_once_with()
            self.delegate.configure_ip_guard.assert_not_called()
            self.delegate.offer_claude_reset.assert_not_called()
            self.delegate.applicationShouldHandleReopen_hasVisibleWindows_(None, False)
            self.assertEqual(self.delegate.show_dashboard.call_count, 2)
            self.delegate.openBrowser_(None)
            session.send.assert_called_with("focus")
            sessions.assert_called_once()

    def test_startup_error_stays_visible_after_chrome_session_closes(self):
        self.delegate.session = Mock()
        self.delegate.show_dashboard = Mock()
        self.delegate.session_event("error", "Публичный IP не разрешён.")
        self.delegate.session_event("closed", None)
        self.delegate.show_dashboard.assert_called_once_with()
        self.assertIsNone(self.delegate.session)
        self.assertEqual(self.delegate.status, "Браузер не открылся")
        self.assertEqual(self.delegate.detail, "Публичный IP не разрешён.")

    def test_guarded_external_links_open_ai_browser_and_never_fall_back(self):
        self.guard_enabled.return_value = True
        self.delegate.start_browser = Mock()
        self.delegate.application_openURLs_(None, [self.login])
        self.delegate.start_browser.assert_called_once_with()
        self.assertEqual(self.delegate.waiting_urls, [self.login])
        self.delegate.session_event("fallback", str(self.login.absoluteString()))
        self.delegate.workspace.openURLs_withApplicationAtURL_configuration_completionHandler_.assert_not_called()

    def test_ip_guard_dialog_saves_explicit_addresses_and_marks_restart_required(self):
        self.delegate.session = Mock()
        modal = Mock()
        modal.runModal.return_value = mac_app.NSAlertFirstButtonReturn
        self.delegate.make_alert = Mock(return_value=modal)
        self.delegate.show_dashboard = Mock()
        with (
            patch.object(mac_app, "NSTextField") as text_field,
            patch.object(mac_app, "save_settings") as save,
        ):
            field = text_field.alloc.return_value.initWithFrame_.return_value
            field.stringValue.return_value = "8.8.8.8  1.1.1.1"
            self.delegate.show_ip_settings("8.8.8.8")
        field.setStringValue_.assert_called_once_with("8.8.8.8")
        save.assert_called_once_with(["8.8.8.8", "1.1.1.1"])
        self.assertTrue(self.delegate.settings_pending)
        self.delegate.show_dashboard.assert_called_once_with()

    def test_setup_auto_detects_ip_but_does_not_save_before_confirmation(self):
        self.delegate.configure_ip_guard = Mock()
        with (
            patch.object(mac_app, "public_ip", return_value="1.1.1.1"),
            patch.object(mac_app.AppHelper, "callAfter", side_effect=lambda fn, value: fn(value)),
            patch.object(mac_app, "save_settings") as save,
        ):
            self.delegate.find_setup_ip()
        self.delegate.configure_ip_guard.assert_called_once_with("1.1.1.1")
        save.assert_not_called()

    def test_switch_uses_setup_on_first_enable(self):
        sender = Mock()
        sender.state.return_value = mac_app.NSControlStateValueOn
        self.delegate.showIPGuardSettings_ = Mock()
        with patch.object(mac_app, "set_enabled", return_value=False) as toggle:
            self.delegate.toggleIPGuard_(sender)
        toggle.assert_called_once_with(True)
        self.delegate.showIPGuardSettings_.assert_called_once_with(sender)

    def test_switch_preserves_saved_ips_and_restarts_an_open_browser_on_request(self):
        sender = Mock()
        sender.state.return_value = 0
        session = self.delegate.session = Mock()
        self.delegate.start_browser = Mock()
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "ip-guard.json"
            settings.write_text('["8.8.8.8"]')
            with patch.object(ip_guard, "SETTINGS", settings):
                self.delegate.toggleIPGuard_(sender)
                self.assertFalse(ip_guard.enabled())
                self.assertEqual(ip_guard.read_settings(), (False, {"8.8.8.8"}))
                sender.state.return_value = mac_app.NSControlStateValueOn
                self.delegate.toggleIPGuard_(sender)
                self.assertTrue(ip_guard.enabled())
                self.assertEqual(ip_guard.load_guard().allowed, {"8.8.8.8"})
                self.assertTrue(self.delegate.settings_pending)
                self.delegate.openBrowser_(None)
                session.send.assert_called_once_with("quit")
                self.delegate.session_event("closed", None)
                self.delegate.start_browser.assert_called_once_with()

    def test_claude_id_reset_defaults_to_skip_on_fixture_only(self):
        with tempfile.TemporaryDirectory() as work:
            fixture = Path(work)
            (fixture / ".claude.json").write_text('{"userID":"fixture"}')
            self.delegate.alert = Mock(return_value=mac_app.NSAlertFirstButtonReturn)
            with (
                patch.object(mac_app.Path, "home", return_value=fixture),
                patch.object(mac_app, "reset_local") as reset,
            ):
                self.delegate.offer_claude_reset()
                reset.assert_not_called()

    def test_profile_files_survive_closing_and_reopening_lock(self):
        with tempfile.TemporaryDirectory() as work:
            profile = Path(work) / "chrome"
            with lock_profile(profile):
                (profile / "fixture-session").write_text("cookie fixture")
                with self.assertRaises(OSError), lock_profile(profile):
                    self.fail("the same profile was acquired twice")
            with lock_profile(profile):
                self.assertTrue((profile / LOCK_NAME).is_file())
                self.assertEqual((profile / "fixture-session").read_text(), "cookie fixture")


if __name__ == "__main__":
    unittest.main()
