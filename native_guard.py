import json
from pathlib import Path
import select
import shutil
import struct
import sys
from tempfile import NamedTemporaryFile
from time import time

from chrome_profile import PROFILE
from ip_guard import load_guard
from ip_location import public_ip


HOST = "com.lnetrebskii.aiguard"
EXTENSION_ID = "dponigpagabmjnhbpegemjpohelkagad"
ORIGIN = f"chrome-extension://{EXTENSION_ID}/"
STATUS = PROFILE / ".ai-guard-extension.json"
BUNDLED_EXTENSION = Path(__file__).resolve().parent / "extension"
EXTENSION_DIRECTORY = PROFILE.parent / "extension"


def write_json(path, data):
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def register_host(executable):
    directory = PROFILE / "NativeMessagingHosts"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(directory / f"{HOST}.json", {
        "name": HOST,
        "description": "AI Browser IP protection",
        "path": str(executable),
        "type": "stdio",
        "allowed_origins": [ORIGIN],
    })


def register_app_host():
    launcher = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__).with_name("ai-guard")
    register_host(launcher.resolve())


def stage_extension():
    shutil.copytree(BUNDLED_EXTENSION, EXTENSION_DIRECTORY, dirs_exist_ok=True)
    return EXTENSION_DIRECTORY


def extension_installed():
    for name in ("Secure Preferences", "Preferences"):
        try:
            preferences = json.loads((PROFILE / "Default" / name).read_text(encoding="utf-8"))
            extension = preferences.get("extensions", {}).get("settings", {}).get(EXTENSION_ID)
            if extension and not extension.get("disable_reasons"):
                return True
        except (OSError, ValueError):
            continue
    return False


def extension_connected(*, active):
    try:
        status = json.loads(STATUS.read_text(encoding="utf-8"))
        return status["active"] is active and 0 <= time() - status["when"] < 8
    except (OSError, ValueError, TypeError, KeyError):
        return False


def receive(stream):
    size = stream.read(4)
    if len(size) != 4:
        return None
    length = struct.unpack("=I", size)[0]
    if not 0 < length <= 1024:
        return None
    return json.loads(stream.read(length))


def send(stream, message):
    data = json.dumps(message).encode("utf-8")
    stream.write(struct.pack("=I", len(data)) + data)
    stream.flush()


def guard_state(guard):
    try:
        if not guard:
            return False, True
        guard.require(public_ip())
        return True, True
    except OSError:
        return True, False


def main():
    input_stream, output_stream = sys.stdin.buffer, sys.stdout.buffer
    try:
        if receive(input_stream) != {"type": "connect"}:
            return 1
        guard = load_guard()
        while True:
            active, allowed = guard_state(guard)
            send(output_stream, {"allowed": allowed})
            if not select.select([input_stream], [], [], 3)[0]:
                return 1
            if receive(input_stream) != {"type": "applied"}:
                return 1
            write_json(STATUS, {"active": active, "allowed": allowed, "when": time()})
            if select.select([input_stream], [], [], 4)[0]:
                return 0
    except (OSError, ValueError):
        return 1
