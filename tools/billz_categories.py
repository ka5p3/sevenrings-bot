"""Отчёт о категориях BILLZ: дерево «категория → подкатегории» и сколько товаров в каждой.

Запуск из корня проекта:  python -m tools.billz_categories

Только читает данные. Выводит названия категорий и числа — без цен, остатков, id клиентов и ключей.
"""
from __future__ import annotations

import asyncio
import os
from collections import Counter

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from bot.billz import BillzClient
from bot.catalog import parse_product


def _children(c: dict) -> list[dict]:
    return c.get("subRows") or c.get("sub_rows") or c.get("children") or []


async def main() -> int:
    client = BillzClient(os.environ["BILLZ_SECRET_TOKEN"].strip(),
                         os.getenv("BILLZ_BASE_URL", "https://api-admin.billz.ai"))
    shop_names = tuple(x.strip() for x in os.getenv("BILLZ_SHOP_NAMES", "").split(",") if x.strip())
    try:
        raw = await client.request("GET", "/v2/category", params={"limit": 200, "page": 1})
        cats = await client.get_categories()
        products = await client.get_products()
    finally:
        await client.close()

    print("Ответ /v2/category, ключи:", sorted((raw or {}).keys()))
    if cats:
        print("Поля категории:", sorted(cats[0].keys()))

    in_all: Counter[str] = Counter()
    in_shop: Counter[str] = Counter()
    nested = Counter()
    product_cat_keys: set[str] = set()
    for p in products:
        pc = [c for c in p.get("categories") or [] if isinstance(c, dict)]
        nested[len(pc)] += 1
        for c in pc:
            product_cat_keys.update(c.keys())
            in_all[str(c.get("id"))] += 1
        variant = parse_product(p, (), shop_names)
        if variant and variant.stock > 0:
            for c in pc:
                in_shop[str(c.get("id"))] += 1
    print("Поля категории в товаре:", sorted(product_cat_keys))
    print("Товаров по числу категорий:", dict(sorted(nested.items())))

    seen: set[str] = set()

    def show(c: dict, depth: int) -> None:
        cid = str(c.get("id"))
        seen.add(cid)
        kids = _children(c)
        parent = c.get("parent_id")
        print(f"{'    ' * depth}• {c.get('name')}  — товаров: {in_all[cid]}, в наличии в магазине: {in_shop[cid]}"
              f"{f', подкатегорий: {len(kids)}' if kids else ''}{'  [parent_id задан]' if parent else ''}")
        for k in kids:
            show(k, depth + 1)

    print(f"\nДерево /v2/category ({len(cats)} корневых записей):")
    for c in cats:
        show(c, 0)

    orphan = [(cid, n) for cid, n in in_all.items() if cid not in seen]
    if orphan:
        names = {}
        for p in products:
            for c in p.get("categories") or []:
                if isinstance(c, dict):
                    names[str(c.get("id"))] = (c.get("name"), c.get("parent_id"))
        print("\nКатегории из товаров, которых нет в дереве:")
        for cid, n in sorted(orphan, key=lambda x: -x[1]):
            name, parent = names.get(cid, ("?", None))
            print(f"• {name} — товаров: {n}{'  [parent_id задан]' if parent else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
