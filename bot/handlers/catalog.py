"""Каталог: карточки товаров, варианты, фото, категории."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InputMediaPhoto, Message

from .. import screens
from .. import texts as T
from ..callbacks import Card, CardPhotos, CardQty, Cat
from ..catalog import Catalog
from ..config import Settings
from ..db import Database

router = Router(name="catalog")
router.message.filter(F.chat.type == "private")
log = logging.getLogger(__name__)


@router.callback_query(Card.filter())
async def cb_card(cb: CallbackQuery, callback_data: Card, state: FSMContext, catalog: Catalog, db: Database,
                  settings: Settings) -> None:
    if not await screens.catalog_ready(cb, catalog):
        return
    await screens.open_card(cb, catalog=catalog, db=db, settings=settings, state=state,
                            scope=callback_data.s, index=callback_data.i, vkey=callback_data.k)
    await cb.answer()


@router.callback_query(CardQty.filter())
async def cb_card_qty(cb: CallbackQuery, callback_data: CardQty, state: FSMContext, catalog: Catalog,
                      db: Database, settings: Settings) -> None:
    if not await screens.catalog_ready(cb, catalog):
        return
    variant = catalog.variant_by_key.get(callback_data.k)
    if variant is None or variant.stock <= 0:
        await cb.answer("Этот товар уже закончился 😔", show_alert=True)
        return

    uid = cb.from_user.id
    current = db.cart_qty(uid, variant.id)
    if callback_data.d > 0 and current >= variant.stock:
        await cb.answer(f"В наличии только {T.qty(variant.stock)} шт", show_alert=True)
        return
    new_qty = db.cart_add(uid, variant.id, 1 if callback_data.d > 0 else -1, max_qty=variant.stock)

    await screens.open_card(cb, catalog=catalog, db=db, settings=settings, state=state,
                            scope=callback_data.s, index=callback_data.i, vkey=variant.key)
    if callback_data.d > 0 and current == 0:
        await cb.answer("Добавлено в корзину ✓")
    elif new_qty == 0:
        await cb.answer("Убрано из корзины")
    else:
        await cb.answer()


@router.callback_query(CardPhotos.filter())
async def cb_photos(cb: CallbackQuery, callback_data: CardPhotos, state: FSMContext, catalog: Catalog,
                    db: Database, settings: Settings) -> None:
    variant = catalog.variant_by_key.get(callback_data.k)
    group = catalog.group_of_variant.get(variant.id) if variant else None
    photos = (variant.photos if variant and len(variant.photos) > 1 else group.photos if group else [])[:10]
    if len(photos) < 2 or not isinstance(cb.message, Message):
        await cb.answer("Других фото нет")
        return
    await cb.answer()
    message = cb.message
    try:
        await message.answer_media_group([InputMediaPhoto(media=p) for p in photos])
    except TelegramBadRequest as err:
        log.warning("Не удалось отправить альбом: %s", err)
        await message.answer("Не получилось загрузить фото 😔")
        return
    # карточку переносим под альбом, чтобы листать дальше было удобно
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await screens.open_card(message, catalog=catalog, db=db, settings=settings, state=state,
                            scope=callback_data.s, index=callback_data.i, vkey=callback_data.k,
                            uid=cb.from_user.id)


@router.callback_query(Cat.filter())
async def cb_category(cb: CallbackQuery, callback_data: Cat, state: FSMContext, catalog: Catalog, db: Database,
                      settings: Settings) -> None:
    if not await screens.catalog_ready(cb, catalog):
        return
    await screens.open_categories(cb, catalog=catalog, db=db, settings=settings, state=state, key=callback_data.k)
    await cb.answer()
