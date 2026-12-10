"""Эмулятор Telegram поверх заглушки aiogram: бот, сообщения, нажатия кнопок, стенограмма."""
from __future__ import annotations

import re
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardMarkup


@dataclass
class TgUser:
    id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    is_bot: bool = False

    @property
    def full_name(self) -> str:
        return " ".join(filter(None, [self.first_name, self.last_name]))


@dataclass
class Chat:
    id: int
    title: str = ""

    @property
    def type(self) -> str:
        return "private" if self.id > 0 else "supergroup"


@dataclass
class PhotoSize:
    file_id: str


@dataclass
class Contact:
    phone_number: str
    first_name: str
    last_name: str | None = None
    user_id: int | None = None


@dataclass
class Location:
    latitude: float
    longitude: float


BOT_USER = TgUser(1, "Bot", username="shop_bot", is_bot=True)


def _markup_sig(markup) -> str:
    if isinstance(markup, InlineKeyboardMarkup):
        return repr([[(b.text, getattr(b, "callback_data", None), getattr(b, "url", None)) for b in row]
                     for row in markup.inline_keyboard])
    return repr(markup)


def render_markup(markup) -> str:
    if isinstance(markup, InlineKeyboardMarkup):
        return "\n".join("   " + "  ".join(f"[{b.text}]" for b in row) for row in markup.inline_keyboard)
    if isinstance(markup, ReplyKeyboardMarkup):
        return "\n".join("   " + "  ".join(f"«{b.text}»" for b in row) for row in markup.keyboard)
    return ""


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


class FakeMessage(Message):
    def __init__(self, bot: "FakeBot", chat_id: int, from_user: TgUser, message_id: int, text=None, caption=None,
                 photo=None, markup=None, contact=None, location=None, reply_to=None):
        self.bot = bot
        self.chat = Chat(chat_id)
        self.from_user = from_user
        self.message_id = message_id
        self.text = text
        self.caption = caption
        self.photo = photo
        self.reply_markup = markup
        self.contact = contact
        self.location = location
        self.reply_to_message = reply_to
        self.deleted = False

    # --- отправка
    async def answer(self, text, reply_markup=None, **kw):
        return await self.bot.send_message(self.chat.id, text, reply_markup=reply_markup)

    async def answer_photo(self, photo, caption=None, reply_markup=None, **kw):
        return await self.bot.send_photo(self.chat.id, photo, caption=caption, reply_markup=reply_markup)

    async def reply(self, text, reply_markup=None, **kw):
        m = await self.bot.send_message(self.chat.id, text, reply_markup=reply_markup)
        m.reply_to_message = self
        return m

    async def answer_media_group(self, media, **kw):
        for m in media:
            self.bot._check_photo(m.media)
        self.bot.log.append(("ALBUM", self.chat.id, f"{len(media)} фото"))

    async def answer_contact(self, phone_number, first_name, last_name=None, **kw):
        self.bot.log.append(("CONTACT", self.chat.id, f"{first_name} {last_name or ''} {phone_number}"))

    # --- редактирование
    async def edit_text(self, text, reply_markup=None, **kw):
        if self.deleted:
            raise TelegramBadRequest("message to edit not found")
        if self.photo:
            raise TelegramBadRequest("there is no text in the message to edit")
        if text == self.text and _markup_sig(reply_markup) == _markup_sig(self.reply_markup):
            raise TelegramBadRequest("Bad Request: message is not modified")
        self.text, self.reply_markup = text, reply_markup
        self.bot.log.append(("EDIT", self.chat.id, self))
        return self

    async def edit_media(self, media, reply_markup=None, **kw):
        if self.deleted:
            raise TelegramBadRequest("message to edit not found")
        self.bot._check_photo(media.media)
        same = (media.caption == self.caption and _markup_sig(reply_markup) == _markup_sig(self.reply_markup)
                and self.photo and self.photo[0].file_id == self.bot._file_id(media.media))
        if same:
            raise TelegramBadRequest("Bad Request: message is not modified")
        self.photo = [PhotoSize(self.bot._file_id(media.media))]
        self.caption, self.reply_markup = media.caption, reply_markup
        self.bot.log.append(("EDIT", self.chat.id, self))
        return self

    async def delete(self, **kw):
        self.deleted = True
        self.bot.log.append(("DELETE", self.chat.id, self.message_id))
        return True

    @property
    def body(self) -> str:
        return self.caption if self.photo else (self.text or "")


