import asyncio
import os
from pathlib import Path
import subprocess
import threading

from playwright.async_api import Error, async_playwright

from chrome_profile import PROFILE, chrome_options, lock_profile
from ip_location import ip_location


def chrome_pid(executable):
    # Find our Chrome under Playwright's driver, even if regular Chrome is also running.
    try:
        rows = subprocess.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,comm="], text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    processes = {}
    for row in rows.splitlines():
        columns = row.split(maxsplit=2)
        if len(columns) == 3:
            pid, parent, command = columns
            processes[int(pid)] = (int(parent), command)
    for pid, (parent, command) in processes.items():
        if Path(command).name != Path(executable).name:
            continue
        while parent in processes and parent > 1:
            if parent == os.getpid():
                return pid
            parent = processes[parent][0]
    return None


class BrowserSession:
    def __init__(self, executable, notify):
        self.executable = executable
        self.notify = notify
        self.loop = asyncio.new_event_loop()
        self.commands = asyncio.Queue()
        self.closing = threading.Event()

    def start(self):
        threading.Thread(target=self.run, name="AI Browser", daemon=True).start()

    def send(self, command, url=None):
        if self.closing.is_set():
            return False
        try:
            self.loop.call_soon_threadsafe(self.commands.put_nowait, (command, url))
            return True
        except RuntimeError:
            return False

    def run(self):
        try:
            with lock_profile(PROFILE):
                self.loop.run_until_complete(self.serve())
        except OSError as error:
            self.notify("error", str(error))
        except Error:
            self.notify("error", "Chrome не удалось запустить. Обновите Google Chrome и попробуйте снова.")
        finally:
            self.closing.set()
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            while not self.commands.empty():
                command, url = self.commands.get_nowait()
                if command == "open":
                    self.notify("fallback", url)
            self.loop.close()
            self.notify("closed", None)

    async def serve(self):
        address, timezone = ip_location()
        async with async_playwright() as playwright:
            context = await playwright.chromium.launch_persistent_context(
                PROFILE, **chrome_options(timezone, headless=False, executable=self.executable),
            )
            navigations = set()

            def stop(*_):
                self.closing.set()
                self.commands.put_nowait(("quit", None))

            def on_page_close(*_):
                if not context.pages:
                    stop()

            def watch(page):
                page.on("close", on_page_close)

            context.on("close", stop)
            context.on("page", watch)
            for page in context.pages:
                watch(page)
            self.notify("ready", (chrome_pid(self.executable), address, timezone))

            try:
                while True:
                    command, url = await self.commands.get()
                    if command == "quit":
                        self.closing.set()
                        break
                    if self.closing.is_set():
                        if command == "open":
                            self.notify("fallback", url)
                        continue
                    try:
                        if command in ("open", "verify"):
                            pages = context.pages
                            page = pages[0] if command == "verify" and len(pages) == 1 and pages[0].url == "about:blank" else await context.new_page()
                            task = asyncio.create_task(self.navigate(page, url))
                            navigations.add(task)
                            task.add_done_callback(navigations.discard)
                        else:
                            pages = context.pages
                            page = pages[-1] if pages else await context.new_page()
                        await page.bring_to_front()
                    except Error:
                        if self.closing.is_set() and command == "open":
                            self.notify("fallback", url)
                        elif not self.closing.is_set():
                            self.notify("navigation-error", None)
            finally:
                for task in navigations:
                    task.cancel()
                await asyncio.gather(*navigations, return_exceptions=True)
                await context.close()

    async def navigate(self, page, url):
        try:
            await page.goto(url, wait_until="commit", timeout=20_000)
        except Error:
            if not page.is_closed():
                self.notify("navigation-error", None)
