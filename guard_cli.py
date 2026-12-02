import argparse
import fcntl
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from chrome_profile import PROFILE, LOCK_NAME, LOCALE, chrome_options, lock_profile
from ip_location import ip_location


def web_url(value):
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("укажите полный адрес http:// или https://")


def launch_chrome(playwright, profile, *, timezone, headless):
    return playwright.chromium.launch_persistent_context(
        profile, **chrome_options(timezone, headless=headless),
    )


def open_browser(url):
    from playwright.sync_api import Error, sync_playwright

    with lock_profile(PROFILE):
        address, timezone = ip_location()
        print(f"Внешний IP: {address}. Часовой пояс: {timezone}", flush=True)
        with sync_playwright() as playwright:
            context = launch_chrome(playwright, PROFILE, timezone=timezone, headless=False)
            with context.expect_event("close", timeout=0):
                if url:
                    page = context.pages[0] if context.pages else context.new_page()
                    try:
                        page.goto(url, wait_until="commit")
                    except Error:
                        print("Не удалось открыть страницу.", file=sys.stderr)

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


def doctor():
    from playwright.sync_api import Error, sync_playwright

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

    try:
        with TemporaryDirectory(prefix="ai-guard-doctor-") as profile, sync_playwright() as playwright:
            context = launch_chrome(playwright, profile, timezone=timezone, headless=True)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                language, browser_zone, expected_zone = page.evaluate(
                    """timezone => [
                        navigator.language,
                        Intl.DateTimeFormat().resolvedOptions().timeZone,
                        Intl.DateTimeFormat(undefined, {timeZone: timezone}).resolvedOptions().timeZone,
                    ]""",
                    timezone,
                )
            finally:
                context.close()
    except (Error, OSError) as error:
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
    return 0 if profile_ok and values_ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Открыть Chrome с одним постоянным профилем.")
    commands = parser.add_subparsers(dest="command", required=True)
    browser = commands.add_parser("browser", help="создать или открыть профиль")
    browser.add_argument("url", nargs="?", type=web_url, help="сайт для открытия")
    commands.add_parser("doctor", help="проверить Chrome, профиль, язык и часовой пояс")
    reset = commands.add_parser("reset-device-id", help="сбросить ID Claude Code и сохранить отчёт")
    reset.add_argument("--keep-machine-id", action="store_true", help="оставить machineID в конфиге")
    args = parser.parse_args(argv)

    if args.command == "reset-device-id":
        from device_id import run_reset

        return run_reset(keep_machine_id=args.keep_machine_id)

    from playwright.sync_api import Error

    try:
        if args.command == "doctor":
            return doctor()
        return open_browser(args.url)
    except KeyboardInterrupt:
        return 130
    except (Error, OSError) as error:
        print(f"Не удалось запустить Chrome. {str(error).splitlines()[0]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
