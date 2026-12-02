from ipaddress import ip_address
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from chrome_profile import PROFILE


SETTINGS = PROFILE.parent / "ip-guard.json"


def allowlist(values):
    if not isinstance(values, list) or not values:
        raise ValueError("Укажите хотя бы один публичный IP.")
    result = set()
    for text in values:
        if not isinstance(text, str) or "%" in text:
            raise ValueError("Укажите публичный IP без идентификатора интерфейса.")
        address = ip_address(text)
        if not address.is_global or address.is_multicast:
            raise ValueError("Для проверки подходят только публичные IP.")
        result.add(str(address))
    return frozenset(result)


def read_settings():
    try:
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if isinstance(settings, list):
            return True, allowlist(settings)
        if not isinstance(settings, dict) or type(settings.get("enabled")) is not bool:
            raise ValueError("Некорректное состояние проверки IP.")
        return settings["enabled"], allowlist(settings.get("addresses"))
    except FileNotFoundError as error:
        if not SETTINGS.is_symlink():
            return False, frozenset()
        raise OSError("Файл настроек IP недоступен.") from error
    except (OSError, ValueError) as error:
        raise OSError("Не удалось прочитать список разрешённых IP. Проверьте ai-guard ip-guard status.") from error


def enabled():
    try:
        active, _ = read_settings()
        return active
    except OSError:
        return True


def load_guard():
    active, allowed = read_settings()
    return IPGuard(allowed) if active else None


def save_settings(addresses, *, active=True):
    allowed = sorted(allowlist(addresses))
    SETTINGS.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=SETTINGS.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump({"enabled": active, "addresses": allowed}, stream)
        os.replace(temporary, SETTINGS)
    finally:
        temporary.unlink(missing_ok=True)


def set_enabled(active):
    old_active, allowed = read_settings()
    if allowed and active != old_active:
        save_settings(list(allowed), active=active)
    return bool(allowed)


def configure(action, addresses):
    if action == "off":
        set_enabled(False)
        print("Проверка IP отключена. Перезапустите AI Browser.")
    elif action == "set":
        save_settings(addresses)
        print("Список разрешённых IP сохранён. Перезапустите AI Browser.")
    else:
        guard = load_guard()
        if guard:
            print("Разрешённые IP: " + ", ".join(sorted(guard.allowed)))
        else:
            print("Проверка IP отключена.")
    return 0


class IPGuard:
    def __init__(self, allowed):
        self.allowed = allowed

    def require(self, address):
        if str(ip_address(address)) not in self.allowed:
            raise OSError(f"Публичный IP {address} не входит в список разрешённых. Проверьте подключение к VPN.")
