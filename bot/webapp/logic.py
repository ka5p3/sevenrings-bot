"""Логика API мини-приложения. Без aiohttp — чтобы легко тестировать."""
from __future__ import annotations

import logging
import time
from typing import Any

from .. import keyboards as K
from .. import texts as T
from ..billz import BillzClient
from ..catalog import Catalog, Group, short_key
from ..config import Settings
from ..db import Database
from ..payments import PROVIDER_NAMES, create_payment_link
from ..purchases import purchases_view
from ..screens import cashback_for
from ..services import CashbackCache, can_use_cashback, max_cashback, normalize_phone, pretty_phone
from .subcats import split_by_type

log = logging.getLogger(__name__)

MAX_LINES = 50


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}

    def payload(self) -> dict:
        return {"error": self.code, "message": self.message, **self.extra}


# ---------------------------------------------------------------- каталог
def _variant_title(group: Group) -> str:
    if not group.has_choice:
        return ""
    names: list[str] = []
    for v in group.variants:
        for n, _ in v.attrs:
            if n not in names:
                names.append(n)
    differing = [n for n in names if len({dict(v.attrs).get(n) for v in group.variants}) > 1]
    return " · ".join(differing) or "Вариант"


def _qty(value: float) -> float | int:
    return int(value) if float(value).is_integer() else value


def catalog_payload(catalog: Catalog, settings: Settings) -> dict:
    cats_of_group: dict[str, list[str]] = {}
    for cat in catalog.categories.values():
        for gkey in cat.groups:
            cats_of_group.setdefault(gkey, []).append(cat.key)

    ordered: list[dict] = []

    def walk(cat_id: str, parent_key: str | None) -> None:
        cat = catalog.categories[cat_id]
        ordered.append({"k": cat.key, "n": cat.name, "p": parent_key, "c": len(cat.groups)})
        for child in cat.children:
            walk(child, cat.key)
        if not cat.children:
            # своих подкатегорий в BILLZ нет — делим по типу товара из названия
            names = {k: catalog.group_by_key[k].name for k in cat.groups if k in catalog.group_by_key}
            for name, keys in (split_by_type(names) or {}).items():
                sub_key = short_key(f"{cat.key}:{name}", 8)
                ordered.append({"k": sub_key, "n": name, "p": cat.key, "c": len(keys), "auto": True})
                for gkey in keys:
                    cats_of_group.setdefault(gkey, []).append(sub_key)

    for root in catalog.roots:
        walk(root, None)

    products = []
    for g in catalog.groups:
        products.append({
            "k": g.key,
            "n": g.name,
            "d": T.cut(g.description, 1500) if g.description else "",
            "i": g.photos[:8],
            "c": cats_of_group.get(g.key, []),
            "vn": _variant_title(g),
            "t": catalog.added_at(g),  # когда появился в магазине — для сортировки «новые/старые»
            "v": [
                {
                    "k": v.key,
                    "l": v.label,
                    "p": v.price,
                    "o": v.old_price,
                    "s": _qty(v.stock),
                    "a": v.sku,
                    "i": v.photos[:8] if v.photos and v.photos != g.photos else None,
                    "t": [[n, val] for n, val in v.attrs],
                }
                for v in g.variants
            ],
        })
    return {
        "shop": settings.shop_name,
        "tagline": settings.shop_tagline,
        "currency": settings.currency,
        "delivery": settings.delivery_enabled,
        "pickup": settings.pickup_enabled,
        "pickup_address": settings.pickup_address,
        "cb_pct": settings.cashback_max_percent,
        "support": {"username": settings.support_username, "url": settings.support_url,
                    "phone": settings.support_phone},
        "categories": ordered,
        "products": products,
        "updated": int(time.time()),
    }


# ---------------------------------------------------------------- профиль
def _order_view(order: dict) -> dict:
    icon, label = T.STATUS.get(order["status"], ("•", order["status"]))
    return {
        "id": order["id"],
        "status": order["status"],
        "status_label": label,
        "status_icon": icon,
        "total": order["total"],
        "subtotal": order["subtotal"],
        "cashback": order["cashback"],
        "payment": order["payment"],
        "delivery": order["delivery"],
        "address": "по геолокации" if (order.get("address") or "").startswith("geo:") else order.get("address") or "",
        "created": order["created_at"],
        "items": [{"n": it["name"], "l": it.get("label", ""), "q": _qty(it["qty"]), "p": it["price"]}
                  for it in order["items"]],
    }


