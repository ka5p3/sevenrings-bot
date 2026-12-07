import asyncio

import pytest

from bot import texts as T
from bot.catalog import ROOT, Catalog, parse_product
from bot.db import Database
from bot.services import cart_lines, cart_total, max_cashback, normalize_phone, order_items, pretty_phone

from .fake_billz import CAT_BAGS, CAT_JEWELRY, CAT_RINGS, PRODUCTS, SHOP, FakeBillz


@pytest.fixture
def catalog():
    c = Catalog(FakeBillz(), shop_ids=(SHOP,))
    asyncio.run(c.refresh())
    return c


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def test_parse_product_promo_and_photos():
    v = parse_product(next(p for p in PRODUCTS if p["id"] == "e-1"))
    assert v.price == 280000 and v.old_price == 320000
    assert v.photos == ["https://cdn.billz.test/e-1/0.jpg"]
    assert parse_product(next(p for p in PRODUCTS if p["id"] == "x-1")) is None  # нет цены


def test_catalog_filters_and_groups(catalog):
    names = [g.name for g in catalog.groups]
    assert "Закончился" not in names and "Без цены" not in names and "Другой магазин" not in names
    orbit = next(g for g in catalog.groups if g.name == "Кольцо Orbit")
    # 19-й размер закончился, остальные отсортированы по-человечески
    assert [v.label for v in orbit.variants] == ["16", "17.5", "18"]
    assert orbit.has_choice and orbit.photos


def test_category_tree(catalog):
    roots = [c.name for c in catalog.children_of(ROOT)]
    assert roots == ["Аксессуары", "Украшения"]  # «Пустая» скрыта
    jewelry = next(c for c in catalog.categories.values() if c.id == CAT_JEWELRY)
    assert len(jewelry.groups) == 3  # кольцо + 2 серьги — из подкатегорий
    assert [c.name for c in catalog.children_of(jewelry.key)] == ["Кольца", "Серьги"]
    rings = catalog.categories[CAT_RINGS]
    assert catalog.parent_key(rings.key) == jewelry.key
    assert len(catalog.scope_groups("c" + rings.key)) == 1
    bags = catalog.categories[CAT_BAGS]
    assert [g.name for g in catalog.scope_groups("c" + bags.key)] == ["Сумка Mini"]


def test_tree_from_products_only():
    c = Catalog(FakeBillz(categories=[]), shop_ids=(SHOP,))
    asyncio.run(c.refresh())
    assert len(c.children_of(ROOT)) == 3  # кольца, серьги, сумки как корни


def test_search(catalog):
    assert [g.name for g in catalog.search("orbit")] == ["Кольцо Orbit"]
    assert [g.name for g in catalog.search("SR-014")] == ["Серьги Luna"]
    assert catalog.search("нет такого") == []


def test_callback_data_fits_telegram_limit(catalog):
    from bot.callbacks import Card, CardQty

    for g in catalog.groups:
        for v in g.variants:
            for cat in catalog.categories.values():
                assert len(CardQty(s="c" + cat.key, i=9999, k=v.key, d=-1).pack().encode()) <= 64
                assert len(Card(s="c" + cat.key, i=9999, k=v.key).pack().encode()) <= 64


def test_cart_and_order(catalog, db):
    uid = 42
    orbit = next(g for g in catalog.groups if g.name == "Кольцо Orbit")
    v16 = orbit.variants[0]
    db.cart_add(uid, v16.id, 1, max_qty=v16.stock)
    db.cart_add(uid, v16.id, 1, max_qty=v16.stock)
    db.cart_add(uid, v16.id, 1, max_qty=v16.stock)  # остаток 2 — дальше не растёт
    assert db.cart_qty(uid, v16.id) == 2
    db.cart_set(uid, "e-1", 1)
    db.cart_set(uid, "ghost", 1)  # товар пропал из BILLZ
    lines = cart_lines(db, catalog, uid)
    assert [ln.available for ln in lines] == [True, True, False]
    assert cart_total(lines) == 2 * 450000 + 280000
    items = order_items(lines)
    assert len(items) == 2 and items[0]["label"] == "16"

    oid = db.create_order(tg_id=uid, name="Тест", phone="+998 90 123 45 67", delivery="pickup", address="",
                          payment="cash", items=items, subtotal=1180000, cashback=0, total=1180000)
    assert oid == 1001
    assert db.get_order(oid)["items"][0]["name"] == "Кольцо Orbit"
    assert db.count_user_orders(uid) == 1


