"""Программа лояльности: регистрация клиента в BILLZ и баланс кэшбека."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from .. import keyboards as K
from .. import screens
from .. import texts as T
from ..billz import BillzClient
from ..callbacks import Menu
from ..config import Settings
from ..db import Database
from ..services import CashbackCache, normalize_phone, pretty_phone

router = Router(name="loyalty")
router.message.filter(F.chat.type == "private")
log = logging.getLogger(__name__)


class Reg(StatesGroup):
    contact = State()
    first = State()
    last = State()


async def _send(target: Message | CallbackQuery, text: str, kb=None) -> None:
    if isinstance(target, CallbackQuery):
        await target.bot.send_message(target.from_user.id, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


async def _show_card(target: Message | CallbackQuery, *, db: Database, settings: Settings, billz: BillzClient,
                     cashback_cache: CashbackCache, new: bool = False) -> None:
    user = db.get_user(target.from_user.id) or {}
    _, balance = await screens.cashback_for(user.get("phone"), billz, cashback_cache,
                                            client_id=user.get("billz_client_id"))
    name = (user.get("name") or target.from_user.first_name or "").split(" ")[0]
    await _send(target, T.loyalty_card(name, pretty_phone(user.get("phone") or ""), balance, settings.currency, new),
                K.main_menu())


async def open_loyalty(target: Message | CallbackQuery, *, state: FSMContext, db: Database, settings: Settings,
                       billz: BillzClient, cashback_cache: CashbackCache) -> None:
    uid = target.from_user.id
    db.touch_user(uid, target.from_user.full_name, target.from_user.username)
    user = db.get_user(uid) or {}
    if user.get("billz_client_id"):
        await _show_card(target, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)
        return
    await state.set_state(Reg.contact)
    await _send(target, T.loyalty_intro(settings.shop_name), K.phone_request())


@router.message(F.text == T.BTN_CASHBACK)
@router.message(Command("cashback"))
async def msg_loyalty(message: Message, state: FSMContext, db: Database, settings: Settings, billz: BillzClient,
                      cashback_cache: CashbackCache) -> None:
    await state.set_state(None)
    await open_loyalty(message, state=state, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)


@router.callback_query(Menu.filter(F.a == "cashback"))
async def cb_loyalty(cb: CallbackQuery, state: FSMContext, db: Database, settings: Settings, billz: BillzClient,
                     cashback_cache: CashbackCache) -> None:
    await cb.answer()
    await state.set_state(None)
    await open_loyalty(cb, state=state, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)


@router.message(StateFilter(Reg.contact, Reg.first, Reg.last), F.text == T.BTN_CANCEL)
async def reg_cancel(message: Message, state: FSMContext) -> None:
    await state.set_state(None)
    await message.answer(T.LOYALTY_CANCELLED, reply_markup=K.main_menu())


@router.message(Reg.contact, F.contact)
async def reg_contact(message: Message, state: FSMContext, db: Database, settings: Settings, billz: BillzClient,
                      cashback_cache: CashbackCache) -> None:
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer(T.LOYALTY_OWN_CONTACT, reply_markup=K.phone_request())
        return
    digits = "".join(ch for ch in contact.phone_number if ch.isdigit())
    phone = normalize_phone(contact.phone_number) or ("+" + digits if len(digits) >= 10 else None)
    if not phone:
        await message.answer(T.BAD_PHONE)
        return
    uid = message.from_user.id
    db.update_user(uid, phone=phone, phone_verified=1)

    try:
        existing = await billz.find_client_by_phone(phone)
    except Exception:
        log.exception("BILLZ: поиск клиента не удался")
        await state.set_state(None)
        await message.answer(T.LOYALTY_UNAVAILABLE, reply_markup=K.main_menu())
        return

    if existing and existing.get("id"):
        name = " ".join(filter(None, [existing.get("first_name"), existing.get("last_name")]))
        db.update_user(uid, billz_client_id=existing["id"], **({"name": name} if name else {}))
        await state.set_state(None)
        await _show_card(message, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache)
        return

    await state.update_data(reg={"phone": phone, "last_hint": contact.last_name or ""})
    await state.set_state(Reg.first)
    await message.answer(T.LOYALTY_ASK_FIRST, reply_markup=K.answer_options(contact.first_name or ""))


@router.message(Reg.contact)
async def reg_contact_other(message: Message) -> None:
    await message.answer(T.LOYALTY_OWN_CONTACT, reply_markup=K.phone_request())


@router.message(Reg.first, F.text)
async def reg_first(message: Message, state: FSMContext) -> None:
    first = " ".join(message.text.split())[:40]
    if len(first) < 2:
        await message.answer(T.LOYALTY_ASK_FIRST)
        return
    reg = dict((await state.get_data()).get("reg") or {})
    reg["first"] = first
    await state.update_data(reg=reg)
    await state.set_state(Reg.last)
    await message.answer(T.LOYALTY_ASK_LAST, reply_markup=K.answer_options(reg.get("last_hint", ""), T.LOYALTY_SKIP))


@router.message(Reg.last, F.text)
async def reg_last(message: Message, state: FSMContext, db: Database, settings: Settings, billz: BillzClient,
                   cashback_cache: CashbackCache) -> None:
    last = "" if message.text == T.LOYALTY_SKIP else " ".join(message.text.split())[:40]
    reg = dict((await state.get_data()).get("reg") or {})
    phone, first = reg.get("phone"), reg.get("first")
    await state.set_state(None)
    await state.update_data(reg=None)
    if not phone or not first:
        await message.answer(T.LOYALTY_CANCELLED, reply_markup=K.main_menu())
        return

    uid = message.from_user.id
    try:
        # BILLZ не проверяет дубли — перед созданием ещё раз ищем по номеру
        existing = await billz.find_client_by_phone(phone)
        client_id = existing["id"] if existing and existing.get("id") else await billz.create_client(first, last, phone)
    except Exception:
        log.exception("BILLZ: регистрация клиента не удалась")
        await message.answer(T.LOYALTY_UNAVAILABLE, reply_markup=K.main_menu())
        return
    db.update_user(uid, billz_client_id=client_id, name=" ".join(filter(None, [first, last])))
    cashback_cache.put(phone, client_id, 0)
    await _show_card(message, db=db, settings=settings, billz=billz, cashback_cache=cashback_cache, new=True)