async def me_payload(uid: int, tg_user: dict, *, db: Database, billz: BillzClient,
                     cashback_cache: CashbackCache, settings: Settings | None = None) -> dict:
    db.touch_user(uid, _full_name(tg_user), tg_user.get("username"))
    user = db.get_user(uid) or {}
    phone = user.get("phone") or ""
    verified = bool(user.get("phone_verified"))
    registered, balance, unavailable = bool(user.get("billz_client_id")), None, False
    client_id = None
    if verified:
        client_id, balance = await cashback_for(phone, billz, cashback_cache, client_id=user.get("billz_client_id"))
        if client_id and not user.get("billz_client_id"):
            db.update_user(uid, billz_client_id=client_id)  # клиент уже был в BILLZ — привязываем
        registered = registered or bool(client_id)
        # BILLZ не ответил: не предлагаем вступить — иначе у клиента появится вторая карта с нулём
        unavailable = not registered and balance is None
    # История покупок — как и кэшбек, только по номеру, которым клиент поделился сам
    purchases = purchases_view(
        db, enabled=settings.purchases_enabled if settings else True, verified=verified, phone=phone,
        client_ids=[user.get("billz_client_id"), client_id],
    )
    return {
        "user": {
            "name": user.get("name") or _full_name(tg_user),
            "first_name": tg_user.get("first_name", ""),
            "last_name": tg_user.get("last_name", ""),
            "phone": pretty_phone(phone) if phone else "",
            "phone_verified": verified,
        },
        "cashback": {"registered": registered, "balance": balance, "unavailable": unavailable},
        "orders": [_order_view(o) for o in db.user_orders(uid, 20)],
        "purchases": purchases,
    }


def _full_name(tg_user: dict) -> str:
    return " ".join(filter(None, [tg_user.get("first_name"), tg_user.get("last_name")])) or "Клиент"


