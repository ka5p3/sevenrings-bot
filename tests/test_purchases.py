"""История покупок из BILLZ: разбор отчёта, фоновая загрузка, профиль; оплата кэшбеком с доплатой."""
import asyncio
from datetime import datetime

import pytest

from .conftest import STUBBED
from .fake_billz import purchase

pytestmark = pytest.mark.skipif(not STUBBED, reason="использует офлайн-заглушку aiogram")


def _ts(*args) -> float:
    from bot.purchases import TZ

    return datetime(*args, tzinfo=TZ).timestamp()


def test_parse_time_formats():
    from bot.purchases import parse_time

    assert parse_time("2026-08-01 14:23:11").isoformat() == "2026-08-01T14:23:11+05:00"  # местное время
    assert parse_time("2026-08-01T09:23:11Z").isoformat() == "2026-08-01T14:23:11+05:00"
    assert parse_time("2026-08-01T14:23:11.123456789+05:00").isoformat() == "2026-08-01T14:23:11+05:00"
    assert parse_time("2026-08-01T21:10:00+0300").isoformat() == "2026-08-01T23:10:00+05:00"
    assert parse_time("01.08.2026 14:23").isoformat() == "2026-08-01T14:23:00+05:00"
    assert parse_time("2026-08-01").isoformat() == "2026-08-01T00:00:00+05:00"
    assert parse_time("") is None and parse_time("вчера") is None and parse_time("2026-13-01") is None


def _rows():
    return [
        purchase("o1", "2026-12-09 18:30:00", "r-16", "КОЛЬЦО ORBIT 16", 1, 450000, number="1201"),
        purchase("o1", "2026-12-09 18:30:00", "e-1", "СЕРЬГИ LUNA", 2, 560000, number="1201", gross=640000),
        # другая карта с тем же номером — покупка всё равно её
        purchase("o2", "2026-11-02 11:00:00", "b-1", "СУМКА MINI", 1, 890000, customer="card-2",
                 phones=("998977759700",)),
        # чужая покупка
        purchase("o3", "2026-12-01 12:00:00", "x-9", "ЧУЖОЕ", 1, 100, customer="client-2", phones=("+998901234567",)),
        # возврат без телефона в строке — находится по карте
        purchase("o4", "2026-12-05 12:00:00", "e-1", "СЕРЬГИ LUNA", 0, -280000, order_type="RETURN", returned=1,
                 phones=None),
        purchase("o8", "2025-12-11 10:00:00", "r-16", "КОЛЬЦО ORBIT 16", 1, 1000),  # первый день периода
        purchase("o9", "2025-01-01 10:00:00", "old", "СТАРОЕ", 1, 5),  # вне периода
    ]


def test_sync_full_then_recent_days_without_duplicates(tmp_path):
    from bot.db import Database
    from bot.purchases import STATE_KEY, PurchaseSync

    from .fake_billz import FakeBillz

    db = Database(tmp_path / "shop.db")
    billz = FakeBillz(purchases=_rows())
    clock = [_ts(2026, 12, 10, 12, 0)]
    sync = PurchaseSync(billz, db, days=365, clock=lambda: clock[0])

    async def run():
        assert await sync.sync_once() == 6
        assert billz.purchase_windows == [("2025-12-11", "2026-12-10")]  # первый раз — весь год
        assert db.kv_get(STATE_KEY)["since"] == "2025-12-11"

        billz.purchases.append(purchase("o5", "2026-12-10 11:40:00", "b-1", "СУМКА MINI", 1, 890000))
        clock[0] += 600
        assert await sync.sync_once() == 3  # o1 ×2 и o5
        assert billz.purchase_windows[-1] == ("2026-12-08", "2026-12-10")  # дальше — последние дни с запасом
        assert db.count_purchase_rows() == 7  # чек o1 не задвоился

        clock[0] += 86400  # раз в сутки — весь период заново, старше года — убираем
        await sync.sync_once()
        assert billz.purchase_windows[-1] == ("2025-12-12", "2026-12-11")
        assert db.count_purchase_rows() == 6 and db.kv_get(STATE_KEY)["since"] == "2025-12-12"

    asyncio.run(run())


