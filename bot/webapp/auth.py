"""Проверка подписи initData мини-приложения Telegram.

Алгоритм из документации Telegram: секрет = HMAC-SHA256(key="WebAppData", msg=токен бота),
подпись = HMAC-SHA256(key=секрет, msg=строки «ключ=значение» по алфавиту через \\n, без hash).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def validate_init_data(init_data: str, bot_token: str, max_age: int = 86400,
                       now: float | None = None) -> dict | None:
    """Возвращает пользователя Telegram (dict) или None, если подпись неверна или устарела."""
    if not init_data:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received = pairs.pop("hash", "")
    if not received:
        return None
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    if max_age and (now or time.time()) - auth_date > max_age:
        return None
    try:
        user = json.loads(pairs.get("user") or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        return None
    return user


def sign_init_data(fields: dict[str, str], bot_token: str) -> str:
    """Для тестов: собрать подписанную строку initData."""
    from urllib.parse import urlencode

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    signature = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})
