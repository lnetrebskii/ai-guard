from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from guard_cli import browser_diagnostics
import native_guard


@unittest.skipUnless(os.getenv("AI_GUARD_RUN_CHROME_TESTS") == "1", "requires installed Chrome")
class ChromeIntegrationTests(unittest.TestCase):
    def test_direct_chrome_uses_ip_timezone(self):
        language, actual, expected = browser_diagnostics("America/New_York")
        self.assertEqual(language, "en-US")
        self.assertEqual(actual, expected)


@unittest.skipUnless(os.getenv("AI_GUARD_CHROME_FOR_TESTING"), "requires Chrome for Testing")
class ExtensionIntegrationTests(unittest.TestCase):
    def test_native_extension_blocks_and_restores_requests_after_ip_changes(self):
        requests = Queue()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/fixture"):
                    requests.put(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass

        with TemporaryDirectory(prefix="ai-guard-extension-") as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(directory)
            profile = root / "chrome"
            extension = root / "extension"
            shutil.copytree(native_guard.BUNDLED_EXTENSION, extension, ignore=shutil.ignore_patterns("_metadata"))
            status = profile / ".ai-guard-extension.json"
            address = root / "ip"
            address.write_text("1.1.1.1")
            launcher = root / "host"
            launcher.write_text(
                f"#!{sys.executable}\n"
                "from pathlib import Path\n"
                "import sys\n"
                f"sys.path.insert(0, {str(native_guard.BUNDLED_EXTENSION.parent)!r})\n"
                "import ip_guard, native_guard\n"
                "assert sys.argv[1] == native_guard.ORIGIN, sys.argv[1:]\n"
                f"ip_guard.SETTINGS = Path({str(root / 'ip-guard.json')!r})\n"
                "ip_guard.save_settings(['8.8.8.8'])\n"
                f"native_guard.STATUS = Path({str(status)!r})\n"
                f"native_guard.public_ip = lambda: Path({str(address)!r}).read_text()\n"
                "raise SystemExit(native_guard.main())\n",
            )
            launcher.chmod(0o700)
            with patch.object(native_guard, "PROFILE", profile):
                native_guard.register_host(launcher)
            page = root / "probe.html"
            url = f"http://127.0.0.1:{server.server_port}"
            page.write_text(
                "<script>let count=0;setInterval(() => {"
                f"window.open('{url}/fixture?'+count++, 'fixture');"
                "},750);</script>",
            )

            def wait_for_decision(allowed):
                deadline = monotonic() + 15
                while monotonic() < deadline:
                    try:
                        if json.loads(status.read_text())["allowed"] is allowed:
                            return
                    except FileNotFoundError:
                        pass
                    sleep(0.1)
                self.fail(f"Extension did not acknowledge allowed={allowed}")

            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            with (root / "chrome.log").open("w+") as log:
                process = subprocess.Popen(
                    [os.environ["AI_GUARD_CHROME_FOR_TESTING"], f"--user-data-dir={profile}",
                     "--headless", "--no-first-run", "--disable-popup-blocking", "--enable-logging=stderr",
                     f"--load-extension={extension}",
                     page.as_uri()],
                    stdout=log, stderr=log,
                )
                try:
                    wait_for_decision(False)
                    with self.assertRaises(Empty):
                        requests.get(timeout=0.75)
                    address.write_text("8.8.8.8")
                    wait_for_decision(True)
                    self.assertTrue(requests.get(timeout=5).startswith("/fixture"))
                    address.write_text("1.1.1.1")
                    wait_for_decision(False)
                    while not requests.empty():
                        requests.get_nowait()
                    with self.assertRaises(Empty):
                        requests.get(timeout=0.75)
                    with patch.object(native_guard, "PROFILE", profile):
                        self.assertTrue(native_guard.extension_installed())
                except (AssertionError, Empty):
                    log.seek(0)
                    print(log.read()[-2500:])
                    raise
                finally:
                    try:
                        process.terminate()
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    finally:
                        server.shutdown()
