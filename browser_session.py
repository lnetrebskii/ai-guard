import asyncio
import threading

from chrome_profile import PROFILE, lock_profile, start_direct_chrome
from ip_guard import enabled as ip_guard_enabled, load_guard
from ip_location import ip_location
from native_guard import EXTENSION_DIRECTORY, STATUS, extension_connected, extension_installed, register_app_host, stage_extension


class BrowserSession:
    def __init__(self, executable, notify, *, loop=None):
        self.executable = executable
        self.notify = notify
        self.loop = loop or asyncio.new_event_loop()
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
        finally:
            self.closing.set()
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.run_until_complete(self.loop.shutdown_default_executor())
            while not self.commands.empty():
                command, url = self.commands.get_nowait()
                if command == "open" and not ip_guard_enabled():
                    self.notify("fallback", url)
            self.loop.close()
            self.notify("closed", None)

    async def serve(self):
        guard = load_guard()
        address, timezone = await asyncio.to_thread(ip_location)
        if guard:
            if not extension_installed():
                raise OSError("Установите расширение через меню AI Browser → «Установить расширение защиты…».")
            guard.require(address)
        register_app_host()
        if EXTENSION_DIRECTORY.is_dir():
            stage_extension()
        STATUS.unlink(missing_ok=True)
        await self.serve_direct(address, timezone, bool(guard))

    async def serve_direct(self, address, timezone, guarded):
        initial_url = None
        if not guarded and not self.commands.empty():
            action, url = self.commands.get_nowait()
            if action == "quit":
                return
            if action in ("open", "verify"):
                initial_url = url
        process = await start_direct_chrome(self.executable, PROFILE, timezone, initial_url)
        exited = asyncio.create_task(process.wait())
        command = asyncio.create_task(self.commands.get())
        url_launches = set()
        try:
            if guarded:
                for _ in range(40):
                    if extension_connected(active=True):
                        break
                    if exited.done() or self.closing.is_set():
                        raise OSError("Chrome закрылся до подключения расширения защиты.")
                    await asyncio.sleep(0.25)
                else:
                    raise OSError("Расширение не подключилось. Проверьте его в chrome://extensions.")
            self.notify("ready", (process.pid, address, timezone, guarded))
            while True:
                completed, _ = await asyncio.wait((exited, command), timeout=1 if guarded else None,
                                                  return_when=asyncio.FIRST_COMPLETED)
                if not completed and not extension_connected(active=True):
                    raise OSError("Связь с расширением защиты потеряна. Chrome остановлен.")
                if command.done():
                    action, url = command.result()
                    if action == "quit":
                        self.closing.set()
                        break
                    if action in ("open", "verify"):
                        if exited.done():
                            if action == "open":
                                self.notify("fallback", url)
                        else:
                            task = asyncio.create_task(self.open_direct_url(timezone, url))
                            url_launches.add(task)
                            task.add_done_callback(url_launches.discard)
                    command = asyncio.create_task(self.commands.get())
                if exited.done():
                    if exited.result() != 0:
                        raise OSError("Chrome завершился с ошибкой. Закройте экземпляр с этим профилем и попробуйте снова.")
                    break
        finally:
            self.closing.set()
            command.cancel()
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(asyncio.shield(exited), timeout=10)
            except asyncio.TimeoutError:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                await exited
            await asyncio.gather(command, *url_launches, return_exceptions=True)

    async def open_direct_url(self, timezone, url):
        try:
            process = await start_direct_chrome(self.executable, PROFILE, timezone, url)
            if await process.wait():
                self.notify("navigation-error", None)
        except OSError:
            self.notify("navigation-error", None)
