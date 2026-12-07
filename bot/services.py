"""Бизнес-логика без Telegram: строки корзины, черновик заказа, кэшбек."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .catalog import Catalog, Group, Variant
from .db import Database


@dataclass
class CartLine:
    product_id: str
    qty: float
    variant: Variant | None
    group: Group | None
    capped: bool = False

    @property
    def available(self) -> bool:
        return self.variant is not None and self.variant.stock > 0 and self.qty > 0

    @property
    def title(self) -> str:
        if self.group and self.variant:
            return self.group.name + (f" · {self.variant.label}" if self.variant.label else "")
        return "Товар больше недоступен"

    @property
    def price(self) -> int:
        return self.variant.price if self.variant else 0

    @property
    def sum(self) -> int:
        return int(round(self.price * self.qty)) if self.available else 0

    @property
    def key(self) -> str:
        return self.product_id[:12]


def cart_lines(db: Database, catalog: Catalog, tg_id: int, fix: bool = True) -> list[CartLine]:
    """Собирает корзину с актуальными ценами и остатками. fix=True — подрезает количество под остаток."""
    out: list[CartLine] = []
    for pid, q in db.cart_items(tg_id):
        variant = catalog.variant_by_id.get(pid)
        group = catalog.group_of_variant.get(pid)
        line = CartLine(pid, q, variant, group)
        if variant and variant.stock > 0 and q > variant.stock:
            line.qty = variant.stock
            line.capped = True
            if fix:
                db.cart_set(tg_id, pid, variant.stock)
        out.append(line)
    return out


def cart_total(lines: list[CartLine]) -> int:
    return sum(line.sum for line in lines)


def order_items(lines: list[CartLine]) -> list[dict]:
    return [
        {
            "id": line.product_id,
            "name": line.group.name if line.group else line.title,
            "label": line.variant.label if line.variant else "",
            "sku": line.variant.sku if line.variant else "",
            "price": line.price,
            "qty": line.qty,
        }
        for line in lines
        if line.available
    ]


def max_cashback(balance: int, subtotal: int, max_percent: int = 100) -> int:
    limit = subtotal * max(0, min(max_percent, 100)) // 100
    return max(0, min(balance, limit))


_PHONE_RE = re.compile(r"\D")


def normalize_phone(raw: str) -> str | None:
    """Приводит номер к +998XXXXXXXXX. Принимает 9 цифр, 998…, +998…, 8-…"""
    digits = _PHONE_RE.sub("", raw or "")
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if 10 <= len(digits) <= 15 and raw.strip().startswith("+"):
        return "+" + digits  # иностранный номер
    return None


def pretty_phone(phone: str) -> str:
    d = _PHONE_RE.sub("", phone)
    if len(d) == 12 and d.startswith("998"):
        return f"+998 {d[3:5]} {d[5:8]} {d[8:10]} {d[10:12]}"
    return phone


def same_phone(a: str | None, b: str | None) -> bool:
    da, db_ = _PHONE_RE.sub("", a or ""), _PHONE_RE.sub("", b or "")
    return bool(da) and da[-9:] == db_[-9:]


def remember_phone(db: Database, tg_id: int, phone: str, verified: bool) -> None:
    """Подтверждённый номер (клиент сам поделился контактом) не перезаписываем введённым вручную."""
    user = db.get_user(tg_id) or {}
    if verified:
        db.update_user(tg_id, phone=phone, phone_verified=1)
    elif not user.get("phone_verified"):
        db.update_user(tg_id, phone=phone, phone_verified=0)


def can_use_cashback(user: dict | None, phone: str | None) -> bool:
    """Кэшбек показываем и списываем только по номеру, которым клиент поделился сам."""
    return bool(user and user.get("phone_verified") and same_phone(user.get("phone"), phone))


class CashbackCache:
    """Не дёргаем BILLZ на каждый клик: баланс кэшируется на несколько минут."""

    def __init__(self, ttl: int = 180) -> None:
        self.ttl = ttl
        self._data: dict[str, tuple[float, str | None, int]] = {}

    def get(self, phone: str) -> tuple[str | None, int] | None:
        item = self._data.get(phone)
        if item and time.monotonic() - item[0] < self.ttl:
            return item[1], item[2]
        return None

    def put(self, phone: str, client_id: str | None, balance: int) -> None:
        self._data[phone] = (time.monotonic(), client_id, balance)
