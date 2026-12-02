import os
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import browser_session


@unittest.skipUnless(os.getenv("AI_GUARD_RUN_CHROME_TESTS") == "1", "requires installed Chrome")
class ChromeIntegrationTests(unittest.TestCase):
    def test_real_chrome_tab_routing_and_cookie_persistence(self):
        requests = Queue()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == "/favicon.ico":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if url.path == "/first":
                    self.send_header("Set-Cookie", "ai_guard_fixture=stable; Path=/; Max-Age=600")
                self.end_headers()
                if url.path == "/first":
                    self.wfile.write(b"""<script>
                      fetch('/timezone?value=' + encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone))
                    </script>""")
                else:
                    requests.put((url, self.headers.get("Cookie")))

            def log_message(self, *_):
                pass

        def headless_options(timezone, **kwargs):
            kwargs["headless"] = True
            return options(timezone, **kwargs)

        @contextmanager
        def chrome_session():
            events = Queue()
            executable = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            session = browser_session.BrowserSession(executable, lambda kind, detail: events.put((kind, detail)))
            session.start()
            try:
                kind, detail = events.get(timeout=40)
                self.assertEqual(kind, "ready", detail)
                yield session
            finally:
                session.send("quit")
                kind, _ = events.get(timeout=30)
                self.assertEqual(kind, "closed")

        options = browser_session.chrome_options
        with TemporaryDirectory(prefix="ai-guard-chrome-test-") as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                with (
                    patch.object(browser_session, "PROFILE", Path(directory) / "chrome"),
                    patch.object(browser_session, "ip_location", return_value=("203.0.113.42", "America/New_York")),
                    patch.object(browser_session, "chrome_options", side_effect=headless_options),
                ):
                    with chrome_session() as active:
                        self.assertTrue(active.send("verify", f"{url}/first"))
                        observed, cookie = requests.get(timeout=25)
                        self.assertEqual(observed.path, "/timezone")
                        self.assertEqual(parse_qs(observed.query)["value"], ["America/New_York"])
                        self.assertIn("ai_guard_fixture=stable", cookie)
                        self.assertTrue(active.send("open", f"{url}/login"))
                        observed, cookie = requests.get(timeout=25)
                        self.assertEqual(observed.path, "/login")
                        self.assertIn("ai_guard_fixture=stable", cookie)
                    with chrome_session() as reopened:
                        self.assertTrue(reopened.send("open", f"{url}/reopened"))
                        observed, cookie = requests.get(timeout=25)
                        self.assertEqual(observed.path, "/reopened")
                        self.assertIn("ai_guard_fixture=stable", cookie)
            finally:
                server.shutdown()