def test_stock_drop_caps_cart(catalog, db):
    uid = 7
    db.cart_set(uid, "r-17.5", 5)
    catalog.variant_by_id["r-17.5"].stock = 2
    lines = cart_lines(db, catalog, uid)
    assert lines[0].capped and lines[0].qty == 2 and db.cart_qty(uid, "r-17.5") == 2


def test_phone_and_money():
    assert normalize_phone("97 775 97 00") == "+998977759700"
    assert normalize_phone("+998 (97) 775-97-00") == "+998977759700"
    assert normalize_phone("12345") is None
    assert pretty_phone("+998977759700") == "+998 97 775 97 00"
    assert T.money(1350000) == "1 350 000 сум"
    assert max_cashback(45000, 1000000) == 45000
    assert max_cashback(45000, 30000) == 30000
    assert max_cashback(45000, 100000, max_percent=20) == 20000


def test_html_is_escaped(catalog):
    g = next(g for g in catalog.groups if "Classic" in g.name)
    text = T.product_card(g, g.variants[0], "сум", 0)
    assert "&lt;Classic&gt; &amp; Co" in text


def test_ensure_fresh_serves_cache_and_survives_billz_outage():
    billz = FakeBillz()
    c = Catalog(billz, shop_ids=(SHOP,), ttl=300)
    asyncio.run(c.ensure_fresh())
    asyncio.run(c.ensure_fresh())
    assert billz.calls.count("products") == 1  # второй раз — из кэша

    async def boom():
        raise RuntimeError("BILLZ down")

    billz.get_products = boom
    c.updated_at -= 300 * 3 + 1  # фон давно не обновлял
    asyncio.run(c.ensure_fresh())  # не падает — показываем старые данные
    assert c.groups

    empty = Catalog(billz, shop_ids=(SHOP,))
    with pytest.raises(RuntimeError):
        asyncio.run(empty.ensure_fresh())  # данных нет совсем — ошибка наружу


def test_shop_filter_by_name():
    every = Catalog(FakeBillz())
    asyncio.run(every.refresh())
    assert "Другой магазин" in [g.name for g in every.groups]
    only_store = Catalog(FakeBillz(), shop_names=("7RINGS",))
    asyncio.run(only_store.refresh())
    names = [g.name for g in only_store.groups]
    assert "Другой магазин" not in names and "Серьги Luna" in names


def test_first_seen_marks_new_products_and_keeps_old_dates(tmp_path, monkeypatch):
    import time as _time

    from .fake_billz import product

    db = Database(tmp_path / "seen.db")
    billz = FakeBillz()
    c = Catalog(billz, shop_ids=(SHOP,), first_seen=db.first_seen)
    monkeypatch.setattr(_time, "time", lambda: 1_000_000)
    asyncio.run(c.refresh())
    orbit = next(g for g in c.groups if g.name == "Кольцо Orbit")
    assert c.added_at(orbit) == 1_000_000
    # товар без остатка тоже отмечен: когда вернётся в наличие, новинкой он не станет
    assert db.first_seen(["x-2"]) == {"x-2": 1_000_000}

    # через день: новый товар и новый размер старого кольца
    monkeypatch.setattr(_time, "time", lambda: 1_086_400)
    billz.products = [*billz.products,
                      product("n-1", "Браслет Nova", 150000, 2, [CAT_BAGS], photos=1),
                      product("r-20", "Кольцо Orbit 20", 450000, 1, [CAT_RINGS], parent="orbit",
                              attrs=[("Металл", "Серебро 925"), ("Размер", "20")], photos=3)]
    asyncio.run(c.refresh())
    nova = next(g for g in c.groups if g.name == "Браслет Nova")
    orbit = next(g for g in c.groups if g.name == "Кольцо Orbit")
    assert c.added_at(nova) == 1_086_400
    assert c.added_at(orbit) == 1_000_000  # новый размер не делает кольцо новинкой

    # без хранилища дат нет — сортировка по новизне опирается на порядок BILLZ
    plain = Catalog(FakeBillz(), shop_ids=(SHOP,))
    asyncio.run(plain.refresh())
    assert {plain.added_at(g) for g in plain.groups} == {0}
