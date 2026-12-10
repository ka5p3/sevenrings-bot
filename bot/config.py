"""Настройки бота. Всё читается из переменных окружения / файла .env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # python-dotenv необязателен, но удобен для локального запуска
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _list(name: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in os.getenv(name, "").split(",") if x.strip())


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "da", "да"}


def _int(name: str, default: int | None) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    # --- Telegram ---
    bot_token: str
    admin_chat_id: int | None          # куда падают новые заказы (группа или личка менеджера)
    admin_ids: frozenset[int]          # кто может менять статусы и делать /reload

    # --- BILLZ ---
    billz_secret: str
    billz_base_url: str
    shop_ids: tuple[str, ...]          # пусто = все магазины компании
    shop_names: tuple[str, ...]        # или по названиям магазинов в BILLZ (например, 7rings)
    catalog_ttl: int                   # как часто обновлять каталог, сек
    hide_out_of_stock: bool
    group_variations: bool

    # --- Проводка продаж в BILLZ (выключено по умолчанию) ---
    push_orders: bool
    billz_shop_id: str | None
    billz_cashbox_id: str | None
    billz_payment_types: dict[str, str]  # способ оплаты в боте -> company_payment_type_id
    cashback_max_percent: int          # какую долю заказа можно оплатить кэшбеком

    # --- Витрина ---
    shop_name: str
    shop_tagline: str
    support_username: str
    support_phone: str
    welcome_photo: str | None
    currency: str
    delivery_enabled: bool
    pickup_enabled: bool
    pickup_address: str
    loyalty_enabled: bool

    # --- Мини-приложение ---
    webapp_url: str | None             # https://… — если задан, бот работает как мини-приложение
    web_host: str
    web_port: int

    # --- Прочее ---
    db_path: Path

    # --- История покупок из BILLZ (отчёт «Покупки клиентов», копия в базе бота) ---
    purchases_enabled: bool = True
    purchases_days: int = 365          # за сколько дней показывать покупки
    purchases_sync_minutes: int = 10   # как часто подтягивать свежие покупки

    @property
    def support_url(self) -> str:
        return f"https://t.me/{self.support_username.lstrip('@')}"


def load_settings() -> Settings:
    token = _str("BOT_TOKEN")
    secret = _str("BILLZ_SECRET_TOKEN")
    missing = [n for n, v in (("BOT_TOKEN", token), ("BILLZ_SECRET_TOKEN", secret)) if not v]
    if missing:
        raise SystemExit(
            "Не заданы переменные окружения: " + ", ".join(missing) + ".\n"
            "Скопируйте .env.example в .env и заполните его."
        )

    shop_ids = _list("BILLZ_SHOP_IDS")
    return Settings(
        bot_token=token,
        admin_chat_id=_int("ADMIN_CHAT_ID", None),
        admin_ids=frozenset(int(x) for x in _list("ADMIN_IDS")),
        billz_secret=secret,
        billz_base_url=_str("BILLZ_BASE_URL", "https://api-admin.billz.ai"),
        shop_ids=shop_ids,
        shop_names=tuple(n.casefold() for n in _list("BILLZ_SHOP_NAMES")),
        catalog_ttl=_int("CATALOG_TTL", 300) or 300,
        hide_out_of_stock=_bool("HIDE_OUT_OF_STOCK", True),
        group_variations=_bool("GROUP_VARIATIONS", True),
        push_orders=_bool("BILLZ_PUSH_ORDERS", False),
        billz_shop_id=_str("BILLZ_ORDER_SHOP_ID") or (shop_ids[0] if shop_ids else None),
        billz_cashbox_id=_str("BILLZ_CASHBOX_ID") or None,
        billz_payment_types={
            k: v
            for k, v in {
                "cash": _str("BILLZ_PAYMENT_TYPE_CASH"),
                "payme": _str("BILLZ_PAYMENT_TYPE_PAYME"),
                "click": _str("BILLZ_PAYMENT_TYPE_CLICK"),
            }.items()
            if v
        },
        cashback_max_percent=_int("CASHBACK_MAX_PERCENT", 100) or 0,
        shop_name=_str("SHOP_NAME", "Seven Rings"),
        shop_tagline=_str("SHOP_TAGLINE", "Официальный магазин · Ташкент"),
        support_username=_str("SUPPORT_USERNAME", "@sevenringstashkent"),
        support_phone=_str("SUPPORT_PHONE", "+998 97 775 97 00"),
        welcome_photo=_str("WELCOME_PHOTO") or None,
        currency=_str("CURRENCY", "сум"),
        delivery_enabled=_bool("DELIVERY_ENABLED", True),
        pickup_enabled=_bool("PICKUP_ENABLED", True),
        pickup_address=_str("PICKUP_ADDRESS", ""),
        loyalty_enabled=_bool("LOYALTY_ENABLED", True),
        webapp_url=_str("WEBAPP_URL").rstrip("/") or None,
        web_host=_str("WEB_HOST", "127.0.0.1"),
        web_port=_int("WEB_PORT", 8080) or 8080,
        db_path=Path(_str("DB_PATH", "data/shop.db")),
        purchases_enabled=_bool("PURCHASES_ENABLED", True),
        purchases_days=max(7, _int("PURCHASES_DAYS", 365) or 365),
        purchases_sync_minutes=max(2, _int("PURCHASES_SYNC_MINUTES", 10) or 10),
    )
