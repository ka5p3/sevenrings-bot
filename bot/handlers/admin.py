"""Менеджерская часть: уведомления о заказах, смена статусов, /reload, проводка в BILLZ."""
from __future__ import annotations

import logging

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramMigrateToChat
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .. import keyboards as K
from .. import texts as T
from ..billz import BillzClient, BillzError
from ..callbacks import Admin, Orders
from ..catalog import Catalog
from ..config import Settings
from ..db import Database

router = Router(name="admin")
log = logging.getLogger(__name__)

# Если обычную группу превратили в супергруппу, Telegram меняет её ID — запоминаем новый
_migrated_chat: dict[int, int] = {}


async def resolve_admin_chat(bot: Bot, settings: Settings) -> None:
    """При запуске проверяет, что бот видит группу менеджеров.

    ID из адреса Telegram Web у супергрупп пишется без «-100» — пробуем оба варианта.
    """
    if not settings.admin_chat_id:
        return
    raw = str(settings.admin_chat_id)
    candidates = [settings.admin_chat_id]
    if raw.startswith("-") and not raw.startswith("-100"):
        candidates.append(int("-100" + raw[1:]))
    for chat_id in candidates:
        try:
            chat = await bot.get_chat(chat_id)
        except TelegramAPIError as err:
            log.info("Чат менеджеров %s недоступен: %s", chat_id, err)
            continue
        if chat_id != settings.admin_chat_id:
            _migrated_chat[settings.admin_chat_id] = chat_id
        log.info("Новые заказы будут приходить в «%s» (chat_id=%s)", getattr(chat, "title", ""), chat_id)
        return
    log.error("Бот не видит группу менеджеров %s — проверьте, что он добавлен в неё", settings.admin_chat_id)


def admin_chat(settings: Settings) -> int | None:
    if settings.admin_chat_id is None:
        return None
    return _migrated_chat.get(settings.admin_chat_id, settings.admin_chat_id)


def _is_admin(user_id: int, chat_id: int | None, settings: Settings) -> bool:
    if settings.admin_ids:
        return user_id in settings.admin_ids
    # список админов не задан — доверяем всем участникам чата для заказов
    return settings.admin_chat_id is not None and chat_id in (settings.admin_chat_id, admin_chat(settings))


async def post_order(bot: Bot, order: dict, db: Database, settings: Settings,
                     location: tuple[float, float] | None = None) -> None:
    """Отправляет новый заказ менеджерам."""
    chat_id = admin_chat(settings)
    if not chat_id:
        log.warning("ADMIN_CHAT_ID не задан — заказ №%s никуда не отправлен", order.get("id"))
        return
    text = T.admin_order(order, db.get_user(order["tg_id"]), settings.currency, settings.pickup_address)
    kb = K.admin_order(order, settings.push_orders)
    try:
        try:
            msg = await bot.send_message(chat_id, text, reply_markup=kb)
        except TelegramMigrateToChat as err:
            log.warning("Группа менеджеров стала супергруппой: %s → %s. Обновите ADMIN_CHAT_ID в deploy/settings.env",
                        chat_id, err.migrate_to_chat_id)
            _migrated_chat[settings.admin_chat_id] = chat_id = err.migrate_to_chat_id
            msg = await bot.send_message(chat_id, text, reply_markup=kb)
        db.update_order(order["id"], admin_chat_id=msg.chat.id, admin_msg_id=msg.message_id)
        if location:
            await bot.send_location(chat_id, latitude=location[0], longitude=location[1])
    except TelegramAPIError:
        log.exception("Не удалось отправить заказ №%s в чат менеджеров", order.get("id"))


async def _refresh_admin_message(cb: CallbackQuery, order: dict, db: Database, settings: Settings) -> None:
    try:
        await cb.message.edit_text(
            T.admin_order(order, db.get_user(order["tg_id"]), settings.currency, settings.pickup_address),
            reply_markup=K.admin_order(order, settings.push_orders),
        )
    except TelegramBadRequest as err:
        if "not modified" not in str(err).lower():
            log.warning("Не удалось обновить сообщение заказа: %s", err)


