"""Рассылка новостей и акций из группы менеджеров (эмулятор Telegram)."""
import asyncio

import pytest

from .conftest import STUBBED
from .test_flow import ADMIN_CHAT, ADMIN_ID, body, setup

pytestmark = pytest.mark.skipif(not STUBBED, reason="сценарий рассчитан на офлайн-заглушку aiogram")


@pytest.fixture
def webapp():
    from bot import keyboards as K

    K.configure("https://shop.test")
    yield
    K.configure(None)


def _customers(db, ids):
    for i in ids:
        db.touch_user(i, f"Покупатель {i}", None)


def _web_url(msg):
    btn = msg.reply_markup.inline_keyboard[0][0]
    return btn.text, btn.web_app.url


def test_resolve_button(tmp_path):
    from bot.broadcast import SHOP_BUTTON, resolve_button

    async def run():
        dp, bot, db, billz = setup(tmp_path)
        cat = dp.workflow["catalog"]
        await cat.refresh()
        rings = next(c for c in cat.categories.values() if c.name == "Кольца")
        luna = next(g for g in cat.groups if g.name == "Серьги Luna")
        assert resolve_button("", cat) == (resolve_button("", cat)[0], "") and resolve_button("", cat)[0].text == SHOP_BUTTON
        assert resolve_button("без кнопки", cat) == (None, "")
        for q in ("кольца", "Кольца", "кольцо"):
            b, note = resolve_button(q, cat)
            assert (b.text, b.path, note) == ("🛍 Смотреть: Кольца", f"#cat/{rings.key}", ""), q
        for q in ("SR-014", "sr-014", "Luna", "серьги luna"):
            b, note = resolve_button(q, cat)
            assert (b.text, b.path) == ("🛍 Смотреть товар", f"#p/{luna.key}"), q
        b, note = resolve_button("xyz", cat)
        assert b.text == SHOP_BUTTON and "такой категории или товара нет" in note
        b, note = resolve_button("серебро", cat)  # есть у нескольких товаров
        assert b.text == SHOP_BUTTON and ("несколько" in note or "нет" in note)

    asyncio.run(run())


def test_broadcast_reply_with_post_then_send_to_everyone(tmp_path, webapp):
    from bot import broadcast as BC

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        await dp.workflow["catalog"].refresh()
        _customers(db, [42, 43, 44, 45, 46])
        db.mark_blocked(46)       # заблокировал раньше — не считаем и не шлём
        bot.blocked = {45, 46}    # 45 заблокировал бота только что
        admin = Client(dp, bot, TgUser(ADMIN_ID, "Менеджер"), chat_id=ADMIN_CHAT)

        post = await admin.post(photo="FILE_sale", caption="Скидка 20% на все кольца до воскресенья!")
        _, handled = await admin.reply(post, text="/post кольца")
        assert handled == "cmd_post"
        ctrl = bot.last(ADMIN_CHAT)
        assert ctrl.reply_to_message is post  # сообщение с кнопками — ответом на сам пост
        text = body(ctrl)
        assert "Рассылка №1" in text and "Получат: 4 покупателя" in text and "«🛍 Смотреть: Кольца»" in text

        # Прислать себе — ровно так, как увидят покупатели
        await admin.press("Прислать мне", ctrl)
        mine = bot.last(ADMIN_ID)
        assert mine.caption == post.caption and mine.photo[0].file_id == "FILE_sale"
        rings = next(c for c in dp.workflow["catalog"].categories.values() if c.name == "Кольца")
        assert _web_url(mine) == ("🛍 Смотреть: Кольца", f"https://shop.test#cat/{rings.key}")

        await admin.press("Отправить всем", ctrl)
        assert "Отправить пост? Его получат 4 покупателя." in body(ctrl)
        await admin.press("Назад", ctrl)
        assert "Отправить пост?" not in body(ctrl)
        await admin.press("Отправить всем", ctrl)
        bot.flood = 1  # посреди рассылки Telegram один раз попросит подождать — бот подождёт и продолжит
        await admin.press("Да, отправить 4", ctrl)
        assert "идёт" in body(ctrl) and "Отправлено 0 из 4" in body(ctrl)
        assert "Остановить" in str(ctrl.reply_markup.inline_keyboard)
        await BC.wait_all()

        got = {m.chat.id for m in bot.messages if m.chat.id > 0 and m.caption == post.caption}
        assert got == {42, 43, 44, ADMIN_ID}  # 45 заблокировал, 46 — давно
        assert _web_url(bot.last(43))[1] == f"https://shop.test#cat/{rings.key}"
        report = body(ctrl)
        assert "Рассылка №1 завершена" in report and "Доставлено: 3" in report
        assert "Заблокировали бота или не начинали с ним чат: 1" in report
        assert ctrl.reply_markup is None
        assert db.get_user(45)["blocked"] == 1 and db.count_recipients() == 3

        # старые кнопки после рассылки ничего не делают
        await admin.press_data(f"bc:1:go", ctrl)
        assert admin.last_callback.answers[-1][0] == "Эта рассылка уже не черновик"
        assert len([m for m in bot.messages if m.chat.id == 43 and m.caption == post.caption]) == 1

        # покупатель снова написал боту — следующие рассылки до него дойдут
        db.touch_user(45, "Покупатель 45", None)
        assert db.get_user(45)["blocked"] == 0 and db.count_recipients() == 4

    asyncio.run(scenario())


