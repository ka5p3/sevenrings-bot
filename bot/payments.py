"""Онлайн-оплата Payme / Click — точка подключения.

Сейчас провайдеры не подключены: заказ создаётся со статусом «Новый», а ссылку
на оплату присылает менеджер. Оплату он отмечает кнопкой «💳 Оплачен».

Как подключить позже:
  • Payme — нужен merchant_id и серверный обработчик Merchant API
    (CheckPerformTransaction / CreateTransaction / PerformTransaction …).
    Ссылка на оплату: https://checkout.paycom.uz/<base64("m=<merchant_id>;ac.order_id=<№>;a=<сумма в тийинах>")>
  • Click — нужны service_id / merchant_id и обработчики Prepare / Complete (SHOP API).
    Ссылка: https://my.click.uz/services/pay?service_id=…&merchant_id=…&amount=…&transaction_param=<№>

Когда обработчики будут готовы, достаточно вернуть ссылку из create_payment_link —
бот сам покажет кнопку «Оплатить», а обработчик оплаты должен вызвать
Database.update_order(order_id, status="paid").
"""
from __future__ import annotations

from .config import Settings

PROVIDER_NAMES = {"payme": "Payme", "click": "Click"}


async def create_payment_link(order: dict, settings: Settings) -> str | None:
    """Вернуть ссылку на оплату заказа или None, если провайдер ещё не подключён."""
    return None
