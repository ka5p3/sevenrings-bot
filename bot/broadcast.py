"""Рассылка новостей, акций и скидок всем покупателям бота.

В группе менеджеров:
  • ответьте на готовый пост командой /post — или отправьте /post и пришлите пост ответом на подсказку бота;
  • бот показывает, сколько покупателей получат пост и какая под ним будет кнопка;
  • «Отправить всем» → «Да, отправить» — бот рассылает копию поста.

Пост — одно сообщение: текст, фото, видео, GIF или файл с подписью; можно переслать пост из канала
(покупатели увидят его без «Переслано из…»). Альбом из нескольких фото уходит только первым фото.

Telegram пускает не больше ~30 сообщений в секунду — бот шлёт ~20 и ждёт, если Telegram просит паузу.
Кто заблокировал бота, тот помечается и в следующие рассылки не попадает (пока снова не напишет боту).
Если бота перезапустили посреди рассылки, он продолжит с того же места.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup, WebAppInfo

from . import keyboards as K
from . import texts as T
from .callbacks import Bcast, Menu
from .catalog import Catalog
from .db import Database

try:  # в aiogram 3 есть оба; офлайн-заглушка для тестов может их не знать
    from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
except ImportError:  # pragma: no cover
    TelegramForbiddenError = TelegramRetryAfter = type("_Never", (Exception,), {})  # type: ignore[misc,assignment]

log = logging.getLogger(__name__)

PROMPT_MARK = "📣 Пришлите пост для рассылки"
SHOP_BUTTON = "🛍 Открыть магазин"
NO_BUTTON = {"-", "нет", "без кнопки", "безкнопки", "no"}
RATE = 20               # сообщений в секунду (лимит Telegram — около 30)
PROGRESS_EVERY = 5.0    # как часто обновлять «Отправлено N из M», секунд
SAVE_EVERY = 20         # как часто запоминать, до кого дошла очередь

_lock = asyncio.Lock()          # одна рассылка за раз — иначе вдвое быстрее лимита
_tasks: set[asyncio.Task] = set()


# ------------------------------------------------------------------ кнопка под постом
@dataclass
class Button:
    text: str
    path: str = ""  # «#cat/<ключ>» или «#p/<ключ>» в мини-приложении; пусто — главная


def resolve_button(arg: str, catalog: Catalog) -> tuple[Button | None, str]:
    """Что написали после /post → кнопка под постом и пояснение для менеджера.

    /post — «Открыть магазин»; /post кольца — категория; /post ORB-16 или /post Orbit — товар;
    /post без кнопки — пост без кнопки.
    """
    q = re.sub(r"\s+", " ", (arg or "").strip())
    if not q:
        return Button(SHOP_BUTTON), ""
    low = q.lower()
    if low in NO_BUTTON:
        return None, ""
    cats = list(catalog.categories.values())
    hit = next((c for c in cats if c.name.lower() == low), None)
    if not hit and " " not in low:  # одно слово: «кольцо» → «Кольца», «серьг» → «Серьги»
        hit = next((c for c in cats if len(c.name) > 3 and (c.name.lower().startswith(low)
                    or (low.startswith(c.name.lower()[:-1]) and len(low) <= len(c.name) + 1))), None)
    if hit:
        return Button(f"🛍 Смотреть: {hit.name}"[:60], f"#cat/{hit.key}"), ""
    by_sku = [g for g in catalog.groups if any(v.sku and v.sku.lower() == low for v in g.variants)]
    found = by_sku or catalog.search(q, limit=3)
    if len(found) == 1:
        return Button("🛍 Смотреть товар", f"#p/{found[0].key}"), f"Товар: {T.h(found[0].name)}"
    reason = "нашлось несколько товаров — уточните артикул" if found else "такой категории или товара нет"
    return Button(SHOP_BUTTON), f"⚠️ «{T.h(q)}»: {reason}. Пока под постом — «{SHOP_BUTTON}»."


def customer_markup(bc: dict) -> InlineKeyboardMarkup | None:
    """Кнопка под постом у покупателя: открывает мини-приложение (или каталог в чат-версии)."""
    if not bc.get("button_text"):
        return None
    if K.WEBAPP_URL:
        btn = B(text=bc["button_text"], web_app=WebAppInfo(url=K.WEBAPP_URL + (bc.get("button_path") or "")))
    else:
        btn = B(text=bc["button_text"], callback_data=Menu(a="catalog").pack())
    return InlineKeyboardMarkup(inline_keyboard=[[btn]])


# ------------------------------------------------------------------ тексты и кнопки в группе
def _n(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _people(n: int) -> str:
    return f"{_n(n)} {T.plural(n, 'покупатель', 'покупателя', 'покупателей')}"


def _took(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60} мин {s % 60} c" if s >= 60 else f"{s} c"


def control_view(bc: dict, recipients: int, note: str = "", confirm: bool = False) -> tuple[str, InlineKeyboardMarkup | None]:
    """Текст и кнопки сообщения рассылки в группе менеджеров — по её состоянию."""
    st, bid = bc["status"], bc["id"]
    button = f"кнопка «{T.h(bc['button_text'])}»" if bc.get("button_text") else "без кнопки"
    kb = None
    if st == "draft":
        lines = [f"📣 <b>Рассылка №{bid}</b> — пост выше",
                 f"Получат: <b>{_people(recipients)}</b>",
                 f"Под постом: {button}"]
        if note:
            lines.append(note)
        if confirm:
            lines.append(f"\nОтправить пост? Его получат {_people(recipients)}. "
                         "Рассылку можно остановить, но уже отправленное не вернуть.")
            kb = [[B(text=f"✅ Да, отправить {_n(recipients)}", callback_data=Bcast(id=bid, a="go").pack())],
                  [B(text="↩️ Назад", callback_data=Bcast(id=bid, a="back").pack())]]
        else:
            lines.append("\n<i>Сменить кнопку: /post кольца — категория, /post артикул — товар, /post без кнопки.</i>")
            kb = [[B(text="📤 Отправить всем", callback_data=Bcast(id=bid, a="ask").pack())],
                  [B(text="👀 Прислать мне", callback_data=Bcast(id=bid, a="test").pack()),
                   B(text="✖️ Отмена", callback_data=Bcast(id=bid, a="cancel").pack())]]
        return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb)

    done = bc["sent"] + bc["blocked"] + bc["failed"]
    if st in ("sending", "stopping"):
        text = (f"📣 <b>Рассылка №{bid}</b> идёт\n"
                f"Отправлено {_n(done)} из {_n(bc['total'])}…" + ("\nОстанавливаю…" if st == "stopping" else ""))
        if st == "sending":
            kb = InlineKeyboardMarkup(inline_keyboard=[[B(text="⏹ Остановить", callback_data=Bcast(id=bid, a="stop").pack())]])
        return text, kb
    if st == "cancelled":
        return f"📣 Рассылка №{bid} отменена.", None
    took = _took((bc.get("finished_at") or time.time()) - (bc.get("started_at") or time.time()))
    head = {"done": f"✓ <b>Рассылка №{bid} завершена</b> за {took}",
            "stopped": f"⏹ <b>Рассылка №{bid} остановлена</b> — дошли до {_n(done)} из {_n(bc['total'])}",
            "failed": f"⚠️ <b>Рассылка №{bid} прервана</b>: {T.h(bc.get('error') or 'ошибка Telegram')}"}.get(st, f"Рассылка №{bid}")
    lines = [head, f"Доставлено: <b>{_n(bc['sent'])}</b>"]
    if bc["blocked"]:
        lines.append(f"Заблокировали бота или не начинали с ним чат: {_n(bc['blocked'])}")
    if bc["failed"]:
        lines.append(f"Не доставлено по другим причинам: {_n(bc['failed'])}")
    return "\n".join(lines), None


async def update_control(bot: Bot, db: Database, bc_id: int, note: str = "", confirm: bool = False) -> None:
    bc = db.get_broadcast(bc_id)
    if not bc or not bc.get("control_msg_id"):
        return
    text, kb = control_view(bc, db.count_recipients(), note, confirm)
    try:
        await bot.edit_message_text(text=text, chat_id=bc["chat_id"], message_id=bc["control_msg_id"], reply_markup=kb)
    except TelegramBadRequest as err:
        if "not modified" not in str(err).lower():
            log.warning("Не удалось обновить сообщение рассылки №%s: %s", bc_id, err)
    except TelegramAPIError as err:
        log.warning("Не удалось обновить сообщение рассылки №%s: %s", bc_id, err)


# ------------------------------------------------------------------ отправка
async def send_copy(bot: Bot, bc: dict, chat_id: int) -> None:
    await bot.copy_message(chat_id=chat_id, from_chat_id=bc["chat_id"], message_id=bc["message_id"],
                           reply_markup=customer_markup(bc))


def _unreachable(err: Exception) -> bool:
    """Покупатель недоступен: заблокировал бота, удалил аккаунт или ни разу не открывал чат с ботом."""
    if isinstance(err, TelegramForbiddenError):
        return True
    text = str(err).lower()
    return any(s in text for s in ("forbidden", "blocked", "deactivated", "chat not found", "initiate conversation"))


def _post_gone(err: Exception) -> bool:
    text = str(err).lower()
    return "message to copy not found" in text or "message_id_invalid" in text


def start(bot: Bot, db: Database, bc_id: int) -> asyncio.Task:
    task = asyncio.create_task(run(bot, db, bc_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def wait_all() -> None:
    """Дождаться всех идущих рассылок (для тестов и остановки бота)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


