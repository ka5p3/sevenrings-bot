"""Экраны, которые открываются из разных мест (меню, кнопки, команды)."""
from __future__ import annotations

import logging
import math

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from . import keyboards as K
from . import texts as T
from .billz import BillzClient
from .catalog import ROOT, Catalog
from .config import Settings
from .db import Database
from .services import CashbackCache, cart_lines
from .ui import show

log = logging.getLogger(__name__)

ORDERS_PER_PAGE = 5


async def catalog_ready(target: Message | CallbackQuery, catalog: Catalog) -> bool:
    try:
        await catalog.ensure_fresh()
        return True
    except Exception:
        log.exception("Каталог BILLZ недоступен")
        if isinstance(target, CallbackQuery):
            await target.answer(T.CATALOG_UNAVAILABLE, show_alert=True)
        else:
            await target.answer(T.CATALOG_UNAVAILABLE)
        return False


# ---------------------------------------------------------------- карточка
async def open_card(
    target: Message | CallbackQuery,
    *,
    catalog: Catalog,
    db: Database,
    settings: Settings,
    state: FSMContext,
    scope: str,
    index: int = 0,
    vkey: str = "",
    uid: int | None = None,
) -> None:
    uid = uid or target.from_user.id
    data = await state.get_data()
    groups = catalog.scope_groups(scope, data.get("search"))
    if not groups:
        text = T.CATALOG_EMPTY if scope == "a" else "Список устарел — откройте каталог заново 🙌"
        await show(target, text, K.to_catalog())
        return

    # если по индексу уже другой товар (каталог обновился) — ищем нужный по ключу варианта
    if vkey and vkey in catalog.variant_by_key:
        wanted = catalog.group_of_variant[catalog.variant_by_key[vkey].id]
        for pos, g in enumerate(groups):
            if g.key == wanted.key:
                index = pos
                break
    index %= len(groups)
    group = groups[index]
    variant = group.variant(vkey)
    if not vkey and group.has_choice:  # по умолчанию — вариант, который уже в корзине
        for v in group.variants:
            if db.cart_qty(uid, v.id):
                variant = v
                break

    hint, back = "", None
    if scope.startswith("c"):
        cat = catalog.category_by_key.get(scope[1:])
        if cat:
            hint = cat.name
            back = cat.key if cat.children else catalog.parent_key(cat.key)
    elif scope == "q":
        hint = f"Поиск: «{T.cut(data.get('search_q', ''), 30)}»"

    in_cart = db.cart_qty(uid, variant.id)
    text = T.product_card(group, variant, settings.currency, in_cart, hint)
    kb = K.card(scope, index, len(groups), group, variant, in_cart, db.cart_count(uid), back, settings.currency)
    photos = variant.photos or group.photos
    await show(target, text, kb, photos[0] if photos else None)


# ---------------------------------------------------------------- категории
async def open_categories(
    target: Message | CallbackQuery,
    *,
    catalog: Catalog,
    db: Database,
    settings: Settings,
    state: FSMContext,
    key: str = ROOT,
) -> None:
    if key != ROOT and key not in catalog.category_by_key:
        key = ROOT
    if key == ROOT:
        roots = catalog.children_of(ROOT)
        if not roots:  # категорий в BILLZ нет — просто показываем все товары
            await open_card(target, catalog=catalog, db=db, settings=settings, state=state, scope="a")
            return
        await show(target, T.categories_root(), K.categories(roots, None, None))
        return

    cat = catalog.category_by_key[key]
    children = catalog.children_of(key)
    if not children:  # конечная подкатегория — сразу товары
        await open_card(target, catalog=catalog, db=db, settings=settings, state=state, scope="c" + key)
        return
    await show(
        target,
        T.category_screen(cat.name, len(cat.groups)),
        K.categories(children, cat, catalog.parent_key(key)),
    )


# ---------------------------------------------------------------- корзина
async def open_cart(target: Message | CallbackQuery, *, catalog: Catalog, db: Database, settings: Settings,
                    prefix: str = "") -> None:
    lines = cart_lines(db, catalog, target.from_user.id)
    if not lines:
        await show(target, (prefix + "\n\n" if prefix else "") + T.CART_EMPTY, K.cart_empty())
        return
    await show(target, (prefix + "\n\n" if prefix else "") + T.cart(lines, settings.currency), K.cart(lines))


# ---------------------------------------------------------------- кэшбек
async def cashback_for(phone: str | None, billz: BillzClient, cache: CashbackCache,
                       client_id: str | None = None) -> tuple[str | None, int | None]:
    """(id клиента BILLZ, баланс). Баланс None — не удалось проверить.

    Если клиент уже привязан (client_id), баланс берём по id: только что созданный
    клиент может ещё не находиться поиском по телефону.
    """
    key = phone or client_id
    if not key:
        return None, None
    cached = cache.get(key)
    if cached:
        return cached
    result: tuple[str | None, int] | None = None
    if client_id:
        try:
            result = client_id, await billz.get_client_balance(client_id)
        except Exception:
            log.warning("BILLZ: баланс по id клиента не получен, ищу по телефону")
    if result is None and phone:
        try:
            result = await billz.get_cashback_balance(phone)
        except Exception:
            log.exception("Не удалось получить кэшбек из BILLZ")
    if result is None:
        return None, None
    cache.put(key, *result)
    return result


# ---------------------------------------------------------------- мои заказы
async def open_orders(
    target: Message | CallbackQuery,
    *,
    db: Database,
    settings: Settings,
    billz: BillzClient,
    cashback_cache: CashbackCache,
    page: int = 0,
) -> None:
    uid = target.from_user.id
    total = db.count_user_orders(uid)
    if not total:
        await show(target, T.NO_ORDERS, K.no_orders())
        return
    pages = max(1, math.ceil(total / ORDERS_PER_PAGE))
    page = max(0, min(page, pages - 1))
    orders = db.user_orders(uid, ORDERS_PER_PAGE, page * ORDERS_PER_PAGE)
    user = db.get_user(uid) or {}
    client_id, balance = await cashback_for(user.get("phone"), billz, cashback_cache,
                                            client_id=user.get("billz_client_id"))
    await show(
        target,
        T.orders_list(total, balance if client_id else None, settings.currency),
        K.orders_list(orders, page, pages, settings.currency),
    )


async def open_support(target: Message | CallbackQuery, settings: Settings) -> None:
    await show(
        target,
        T.support(settings.shop_name, settings.support_username, settings.support_phone),
        K.support(settings.support_url),
    )
