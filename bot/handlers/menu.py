"""Старт, главное меню, поддержка, поиск."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from .. import keyboards as K
from .. import screens
from .. import texts as T
from ..billz import BillzClient
from ..callbacks import NOOP, Menu
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from ..services import CashbackCache, normalize_phone, remember_phone

router = Router(name="menu")
router.message.filter(F.chat.type == "private")


async def _leave_checkout(state: FSMContext) -> None:
    if await state.get_state() is not None:
        await state.set_state(None)
        await state.update_data(co=None)


async def _drop_reply_keyboard(message: Message) -> None:
    """Убирает старую клавиатуру чат-версии. Одно сообщение не может нести и её снятие, и кнопку
    мини-приложения, поэтому шлём служебное сообщение со снятием и сразу удаляем его."""
    try:
        tmp = await message.answer("…", reply_markup=K.ReplyKeyboardRemove())
        await tmp.delete()
    except Exception:  # noqa: BLE001 — косметика, не должна мешать приветствию
        pass


async def _to_webapp(message: Message, state: FSMContext, text: str, button: str, path: str = "") -> None:
    """Кнопки старой клавиатуры ведут в мини-приложение, когда оно включено."""
    await _leave_checkout(state)
    await _drop_reply_keyboard(message)
    await message.answer(text, reply_markup=K.open_shop(button, path))


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    await _leave_checkout(state)
    user = message.from_user
    db.touch_user(user.id, user.full_name, user.username)
    if settings.webapp_url:
        await _drop_reply_keyboard(message)
        try:
            # Кнопка «Магазин» для этого чата: клиенты Telegram применяют её сразу, без перезапуска
            await message.bot.set_chat_menu_button(chat_id=message.chat.id, menu_button=K.menu_button())
        except Exception:  # noqa: BLE001
            pass
        text = T.welcome_webapp(settings.shop_name, settings.shop_tagline, user.first_name or "")
        if settings.welcome_photo:
            try:
                await message.answer_photo(settings.welcome_photo, caption=text, reply_markup=K.open_shop())
                return
            except Exception:  # noqa: BLE001
                pass
        await message.answer(text, reply_markup=K.open_shop())
        return
    text = T.welcome(settings.shop_name, settings.shop_tagline, user.first_name or "")
    if settings.welcome_photo:
        try:
            await message.answer_photo(settings.welcome_photo, caption=text, reply_markup=K.main_menu())
            return
        except Exception:  # noqa: BLE001 — битая картинка не должна ломать /start
            pass
    await message.answer(text, reply_markup=K.main_menu())


# ---------------------------------------------------------------- каталог
@router.message(F.text == T.BTN_CATALOG)
@router.message(Command("catalog"))
async def msg_catalog(message: Message, state: FSMContext, catalog: Catalog, db: Database, settings: Settings) -> None:
    if settings.webapp_url:
        return await _to_webapp(message, state, T.IN_WEBAPP_CATALOG, "🛍 Открыть каталог")
    await _leave_checkout(state)
    if await screens.catalog_ready(message, catalog):
        await screens.open_card(message, catalog=catalog, db=db, settings=settings, state=state, scope="a")


@router.message(F.text == T.BTN_CATEGORIES)
@router.message(Command("categories"))
async def msg_categories(message: Message, state: FSMContext, catalog: Catalog, db: Database,
                         settings: Settings) -> None:
    if settings.webapp_url:
        return await _to_webapp(message, state, T.IN_WEBAPP_CATALOG, "🛍 Открыть каталог")
    await _leave_checkout(state)
    if await screens.catalog_ready(message, catalog):
        await screens.open_categories(message, catalog=catalog, db=db, settings=settings, state=state)


@router.message(F.text == T.BTN_CART)
@router.message(Command("cart"))
async def msg_cart(message: Message, state: FSMContext, catalog: Catalog, db: Database, settings: Settings) -> None:
    if settings.webapp_url:
        return await _to_webapp(message, state, T.IN_WEBAPP_CART, "🛒 Открыть корзину", "#cart")
    await _leave_checkout(state)
    if await screens.catalog_ready(message, catalog):
        await screens.open_cart(message, catalog=catalog, db=db, settings=settings)


@router.message(F.text == T.BTN_ORDERS)
@router.message(Command("orders"))
async def msg_orders(message: Message, state: FSMContext, db: Database, settings: Settings, billz: BillzClient,
                     cashback_cache: CashbackCache) -> None:
    if settings.webapp_url:
        return await _to_webapp(message, state, T.IN_WEBAPP_ORDERS, "📦 Мои заказы", "#profile")
    await _leave_checkout(state)
    await screens.open_orders(message, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)


@router.message(F.text == T.BTN_SUPPORT)
@router.message(Command("support"))
async def msg_support(message: Message, state: FSMContext, settings: Settings) -> None:
    await _leave_checkout(state)
    await screens.open_support(message, settings)


@router.message(F.text == T.BTN_SEARCH)
async def msg_search(message: Message, state: FSMContext) -> None:
    await _leave_checkout(state)
    await message.answer(T.SEARCH_PROMPT)


# ---------------------------------------------------------------- inline-переходы
@router.callback_query(Menu.filter())
async def cb_menu(cb: CallbackQuery, callback_data: Menu, state: FSMContext, catalog: Catalog, db: Database,
                  settings: Settings, billz: BillzClient, cashback_cache: CashbackCache) -> None:
    action = callback_data.a
    if action == "contact":
        await cb.bot.send_contact(
            cb.from_user.id,
            phone_number=settings.support_phone.replace(" ", ""),
            first_name=settings.shop_name,
            last_name="· поддержка",
        )
        await cb.answer()
        return

    await _leave_checkout(state)
    if action == "support":
        await screens.open_support(cb, settings)
    elif action == "orders":
        await screens.open_orders(cb, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)
    elif await screens.catalog_ready(cb, catalog):
        if action == "catalog":
            await screens.open_card(cb, catalog=catalog, db=db, settings=settings, state=state, scope="a")
        elif action == "categories":
            await screens.open_categories(cb, catalog=catalog, db=db, settings=settings, state=state)
        elif action == "cart":
            await screens.open_cart(cb, catalog=catalog, db=db, settings=settings)
    await cb.answer()


@router.message(StateFilter(None), F.contact)
async def shared_contact(message: Message, db: Database) -> None:
    """Номер, которым клиент поделился из мини-приложения (кнопка «Поделиться номером»)."""
    contact = message.contact
    if contact.user_id != message.from_user.id:
        return
    digits = "".join(ch for ch in contact.phone_number if ch.isdigit())
    phone = normalize_phone(contact.phone_number) or ("+" + digits if len(digits) >= 10 else None)
    if not phone:
        return
    db.touch_user(message.from_user.id, message.from_user.full_name, message.from_user.username)
    remember_phone(db, message.from_user.id, phone, verified=True)
    await message.answer(T.PHONE_SAVED, reply_markup=K.main_menu())


@router.callback_query(F.data == NOOP)
async def cb_noop(cb: CallbackQuery) -> None:
    await cb.answer()


# ---------------------------------------------------------------- поиск (любой текст вне оформления)
search_router = Router(name="search")
search_router.message.filter(F.chat.type == "private")


@search_router.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def free_text_search(message: Message, state: FSMContext, catalog: Catalog, db: Database,
                           settings: Settings) -> None:
    query = message.text.strip()
    if len(query) < 2:
        await message.answer(T.SEARCH_PROMPT)
        return
    if not await screens.catalog_ready(message, catalog):
        return
    found = catalog.search(query)
    if not found:
        await message.answer(T.nothing_found(query), reply_markup=K.to_catalog())
        return
    await state.update_data(search=[g.key for g in found], search_q=query)
    await screens.open_card(message, catalog=catalog, db=db, settings=settings, state=state, scope="q")


@search_router.callback_query()
async def stale_button(cb: CallbackQuery) -> None:
    await cb.answer("Эта кнопка уже неактуальна — откройте раздел заново из меню 🙌")
