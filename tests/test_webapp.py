"""API мини-приложения: подпись Telegram, заказ, кэшбек, регистрация."""
import asyncio
import json
import time

import pytest

from .conftest import STUBBED

pytestmark = pytest.mark.skipif(not STUBBED, reason="использует офлайн-заглушку aiogram")

TOKEN = "123456:TEST-TOKEN"


def test_init_data_signature():
    from bot.webapp.auth import sign_init_data, validate_init_data

    user = {"id": 42, "first_name": "Азиз"}
    fields = {"auth_date": str(int(time.time())), "query_id": "AAE", "user": json.dumps(user, ensure_ascii=False)}
    good = sign_init_data(fields, TOKEN)
    assert validate_init_data(good, TOKEN)["first_name"] == "Азиз"
    assert validate_init_data(good, "999:OTHER") is None  # чужой токен
    assert validate_init_data(good.replace("42", "43"), TOKEN) is None  # подмена пользователя
    old = sign_init_data({**fields, "auth_date": str(int(time.time()) - 3 * 86400)}, TOKEN)
    assert validate_init_data(old, TOKEN) is None  # просрочено
    assert validate_init_data("", TOKEN) is None


def _ctx(tmp_path, **over):
    from bot.catalog import Catalog
    from bot.db import Database
    from bot.handlers import admin
    from bot.services import CashbackCache

    from .fake_billz import SHOP, FakeBillz
    from .test_flow import make_settings
    from .tg_emulator import FakeBot

    admin._migrated_chat.clear()
    settings = make_settings(tmp_path, bot_token=TOKEN, pickup_enabled=False, **over)
    billz = FakeBillz(clients={"977759700": {"id": "client-1", "balance": 45000}})
    catalog = Catalog(billz, shop_ids=(SHOP,))
    asyncio.run(catalog.refresh())
    return dict(settings=settings, db=Database(settings.db_path), billz=billz, catalog=catalog,
                cashback_cache=CashbackCache(), bot=FakeBot())


def test_catalog_payload_shape(tmp_path):
    from bot.webapp.logic import catalog_payload

    ctx = _ctx(tmp_path)
    data = catalog_payload(ctx["catalog"], ctx["settings"])
    orbit = next(p for p in data["products"] if p["n"] == "Кольцо Orbit")
    assert orbit["vn"] == "Размер" and [v["l"] for v in orbit["v"]] == ["16", "17.5", "18"]
    rings = next(c for c in data["categories"] if c["n"] == "Кольца")
    jewelry = next(c for c in data["categories"] if c["n"] == "Украшения")
    assert rings["p"] == jewelry["k"] and orbit["k"] and rings["k"] in orbit["c"] and jewelry["k"] in orbit["c"]
    assert data["support"]["username"] == "@sevenringstashkent" and data["pickup"] is False
    assert all(p["t"] == 0 for p in data["products"])  # без хранилища дат появления нет
    json.dumps(data, ensure_ascii=False)


