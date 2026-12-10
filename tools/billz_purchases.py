"""Проверка истории покупок: отдаёт ли BILLZ отчёт «Покупки клиентов» и как бот его понимает.

Запуск из корня проекта:  python -m tools.billz_purchases

Только читает BILLZ и базу бота. Журнал GitHub Actions публичный, поэтому в выводе нет имён,
номеров, id и сумм — только количество строк, формат дат, типы чеков и сколько покупателей бота нашлось.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from bot.billz import BillzClient, BillzError
from bot.config import load_settings
from bot.db import Database
from bot.purchases import STATE_KEY, TZ, normalize_row, phone_tail


def _shape(value: object) -> str:
    """«2026-08-01 14:23:11» → «9999-99-99 99:99:99»: формат без самих данных."""
    return re.sub(r"\d", "9", str(value))[:40]


async def main() -> int:
    settings = load_settings()
    db = Database(settings.db_path)
    client = BillzClient(settings.billz_secret, settings.billz_base_url)
    today = datetime.now(TZ).date()
    start = today - timedelta(days=29)
    try:
        st = db.kv_get(STATE_KEY) or {}
        print(f"В базе бота строк покупок: {db.count_purchase_rows()}")
        if st:
            ago = int(time.time() - float(st.get("synced_at") or 0)) // 60 if st.get("synced_at") else None
            print(f"Последняя загрузка: {'нет' if ago is None else f'{ago} мин назад'}; период с {st.get('since') or '—'}"
                  + (f"; ошибка: {st['error'][:120]}" if st.get("error") else ""))

        print(f"\nЗапрашиваю отчёт «Покупки клиентов» за {start} — {today}…")
        rows, total = await client.customer_purchases(start.isoformat(), today.isoformat(), page=1, limit=200)
        print(f"Строк в отчёте: {total} (на первой странице {len(rows)})")
        if not rows:
            print("Покупок с клиентом за 30 дней нет — проверьте, что в BILLZ к продажам привязываются клиенты.")
            return 0
        first = rows[0]
        print("Поля строки:", ", ".join(sorted(first.keys())))
        print("Формат created_at:", ", ".join(sorted({_shape(r.get("created_at")) for r in rows})))
        print("Типы чеков:", dict(Counter(str(r.get("order_type")) for r in rows)))
        parsed = [normalize_row(r) for r in rows]
        print(f"Бот разобрал строк: {sum(1 for p in parsed if p)} из {len(rows)}")
        with_phone = sum(1 for r in rows if r.get("phone_numbers"))
        print(f"Строк с телефоном клиента: {with_phone}; с id клиента: {sum(1 for r in rows if r.get('customer_id'))}")
        print(f"Чеков: {len({r.get('order_id') for r in rows})}; клиентов: {len({r.get('customer_id') for r in rows})}")
        net_lt_gross = sum(1 for r in rows if float(r.get("net_sales") or 0) < float(r.get("gross_sales") or 0))
        negative = sum(1 for r in rows if float(r.get("net_sales") or 0) < 0)
        returned = sum(1 for r in rows if float(r.get("returned_measurement_value") or 0) > 0)
        print(f"Строк, где net < gross (скидка/возврат): {net_lt_gross}; с отрицательной суммой: {negative}; "
              f"с возвратом: {returned}")

        users = db._all("SELECT phone, billz_client_id FROM users WHERE phone_verified = 1 AND phone IS NOT NULL")
        ids = {r.get("customer_id") for r in rows}
        tails = {t for r in rows for t in (phone_tail(p) for p in (r.get("phone_numbers") or [])) if t}
        found = sum(1 for u in users if u["billz_client_id"] in ids or phone_tail(u["phone"]) in tails)
        print(f"\nПокупателей бота с подтверждённым номером: {len(users)}; "
              f"с покупками на первой странице отчёта: {found}")
        return 0
    except BillzError as err:
        print(f"⚠️ Ошибка BILLZ: HTTP {err.status} — {err.message[:150]}")
        if err.status == 403:
            print("У ключа интеграции нет прав на отчёты: BILLZ → Настройки компании → Ключи интеграций → роль ключа.")
        return 2
    finally:
        await client.close()
        db.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
