import asyncio
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path


PROFILE = Path.home() / "Library" / "Application Support" / "ai-guard" / "chrome"
LOCK_NAME = ".ai-guard.lock"
LOCALE = "en-US"
CHROME_EXECUTABLE = Path("Google Chrome.app/Contents/MacOS/Google Chrome")


@contextmanager
def lock_profile(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (path / LOCK_NAME).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise OSError("Chrome с этим профилем уже открыт.") from error
        yield


def find_chrome_executable():
    for directory in (Path("/Applications"), Path.home() / "Applications"):
        executable = directory / CHROME_EXECUTABLE
        if executable.is_file():
            return executable
    raise OSError("Установите Google Chrome и попробуйте снова.")


def chrome_command(executable, profile):
    return [
        executable, f"--user-data-dir={profile}", f"--lang={LOCALE}", f"--accept-lang={LOCALE}",
        "--window-size=1512,982", "--no-first-run", "--no-default-browser-check",
    ]


def chrome_environment(timezone):
    return {**os.environ, "TZ": timezone}


async def start_direct_chrome(executable, profile, timezone, url=None):
    return await asyncio.create_subprocess_exec(
        *chrome_command(executable, profile), *([url] if url else []),
        env=chrome_environment(timezone),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
