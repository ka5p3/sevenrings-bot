"""HTTP-сервер мини-приложения (aiohttp работает в том же процессе, что и бот)."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from aiohttp import web

from ..billz import BillzClient
from ..catalog import Catalog
from ..config import Settings
from ..db import Database
from ..services import CashbackCache
from .auth import validate_init_data
from .logic import ApiError, catalog_payload, me_payload, place_order, register_loyalty

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def _json(data: Any, status: int = 200, **headers: str) -> web.Response:
    return web.Response(text=json.dumps(data, ensure_ascii=False, separators=(",", ":")), status=status,
                        content_type="application/json", headers=headers)


def _asset_version() -> str:
    digest = hashlib.sha1()
    for name in ("app.js", "app.css"):
        path = STATIC / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


@web.middleware
async def errors(request: web.Request, handler):
    try:
        return await handler(request)
    except ApiError as err:
        return _json(err.payload(), status=err.status)
    except web.HTTPException:
        raise
    except Exception:
        log.exception("Ошибка API %s", request.path)
        return _json({"error": "internal", "message": "Что-то пошло не так. Попробуйте ещё раз"}, status=500)


def create_web_app(*, settings: Settings, db: Database, billz: BillzClient, catalog: Catalog,
                   cashback_cache: CashbackCache, bot: Any) -> web.Application:
    app = web.Application(middlewares=[errors], client_max_size=128 * 1024)
    index_html = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{v}}", _asset_version())
    cache: dict[str, Any] = {"stamp": None, "body": None}

    def user_of(request: web.Request) -> tuple[int, dict]:
        user = validate_init_data(request.headers.get("X-Init-Data", ""), settings.bot_token)
        if not user:
            raise ApiError(401, "unauthorized", "Откройте магазин из Telegram")
        return user["id"], user

    async def index(_: web.Request) -> web.Response:
        return web.Response(text=index_html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def get_catalog(_: web.Request) -> web.Response:
        try:
            await catalog.ensure_fresh()
        except Exception:
            raise ApiError(503, "catalog_unavailable", "Каталог обновляется. Попробуйте через минуту") from None
        if cache["stamp"] != catalog.updated_at:
            cache["body"] = json.dumps(catalog_payload(catalog, settings), ensure_ascii=False, separators=(",", ":"))
            cache["stamp"] = catalog.updated_at
        return web.Response(text=cache["body"], content_type="application/json",
                            headers={"Cache-Control": "no-cache"})

    async def get_me(request: web.Request) -> web.Response:
        uid, user = user_of(request)
        return _json(await me_payload(uid, user, db=db, billz=billz, cashback_cache=cashback_cache,
                                      settings=settings))

    async def post_order(request: web.Request) -> web.Response:
        uid, user = user_of(request)
        data = await request.json()
        result = await place_order(uid, user, data if isinstance(data, dict) else {}, db=db, catalog=catalog,
                                   billz=billz, cashback_cache=cashback_cache, settings=settings, bot=bot)
        return _json(result)

    async def post_register(request: web.Request) -> web.Response:
        uid, user = user_of(request)
        data = await request.json()
        return _json(await register_loyalty(uid, user, data if isinstance(data, dict) else {}, db=db, billz=billz,
                                            cashback_cache=cashback_cache, settings=settings))

    async def health(_: web.Request) -> web.Response:
        return _json({"ok": True, "catalog": len(catalog.groups)})

    app.router.add_get("/", index)
    app.router.add_get("/api/catalog", get_catalog)
    app.router.add_get("/api/me", get_me)
    app.router.add_post("/api/order", post_order)
    app.router.add_post("/api/register", post_register)
    app.router.add_get("/healthz", health)
    app.router.add_static("/static/", STATIC, append_version=False)
    return app


async def start_web(app: web.Application, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info("Мини-приложение слушает http://%s:%s", host, port)
    return runner
