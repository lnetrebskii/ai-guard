import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from Foundation import NSURL

import mac_app
from chrome_profile import LOCK_NAME, lock_profile


class BrowserAppTests(unittest.TestCase):
    def setUp(self):
        self.delegate = mac_app.BrowserApp.alloc().init()
        self.delegate.app = Mock()
        self.delegate.workspace = Mock()
        self.delegate.preferences = Mock()
        self.delegate.session = None
        self.delegate.chrome_pid = None
        self.delegate.starting = False
        self.delegate.quitting = False
        self.delegate.waiting_urls = []
        self.chrome = NSURL.fileURLWithPath_("/Applications/Google Chrome.app")
        self.login = NSURL.URLWithString_("https://example.test/login?code=fixture")

    def test_appkit_exposes_url_and_reopen_events(self):
        for selector in (
            "application:openURLs:",
            "applicationOpenUntitledFile:",
            "applicationShouldHandleReopen:hasVisibleWindows:",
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

    def test_first_launch_opens_verification_and_next_launch_reuses_session(self):
        self.delegate.preferences.boolForKey_.return_value = False
        self.delegate.require_chrome = Mock(return_value=self.chrome)
        self.delegate.offer_claude_reset = Mock()
        bundle = Mock()
        bundle.executablePath.return_value = "/fixture/Google Chrome"
        with (
            patch.object(mac_app, "NSBundle") as nsbundle,
            patch.object(mac_app, "BrowserSession") as sessions,
        ):
            nsbundle.bundleWithURL_.return_value = bundle
            self.delegate.applicationOpenUntitledFile_(None)
            session = sessions.return_value
            session.send.assert_called_once_with("verify", mac_app.CHECK)
            session.start.assert_called_once_with()
            self.delegate.applicationShouldHandleReopen_hasVisibleWindows_(None, False)
            session.send.assert_called_with("focus")
            sessions.assert_called_once()

    def test_claude_id_reset_defaults_to_skip_on_fixture_only(self):
        self.delegate.preferences.boolForKey_.return_value = False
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
                self.delegate.preferences.setBool_forKey_.assert_called_once_with(True, "OfferedClaudeReset")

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
