"""Корзина: +/−, удалить, очистить, открыть товар, перейти к оформлению."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from .. import screens
from .. import texts as T
from ..callbacks import CartOp
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from ..services import cart_lines
from . import checkout

router = Router(name="cart")
router.message.filter(F.chat.type == "private")


@router.callback_query(CartOp.filter())
async def cb_cart(cb: CallbackQuery, callback_data: CartOp, state: FSMContext, catalog: Catalog, db: Database,
                  settings: Settings) -> None:
    if not await screens.catalog_ready(cb, catalog):
        return
    uid = cb.from_user.id
    op, key = callback_data.op, callback_data.k

    if op == "checkout":
        await checkout.start(cb, state=state, catalog=catalog, db=db, settings=settings)
        return

    if op == "clear":
        db.cart_clear(uid)
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings)
        await cb.answer("Корзина очищена")
        return

    line = next((ln for ln in cart_lines(db, catalog, uid) if ln.key == key), None) if key else None
    if key and line is None:
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings)
        await cb.answer()
        return

    if op == "inc" and line:
        if line.variant and line.qty < line.variant.stock:
            db.cart_add(uid, line.product_id, 1, max_qty=line.variant.stock)
        else:
            stock = T.qty(line.variant.stock) if line.variant else "0"
            await cb.answer(f"В наличии только {stock} шт", show_alert=True)
            return
    elif op == "dec" and line:
        db.cart_add(uid, line.product_id, -1)
    elif op == "del" and line:
        db.cart_set(uid, line.product_id, 0)
    elif op == "open" and line and line.group and line.variant:
        index = next((i for i, g in enumerate(catalog.groups) if g.key == line.group.key), 0)
        await screens.open_card(cb, catalog=catalog, db=db, settings=settings, state=state,
                                scope="a", index=index, vkey=line.variant.key)
        await cb.answer()
        return

    await screens.open_cart(cb, catalog=catalog, db=db, settings=settings)
    await cb.answer()