class FakeCallback(CallbackQuery):
    def __init__(self, bot, from_user, message, data):
        self.bot, self.from_user, self.message, self.data = bot, from_user, message, data
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text=None, show_alert=False, **kw):
        self.answers.append((text, show_alert))
        if text:
            self.bot.log.append(("ALERT" if show_alert else "TOAST", self.from_user.id, text))


class FakeBot(Bot):
    def __init__(self):
        super().__init__("123:TEST")
        self.messages: list[FakeMessage] = []
        self.log: list[tuple] = []
        self._next = 100
        self.blocked: set[int] = set()  # кто заблокировал бота
        self.flood = 0                  # сколько раз ответить «слишком часто, подождите»

    def _id(self):
        self._next += 1
        return self._next

    @staticmethod
    def _check_photo(photo):
        if "broken" in str(photo):
            raise TelegramBadRequest("Bad Request: failed to get HTTP URL content")

    @staticmethod
    def _file_id(photo):
        return photo if str(photo).startswith("FILE_") else "FILE_" + str(photo).rsplit("/", 2)[-2] + "_" + str(photo).rsplit("/", 1)[-1]

    async def set_chat_menu_button(self, chat_id=None, menu_button=None, **kw):
        self.log.append(("MENU_BUTTON", chat_id, menu_button))
        return True

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        m = FakeMessage(self, chat_id, BOT_USER, self._id(), text=text, markup=reply_markup)
        self.messages.append(m)
        self.log.append(("SEND", chat_id, m))
        return m

    async def send_photo(self, chat_id, photo, caption=None, reply_markup=None, **kw):
        self._check_photo(photo)
        m = FakeMessage(self, chat_id, BOT_USER, self._id(), caption=caption,
                        photo=[PhotoSize(self._file_id(photo))], markup=reply_markup)
        self.messages.append(m)
        self.log.append(("SEND", chat_id, m))
        return m

    def find(self, chat_id, message_id) -> FakeMessage | None:
        for m in self.messages:
            if m.chat.id == chat_id and m.message_id == message_id and not m.deleted:
                return m
        return None

    async def copy_message(self, chat_id, from_chat_id, message_id, reply_markup=None, **kw):
        """Копия сообщения без «Переслано из». blocked — кто заблокировал бота; flood — сколько раз попросить паузу."""
        if self.flood:
            self.flood -= 1
            raise TelegramRetryAfter("Too Many Requests: retry after 0", retry_after=0)
        if chat_id in self.blocked:
            raise TelegramForbiddenError("Forbidden: bot was blocked by the user")
        src = self.find(from_chat_id, message_id)
        if src is None:
            raise TelegramBadRequest("Bad Request: message to copy not found")
        m = FakeMessage(self, chat_id, BOT_USER, self._id(), text=src.text, caption=src.caption, photo=src.photo,
                        markup=reply_markup)
        self.messages.append(m)
        self.log.append(("COPY", chat_id, m))
        return m

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kw):
        m = self.find(chat_id, message_id)
        if m is None:
            raise TelegramBadRequest("Bad Request: message to edit not found")
        return await m.edit_text(text, reply_markup=reply_markup)

    async def send_contact(self, chat_id, phone_number, first_name, last_name=None, **kw):
        self.log.append(("CONTACT", chat_id, f"{first_name} {last_name or ''} {phone_number}"))

    async def send_location(self, chat_id, latitude, longitude, **kw):
        self.log.append(("LOCATION", chat_id, f"{latitude},{longitude}"))

    async def set_my_commands(self, *a, **kw):
        return True

    # --- помощники для тестов
    def live(self, chat_id):
        return [m for m in self.messages if m.chat.id == chat_id and not m.deleted]

    def last(self, chat_id) -> FakeMessage:
        return self.live(chat_id)[-1]


