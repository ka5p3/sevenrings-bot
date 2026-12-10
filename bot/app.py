"""Сборка диспетчера: зависимости и порядок роутеров."""
from __future__ import annotations

import logging

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import ErrorEvent

from .billz import BillzClient
from .catalog import Catalog
from .config import Settings
from .db import Database
from .handlers import admin, broadcast, cart, catalog as catalog_handlers, checkout, loyalty, menu, orders
from .services import CashbackCache

log = logging.getLogger("bot")


async def _on_error(event: ErrorEvent) -> bool:
    log.exception("Ошибка при обработке апдейта", exc_info=event.exception)
    cb = event.update.callback_query
    if cb:
        try:
            await cb.answer("Что-то пошло не так. Попробуйте ещё раз 🙏", show_alert=True)
        except Exception:  # noqa: BLE001
            pass
    return True


def create_dispatcher(*, settings: Settings, db: Database, billz: BillzClient, catalog: Catalog) -> Dispatcher:
    dp = Dispatcher(
        storage=MemoryStorage(),
        settings=settings,
        db=db,
        billz=billz,
        catalog=catalog,
        cashback_cache=CashbackCache(),
    )
    dp.errors.register(_on_error)
    # порядок важен: меню перехватывает кнопки раньше шагов оформления, поиск — последним
    dp.include_routers(
        menu.router,
        admin.router,
        broadcast.router,
        loyalty.router,
        catalog_handlers.router,
        cart.router,
        checkout.router,
        orders.router,
        menu.search_router,
    )
    return dp