async def stop_all() -> None:
    """Остановка бота: прервать рассылки (место, где остановились, сохраняется — после запуска продолжат)."""
    for task in list(_tasks):
        task.cancel()
    if _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def resume(bot: Bot, db: Database) -> int:
    """После перезапуска бота — продолжить рассылки, которые шли."""
    pending = db.broadcasts_in_progress()
    for bc in pending:
        log.info("Продолжаю рассылку №%s с покупателя после %s", bc["id"], bc["cursor"])
        start(bot, db, bc["id"])
    return len(pending)


async def run(bot: Bot, db: Database, bc_id: int, rate: float = RATE) -> None:
    async with _lock:
        bc = db.get_broadcast(bc_id)
        if not bc or bc["status"] not in ("sending", "stopping"):
            return
        if not bc.get("started_at"):
            db.update_broadcast(bc_id, started_at=int(time.time()), total=db.count_recipients())
        counters = {k: bc[k] for k in ("sent", "blocked", "failed")}
        cursor = bc["cursor"]
        last_progress = time.monotonic()
        since_save = 0
        status, error = "done", None
        try:
            while True:
                batch = db.recipients_after(cursor)
                if not batch:
                    break
                for tg_id in batch:
                    current = db.get_broadcast(bc_id) if since_save == 0 else bc
                    if current and current["status"] == "stopping":
                        status = "stopped"
                        break
                    bc = current or bc
                    outcome = await _deliver(bot, db, bc, tg_id)
                    if outcome == "gone":
                        status, error = "failed", "пост удалили из группы — копировать нечего"
                        break
                    counters[outcome] += 1
                    cursor = tg_id
                    since_save += 1
                    if since_save >= SAVE_EVERY:
                        db.update_broadcast(bc_id, cursor=cursor, **counters)
                        since_save = 0
                    if time.monotonic() - last_progress >= PROGRESS_EVERY:
                        db.update_broadcast(bc_id, cursor=cursor, **counters)
                        since_save = 0
                        await update_control(bot, db, bc_id)
                        last_progress = time.monotonic()
                    if rate:
                        await asyncio.sleep(1 / rate)
                if status != "done":
                    break
        except asyncio.CancelledError:
            db.update_broadcast(bc_id, cursor=cursor, **counters)  # продолжим после перезапуска
            raise
        except Exception as err:  # noqa: BLE001 — рассылка не должна ронять бота
            log.exception("Рассылка №%s прервалась", bc_id)
            status, error = "failed", str(err)[:200]
        db.update_broadcast(bc_id, cursor=cursor, status=status, error=error, finished_at=int(time.time()), **counters)
        log.info("Рассылка №%s: %s, доставлено %s, недоступны %s, ошибок %s",
                 bc_id, status, counters["sent"], counters["blocked"], counters["failed"])
        await update_control(bot, db, bc_id)


async def _deliver(bot: Bot, db: Database, bc: dict, tg_id: int) -> str:
    """sent | blocked | failed | gone (пост удалён — дальше слать нечего)."""
    for _attempt in range(4):
        try:
            await send_copy(bot, bc, tg_id)
            return "sent"
        except TelegramRetryAfter as err:  # Telegram просит паузу
            await asyncio.sleep(float(getattr(err, "retry_after", 5)) + 1)
        except TelegramAPIError as err:
            if _post_gone(err):
                return "gone"
            if _unreachable(err):
                db.mark_blocked(tg_id)
                return "blocked"
            log.info("Рассылка №%s: покупатель %s не получил пост: %s", bc["id"], tg_id, err)
            return "failed"
    return "failed"
