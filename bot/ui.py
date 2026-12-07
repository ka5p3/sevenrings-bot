"""Отрисовка «экранов»: по возможности редактируем то же сообщение, а не плодим новые."""
from __future__ import annotations

import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message

log = logging.getLogger(__name__)

# url фото в BILLZ -> file_id в Telegram (после первой отправки фото грузится мгновенно)
_file_ids: dict[str, str] = {}


def _media(photo: str) -> str:
    return _file_ids.get(photo, photo)


def _remember(photo: str, msg: Message | bool | None) -> None:
    if isinstance(msg, Message) and msg.photo:
        _file_ids[photo] = msg.photo[-1].file_id


def _not_modified(err: TelegramBadRequest) -> bool:
    return "not modified" in str(err).lower()


async def show(
    target: Message | CallbackQuery,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    photo: str | None = None,
) -> None:
    """Показывает экран. Для callback — редактирует сообщение, для message — отправляет новое."""
    if isinstance(target, CallbackQuery):
        msg = target.message
        if isinstance(msg, Message):
            try:
                if photo and msg.photo:
                    res = await msg.edit_media(InputMediaPhoto(media=_media(photo), caption=text, parse_mode="HTML"), reply_markup=kb)
                    _remember(photo, res)
                    return
                if not photo and not msg.photo:
                    await msg.edit_text(text, reply_markup=kb)
                    return
            except TelegramBadRequest as err:
                if _not_modified(err):
                    return
                log.debug("edit failed, resend: %s", err)
            # тип сообщения меняется (текст <-> фото) — удаляем и отправляем заново
            try:
                await msg.delete()
            except TelegramBadRequest:
                pass
            await _send(msg, text, kb, photo)
            return
        # сообщение недоступно (старше 48 ч) — пишем новое
        await _send_to(target, text, kb, photo)
        return
    await _send(target, text, kb, photo)


async def _send(msg: Message, text: str, kb: InlineKeyboardMarkup | None, photo: str | None) -> None:
    if photo:
        try:
            res = await msg.answer_photo(_media(photo), caption=text, reply_markup=kb)
            _remember(photo, res)
            return
        except TelegramBadRequest as err:
            _file_ids.pop(photo, None)
            log.warning("Не удалось отправить фото %s: %s — показываю без фото", photo, err)
    await msg.answer(text, reply_markup=kb)


async def _send_to(cb: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None, photo: str | None) -> None:
    bot = cb.bot
    chat_id = cb.from_user.id
    if photo:
        try:
            res = await bot.send_photo(chat_id, _media(photo), caption=text, reply_markup=kb)
            _remember(photo, res)
            return
        except TelegramBadRequest:
            _file_ids.pop(photo, None)
    await bot.send_message(chat_id, text, reply_markup=kb)