def test_place_order_and_cashback_rules(tmp_path):
    from bot.webapp.logic import ApiError, me_payload, place_order

    ctx = _ctx(tmp_path)
    cat, db = ctx["catalog"], ctx["db"]
    v175 = cat.variant_by_id["r-17.5"]
    luna = cat.variant_by_id["e-1"]
    tg_user = {"id": 42, "first_name": "Азиз", "username": "aziz"}
    kw = {k: ctx[k] for k in ("db", "catalog", "billz", "cashback_cache", "settings", "bot")}

    async def run():
        base = {"items": [{"v": v175.key, "q": 2}, {"v": luna.key, "q": 1}], "phone": "+998 97 775 97 00",
                "name": "Азиз", "address": "Юнусабад, 4 квартал, дом 12", "payment": "payme"}

        # номер не подтверждён — кэшбек нельзя
        with pytest.raises(ApiError) as e:
            await place_order(42, tg_user, {**base, "use_cashback": True}, **kw)
        assert e.value.code == "cashback_unavailable"

        db.touch_user(42, "Азиз", "aziz")
        db.update_user(42, phone="+998977759700", phone_verified=1)
        me = await me_payload(42, tg_user, db=db, billz=ctx["billz"], cashback_cache=ctx["cashback_cache"])
        assert me["cashback"] == {"registered": True, "balance": 45000, "unavailable": False} and me["user"]["phone_verified"]

        # больше, чем есть в наличии
        with pytest.raises(ApiError) as e:
            await place_order(42, tg_user, {**base, "items": [{"v": v175.key, "q": 99}]}, **kw)
        assert e.value.status == 409 and e.value.extra["items"][0]["stock"] == 5

        with pytest.raises(ApiError) as e:
            await place_order(42, tg_user, {**base, "address": "дом"}, **kw)
        assert e.value.code == "bad_address"

        res = await place_order(42, tg_user, {**base, "use_cashback": True, "comment": "Позвонить заранее"}, **kw)
        assert res == {"order_id": 1001, "subtotal": 1180000, "cashback": 45000, "total": 1135000,
                       "payment": "payme", "payment_url": None}
        order = db.get_order(1001)
        assert order["comment"] == "Позвонить заранее" and order["delivery"] == "delivery"
        bot = ctx["bot"]
        assert "Заказ №1001" in bot.last(-100500).text and "Позвонить заранее" in bot.last(-100500).text
        assert "Заказ №1001 оформлен" in bot.last(42).text

        me = await me_payload(42, tg_user, db=db, billz=ctx["billz"], cashback_cache=ctx["cashback_cache"])
        assert me["orders"][0]["id"] == 1001 and me["orders"][0]["status_label"] == "Новый"

    asyncio.run(run())


def test_register_from_webapp(tmp_path):
    from bot.webapp.logic import ApiError, register_loyalty

    ctx = _ctx(tmp_path)
    db, billz = ctx["db"], ctx["billz"]
    tg_user = {"id": 7, "first_name": "Мадина"}

    async def run():
        db.touch_user(7, "Мадина", None)
        with pytest.raises(ApiError) as e:
            await register_loyalty(7, tg_user, {"first_name": "Мадина"}, db=db, billz=billz,
                                   cashback_cache=ctx["cashback_cache"])
        assert e.value.code == "need_phone"
        db.update_user(7, phone="+998901234567", phone_verified=1)
        me = await register_loyalty(7, tg_user, {"first_name": "Мадина", "last_name": "Юсупова"}, db=db,
                                    billz=billz, cashback_cache=ctx["cashback_cache"])
        assert billz.created == ("Мадина", "Юсупова", "+998901234567")
        assert me["cashback"] == {"registered": True, "balance": 0, "unavailable": False}

    asyncio.run(run())


def test_product_type_from_name():
    from bot.webapp.subcats import product_type

    assert product_type("СЕРЬГИ ПУСЕТЫ ЗОЛ") == "Серьги"
    assert product_type("ЦЕПОЧКА НА ЛЕСКЕ КУЛОН ЦВЕТОК") == "Цепочки"  # первое слово важнее
    assert product_type("КУЛОНЫ БУКВЫ") == "Кулоны"
    assert product_type("ПАЛЬТО-ПИДЖАК КЛАССИЧЕСКОЕ АЙВОРИ") == "Пальто"
    assert product_type("ВЯЗАНЫЙ СВИТЕР ОБЪЁМНЫЙ") == "Свитеры"  # прилагательное пропускаем
    assert product_type("КРАБИКИ МИНИ НАБОР") == "Крабы"
    assert product_type("250.000") is None


