from contextlib import contextmanager
import fcntl
from pathlib import Path


PROFILE = Path.home() / "Library" / "Application Support" / "ai-guard" / "chrome"
LOCK_NAME = ".ai-guard.lock"
LOCALE = "en-US"


@contextmanager
def lock_profile(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (path / LOCK_NAME).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise OSError("Chrome с этим профилем уже открыт.") from error
        yield


def chrome_options(timezone, *, headless, executable=None):
    return {
        "channel": "chrome",
        "executable_path": executable,
        "headless": headless,
        "chromium_sandbox": True,
        "locale": LOCALE,
        "timezone_id": timezone,
        "no_viewport": True,
        "args": ["--window-size=1512,982"],
    }
