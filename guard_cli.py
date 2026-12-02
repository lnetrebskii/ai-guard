import argparse
import asyncio
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from browser_session import BrowserSession
from chrome_profile import PROFILE, LOCK_NAME, LOCALE, chrome_command, chrome_environment, find_chrome_executable, lock_profile
from ip_guard import configure as configure_ip_guard, load_guard
from ip_location import ip_location


def web_url(value):
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("укажите полный адрес http:// или https://")


async def open_browser(url):
    def notify(kind, detail):
        if kind == "ready":
            _, address, timezone, guarded = detail
            protection = "включена" if guarded else "выключена"
            print(f"Внешний IP: {address}. Часовой пояс: {timezone}. Защита: {protection}.", flush=True)
        elif kind == "navigation-error":
            print("Не удалось открыть страницу.", file=sys.stderr)

    session = BrowserSession(str(find_chrome_executable()), notify, loop=asyncio.get_running_loop())
    if url:
        session.commands.put_nowait(("open", url))
    with lock_profile(PROFILE):
        await session.serve()
    return 0


def check_profile():
    parent = PROFILE
    while not parent.exists() and not parent.is_symlink():
        parent = parent.parent

    if not parent.is_dir():
        raise OSError(f"ожидалась папка: {parent}")
    if not os.access(parent, os.R_OK | os.W_OK | os.X_OK):
        raise OSError(f"нет полного доступа к папке: {parent}")

    lock_path = PROFILE / LOCK_NAME
    if lock_path.exists() or lock_path.is_symlink():
        with lock_path.open("r+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "профиль сейчас открыт"

    if (PROFILE / "Default" / "Preferences").is_file():
        return "профиль доступен"
    return "профиль будет создан при первом запуске"


def browser_diagnostics(timezone):
    with TemporaryDirectory(prefix="ai-guard-doctor-") as directory:
        root = Path(directory)
        probe = root / "probe.html"
        probe.write_text(
            '<!doctype html><pre id="result"></pre><script>'
            'document.getElementById("result").textContent = JSON.stringify(['
            'navigator.language, Intl.DateTimeFormat().resolvedOptions().timeZone, '
            'Intl.DateTimeFormat(undefined, {timeZone: ' + json.dumps(timezone) + '}).resolvedOptions().timeZone'
            ']);</script>',
            encoding="utf-8",
        )
        output = subprocess.run(
            [*chrome_command(find_chrome_executable(), root / "chrome"), "--headless", "--dump-dom", probe.as_uri()],
            capture_output=True, text=True, check=True, timeout=25, env=chrome_environment(timezone),
        ).stdout
        result = re.search(r'<pre id="result">(.*?)</pre>', output)
        if not result:
            raise OSError("Chrome не вернул данные диагностики.")
        return json.loads(result[1])


def doctor():
    profile_ok = True
    try:
        print(f"OK  Профиль: {check_profile()} ({PROFILE})", flush=True)
    except OSError as error:
        print(f"FAIL  Профиль: {error}", flush=True)
        profile_ok = False

    try:
        address, timezone = ip_location()
    except OSError as error:
        print(f"FAIL  Определение часового пояса по IP: {error}")
        return 1
    print(f"OK  Внешний IP: {address}. Часовой пояс по IP: {timezone}", flush=True)

    guard_ok = True
    try:
        guard = load_guard()
        if guard:
            guard.require(address)
            print("OK  Проверка IP: текущий адрес разрешён")
        else:
            print("OK  Проверка IP: отключена")
    except OSError as error:
        print(f"FAIL  Проверка IP: {error}")
        guard_ok = False

    try:
        language, browser_zone, expected_zone = browser_diagnostics(timezone)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"FAIL  Проверка Chrome: {str(error).splitlines()[0]}")
        return 1

    print("OK  Chrome запустился без окна")
    values_ok = True
    for label, actual, expected in (("Язык", language, LOCALE), ("Часовой пояс Chrome", browser_zone, expected_zone)):
        if actual == expected:
            print(f"OK  {label}: {actual}")
        else:
            print(f"FAIL  {label}: {actual}, ожидалось {expected}")
            values_ok = False
    return 0 if profile_ok and guard_ok and values_ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Открыть Chrome с одним постоянным профилем.")
    commands = parser.add_subparsers(dest="command", required=True)
    browser = commands.add_parser("browser", help="создать или открыть профиль")
    browser.add_argument("url", nargs="?", type=web_url, help="сайт для открытия")
    commands.add_parser("doctor", help="проверить Chrome, профиль, IP, язык и часовой пояс")
    guard = commands.add_parser("ip-guard", help="ограничить все сайты разрешёнными внешними IP")
    actions = guard.add_subparsers(dest="action", required=True)
    enable = actions.add_parser("set", help="сохранить разрешённые публичные IP")
    enable.add_argument("addresses", metavar="IP", nargs="+")
    actions.add_parser("status", help="показать список")
    actions.add_parser("off", help="отключить проверку")
    reset = commands.add_parser("reset-device-id", help="сбросить ID Claude Code и сохранить отчёт")
    reset.add_argument("--keep-machine-id", action="store_true", help="оставить machineID в конфиге")
    args = parser.parse_args(argv)

    if args.command == "ip-guard":
        try:
            return configure_ip_guard(args.action, getattr(args, "addresses", []))
        except (OSError, ValueError) as error:
            print(error, file=sys.stderr)
            return 1

    if args.command == "reset-device-id":
        from device_id import run_reset

        return run_reset(keep_machine_id=args.keep_machine_id)

    try:
        if args.command == "doctor":
            return doctor()
        return asyncio.run(open_browser(args.url))
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(f"Не удалось запустить Chrome. {str(error).splitlines()[0]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