def test_split_by_type_rules():
    from bot.webapp.subcats import OTHER, split_by_type

    names = {f"s{i}": "СЕРЬГИ КОЛЬЦА" for i in range(5)}
    names |= {f"c{i}": "ЦЕПОЧКА ТОНКАЯ" for i in range(3)}
    names |= {"w": "ЧАСЫ ЖЕНСКИЕ", "x": "250.000"}
    parts = split_by_type(names)
    assert list(parts) == ["Серьги", "Цепочки", OTHER]  # по размеру, «Другое» в конце
    assert sorted(parts[OTHER]) == ["w", "x"]  # одиночный тип и неузнанное — в «Другое»

    assert split_by_type({f"n{i}": "НОСКИ ХЛОПОК" for i in range(20)}) is None  # один тип
    assert split_by_type({f"s{i}": "СЕРЬГИ" for i in range(3)} | {"c": "ЦЕПОЧКА", "d": "ЦЕПЬ"}) is None  # мало
    mixed = {f"q{i}": f"ЧЁРНАЯ ВЕЩЬ {i}" for i in range(6)} | {f"s{i}": "СУМКА" for i in range(3)}
    mixed |= {f"r{i}": "РУБАШКА" for i in range(3)}
    assert split_by_type(mixed) is None  # словарь узнал меньше 60%


def test_catalog_payload_adds_type_subcategories_only_without_billz_ones(tmp_path):
    from bot.catalog import Catalog
    from bot.webapp.logic import catalog_payload

    from .fake_billz import CAT_EARRINGS, SHOP, FakeBillz, product
    from .test_flow import make_settings

    flat = [product(f"e{i}", f"СЕРЬГИ МОДЕЛЬ {i}", 100000, 2, [CAT_EARRINGS], photos=1) for i in range(5)]
    flat += [product(f"k{i}", f"КУЛОН МОДЕЛЬ {i}", 90000, 1, [CAT_EARRINGS], photos=1) for i in range(4)]
    billz = FakeBillz(products=flat, categories=[{"id": CAT_EARRINGS, "name": "УКРАШЕНИЯ", "subRows": []}])
    catalog = Catalog(billz, shop_ids=(SHOP,))
    asyncio.run(catalog.refresh())
    data = catalog_payload(catalog, make_settings(tmp_path))
    root = next(c for c in data["categories"] if c["n"] == "УКРАШЕНИЯ")
    subs = [c for c in data["categories"] if c["p"] == root["k"]]
    assert [(c["n"], c["c"], c.get("auto")) for c in subs] == [("Серьги", 5, True), ("Кулоны", 4, True)]
    earring = next(p for p in data["products"] if p["n"] == "СЕРЬГИ МОДЕЛЬ 0")
    assert root["k"] in earring["c"] and subs[0]["k"] in earring["c"] and subs[1]["k"] not in earring["c"]

    # настоящие подкатегории BILLZ важнее: у «Украшений» из фейковых данных они есть — авто не добавляем
    billz2 = FakeBillz()
    catalog2 = Catalog(billz2, shop_ids=(SHOP,))
    asyncio.run(catalog2.refresh())
    data2 = catalog_payload(catalog2, make_settings(tmp_path))
    jewelry_key = next(c["k"] for c in data2["categories"] if c["n"] == "Украшения")
    assert all(not c.get("auto") for c in data2["categories"] if c["p"] == jewelry_key)



def test_profile_does_not_offer_joining_when_billz_is_down(tmp_path):
    from bot.webapp.logic import me_payload

    ctx = _ctx(tmp_path)
    db, billz = ctx["db"], ctx["billz"]
    tg_user = {"id": 9, "first_name": "К"}
    db.touch_user(9, "К", None)
    db.update_user(9, phone="+998990008548", phone_verified=1)

    async def down(phone):
        raise RuntimeError("BILLZ недоступен")

    async def run():
        billz.get_cashback_balance = down
        me = await me_payload(9, tg_user, db=db, billz=billz, cashback_cache=ctx["cashback_cache"])
        assert me["cashback"] == {"registered": False, "balance": None, "unavailable": True}
        del billz.get_cashback_balance  # BILLZ снова отвечает: клиента нет — тогда предлагаем вступить
        me = await me_payload(9, tg_user, db=db, billz=billz, cashback_cache=ctx["cashback_cache"])
        assert me["cashback"] == {"registered": False, "balance": 0, "unavailable": False}

    asyncio.run(run())
