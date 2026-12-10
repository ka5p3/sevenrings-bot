"""callback_data для inline-кнопок (лимит Telegram — 64 байта, поэтому ключи короткие)."""
from __future__ import annotations

from aiogram.filters.callback_data import CallbackData

NOOP = "noop"


class Card(CallbackData, prefix="v"):
    """Показать карточку: s — список (a / c<key> / q), i — позиция, k — ключ варианта."""

    s: str
    i: int
    k: str = ""


class CardQty(CallbackData, prefix="vq"):
    """Добавить/убавить товар прямо с карточки."""

    s: str
    i: int
    k: str
    d: int


class CardPhotos(CallbackData, prefix="vp"):
    s: str
    i: int
    k: str = ""


class Cat(CallbackData, prefix="c"):
    k: str


class CartOp(CallbackData, prefix="cr"):
    op: str  # show | inc | dec | del | clear | checkout | open
    k: str = ""


class Delivery(CallbackData, prefix="dl"):
    m: str  # delivery | pickup


class Pay(CallbackData, prefix="py"):
    m: str  # payme | click | cash | cashback | cb_on | cb_off


class Confirm(CallbackData, prefix="cf"):
    a: str  # ok | pay | cancel


class Orders(CallbackData, prefix="o"):
    a: str  # list | view | repeat
    id: int = 0
    p: int = 0


class Admin(CallbackData, prefix="ad"):
    id: int
    a: str  # код статуса или billz


class Menu(CallbackData, prefix="m"):
    a: str  # catalog | categories | cart | orders | support | contact


class Bcast(CallbackData, prefix="bc"):
    """Кнопки рассылки в группе менеджеров."""

    id: int
    a: str  # ask | go | back | test | cancel | stop
