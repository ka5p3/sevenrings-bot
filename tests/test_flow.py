"""Сквозной сценарий покупателя и менеджера на эмуляторе Telegram (запуск: pytest -s tests/test_flow.py)."""
import asyncio
from pathlib import Path

import pytest

from .conftest import STUBBED

pytestmark = pytest.mark.skipif(not STUBBED, reason="сценарий рассчитан на офлайн-заглушку aiogram")

ADMIN_CHAT = -100500
ADMIN_ID = 999


def make_settings(tmp: Path, **over):
    from bot.config import Settings

    base = dict(
        bot_token="x", admin_chat_id=ADMIN_CHAT, admin_ids=frozenset({ADMIN_ID}),
        billz_secret="s", billz_base_url="https://api-admin.billz.ai", shop_ids=(), catalog_ttl=300,
        hide_out_of_stock=True, group_variations=True, push_orders=True,
        billz_shop_id="11111111-1111-1111-1111-111111111111", billz_cashbox_id="cash-1",
        billz_payment_types={"cash": "pt-cash", "payme": "pt-payme", "click": "pt-click"},
        cashback_max_percent=100, shop_name="Seven Rings", shop_tagline="Официальный магазин · Ташкент",
        support_username="@sevenringstashkent", support_phone="+998 97 775 97 00", welcome_photo=None,
        currency="сум", delivery_enabled=True, pickup_enabled=True, pickup_address="Ташкент, ТЦ Next, 1 этаж",
        shop_names=(), loyalty_enabled=True, webapp_url=None, web_host="127.0.0.1", web_port=8080,
        db_path=tmp / "shop.db",
    )
    base.update(over)
    return Settings(**base)


def setup(tmp: Path, products=None, **over):
    from bot.app import create_dispatcher
    from bot.catalog import Catalog
    from bot.db import Database
    from bot.handlers import admin

    admin._migrated_chat.clear()

    from .fake_billz import SHOP, FakeBillz
    from .tg_emulator import FakeBot

    settings = make_settings(tmp, **over)
    billz = FakeBillz(products=products, clients={"977759700": {"id": "client-1", "balance": 45000}})
    catalog = Catalog(billz, shop_ids=(SHOP,))
    db = Database(settings.db_path)
    dp = create_dispatcher(settings=settings, db=db, billz=billz, catalog=catalog)
    return dp, FakeBot(), db, billz


def body(msg):
    from .tg_emulator import strip_html
    return strip_html(msg.body)


