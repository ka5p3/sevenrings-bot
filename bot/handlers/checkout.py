"""Оформление заказа: контакт → получение (доставка/самовывоз) → оплата → подтверждение."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message

from .. import keyboards as K
from .. import screens
from .. import texts as T
from ..billz import BillzClient
from ..callbacks import CartOp, Confirm, Delivery, Pay
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from ..payments import PROVIDER_NAMES, create_payment_link
from ..services import (
    CashbackCache, can_use_cashback, cart_lines, cart_total, max_cashback, normalize_phone, order_items,
    pretty_phone, remember_phone,
)
from ..ui import show
from .admin import post_order

router = Router(name="checkout")
router.message.filter(F.chat.type == "private")
log = logging.getLogger(__name__)


class CO(StatesGroup):
    phone = State()
    delivery = State()
    address = State()
    payment = State()
    confirm = State()


def _steps(settings: Settings) -> int:
    return 3 if settings.delivery_enabled else 2


async def _co(state: FSMContext) -> dict:
    return dict((await state.get_data()).get("co") or {})


async def _save(state: FSMContext, co: dict) -> None:
    await state.update_data(co=co)


async def _reset(state: FSMContext) -> None:
    await state.set_state(None)
    await state.update_data(co=None)


def _usable(co: dict, subtotal: int, settings: Settings) -> int:
    if not co.get("cb_client"):
        return 0
    return max_cashback(int(co.get("cb_balance") or 0), subtotal, settings.cashback_max_percent)


# ---------------------------------------------------------------- старт
async def start(cb: CallbackQuery, *, state: FSMContext, catalog: Catalog, db: Database, settings: Settings) -> None:
    uid = cb.from_user.id
    lines = cart_lines(db, catalog, uid)
    available = [ln for ln in lines if ln.available]
    if not available:
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings)
        await cb.answer("Корзина пуста")
        return
    if len(available) != len(lines) or any(ln.capped for ln in lines):
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings, prefix=T.ORDER_CHANGED)
        await cb.answer()
        return

    db.touch_user(uid, cb.from_user.full_name, cb.from_user.username)
    user = db.get_user(uid) or {}
    count = int(sum(ln.qty for ln in available))
    await show(cb, f"🛒 <b>Оформление заказа</b>\n{count} {T.plural(count, 'товар', 'товара', 'товаров')} · "
                   f"{T.money(cart_total(lines), settings.currency)}")
    await state.set_state(CO.phone)
    await _save(state, {"name": user.get("name") or cb.from_user.full_name})
    saved = pretty_phone(user["phone"]) if user.get("phone") else None
    await cb.bot.send_message(uid, T.ask_phone(1, _steps(settings)), reply_markup=K.phone_request(saved))
    await cb.answer()


# ---------------------------------------------------------------- отмена (из любого шага)
@router.message(F.text == T.BTN_CANCEL)
async def msg_cancel(message: Message, state: FSMContext) -> None:
    await _reset(state)
    await message.answer(T.CHECKOUT_CANCELLED, reply_markup=K.main_menu())


@router.callback_query(Confirm.filter(F.a == "cancel"))
async def cb_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await _reset(state)
    await show(cb, T.CHECKOUT_CANCELLED,
               K.ik([[InlineKeyboardButton(text="🛒 Открыть корзину", callback_data=CartOp(op="show").pack())]]))
    await cb.answer()


# ---------------------------------------------------------------- шаг 1: телефон
@router.message(CO.phone, F.contact)
async def got_contact(message: Message, state: FSMContext, db: Database, settings: Settings, catalog: Catalog,
                      billz: BillzClient, cashback_cache: CashbackCache) -> None:
    raw = message.contact.phone_number
    digits = "".join(ch for ch in raw if ch.isdigit())
    phone = normalize_phone(raw) or ("+" + digits if len(digits) >= 10 else None)
    if not phone:
        await message.answer(T.BAD_PHONE)
        return
    name = None
    own = message.contact.user_id == message.from_user.id
    if own:
        name = " ".join(filter(None, [message.contact.first_name, message.contact.last_name]))
    await _after_phone(message, state, db, settings, catalog, billz, cashback_cache, phone, name, verified=own)


@router.message(CO.phone, F.text)
async def got_phone_text(message: Message, state: FSMContext, db: Database, settings: Settings, catalog: Catalog,
                         billz: BillzClient, cashback_cache: CashbackCache) -> None:
    phone = normalize_phone(message.text)
    if not phone:
        await message.answer(T.BAD_PHONE)
        return
    await _after_phone(message, state, db, settings, catalog, billz, cashback_cache, phone, None)


@router.message(CO.phone)
async def phone_other(message: Message) -> None:
    await message.answer(T.BAD_PHONE)


async def _after_phone(message: Message, state: FSMContext, db: Database, settings: Settings, catalog: Catalog,
                       billz: BillzClient, cashback_cache: CashbackCache, phone: str, name: str | None,
                       verified: bool = False) -> None:
    uid = message.from_user.id
    remember_phone(db, uid, phone, verified)
    if name:
        db.update_user(uid, name=name)
    co = await _co(state)
    co["phone"] = phone
    if name:
        co["name"] = name
    co.pop("cb_balance", None)  # номер мог смениться — кэшбек проверим заново
    co.pop("cb_client", None)
    await _save(state, co)
    await message.answer(f"✓ Номер: {pretty_phone(phone)}", reply_markup=K.main_menu())

    if settings.delivery_enabled and not settings.pickup_enabled:
        co["delivery"] = "delivery"
        await _save(state, co)
        await state.set_state(CO.address)
        await message.answer(T.ask_address(2, _steps(settings)), reply_markup=K.location_request())
        return
    if settings.delivery_enabled:
        await state.set_state(CO.delivery)
        await message.answer(T.ask_delivery(2, _steps(settings), settings.pickup_address), reply_markup=K.delivery(True))
        return
    co.update(delivery="pickup", address="")
    await _save(state, co)
    await state.set_state(CO.payment)
    await _payment(message, uid=uid, state=state, catalog=catalog, db=db, settings=settings, billz=billz,
                   cashback_cache=cashback_cache)


# ---------------------------------------------------------------- шаг 2: получение
@router.callback_query(CO.delivery, Delivery.filter())
async def cb_delivery(cb: CallbackQuery, callback_data: Delivery, state: FSMContext, catalog: Catalog,
                      db: Database, settings: Settings, billz: BillzClient, cashback_cache: CashbackCache) -> None:
    co = await _co(state)
    steps = _steps(settings)
    if callback_data.m == "pickup" or not settings.delivery_enabled:
        co.update(delivery="pickup", address="")
        await _save(state, co)
        await state.set_state(CO.payment)
        await _payment(cb, uid=cb.from_user.id, state=state, catalog=catalog, db=db, settings=settings,
                       billz=billz, cashback_cache=cashback_cache)
        await cb.answer()
        return

    co["delivery"] = "delivery"
    await _save(state, co)
    await state.set_state(CO.address)
    await show(cb, T.step(2, steps, "Получение") + "\n\n🚚 Доставка")
    await cb.bot.send_message(cb.from_user.id, T.ask_address(2, steps), reply_markup=K.location_request())
    await cb.answer()


@router.message(CO.address, F.location)
async def got_location(message: Message, state: FSMContext, catalog: Catalog, db: Database, settings: Settings,
                       billz: BillzClient, cashback_cache: CashbackCache) -> None:
    lat, lon = message.location.latitude, message.location.longitude
    co = await _co(state)
    co.update(address=f"geo:{lat:.6f},{lon:.6f}", lat=lat, lon=lon)
    await _save(state, co)
    await message.answer("✓ Геолокация получена", reply_markup=K.main_menu())
    await state.set_state(CO.payment)
    await _payment(message, uid=message.from_user.id, state=state, catalog=catalog, db=db, settings=settings,
                   billz=billz, cashback_cache=cashback_cache)


@router.message(CO.address, F.text)
async def got_address(message: Message, state: FSMContext, catalog: Catalog, db: Database, settings: Settings,
                      billz: BillzClient, cashback_cache: CashbackCache) -> None:
    text = " ".join(message.text.split())
    if len(text) < 5:
        await message.answer("Напишите адрес чуть подробнее: район, улица, дом, ориентир 🙏")
        return
    co = await _co(state)
    co.update(address=T.cut(text, 300), lat=None, lon=None)
    await _save(state, co)
    await message.answer(f"✓ Адрес: {T.h(T.cut(text, 300))}", reply_markup=K.main_menu())
    await state.set_state(CO.payment)
    await _payment(message, uid=message.from_user.id, state=state, catalog=catalog, db=db, settings=settings,
                   billz=billz, cashback_cache=cashback_cache)


@router.message(CO.address)
async def address_other(message: Message, settings: Settings) -> None:
    await message.answer(T.ask_address(2, _steps(settings)), reply_markup=K.location_request())


# ---------------------------------------------------------------- шаг 3: оплата
async def _payment(target: Message | CallbackQuery, *, uid: int, state: FSMContext, catalog: Catalog,
                   db: Database, settings: Settings, billz: BillzClient, cashback_cache: CashbackCache) -> None:
    lines = cart_lines(db, catalog, uid)
    subtotal = cart_total(lines)
    if subtotal <= 0:
        await _reset(state)
        await screens.open_cart(target, catalog=catalog, db=db, settings=settings)
        return
    co = await _co(state)
    if "cb_balance" not in co:  # проверяем кэшбек в BILLZ один раз за оформление
        user = db.get_user(uid) or {}
        if can_use_cashback(user, co.get("phone")):
            client_id, balance = await screens.cashback_for(co.get("phone"), billz, cashback_cache,
                                                            client_id=user.get("billz_client_id"))
            co.update(cb_client=client_id, cb_balance=balance, cb_need_verify=False)
        else:
            co.update(cb_client=None, cb_balance=0, cb_need_verify=True)
    usable = _usable(co, subtotal, settings)
    used = min(int(co.get("cb_used") or 0), usable)
    co.update(cb_used=used, subtotal=subtotal)
    await _save(state, co)

    steps = _steps(settings)
    await show(
        target,
        T.payment_screen(steps, steps, subtotal, usable or None, used, settings.currency),
        K.payment(usable or None, used, used >= subtotal, settings.currency),
    )


@router.callback_query(CO.payment, Pay.filter())
async def cb_pay(cb: CallbackQuery, callback_data: Pay, state: FSMContext, catalog: Catalog, db: Database,
                 settings: Settings, billz: BillzClient, cashback_cache: CashbackCache) -> None:
    co = await _co(state)
    subtotal = int(co.get("subtotal") or 0)
    usable = _usable(co, subtotal, settings)
    used = int(co.get("cb_used") or 0)
    method = callback_data.m
    args = dict(uid=cb.from_user.id, state=state, catalog=catalog, db=db, settings=settings, billz=billz,
                cashback_cache=cashback_cache)

    if method in ("cb_on", "cb_off") or (method == "cashback" and usable and used < subtotal):
        if method != "cb_off" and not usable:
            await cb.answer(T.no_cashback(bool(co.get("cb_client"))), show_alert=True)
            return
        co["cb_used"] = 0 if method == "cb_off" else usable
        await _save(state, co)
        await _payment(cb, **args)
        await cb.answer("Кэшбек применён 💎" if co["cb_used"] else "Кэшбек не списывается")
        return

    if method == "cashback" and not usable:
        if co.get("cb_need_verify"):
            await cb.answer(T.CASHBACK_NEED_VERIFY, show_alert=True)
        elif co.get("phone") and co.get("cb_balance") is None:
            await cb.answer("Не удалось проверить кэшбек прямо сейчас. Выберите другой способ или попробуйте "
                            "чуть позже.", show_alert=True)
        else:
            await cb.answer(T.no_cashback(bool(co.get("cb_client"))), show_alert=True)
        return

    if used >= subtotal > 0:
        method = "cashback"
    if method not in T.PAYMENT:
        await cb.answer()
        return
    await _confirm(cb, state=state, catalog=catalog, db=db, settings=settings, method=method)
    await cb.answer()


@router.message(StateFilter(CO.delivery, CO.payment, CO.confirm))
async def hint_use_buttons(message: Message) -> None:
    await message.answer("Выберите вариант кнопкой в сообщении выше 👆\nИли нажмите «✖️ Отменить».")


# ---------------------------------------------------------------- подтверждение
def _signature(items: list[dict]) -> list[tuple]:
    return sorted((it["id"], float(it["qty"]), int(it["price"])) for it in items)


async def _confirm(cb: CallbackQuery, *, state: FSMContext, catalog: Catalog, db: Database, settings: Settings,
                   method: str) -> None:
    lines = cart_lines(db, catalog, cb.from_user.id)
    subtotal = cart_total(lines)
    co = await _co(state)
    used = min(int(co.get("cb_used") or 0), subtotal)
    draft = {
        "items": order_items(lines),
        "phone": pretty_phone(co.get("phone", "")),
        "delivery": co.get("delivery", "pickup"),
        "address": co.get("address", ""),
        "payment": method,
        "subtotal": subtotal,
        "cashback": used,
        "total": subtotal - used,
    }
    co["draft"] = draft
    await _save(state, co)
    await state.set_state(CO.confirm)
    await show(cb, T.confirm(draft, settings.currency, settings.pickup_address), K.confirm())


@router.callback_query(CO.confirm, Confirm.filter(F.a == "pay"))
async def cb_back_to_pay(cb: CallbackQuery, state: FSMContext, catalog: Catalog, db: Database, settings: Settings,
                         billz: BillzClient, cashback_cache: CashbackCache) -> None:
    await state.set_state(CO.payment)
    await _payment(cb, uid=cb.from_user.id, state=state, catalog=catalog, db=db, settings=settings, billz=billz,
                   cashback_cache=cashback_cache)
    await cb.answer()


@router.callback_query(CO.confirm, Confirm.filter(F.a == "ok"))
async def cb_place_order(cb: CallbackQuery, state: FSMContext, catalog: Catalog, db: Database,
                         settings: Settings) -> None:
    if not await screens.catalog_ready(cb, catalog):
        return
    uid = cb.from_user.id
    co = await _co(state)
    draft = co.get("draft")
    if not draft:
        await _reset(state)
        await show(cb, T.CHECKOUT_EXPIRED)
        await cb.answer()
        return

    lines = cart_lines(db, catalog, uid)
    if (any(not ln.available or ln.capped for ln in lines)
            or _signature(order_items(lines)) != _signature(draft["items"])):
        await _reset(state)
        await screens.open_cart(cb, catalog=catalog, db=db, settings=settings, prefix=T.ORDER_CHANGED)
        await cb.answer()
        return

    order_id = db.create_order(
        tg_id=uid,
        name=co.get("name") or cb.from_user.full_name,
        phone=draft["phone"],
        delivery=draft["delivery"],
        address=draft["address"],
        payment=draft["payment"],
        items=draft["items"],
        subtotal=draft["subtotal"],
        cashback=draft["cashback"],
        total=draft["total"],
        billz_client_id=co.get("cb_client"),
    )
    db.cart_clear(uid)
    await _reset(state)

    order = db.get_order(order_id) or {}
    link = None
    if draft["payment"] in PROVIDER_NAMES:
        try:
            link = await create_payment_link(order, settings)
        except Exception:
            log.exception("Не удалось создать ссылку на оплату")
    await show(cb, T.order_placed(order_id, draft["payment"], bool(link)),
               K.order_placed(link, PROVIDER_NAMES.get(draft["payment"], "")))
    await cb.answer("Заказ оформлен 🎉")

    location = (co["lat"], co["lon"]) if co.get("lat") is not None and co.get("lon") is not None else None
    await post_order(cb.bot, order, db, settings, location)