def test_broadcast_prompt_flow_cancel_and_access(tmp_path, webapp):
    from bot.broadcast import PROMPT_MARK

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        _customers(db, [42, 43])
        admin = Client(dp, bot, TgUser(ADMIN_ID, "Менеджер"), chat_id=ADMIN_CHAT)

        # /post без ответа — бот просит прислать пост ответом (так он увидит его и без прав админа в группе)
        assert await admin.text("/post") == "cmd_post"
        prompt = bot.last(ADMIN_CHAT)
        assert prompt.text.startswith(PROMPT_MARK)
        _, handled = await admin.reply(prompt, text="🎄 Новогодняя коллекция уже в магазине")
        assert handled == "got_post"
        ctrl = bot.last(ADMIN_CHAT)
        assert "Получат: 2 покупателя" in body(ctrl) and "«🛍 Открыть магазин»" in body(ctrl)

        await admin.press("Отмена", ctrl)
        assert "Рассылка №1 отменена" in body(ctrl) and ctrl.reply_markup is None
        await admin.press_data("bc:1:go", ctrl)
        assert not [m for m in bot.messages if m.chat.id in (42, 43)]

        # без кнопки
        post = await admin.post(text="Мы открылись после ремонта!")
        await admin.reply(post, text="/post без кнопки")
        assert "Под постом: без кнопки" in body(bot.last(ADMIN_CHAT))

        # ответ на сообщение бота — не пост
        await admin.reply(bot.last(ADMIN_CHAT), text="/post")
        assert "на сам пост" in body(bot.last(ADMIN_CHAT))

        # чужие: участник группы не из ADMIN_IDS и покупатель в личке
        stranger = Client(dp, bot, TgUser(555, "Чужой"), chat_id=ADMIN_CHAT)
        before = len(bot.log)
        await stranger.reply(post, text="/post")
        customer = Client(dp, bot, TgUser(42, "Азиз"))
        await customer.text("/post")
        assert len(bot.log) == before
        ctrl_id = db.get_broadcast(2)["control_msg_id"]
        await stranger.press_data("bc:2:go", bot.find(ADMIN_CHAT, ctrl_id))
        assert stranger.last_callback.answers[-1] == ("Нет доступа", True)

    asyncio.run(scenario())


def test_broadcast_resume_stop_and_deleted_post(tmp_path, webapp):
    from bot import broadcast as BC

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        _customers(db, [42, 43, 44])
        admin = Client(dp, bot, TgUser(ADMIN_ID, "Менеджер"), chat_id=ADMIN_CHAT)
        post = await admin.post(text="Чёрная пятница: −30%")

        # бота перезапустили, когда рассылка дошла до 42 — продолжаем с 43
        bc = db.create_broadcast(chat_id=ADMIN_CHAT, message_id=post.message_id, button_text="🛍 Открыть магазин",
                                 button_path="", status="sending")
        db.update_broadcast(bc, cursor=42, sent=1, total=3, started_at=1)
        assert BC.resume(bot, db) == 1
        await BC.wait_all()
        assert {m.chat.id for m in bot.messages if m.text == post.text and m.chat.id > 0} == {43, 44}
        assert db.get_broadcast(bc)["status"] == "done" and db.get_broadcast(bc)["sent"] == 3

        # «Остановить» — до следующих покупателей очередь не доходит
        bc2 = db.create_broadcast(chat_id=ADMIN_CHAT, message_id=post.message_id, status="stopping")
        BC.start(bot, db, bc2)
        await BC.wait_all()
        assert db.get_broadcast(bc2)["status"] == "stopped" and db.get_broadcast(bc2)["sent"] == 0

        # пост удалили из группы — рассылка прерывается, а не «не доставлено» всем подряд
        await post.delete()
        bc3 = db.create_broadcast(chat_id=ADMIN_CHAT, message_id=post.message_id, status="sending")
        BC.start(bot, db, bc3)
        await BC.wait_all()
        st = db.get_broadcast(bc3)
        assert st["status"] == "failed" and "пост удалили" in st["error"] and st["failed"] == 0
        assert db.count_recipients() == 3  # никого не пометили заблокировавшим

    asyncio.run(scenario())
