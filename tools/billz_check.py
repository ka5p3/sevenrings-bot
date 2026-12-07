"""Проверка подключения к BILLZ и подсказки для .env.

Запуск из корня проекта:  python -m tools.billz_check

Только читает данные (магазины, кассы, типы оплат, каталог) — ничего не меняет в BILLZ.
"""
from __future__ import annotations

import asyncio
import os
import sys

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from bot.billz import BillzClient, BillzError
from bot.catalog import ROOT, Catalog


def key_hint(secret: str) -> str:
    import re

    if re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", secret):
        return "Похоже на токен Telegram-бота, а не на ключ BILLZ."
    if len(secret) <= 24:
        return "Слишком короткий для ключа BILLZ — возможно, вставился пароль или другое значение."
    if any(ch.isspace() for ch in secret):
        return "В ключе есть пробелы или переносы строк."
    return ""


def line(title: str) -> None:
    print(f"\n── {title} " + "─" * max(0, 60 - len(title)))


async def main() -> int:
    secret = os.getenv("BILLZ_SECRET_TOKEN", "").strip()
    if not secret:
        print("Укажите BILLZ_SECRET_TOKEN в .env (BILLZ → Настройки компании → Ключи интеграций).")
        return 1
    shop_ids = tuple(x.strip() for x in os.getenv("BILLZ_SHOP_IDS", "").split(",") if x.strip())
    shop_names = tuple(x.strip() for x in os.getenv("BILLZ_SHOP_NAMES", "").split(",") if x.strip())
    client = BillzClient(secret, os.getenv("BILLZ_BASE_URL", "https://api-admin.billz.ai"))
    if os.getenv("BILLZ_CHECK_BRIEF") == "1":
        # Краткий режим для журналов GitHub: без названий товаров и id, сам ключ не выводится.
        try:
            try:
                await client._login(force=True)
            except BillzError as err:
                print(f"⚠️ BILLZ не принял ключ при входе: HTTP {err.status} — {err.message[:150]}")
                print(f"   Длина вставленного ключа: {len(secret)} симв. {key_hint(secret)}")
                return 2
            try:
                catalog = Catalog(client, shop_ids=shop_ids, shop_names=shop_names)
                await catalog.refresh()
            except BillzError as err:
                print(f"⚠️ Ключ BILLZ принят, но запрос данных отклонён: HTTP {err.status} — {err.message[:150]}")
                print("   Проверьте права роли этого ключа в BILLZ (Настройки → Компания → Ключи интеграции).")
                return 2
            st = catalog.stats
            print(f"✓ BILLZ подключён: {len(catalog.groups)} карточек в наличии, {len(catalog.categories)} категорий")
            print(f"   Из BILLZ получено товаров: {st.get('raw')} (BILLZ сообщает всего: {client.products_total}, "
                  f"страниц: {client.products_pages})")
            print(f"   Отсеяно: без цены — {st.get('no_price')}, без остатка — {st.get('no_stock')}; "
                  f"с фото — {st.get('with_photo')}")
            return 0
        finally:
            await client.close()
    try:
        line("Магазины и кассы  →  BILLZ_SHOP_IDS / BILLZ_ORDER_SHOP_ID / BILLZ_CASHBOX_ID")
        for shop in await client.get_shops():
            print(f"• {shop.get('name')}\n    shop_id: {shop.get('id')}")
            for box in shop.get("cash_boxes") or []:
                print(f"    касса «{box.get('name')}»: {box.get('id')}")

        line("Типы оплат  →  BILLZ_PAYMENT_TYPE_CASH / _PAYME / _CLICK")
        for pt in await client.get_payment_types():
            cash = "  (наличные)" if pt.get("is_cash_payment_type") else ""
            print(f"• {pt.get('name')}: {pt.get('id')}{cash}")

        line("Каталог")
        catalog = Catalog(client, shop_ids=shop_ids, shop_names=shop_names)
        await catalog.refresh()
        print(f"Карточек в наличии: {len(catalog.groups)} (вариантов: {len(catalog.variant_by_id)})")
        print(f"Категорий с товарами: {len(catalog.categories)}")
        for cat in catalog.children_of(ROOT):
            subs = ", ".join(f"{c.name} ({len(c.groups)})" for c in catalog.children_of(cat.key))
            print(f"• {cat.name} — {len(cat.groups)}" + (f": {subs}" if subs else ""))
        without_photo = sum(1 for g in catalog.groups if not g.photos)
        if without_photo:
            print(f"⚠️ Без фото: {without_photo} карточек — они будут показаны текстом.")
        line("Первые товары")
        for g in catalog.groups[:5]:
            v = g.variants[0]
            sizes = f" · варианты: {', '.join(x.label for x in g.variants)}" if g.has_choice else ""
            price = f"{v.price:,}".replace(",", " ")
            print(f"• {g.name} — {price} сум, остаток {v.stock:g}{sizes}")
        print("\n✓ BILLZ подключён, бот готов к запуску:  python -m bot")
        return 0
    except BillzError as err:
        print(f"\n⚠️ Ошибка BILLZ: {err}")
        return 2
    finally:
        await client.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