def test_full_customer_journey(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        user = Client(dp, bot, TgUser(42, "Азиз", "Каримов", "aziz"))
        admin = Client(dp, bot, TgUser(ADMIN_ID, "Менеджер"), chat_id=ADMIN_CHAT)

        assert await user.text("/start") == "cmd_start"
        assert "SEVEN RINGS" in body(bot.last(42))

        # --- каталог «все подряд»
        assert await user.text(T.BTN_CATALOG) == "msg_catalog"
        card = bot.last(42)
        assert card.photo and "1 / 4" in str(card.reply_markup.inline_keyboard)
        await user.press("▶️")
        assert bot.last(42) is card  # листание редактирует то же сообщение
        await user.press("▶️")
        assert "Серьги-кольца <Classic> & Co" in body(bot.last(42))  # товар без фото — текстовая карточка
        assert not bot.last(42).photo
        await user.press("▶️")
        assert bot.last(42).photo and "Сумка Mini" in body(bot.last(42))  # снова с фото
        await user.press("▶️")  # по кругу на первую
        assert "1 / 4" in str(bot.last(42).reply_markup.inline_keyboard)

        # --- категории и подкатегории
        await user.text(T.BTN_CATEGORIES)
        await user.press("Украшения")
        assert "3 товара в наличии" in body(bot.last(42))
        await user.press("Кольца")  # конечная подкатегория -> сразу товар
        card = bot.last(42)
        assert "Кольцо Orbit" in body(card) and "Размер: 16" in body(card)
        await user.press("17.5")
        assert "Размер: 17.5" in body(bot.last(42))
        await user.press("В корзину")
        assert user.last_callback.answers[-1][0] == "Добавлено в корзину ✓"
        await user.press("➕")
        assert "В корзине: 2" in str(bot.last(42).reply_markup.inline_keyboard)
        for _ in range(5):  # остаток 5 — больше не добавить
            await user.press("➕")
        assert user.last_callback.answers[-1] == ("В наличии только 5 шт", True)
        assert db.cart_qty(42, "r-17.5") == 5
        for _ in range(3):
            await user.press("➖")
        await user.press("🖼 Фото")
        assert any(e[0] == "ALBUM" for e in bot.log)
        assert "Кольцо Orbit" in body(bot.last(42))  # карточка переехала под альбом
        await user.press("К категориям")
        assert "Украшения" in body(bot.last(42))

        # --- поиск
        assert await user.text("luna") == "free_text_search"
        assert "Серьги Luna" in body(bot.last(42)) and "−12%" in body(bot.last(42))
        await user.press("В корзину")
        assert await user.text("несуществующее") == "free_text_search"
        assert "ничего не нашлось" in body(bot.last(42))

        # --- корзина
        await user.text(T.BTN_CART)
        cart_msg = bot.last(42)
        assert "Итого: 1 180 000 сум" in body(cart_msg).replace(" ", " ")
        await user.press("➕", cart_msg)
        assert "№1 · 3 шт" in str(cart_msg.reply_markup.inline_keyboard) and bot.last(42) is cart_msg
        await user.press("➖", cart_msg)
        await user.press("Оформить заказ")
        assert await user.state.get_state() == "CO:phone"
        assert await user.text(T.BTN_CANCEL) == "msg_cancel"
        assert await user.state.get_state() is None
        assert db.cart_count(42) == 3  # корзина на месте

        # --- оформление
        await user.text(T.BTN_CART)
        await user.press("Оформить заказ")
        assert await user.text("12345") == "got_phone_text"
        assert "Не получилось распознать номер" in body(bot.last(42))
        assert await user.contact("998977759700") == "got_contact"
        assert await user.state.get_state() == "CO:delivery"
        await user.press("Доставка")
        assert await user.text("дом") == "got_address"  # слишком коротко
        assert await user.location(41.311081, 69.240562) == "got_location"
        pay = bot.last(42)
        assert "Можно списать кэшбеком: 45 000 сум" in body(pay).replace(" ", " ")
        await user.press("Списать кэшбек")
        assert "К оплате: 1 135 000 сум" in body(bot.last(42)).replace(" ", " ")
        await user.press("Payme")
        assert await user.state.get_state() == "CO:confirm"
        confirm_text = body(bot.last(42)).replace(" ", " ")
        assert "Кольцо Orbit · 17.5 × 2" in confirm_text and "Итого к оплате: 1 135 000 сум" in confirm_text
        await user.press("Подтвердить заказ")
        assert "Заказ №1001 оформлен" in body(bot.last(42))
        assert db.cart_count(42) == 0 and await user.state.get_state() is None

        order = db.get_order(1001)
        assert order["cashback"] == 45000 and order["total"] == 1135000 and order["billz_client_id"] == "client-1"
        admin_msg = bot.last(ADMIN_CHAT)
        assert "Заказ №1001" in body(admin_msg) and "SR-001-175" in body(admin_msg)
        assert any(e[0] == "LOCATION" and e[1] == ADMIN_CHAT for e in bot.log)

        # --- менеджер
        stranger = Client(dp, bot, TgUser(555, "Чужой"), chat_id=ADMIN_CHAT)
        await stranger.press("Подтвердить", admin_msg)
        assert stranger.last_callback.answers[-1] == ("Нет доступа", True)
        await admin.press("Подтвердить", admin_msg)
        assert db.get_order(1001)["status"] == "confirmed"
        assert "подтверждён" in body(bot.last(42))
        await admin.press("Провести продажу в BILLZ", admin_msg)
        sale = billz.sales[-1]
        assert sale["with_cashback"] == 45000 and sale["customer_id"] == "client-1"
        assert sale["payments"] == [{"company_payment_type_id": "pt-payme", "paid_amount": 1135000, "returned_amount": 0}]
        assert sale["items"] == [("r-17.5", 2.0), ("e-1", 1.0)]
        assert db.get_order(1001)["billz_order_id"] == "billz-order-1"
        await admin.press("В пути", admin_msg)
        assert "в пути" in body(bot.last(42))
        labels = str(admin_msg.reply_markup.inline_keyboard)
        assert "Подтвердить" not in labels and "Выполнен" in labels and "Отменить" in labels
        assert "точка на карте" in admin_msg.text and "по геолокации" not in admin_msg.text

        # --- мои заказы
        await user.text(T.BTN_ORDERS)
        assert "Ваш кэшбек: 45 000 сум" in body(bot.last(42)).replace(" ", " ")
        await user.press("№1001")
        assert "Статус: 🚚 В пути" in body(bot.last(42)) and "по геолокации" in body(bot.last(42))
        await user.press("Повторить заказ")
        assert db.cart_count(42) == 3

        # --- поддержка
        await user.text(T.BTN_SUPPORT)
        assert "@sevenringstashkent" in body(bot.last(42)) and "+998 97 775 97 00" in body(bot.last(42))
        await user.press("Контакт для звонка")
        assert any(e[0] == "CONTACT" for e in bot.log)

        # --- /reload доступен только менеджерам
        assert await user.text("/reload") == "cmd_reload"
        assert "Каталог обновлён" not in body(bot.last(42))
        await admin.text("/reload")
        assert "Каталог обновлён" in body(bot.last(ADMIN_CHAT))

    asyncio.run(scenario())


def test_no_cashback_client_and_pickup(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path, delivery_enabled=False)
        user = Client(dp, bot, TgUser(77, "Мадина"), verbose=False)
        await user.text("/start")
        await user.text(T.BTN_CATALOG)
        await user.press("В корзину")
        await user.text(T.BTN_CART)
        await user.press("Оформить заказ")
        assert "шаг 1 из 2" in body(bot.last(77))
        await user.text("+998 90 123 45 67")
        assert await user.state.get_state() == "CO:payment"  # доставки нет — сразу оплата
        await user.press("💎 Кэшбек")
        text, alert = user.last_callback.answers[-1]
        assert alert and "подтвердите номер" in text  # номер введён вручную — кэшбек недоступен
        await user.press("Наличными")
        await user.press("Подтвердить заказ")
        order = db.get_order(1001)
        assert order["payment"] == "cash" and order["delivery"] == "pickup" and order["cashback"] == 0
        assert "Самовывоз: Ташкент, ТЦ Next" in body(bot.last(ADMIN_CHAT))

        # кнопка оплаты из старого сообщения после завершения оформления
        from bot.callbacks import Pay
        assert await user.press_data(Pay(m="cash").pack(), bot.last(77)) == "stale_button"

    asyncio.run(scenario())


def test_stock_changes_during_checkout(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        user = Client(dp, bot, TgUser(88, "Тимур"), verbose=False)
        catalog = dp.workflow["catalog"]
        await user.text(T.BTN_CATALOG)
        await user.press("В корзину")
        await user.text(T.BTN_CART)
        await user.press("Оформить заказ")
        await user.text("901234567")
        await user.press("Самовывоз")
        await user.press("Наличными")
        # пока покупатель думал — товар раскупили
        for v in catalog.groups[0].variants:
            v.stock = 0
        await user.press("Подтвердить заказ")
        assert "наличие изменилось" in body(bot.last(88))
        assert db.count_user_orders(88) == 0

    asyncio.run(scenario())


def test_broken_photo_falls_back_to_text(tmp_path):
    from bot import texts as T

    from .fake_billz import CAT_RINGS, product
    from .tg_emulator import Client, TgUser

    async def scenario():
        broken = product("z-1", "Кольцо Broken", 100000, 3, [CAT_RINGS], photos=1)
        broken["photos"][0]["photo_url"] = "https://cdn.billz.test/broken/0.jpg"
        dp, bot, db, billz = setup(tmp_path, products=[broken])
        user = Client(dp, bot, TgUser(99, "Лола"), verbose=False)
        await user.text(T.BTN_CATALOG)
        assert "Кольцо Broken" in body(bot.last(99)) and not bot.last(99).photo

    asyncio.run(scenario())


def test_loyalty_registration_new_client(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        user = Client(dp, bot, TgUser(55, "Мадина", "Юсупова"), verbose=False)
        await user.text("/start")
        assert await user.text(T.BTN_CASHBACK) == "msg_loyalty"
        assert "Программа лояльности" in body(bot.last(55))
        assert await user.contact("+998 90 123 45 67", own=False) == "reg_contact"
        assert "свой номер" in body(bot.last(55))  # чужой контакт не принимаем
        await user.contact("998901234567")
        assert await user.state.get_state() == "Reg:first"
        await user.text("Мадина")
        assert await user.text(T.LOYALTY_SKIP) == "reg_last"
        assert billz.created == ("Мадина", "", "+998901234567")
        card = body(bot.last(55)).replace("\u00a0", " ")
        assert "Готово, Мадина!" in card and "На счёте: 0 сум" in card
        assert db.get_user(55)["billz_client_id"] == "client-new-2"
        # повторный вход — сразу карта, без регистрации; баланс по id (поиском клиента ещё не видно)
        billz.pending["901234567"]["balance"] = 12000
        dp.workflow["cashback_cache"]._data.clear()
        await user.text(T.BTN_CASHBACK)
        assert "На счёте: 12 000 сум" in body(bot.last(55)).replace("\u00a0", " ")

    asyncio.run(scenario())


def test_loyalty_existing_client_is_linked(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        user = Client(dp, bot, TgUser(56, "Азиз"), verbose=False)
        await user.text(T.BTN_CASHBACK)
        await user.contact("998977759700")
        assert billz.created is None  # дубль не создаём
        assert db.get_user(56)["billz_client_id"] == "client-1"
        assert "На счёте: 45 000 сум" in body(bot.last(56)).replace("\u00a0", " ")
        assert await user.state.get_state() is None

    asyncio.run(scenario())


def test_group_chat_is_quiet_and_join_notice(tmp_path):
    from .tg_emulator import Chat, Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path)
        member = Client(dp, bot, TgUser(77, "Менеджер"), chat_id=ADMIN_CHAT, verbose=False)
        assert await member.text("привет всем") is None  # бот не ищет товары по сообщениям группы
        assert await member.text("/start") is None
        assert await member.text("/id") == "cmd_id"
        assert str(ADMIN_CHAT) in body(bot.last(ADMIN_CHAT))

        class Event:
            pass

        event = Event()
        event.chat = Chat(ADMIN_CHAT, "7rings заказы")
        event.new_chat_member = type("M", (), {"status": "member"})()
        event.bot = bot
        assert await dp.feed("my_chat_member", event, member.state, bot) == "bot_added_to_group"
        text = body(bot.last(ADMIN_CHAT))
        assert "7rings заказы" in text and "Новые заказы будут приходить сюда" in text

    asyncio.run(scenario())


def test_delivery_without_pickup(tmp_path):
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path, pickup_enabled=False)
        user = Client(dp, bot, TgUser(66, "Шахзода"), verbose=False)
        await user.text(T.BTN_CATALOG)
        await user.press("В корзину")
        await user.text(T.BTN_CART)
        await user.press("Оформить заказ")
        await user.text("901112233")
        assert await user.state.get_state() == "CO:address"  # выбора «самовывоз» нет
        await user.text("Чиланзар, 9 квартал, дом 5")
        await user.press("Наличными")
        await user.press("Подтвердить заказ")
        assert db.get_order(1001)["delivery"] == "delivery"

    asyncio.run(scenario())


def test_order_survives_group_upgrade(tmp_path):
    from aiogram.exceptions import TelegramMigrateToChat

    from bot import texts as T

    from .tg_emulator import Client, TgUser

    async def scenario():
        dp, bot, db, billz = setup(tmp_path, delivery_enabled=False)
        original = bot.send_message

        async def send_message(chat_id, text, reply_markup=None, **kw):
            if chat_id == ADMIN_CHAT:
                raise TelegramMigrateToChat("group upgraded", migrate_to_chat_id=-1009999)
            return await original(chat_id, text, reply_markup=reply_markup)

        bot.send_message = send_message
        user = Client(dp, bot, TgUser(91, "Камила"), verbose=False)
        await user.text(T.BTN_CATALOG)
        await user.press("В корзину")
        await user.text(T.BTN_CART)
        await user.press("Оформить заказ")
        await user.text("901234567")
        await user.press("Наличными")
        await user.press("Подтвердить заказ")
        assert "Заказ №1001" in body(bot.last(-1009999))
        assert db.get_order(1001)["admin_chat_id"] == -1009999

    asyncio.run(scenario())


def test_admin_chat_id_resolves_supergroup_form(tmp_path):
    from aiogram.exceptions import TelegramBadRequest

    from bot.handlers import admin

    from .tg_emulator import FakeBot

    async def scenario():
        admin._migrated_chat.clear()
        settings = make_settings(tmp_path, admin_chat_id=-5605056497)
        bot = FakeBot()

        async def get_chat(chat_id):
            if chat_id != -1005605056497:
                raise TelegramBadRequest("chat not found")
            return type("Chat", (), {"title": "7rings заказы"})()

        bot.get_chat = get_chat
        await admin.resolve_admin_chat(bot, settings)
        assert admin.admin_chat(settings) == -1005605056497

        admin._migrated_chat.clear()

        async def get_basic(chat_id):
            return type("Chat", (), {"title": "7rings заказы"})()

        bot.get_chat = get_basic
        await admin.resolve_admin_chat(bot, settings)
        assert admin.admin_chat(settings) == -5605056497

    asyncio.run(scenario())


def test_webapp_mode_points_chat_buttons_to_mini_app(tmp_path):
    from bot import keyboards as K
    from bot import texts as T

    from .tg_emulator import Client, TgUser

    def web_url(msg):
        return msg.reply_markup.inline_keyboard[0][0].web_app.url

    async def scenario():
        dp, bot, db, billz = setup(tmp_path, webapp_url="https://shop.test")
        K.configure("https://shop.test")
        try:
            # новый клиент: одно приветствие с кнопкой магазина, клавиатуру снимать не нужно
            new = Client(dp, bot, TgUser(77, "Нигора"), verbose=False)
            await new.text("/start")
            welcome = bot.last(77)
            assert "Открыть магазин" in body(welcome) and web_url(welcome) == "https://shop.test"
            menu = next(e for e in bot.log if e[0] == "MENU_BUTTON")
            assert menu[1] == 77 and menu[2].web_app.url == "https://shop.test"

            # клиент чат-версии: один раз текст со снятием клавиатуры (не удаляется) и следом кнопка
            db.touch_user(78, "Старый клиент", None)
            old = Client(dp, bot, TgUser(78, "Старый"), verbose=False)
            await old.text(T.BTN_CART)  # кнопка со старой клавиатуры
            sent = [m for m in bot.messages if m.chat.id == 78]
            assert type(sent[-2].reply_markup).__name__ == "ReplyKeyboardRemove"
            assert web_url(sent[-1]) == "https://shop.test#cart"
            assert not any(e[0] == "DELETE" and e[1] == 78 for e in bot.log)

            count = len([m for m in bot.messages if m.chat.id == 78])
            await old.text(T.BTN_ORDERS)  # клавиатура уже снята — одно сообщение
            sent = [m for m in bot.messages if m.chat.id == 78]
            assert len(sent) == count + 1 and web_url(sent[-1]) == "https://shop.test#profile/orders"
        finally:
            K.configure(None)

    asyncio.run(scenario())
