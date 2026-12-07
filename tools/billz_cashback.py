"""Проверка кэшбека: находит ли бот покупателей в BILLZ по номеру и нет ли у них двух карт.

Запуск из корня проекта:  python -m tools.billz_cashback

Только читает BILLZ и базу бота. Журнал GitHub Actions публичный, поэтому в выводе нет
номеров (только две последние цифры), имён, id и сумм — только «есть кэшбек / нет».
"""
from __future__ import annotations

import asyncio
import sys

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from bot.billz import BillzClient, BillzError, phone_queries
from bot.config import load_settings
from bot.db import Database


def _has_cashback(client: dict) -> str:
    try:
        return "есть кэшбек" if float(client.get("balance") or 0) > 0 else "кэшбек 0"
    except (TypeError, ValueError):
        return "кэшбек ?"


async def main() -> int:
    settings = load_settings()
    db = Database(settings.db_path)
    users = db._all(
        "SELECT phone, phone_verified, billz_client_id FROM users WHERE phone IS NOT NULL AND phone != '' "
        "ORDER BY updated_at DESC LIMIT 200"
    )
    client = BillzClient(settings.billz_secret, settings.billz_base_url)
    found_n = dupes = bound_elsewhere = 0
    try:
        print(f"Покупателей с номером в базе бота: {len(users)}")
        for u in users:
            matches: dict[str, dict] = {}
            first_way = ""
            for param, value in phone_queries(u["phone"]):
                for c in await client.clients_matching(u["phone"], param, value):
                    if c.get("id") and c["id"] not in matches:
                        matches[c["id"]] = c
                        first_way = first_way or f"{param}={value[:4]}…"
            bound = u["billz_client_id"]
            parts = ["подтверждён" if u["phone_verified"] else "не подтверждён"]
            if matches:
                found_n += 1
                parts.append(f"найден по {first_way}")
                parts.append(", ".join(_has_cashback(c) for c in matches.values()))
                if len(matches) > 1:
                    dupes += 1
                    parts.append(f"⚠️ карт с этим номером: {len(matches)}")
            else:
                parts.append("в BILLZ не найден")
            if bound and bound not in matches:
                bound_elsewhere += 1
                parts.append("⚠️ бот привязан к карте, которой нет среди найденных")
            elif bound:
                parts.append("привязан")
            print(f"• …{''.join(ch for ch in u['phone'] if ch.isdigit())[-2:]}: " + "; ".join(parts))
        print(f"\nИтого: найдено в BILLZ — {found_n} из {len(users)}; с двумя и более картами — {dupes}; "
              f"привязаны не к найденной карте — {bound_elsewhere}")
        return 0
    except BillzError as err:
        print(f"⚠️ Ошибка BILLZ: HTTP {err.status} — {err.message[:150]}")
        return 2
    finally:
        await client.close()
        db.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