@router.callback_query(Admin.filter())
async def cb_admin(cb: CallbackQuery, callback_data: Admin, db: Database, settings: Settings,
                   billz: BillzClient) -> None:
    chat_id = cb.message.chat.id if cb.message else None
    if not _is_admin(cb.from_user.id, chat_id, settings):
        await cb.answer("Нет доступа", show_alert=True)
        return
    order = db.get_order(callback_data.id)
    if not order:
        await cb.answer("Заказ не найден", show_alert=True)
        return

    if callback_data.a == "billz":
        await _push_to_billz(cb, order, db, settings, billz)
        return

    status = callback_data.a
    if status not in T.STATUS or status == order["status"]:
        await cb.answer()
        return
    db.update_order(order["id"], status=status)
    order = db.get_order(order["id"]) or order
    await _refresh_admin_message(cb, order, db, settings)
    await cb.answer(f"Статус: {T.status_line(status)}")

    try:
        await cb.bot.send_message(
            order["tg_id"],
            T.status_changed(order["id"], status, settings.shop_name, settings.pickup_address,
                             settings.support_username),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="📦 Открыть заказ", callback_data=Orders(a="view", id=order["id"]).pack())]]),
        )
    except TelegramAPIError:
        log.info("Клиент %s не получил уведомление о статусе (возможно, заблокировал бота)", order["tg_id"])


async def _push_to_billz(cb: CallbackQuery, order: dict, db: Database, settings: Settings,
                         billz: BillzClient) -> None:
    if not settings.push_orders:
        await cb.answer("Проводка в BILLZ выключена (BILLZ_PUSH_ORDERS)", show_alert=True)
        return
    if order.get("billz_order_id"):
        await cb.answer("Заказ уже проведён в BILLZ", show_alert=True)
        return
    if not (settings.billz_shop_id and settings.billz_cashbox_id):
        await cb.answer("Не заданы BILLZ_ORDER_SHOP_ID и BILLZ_CASHBOX_ID", show_alert=True)
        return
    if order["cashback"] and not order.get("billz_client_id"):
        await cb.answer("Клиент не найден в BILLZ — кэшбек не списать. Проведите продажу вручную.", show_alert=True)
        return

    payments = []
    if order["total"] > 0:
        type_id = settings.billz_payment_types.get(order["payment"])
        if not type_id:
            await cb.answer(f"Не задан тип оплаты BILLZ для «{order['payment']}» "
                            f"(BILLZ_PAYMENT_TYPE_{order['payment'].upper()})", show_alert=True)
            return
        payments.append({"company_payment_type_id": type_id, "paid_amount": order["total"], "returned_amount": 0})

    await cb.answer("Провожу продажу в BILLZ…")
    try:
        billz_id = await billz.create_sale(
            shop_id=settings.billz_shop_id,
            cashbox_id=settings.billz_cashbox_id,
            items=[(it["id"], it["qty"]) for it in order["items"]],
            customer_id=order.get("billz_client_id"),
            payments=payments,
            with_cashback=int(order["cashback"]),
            comment=f"Telegram-бот, заказ №{order['id']}",
        )
    except BillzError as err:
        log.exception("Проводка заказа №%s в BILLZ не удалась", order["id"])
        await cb.message.reply(f"⚠️ BILLZ не принял заказ №{order['id']}:\n<code>{T.h(err.message[:300])}</code>\n"
                               "Проверьте продажу в BILLZ перед повторной попыткой.")
        return
    db.update_order(order["id"], billz_order_id=billz_id)
    await _refresh_admin_message(cb, db.get_order(order["id"]) or order, db, settings)


@router.message(Command("reload"))
async def cmd_reload(message: Message, catalog: Catalog, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, message.chat.id, settings):
        return
    note = await message.answer("Обновляю каталог из BILLZ…")
    try:
        await catalog.refresh_locked()
    except Exception as err:  # noqa: BLE001
        await note.edit_text(f"⚠️ Не удалось обновить каталог: <code>{T.h(str(err)[:300])}</code>")
        return
    await note.edit_text(
        f"✓ Каталог обновлён\nКарточек: {len(catalog.groups)} · вариантов: {len(catalog.variant_by_id)} · "
        f"категорий: {len(catalog.categories)}"
    )


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(
        f"chat_id: <code>{message.chat.id}</code>\nuser_id: <code>{message.from_user.id}</code>"
    )


@router.my_chat_member()
async def bot_added_to_group(event: ChatMemberUpdated, settings: Settings) -> None:
    """Когда бота добавляют в группу, он сам пишет её ID — так проще настроить ADMIN_CHAT_ID."""
    if event.chat.type not in ("group", "supergroup"):
        return
    if event.new_chat_member.status not in ("member", "administrator"):
        return
    log.info("Бота добавили в группу «%s», chat_id=%s", event.chat.title, event.chat.id)
    try:
        await event.bot.send_message(
            event.chat.id,
            T.group_connected(event.chat.title or "", event.chat.id, event.chat.id == admin_chat(settings)),
        )
    except TelegramAPIError:
        log.warning("Не удалось написать в группу %s", event.chat.id)