def test_sync_error_is_remembered_and_keeps_old_data(tmp_path):
    from bot.db import Database
    from bot.purchases import STATE_KEY, PurchaseSync, purchases_view

    from .fake_billz import FakeBillz

    db = Database(tmp_path / "shop.db")
    billz = FakeBillz(purchases=_rows())

    async def broken(*a, **k):
        raise RuntimeError("BILLZ 403: нет прав на отчёты")
        yield  # noqa: unreachable — это async-генератор

    view = dict(enabled=True, verified=True, phone="+998977759700", client_ids=["client-1"])
    assert purchases_view(db, **view)["state"] == "loading"
    sync = PurchaseSync(billz, db, clock=lambda: _ts(2026, 12, 10, 12, 0))
    billz.iter_customer_purchases = broken

    async def run():
        with pytest.raises(RuntimeError):
            await sync.sync_once()

    asyncio.run(run())
    sync._remember_error(RuntimeError("BILLZ 403: нет прав на отчёты"))
    assert purchases_view(db, **view)["state"] == "error"
    db.kv_set(STATE_KEY, {**db.kv_get(STATE_KEY), "synced_at": 1})  # раньше загружалось — показываем, что есть
    assert purchases_view(db, **view)["state"] == "ok"
    assert purchases_view(db, **{**view, "enabled": False}) == {"state": "off"}


def test_profile_shows_only_own_purchases_grouped_by_receipt(tmp_path):
    from bot.catalog import short_key
    from bot.purchases import PurchaseSync
    from bot.webapp.logic import me_payload

    from .test_webapp import _ctx

    ctx = _ctx(tmp_path)
    db, billz = ctx["db"], ctx["billz"]
    billz.purchases = _rows()
    tg_user = {"id": 42, "first_name": "Азиз"}
    kw = dict(db=db, billz=billz, cashback_cache=ctx["cashback_cache"], settings=ctx["settings"])

    async def run():
        db.touch_user(42, "Азиз", None)
        db.update_user(42, phone="+998977759700", phone_verified=0)
        me = await me_payload(42, tg_user, **kw)
        assert me["purchases"] == {"state": "need_phone"}  # номер набран вручную — чужие чеки не показываем

        db.update_user(42, phone_verified=1)
        me = await me_payload(42, tg_user, **kw)
        assert me["purchases"]["state"] == "loading"

        await PurchaseSync(billz, db, clock=lambda: _ts(2026, 12, 10, 12, 0)).sync_once()
        me = await me_payload(42, tg_user, **kw)
        p = me["purchases"]
        assert p["state"] == "ok" and p["since"] == "2025-12-11"
        assert [r["id"] for r in p["list"]] == ["o1", "o4", "o2", "o8"]  # новые сверху, чужого o3 нет
        o1 = p["list"][0]
        assert o1["no"] == "1201" and o1["kind"] == "sale" and o1["shop"] == "7rings" and o1["total"] == 1010000
        assert [(i["n"], i["q"], i["s"]) for i in o1["items"]] == [("КОЛЬЦО ORBIT 16", 1, 450000),
                                                                    ("СЕРЬГИ LUNA", 2, 560000)]
        assert o1["items"][0]["v"] == short_key("r-16") == ctx["catalog"].variant_by_id["r-16"].key  # ссылка на товар
        ret = p["list"][1]
        assert ret["kind"] == "return" and ret["total"] == 280000 and ret["items"][0]["q"] == 1

    asyncio.run(run())


def test_cashback_plus_payment_for_the_rest(tmp_path):
    from bot.webapp.logic import ApiError, place_order

    from .test_webapp import _ctx

    ctx = _ctx(tmp_path)
    cat, db = ctx["catalog"], ctx["db"]
    tg_user = {"id": 42, "first_name": "Азиз"}
    kw = {k: ctx[k] for k in ("db", "catalog", "billz", "cashback_cache", "settings", "bot")}
    base = {"items": [{"v": cat.variant_by_id["e-1"].key, "q": 1}], "phone": "+998 97 775 97 00", "name": "Азиз",
            "address": "Юнусабад, 4 квартал, дом 12", "use_cashback": True}
    db.touch_user(42, "Азиз", None)
    db.update_user(42, phone="+998977759700", phone_verified=1)

    async def run():
        # кэшбека 45 000 на заказ 280 000 не хватает — остаток без способа оплаты не принимаем
        with pytest.raises(ApiError) as e:
            await place_order(42, tg_user, {**base, "payment": ""}, **kw)
        assert e.value.code == "bad_payment" and "остаток 235 000 сум" in e.value.message.replace("\xa0", " ")
        assert e.value.extra == {"cashback": 45000}

        res = await place_order(42, tg_user, {**base, "payment": "cash"}, **kw)
        assert (res["cashback"], res["total"], res["payment"]) == (45000, 235000, "cash")
        admin = ctx["bot"].last(-100500).text.replace("\xa0", " ")
        assert "Оплата: 💎 Кэшбеком + 💵 Наличными при получении" in admin
        assert "Кэшбек: −45 000 сум" in admin and "К оплате: 235 000 сум" in admin

    asyncio.run(run())


def test_payment_label():
    from bot.texts import payment_label

    assert payment_label("payme") == "💳 Payme"
    assert payment_label("click", 1000) == "💎 Кэшбеком + 💳 Click"
    assert payment_label("cashback", 280000) == "💎 Кэшбеком"
