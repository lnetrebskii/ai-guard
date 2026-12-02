"""Reset the local Claude Code IDs and keep a private record of the attempt."""

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, mkdtemp


def utc_now():
    return datetime.now(timezone.utc)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_atomic(path, data, *, expected=None):
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not None and path.read_bytes() != expected:
            raise OSError("Конфиг изменился во время сброса. Закройте Claude Code и повторите.")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def reset(config, artifacts, *, keep_machine_id):
    started = utc_now()
    prefix = started.strftime("%Y%m%dT%H%M%SZ-")
    directory = Path(mkdtemp(prefix=prefix, dir=artifacts))
    report_path = directory / "report.json"
    report = {
        "started_at": started.isoformat(),
        "config": str(config),
        "keep_machine_id": keep_machine_id,
        "removed_fields": [],
    }

    try:
        target = config.resolve(strict=True)
        original = target.read_bytes()
        data = json.loads(original)
        if not isinstance(data, dict):
            raise ValueError("В корне конфига должен быть объект JSON.")

        candidates = ["userID"] if keep_machine_id else ["userID", "machineID"]
        fields = [field for field in candidates if field in data]
        if fields:
            backup = directory / "claude-config.backup.json"
            write_atomic(backup, original)
            report.update(status="pending", planned_fields=fields, backup=backup.name)
            write_atomic(report_path, json_bytes(report))
            for field in fields:
                del data[field]
            write_atomic(target, json_bytes(data), expected=original)
        report.update(status="reset" if fields else "no_changes", removed_fields=fields)
    except (json.JSONDecodeError, UnicodeError):
        report.update(status="failed", error="Не удалось прочитать конфиг как JSON.")
    except (OSError, ValueError) as error:
        report.update(status="failed", error=str(error))

    report["finished_at"] = utc_now().isoformat()
    try:
        write_atomic(report_path, json_bytes(report))
    except OSError as error:
        if report["status"] == "reset":
            print(f"ID сброшены, но не удалось завершить отчёт. Бэкап: {directory}", file=sys.stderr)
        raise OSError(f"Не удалось записать отчёт {report_path}: {error}") from error

    return report_path, report


def reset_local(*, keep_machine_id):
    home = Path.home()
    artifacts = home / ".ai-guard" / "device-id-resets"
    artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (artifacts / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return reset(home / ".claude.json", artifacts, keep_machine_id=keep_machine_id)


def run_reset(*, keep_machine_id):
    try:
        report_path, report = reset_local(keep_machine_id=keep_machine_id)
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(f"Ошибка сброса: {error}", file=sys.stderr)
        return 1

    print(f"Отчёт: {report_path}")
    if report["status"] == "failed":
        print(f"Ошибка сброса: {report['error']}", file=sys.stderr)
        return 1
    if report["removed_fields"]:
        print("Удалены поля: " + ", ".join(report["removed_fields"]))
        print(f"Бэкап: {report_path.with_name(report['backup'])}")
    else:
        print("Поля для сброса отсутствуют.")
    return 0
