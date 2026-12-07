"""Спрашивает токен бота и ключ BILLZ и записывает их в .env (ввод не попадает в историю команд).

Запуск из папки бота:  python -m tools.set_secrets
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"

FIELDS = [
    ("BOT_TOKEN", "Токен бота от @BotFather", re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")),
    ("BILLZ_SECRET_TOKEN", "Секретный ключ BILLZ (Настройки → Компания → Ключи интеграции)", re.compile(r"^\S{16,}$")),
]


def ask(label: str, pattern: re.Pattern) -> str:
    while True:
        value = input(f"{label}: ").strip().strip('"').strip("'")
        if pattern.match(value):
            return value
        print("  Похоже, вставилось не целиком или с лишними символами. Попробуйте ещё раз.")


def apply_settings(path: pathlib.Path) -> int:
    """Переносит в .env открытые настройки из файла KEY=VALUE (например, deploy/settings.env)."""
    env = ENV.read_text() if ENV.exists() else (ROOT / ".env.example").read_text()
    applied = 0
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key in {name for name, _, _ in FIELDS}:
            continue  # секреты сюда не пишем
        if re.search(rf"^{key}=.*$", env, re.M):
            env = re.sub(rf"^{key}=.*$", lambda _m, line=f"{key}={value}": line, env, flags=re.M)
        else:
            env += f"\n{key}={value}\n"
        applied += 1
    ENV.write_text(env)
    ENV.chmod(0o600)
    print(f"✓ Настройки из {path.name} применены: {applied}")
    return 0


def main() -> int:
    if "--apply" in sys.argv:
        return apply_settings(pathlib.Path(sys.argv[sys.argv.index("--apply") + 1]))
    from_env = "--from-env" in sys.argv
    template = ENV.read_text() if ENV.exists() else (ROOT / ".env.example").read_text()
    for key, label, pattern in FIELDS:
        current = re.search(rf"^{key}=(.+)$", template, re.M)
        if from_env:
            value = os.environ.get(key, "").strip().strip('"').strip("'")
            if not pattern.match(value):
                print(f"⚠️ {key}: значение пустое или вставлено не целиком — проверьте секрет {key}.")
                return 2
        elif current and pattern.match(current.group(1).strip()):
            continue
        else:
            value = ask(label, pattern)
        if re.search(rf"^{key}=.*$", template, re.M):
            template = re.sub(rf"^{key}=.*$", f"{key}={value}", template, flags=re.M)
        else:
            template += f"\n{key}={value}\n"
    ENV.write_text(template)
    ENV.chmod(0o600)
    print(f"✓ Ключи сохранены в {ENV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