# ---------------------------------------------------------------- заказ
async def place_order(uid: int, tg_user: dict, data: dict, *, db: Database, catalog: Catalog, billz: BillzClient,
                      cashback_cache: CashbackCache, settings: Settings, bot: Any) -> dict:
    from ..handlers.admin import post_order  # отложенный импорт: модуль хендлеров тянет aiogram

    raw_items = data.get("items") or []
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > MAX_LINES:
        raise ApiError(400, "empty_cart", "Корзина пуста")

    await catalog.ensure_fresh()
    items, problems, merged = [], [], {}
    for it in raw_items:
        key, qty = str((it or {}).get("v", "")), (it or {}).get("q", 0)
        try:
            qty = float(qty)
        except (TypeError, ValueError):
            qty = 0
        if qty > 0:
            merged[key] = merged.get(key, 0) + qty
    for key, qty in merged.items():
        variant = catalog.variant_by_key.get(key)
        group = catalog.group_of_variant.get(variant.id) if variant else None
        if not variant or not group or variant.stock <= 0:
            problems.append({"v": key, "stock": 0})
            continue
        if qty > variant.stock:
            problems.append({"v": key, "stock": _qty(variant.stock)})
            continue
        items.append({"id": variant.id, "name": group.name, "label": variant.label, "sku": variant.sku,
                      "price": variant.price, "qty": qty})
    if problems or not items:
        raise ApiError(409, "items_changed", "Пока вы выбирали, наличие изменилось. Проверьте корзину.",
                       {"items": problems})

    phone = normalize_phone(str(data.get("phone") or ""))
    if not phone:
        raise ApiError(400, "bad_phone", "Укажите номер телефона в формате +998 90 123 45 67")
    name = " ".join(str(data.get("name") or "").split())[:60] or _full_name(tg_user)

    delivery = "pickup" if (settings.pickup_enabled and data.get("delivery") == "pickup") else "delivery"
    if not settings.delivery_enabled:
        delivery = "pickup"
    address = " ".join(str(data.get("address") or "").split())[:300]
    if delivery == "delivery" and len(address) < 5:
        raise ApiError(400, "bad_address", "Напишите адрес доставки: район, улица, дом, ориентир")
    comment = " ".join(str(data.get("comment") or "").split())[:300]

    subtotal = int(round(sum(i["price"] * i["qty"] for i in items)))
    db.touch_user(uid, _full_name(tg_user), tg_user.get("username"))
    user = db.get_user(uid) or {}

    cashback, client_id = 0, user.get("billz_client_id")
    if data.get("use_cashback"):
        if not can_use_cashback(user, phone):
            raise ApiError(400, "cashback_unavailable", "Кэшбек списывается только по вашему подтверждённому номеру")
        client_id, balance = await cashback_for(phone, billz, cashback_cache, client_id=client_id)
        if balance is None:
            raise ApiError(503, "cashback_unavailable", "Не удалось проверить кэшбек. Попробуйте ещё раз или без кэшбека")
        cashback = max_cashback(balance, subtotal, settings.cashback_max_percent)

    payment = str(data.get("payment") or "")
    if cashback >= subtotal > 0:
        payment = "cashback"
    elif payment not in ("payme", "click", "cash"):
        # кэшбек покрывает не всё (или баланс изменился) — остаток нужно оплатить Payme, Click или наличными
        message = (f"Кэшбеком спишем {T.money(cashback, settings.currency)}. Выберите, как оплатить остаток "
                   f"{T.money(subtotal - cashback, settings.currency)}" if cashback else "Выберите способ оплаты")
        raise ApiError(400, "bad_payment", message, {"cashback": cashback})

    if not user.get("phone"):
        db.update_user(uid, phone=phone, phone_verified=0)
    db.update_user(uid, name=name)

    order_id = db.create_order(
        tg_id=uid, name=name, phone=pretty_phone(phone), delivery=delivery,
        address=address if delivery == "delivery" else "", payment=payment, items=items,
        subtotal=subtotal, cashback=cashback, total=subtotal - cashback, comment=comment,
        billz_client_id=client_id if cashback else (client_id or None),
    )
    order = db.get_order(order_id) or {}
    link = None
    if payment in PROVIDER_NAMES:
        try:
            link = await create_payment_link(order, settings)
        except Exception:
            log.exception("Не удалось создать ссылку на оплату")

    await post_order(bot, order, db, settings)
    try:
        await bot.send_message(uid, T.order_placed(order_id, payment, bool(link)),
                               reply_markup=K.order_placed(link, PROVIDER_NAMES.get(payment, "")))
    except Exception:
        log.info("Не удалось отправить подтверждение заказа №%s клиенту в чат", order_id)

    return {"order_id": order_id, "subtotal": subtotal, "cashback": cashback, "total": subtotal - cashback,
            "payment": payment, "payment_url": link}


# ---------------------------------------------------------------- программа лояльности
async def register_loyalty(uid: int, tg_user: dict, data: dict, *, db: Database, billz: BillzClient,
                           cashback_cache: CashbackCache, settings: Settings | None = None) -> dict:
    user = db.get_user(uid) or {}
    phone = user.get("phone")
    if not (phone and user.get("phone_verified")):
        raise ApiError(400, "need_phone", "Сначала поделитесь номером телефона")
    first = " ".join(str(data.get("first_name") or "").split())[:40]
    last = " ".join(str(data.get("last_name") or "").split())[:40]
    if len(first) < 2:
        raise ApiError(400, "bad_name", "Напишите имя")
    if not user.get("billz_client_id"):
        try:
            existing = await billz.find_client_by_phone(phone)
            client_id = existing["id"] if existing and existing.get("id") else await billz.create_client(first, last, phone)
        except Exception:
            log.exception("BILLZ: регистрация клиента из мини-приложения не удалась")
            raise ApiError(503, "billz_unavailable", "Программа лояльности сейчас недоступна. Попробуйте позже") from None
        db.update_user(uid, billz_client_id=client_id, name=" ".join(filter(None, [first, last])))
        cashback_cache.put(phone, client_id, 0)
    return await me_payload(uid, tg_user, db=db, billz=billz, cashback_cache=cashback_cache, settings=settings)
