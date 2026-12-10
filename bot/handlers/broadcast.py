"""Рассылка из группы менеджеров: /post, пост ответом, кнопки «Отправить всем», «Прислать мне», «Отмена»."""
from __future__ import annotations

import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ForceReply, Message

from .. import broadcast as BC
from ..callbacks import Bcast
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from .admin import _is_admin

router = Router(name="broadcast")
log = logging.getLogger(__name__)

HOW_TO = (f"{BC.PROMPT_MARK} ответом на это сообщение: текст, фото или видео с подписью. "
          "Можно переслать готовый пост из канала.")


def _arg(text: str | None) -> str:
    parts = (text or "").split(maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


async def _show_draft(message: Message, bc_id: int, db: Database, note: str) -> None:
    """Сообщение с кнопками рассылки — ответом на сам пост, чтобы было видно, что уйдёт."""
    bc = db.get_broadcast(bc_id)
    text, kb = BC.control_view(bc, db.count_recipients(), note)
    ctrl = await message.reply(text, reply_markup=kb)
    db.update_broadcast(bc_id, control_msg_id=ctrl.message_id)


@router.message(Command("post"))
async def cmd_post(message: Message, db: Database, settings: Settings, catalog: Catalog) -> None:
    if not _is_admin(message.from_user.id, message.chat.id, settings):
        return
    button, note = BC.resolve_button(_arg(message.text), catalog)
    fields = dict(chat_id=message.chat.id, button_text=button.text if button else None,
                  button_path=button.path if button else None, created_by=message.from_user.id,
                  created_name=message.from_user.full_name or "")
    post = message.reply_to_message
    if post is None:
        prompt = await message.reply(HOW_TO + (f"\n{note}" if note else ""),
                                     reply_markup=ForceReply(selective=True, input_field_placeholder="Пост для рассылки"))
        db.create_broadcast(prompt_msg_id=prompt.message_id, status="await_post", **fields)
        return
    if getattr(post.from_user, "is_bot", False):
        await message.reply("Ответьте командой /post на сам пост — текст, фото или видео, а не на сообщение бота. "
                            "Или отправьте /post без ответа, и я подскажу.")
        return
    bc_id = db.create_broadcast(message_id=post.message_id, **fields)
    await _show_draft(post, bc_id, db, note)


@router.message(F.reply_to_message.text.startswith(BC.PROMPT_MARK))
async def got_post(message: Message, db: Database, settings: Settings) -> None:
    """Пост пришёл ответом на подсказку бота (так бот видит его и без прав администратора в группе)."""
    if not _is_admin(message.from_user.id, message.chat.id, settings):
        return
    bc = db.broadcast_by_prompt(message.chat.id, message.reply_to_message.message_id)
    if not bc or bc["status"] != "await_post":
        return
    db.update_broadcast(bc["id"], message_id=message.message_id, status="draft")
    await _show_draft(message, bc["id"], db, "")


@router.callback_query(Bcast.filter())
async def cb_broadcast(cb: CallbackQuery, callback_data: Bcast, db: Database, settings: Settings, bot: Bot) -> None:
    chat_id = cb.message.chat.id if cb.message else None
    if not _is_admin(cb.from_user.id, chat_id, settings):
        await cb.answer("Нет доступа", show_alert=True)
        return
    bc = db.get_broadcast(callback_data.id)
    if not bc:
        await cb.answer("Рассылка не найдена", show_alert=True)
        return
    a, st = callback_data.a, bc["status"]

    if a == "test":
        try:
            await BC.send_copy(bot, bc, cb.from_user.id)
        except TelegramAPIError:
            await cb.answer("Не получилось прислать: откройте чат с ботом, нажмите «Старт» и попробуйте ещё раз.",
                            show_alert=True)
            return
        await cb.answer("Прислал вам в личные сообщения — так пост увидят покупатели")
        return

    if a == "stop":
        if st == "sending":
            db.update_broadcast(bc["id"], status="stopping")
            await BC.update_control(bot, db, bc["id"])
        await cb.answer("Останавливаю рассылку")
        return

    if st != "draft":  # уже отправляется, отправлена или отменена — кнопки устарели
        await BC.update_control(bot, db, bc["id"])
        await cb.answer("Эта рассылка уже не черновик")
        return

    if a == "cancel":
        db.update_broadcast(bc["id"], status="cancelled")
        await BC.update_control(bot, db, bc["id"])
        await cb.answer("Рассылка отменена")
    elif a in ("ask", "back"):
        await BC.update_control(bot, db, bc["id"], confirm=a == "ask")
        await cb.answer()
    elif a == "go":
        if not db.count_recipients():
            await cb.answer("Пока некому отправлять — никто не открывал бота", show_alert=True)
            return
        db.update_broadcast(bc["id"], status="sending", total=db.count_recipients(), started_at=int(time.time()))
        await BC.update_control(bot, db, bc["id"])
        BC.start(bot, db, bc["id"])
        await cb.answer("Рассылка началась")
        log.info("Рассылка №%s запущена: %s", bc["id"], cb.from_user.id)
    else:
        await cb.answer()
