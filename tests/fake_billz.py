"""Фейковые данные в формате ответа BILLZ GET /v2/products и /v2/category."""
from __future__ import annotations

SHOP = "11111111-1111-1111-1111-111111111111"
SHOP2 = "22222222-2222-2222-2222-222222222222"
SHOP_NAMES = {SHOP: "7rings", SHOP2: "Склад"}

CAT_JEWELRY = "c0000000-0000-0000-0000-000000000001"
CAT_RINGS = "c0000000-0000-0000-0000-000000000002"
CAT_EARRINGS = "c0000000-0000-0000-0000-000000000003"
CAT_ACCESSORIES = "c0000000-0000-0000-0000-000000000004"
CAT_BAGS = "c0000000-0000-0000-0000-000000000005"
CAT_EMPTY = "c0000000-0000-0000-0000-000000000006"


def product(pid, name, price, stock, cats, *, parent=None, attrs=(), photos=0, promo=None, sku="", desc="",
            shop=SHOP):
    return {
        "id": pid,
        "name": name,
        "sku": sku,
        "barcode": "",
        "description": desc,
        "parent_id": parent,
        "main_image_url": f"https://cdn.billz.test/{pid}/main.jpg" if photos else "",
        "main_image_url_full": f"https://cdn.billz.test/{pid}/main_full.jpg" if photos else "",
        "photos": [
            {"photo_url": f"https://cdn.billz.test/{pid}/{i}.jpg", "sequence": i, "is_main": i == 0}
            for i in range(photos)
        ],
        "categories": [{"id": c, "name": "x", "parent_id": None} for c in cats],
        "product_attributes": [
            {"attribute_id": "a", "attribute_value_id": "b", "attribute_name": n, "attribute_value": v}
            for n, v in attrs
        ],
        "shop_measurement_values": [{"shop_id": shop, "shop_name": SHOP_NAMES[shop], "active_measurement_value": stock}],
        "shop_prices": [{
            "shop_id": shop, "shop_name": SHOP_NAMES[shop], "retail_price": price, "retail_currency": "UZS",
            "supply_price": 0, "supply_currency": "", "promo_price": promo or 0,
            "promos": [{"id": "p", "name": "Sale", "discount_type": "PERCENTAGE", "discount_value": 10}] if promo else [],
        }],
    }


PRODUCTS = [
    # Кольцо с размерами (варианты через parent_id), размеры намеренно не по порядку
    product("r-18", "Кольцо Orbit 18", 450000, 1, [CAT_RINGS], parent="orbit", attrs=[("Металл", "Серебро 925"), ("Размер", "18")], photos=3, sku="SR-001-18",
            desc="Минималистичное кольцо из серебра 925 пробы с матовой текстурой."),
    product("r-16", "Кольцо Orbit 16", 450000, 2, [CAT_RINGS], parent="orbit", attrs=[("Металл", "Серебро 925"), ("Размер", "16")], photos=3, sku="SR-001-16"),
    product("r-17.5", "Кольцо Orbit 17.5", 450000, 5, [CAT_RINGS], parent="orbit", attrs=[("Металл", "Серебро 925"), ("Размер", "17.5")], photos=3, sku="SR-001-175"),
    product("r-19", "Кольцо Orbit 19", 450000, 0, [CAT_RINGS], parent="orbit", attrs=[("Металл", "Серебро 925"), ("Размер", "19")], photos=3, sku="SR-001-19"),
    # Одиночный товар со скидкой
    product("e-1", "Серьги Luna", 320000, 4, [CAT_EARRINGS], photos=1, promo=280000, sku="SR-014"),
    # Без фото
    product("e-2", "Серьги-кольца <Classic> & Co", 190000, 10, [CAT_EARRINGS], sku="SR-015"),
    # Аксессуар
    product("b-1", "Сумка Mini", 890000, 3, [CAT_BAGS], photos=2, sku="BG-001"),
    # Нет цены — не показываем
    product("x-1", "Без цены", 0, 5, [CAT_BAGS]),
    # Нет в наличии — не показываем
    product("x-2", "Закончился", 100000, 0, [CAT_EMPTY]),
    # Лежит в другом магазине
    product("x-3", "Другой магазин", 100000, 7, [CAT_BAGS], shop=SHOP2),
]

CATEGORIES = [
    {"id": CAT_JEWELRY, "name": "Украшения", "parent_id": None, "subRows": [
        {"id": CAT_RINGS, "name": "Кольца", "parent_id": CAT_JEWELRY, "subRows": []},
        {"id": CAT_EARRINGS, "name": "Серьги", "parent_id": CAT_JEWELRY, "subRows": []},
    ]},
    {"id": CAT_ACCESSORIES, "name": "Аксессуары", "parent_id": None, "subRows": [
        {"id": CAT_BAGS, "name": "Сумки", "parent_id": CAT_ACCESSORIES},
    ]},
    {"id": CAT_EMPTY, "name": "Пустая", "parent_id": None},
]


class FakeBillz:
    def __init__(self, products=None, categories=None, clients=None):
        self.products = PRODUCTS if products is None else products
        self.categories = CATEGORIES if categories is None else categories
        self.clients = clients or {}
        self.pending = {}  # созданы, но ещё не находятся поиском (как в настоящем BILLZ)
        self.created = None
        self.calls: list[str] = []
        self.sales: list[dict] = []

    async def get_products(self):
        self.calls.append("products")
        return self.products

    async def get_categories(self):
        self.calls.append("categories")
        return self.categories

    async def get_cashback_balance(self, phone):
        self.calls.append(f"cashback:{phone}")
        tail = "".join(c for c in phone if c.isdigit())[-9:]
        client = self.clients.get(tail)
        return (client["id"], client["balance"]) if client else (None, 0)

    async def find_client_by_phone(self, phone):
        self.calls.append(f"find:{phone}")
        tail = "".join(c for c in phone if c.isdigit())[-9:]
        return self.clients.get(tail)

    async def create_client(self, first_name, last_name, phone):
        self.calls.append(f"create:{first_name}|{last_name}|{phone}")
        tail = "".join(c for c in phone if c.isdigit())[-9:]
        new_id = f"client-new-{len(self.clients) + 1}"
        self.created = (first_name, last_name, phone)
        self.pending[tail] = {"id": new_id, "balance": 0, "first_name": first_name}
        return new_id

    async def get_client_balance(self, client_id):
        self.calls.append(f"balance:{client_id}")
        for c in list(self.clients.values()) + list(self.pending.values()):
            if c["id"] == client_id:
                return c["balance"]
        raise RuntimeError("unknown client")

    async def create_sale(self, **kwargs):
        self.sales.append(kwargs)
        return "billz-order-1"

    async def close(self):
        pass