class Client:
    """Пользователь (или менеджер), который пишет боту и жмёт кнопки."""

    def __init__(self, dp, bot: FakeBot, user: TgUser, chat_id: int | None = None, verbose=True):
        self.dp, self.bot, self.user = dp, bot, user
        self.chat_id = chat_id or user.id
        self.state = FSMContext()
        self.verbose = verbose
        self.last_callback: FakeCallback | None = None

    def _flush(self, title, start):
        if not self.verbose:
            return
        print(f"\n━━━━ {title}")
        for kind, chat, obj in self.bot.log[start:]:
            if isinstance(obj, FakeMessage):
                where = "" if chat == self.chat_id else f" → чат {chat}"
                pic = f"🖼 {obj.photo[0].file_id}\n" if obj.photo else ""
                print(f"[{kind}{where}]\n{pic}{strip_html(obj.body)}")
                kb = render_markup(obj.reply_markup)
                if kb:
                    print(kb)
            else:
                print(f"[{kind}] {obj}")

    async def text(self, text):
        start = len(self.bot.log)
        msg = FakeMessage(self.bot, self.chat_id, self.user, self.bot._id(), text=text)
        handled = await self.dp.feed("message", msg, self.state, self.bot)
        self._flush(f"👤 «{text}» → {handled}", start)
        return handled

    async def reply(self, to: FakeMessage, text=None, photo=None, caption=None):
        """Ответить на сообщение (так менеджер присылает пост для рассылки)."""
        start = len(self.bot.log)
        msg = FakeMessage(self.bot, self.chat_id, self.user, self.bot._id(), text=text, caption=caption,
                          photo=[PhotoSize(photo)] if photo else None, reply_to=to)
        self.bot.messages.append(msg)
        handled = await self.dp.feed("message", msg, self.state, self.bot)
        self._flush(f"👤 ↩︎ «{text or caption}» → {handled}", start)
        return msg, handled

    async def post(self, text=None, photo=None, caption=None) -> FakeMessage:
        """Просто сообщение в чате, которое бот не видит (например, пост в группе без упоминания бота)."""
        msg = FakeMessage(self.bot, self.chat_id, self.user, self.bot._id(), text=text, caption=caption,
                          photo=[PhotoSize(photo)] if photo else None)
        self.bot.messages.append(msg)
        return msg

    async def contact(self, phone, own=True):
        start = len(self.bot.log)
        c = Contact(phone, self.user.first_name, self.user.last_name, self.user.id if own else 777)
        msg = FakeMessage(self.bot, self.chat_id, self.user, self.bot._id(), contact=c)
        handled = await self.dp.feed("message", msg, self.state, self.bot)
        self._flush(f"👤 📱 контакт {phone} → {handled}", start)
        return handled

    async def location(self, lat, lon):
        start = len(self.bot.log)
        msg = FakeMessage(self.bot, self.chat_id, self.user, self.bot._id(), location=Location(lat, lon))
        handled = await self.dp.feed("message", msg, self.state, self.bot)
        self._flush(f"👤 📍 {lat},{lon} → {handled}", start)
        return handled

    def find_button(self, label, message=None):
        candidates = [message] if message else reversed(self.bot.live(self.chat_id))
        for m in candidates:
            if isinstance(m.reply_markup, InlineKeyboardMarkup):
                for row in m.reply_markup.inline_keyboard:
                    for b in row:
                        if label in b.text and getattr(b, "callback_data", None):
                            return m, b
        raise AssertionError(f"Кнопка «{label}» не найдена")

    async def press_data(self, data, message):
        start = len(self.bot.log)
        cb = FakeCallback(self.bot, self.user, message, data)
        self.last_callback = cb
        handled = await self.dp.feed("callback_query", cb, self.state, self.bot)
        self._flush(f"👆 ({data}) → {handled}", start)
        assert cb.answers, f"callback {data} не получил answer()"
        return handled

    async def press(self, label, message=None):
        m, b = self.find_button(label, message)
        start = len(self.bot.log)
        cb = FakeCallback(self.bot, self.user, m, b.callback_data)
        self.last_callback = cb
        handled = await self.dp.feed("callback_query", cb, self.state, self.bot)
        self._flush(f"👆 [{b.text}] ({b.callback_data}) → {handled}", start)
        assert cb.answers, f"callback {b.callback_data} не получил answer()"
        return handled
