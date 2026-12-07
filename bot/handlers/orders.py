"""Мои заказы: список, детали, повтор заказа."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery

from .. import keyboards as K
from .. import screens
from .. import texts as T
from ..billz import BillzClient
from ..callbacks import Orders
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from ..services import CashbackCache
from ..ui import show

router = Router(name="orders")
router.message.filter(F.chat.type == "private")


@router.callback_query(Orders.filter())
async def cb_orders(cb: CallbackQuery, callback_data: Orders, db: Database, settings: Settings, catalog: Catalog,
                    billz: BillzClient, cashback_cache: CashbackCache) -> None:
    uid = cb.from_user.id

    if callback_data.a == "list":
        await screens.open_orders(cb, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache,
                                  page=callback_data.p)
        await cb.answer()
        return

    order = db.get_order(callback_data.id)
    if not order or order["tg_id"] != uid:
        await cb.answer("Заказ не найден", show_alert=True)
        return

    if callback_data.a == "view":
        await show(cb, T.order_details(order, settings.currency, settings.pickup_address),
                   K.order_details(order["id"], callback_data.p))
        await cb.answer()
        return

    if callback_data.a == "repeat":
        if not await screens.catalog_ready(cb, catalog):
            return
        added = 0
        for item in order["items"]:
            variant = catalog.variant_by_id.get(item["id"])
            if not variant or variant.stock <= 0:
                continue
            want = max(db.cart_qty(uid, variant.id), min(float(item["qty"]), variant.stock))
            db.cart_set(uid, variant.id, want)
            added += 1
        total = len(order["items"])
        if not added:
            await cb.answer("Этих товаров сейчас нет в наличии 😔", show_alert=True)
            return
        note = "Все товары добавлены в корзину ✓" if added == total else f"Добавлено {added} из {total} — остальных нет в наличии"
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings, prefix=f"<i>{note}</i>")
        await cb.answer()
        return

    await cb.answer()
