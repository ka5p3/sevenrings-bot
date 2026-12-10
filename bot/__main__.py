"""Запуск: python -m bot"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, MenuButtonWebApp, WebAppInfo

from . import broadcast
from .app import create_dispatcher
from .billz import BillzClient
from .catalog import Catalog
from .config import load_settings
from .db import Database
from . import keyboards as K
from .handlers import admin

log = logging.getLogger("bot")


async def _keep_catalog_fresh(catalog: Catalog) -> None:
    """Фоново обновляет каталог, чтобы покупатели не ждали загрузку из BILLZ."""
    while True:
        try:
            await catalog.refresh_locked()
        except Exception:
            log.exception("Каталог BILLZ пока недоступен, повторю через минуту")
            await asyncio.sleep(60)
            continue
        await asyncio.sleep(max(60, catalog.ttl))


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    settings = load_settings()
    if not settings.admin_chat_id:
        log.warning("ADMIN_CHAT_ID не задан — новые заказы не будут приходить менеджерам. "
                    "Узнать id чата: добавьте бота в группу и отправьте /id")

    db = Database(settings.db_path)
    billz = BillzClient(settings.billz_secret, settings.billz_base_url)
    catalog = Catalog(
        billz,
        shop_ids=settings.shop_ids,
        shop_names=settings.shop_names,
        hide_out_of_stock=settings.hide_out_of_stock,
        group_variations=settings.group_variations,
        ttl=settings.catalog_ttl,
        first_seen=db.first_seen,
    )

    bot = Bot(
        settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    dp = create_dispatcher(settings=settings, db=db, billz=billz, catalog=catalog)
    K.configure(settings.webapp_url)
    web_runner = None
    if settings.webapp_url:
        from .webapp.server import create_web_app, start_web

        web_app = create_web_app(settings=settings, db=db, billz=billz, catalog=catalog,
                                 cashback_cache=dp["cashback_cache"], bot=bot)
        web_runner = await start_web(web_app, settings.web_host, settings.web_port)

    await admin.resolve_admin_chat(bot, settings)
    if settings.webapp_url:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Магазин", web_app=WebAppInfo(url=settings.webapp_url))
            )
            current = await bot.get_chat_menu_button()
            log.info("Кнопка меню бота: %s", getattr(current, "type", current))
        except Exception:
            log.exception("Не удалось установить кнопку «Магазин»")
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="catalog", description="Каталог"),
        BotCommand(command="categories", description="Категории"),
        BotCommand(command="cart", description="Корзина"),
        BotCommand(command="orders", description="Мои заказы"),
        BotCommand(command="support", description="Поддержка"),
    ])
    group = admin.admin_chat(settings)
    if group:  # в группе менеджеров — свои команды, чтобы /post был в подсказках Telegram
        try:
            await bot.set_my_commands([
                BotCommand(command="post", description="Рассылка покупателям: ответьте так на пост"),
                BotCommand(command="reload", description="Обновить каталог из BILLZ"),
                BotCommand(command="id", description="ID чата"),
            ], scope=BotCommandScopeChat(chat_id=group))
        except Exception:  # noqa: BLE001 — не мешаем запуску
            log.warning("Не удалось показать команды в группе менеджеров", exc_info=True)

    refresher = asyncio.create_task(_keep_catalog_fresh(catalog))
    background = [refresher]
    if settings.purchases_enabled:
        from .purchases import PurchaseSync

        sync = PurchaseSync(billz, db, days=settings.purchases_days, every=settings.purchases_sync_minutes * 60)
        background.append(asyncio.create_task(sync.run_forever()))
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        me = await bot.get_me()
        log.info("Бот @%s запущен", me.username)
        if broadcast.resume(bot, db):  # рассылка шла, когда бота перезапустили — продолжаем
            log.info("Продолжаю прерванные рассылки")
        await dp.start_polling(bot)
    finally:
        for task in background:
            task.cancel()
        await broadcast.stop_all()  # запоминает, до кого дошла рассылка
        if web_runner:
            await web_runner.cleanup()
        await billz.close()
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code not in (None, 0):
            raise
