"""Минимальная заглушка aiogram 3 для офлайн-тестов (маршрутизация и фильтры как в оригинале)."""
import inspect
from .magic import F
from .client.bot import Bot
from .fsm.context import FSMContext


class _Observer:
    def __init__(self, kind):
        self.kind = kind
        self.handlers = []
        self.router_filters = ()

    def filter(self, *filters):
        self.router_filters = self.router_filters + filters

    def __call__(self, *filters, **kw):
        def deco(func):
            self.handlers.append((filters, func))
            return func
        return deco

    def register(self, func, *filters):
        self.handlers.append((filters, func))


class Router:
    def __init__(self, name=None):
        self.name = name
        self.message = _Observer("message")
        self.callback_query = _Observer("callback_query")
        self.errors = _Observer("errors")
        self.my_chat_member = _Observer("my_chat_member")


class Dispatcher(Router):
    def __init__(self, storage=None, **workflow):
        super().__init__("dispatcher")
        self.workflow = dict(workflow)
        self.routers = []
        self.storage = storage

    def __setitem__(self, k, v):
        self.workflow[k] = v

    def include_routers(self, *routers):
        self.routers.extend(routers)

    async def start_polling(self, bot):  # pragma: no cover
        raise RuntimeError("stub")

    async def feed(self, kind, event, state: FSMContext, bot):
        from .filters import match
        current = await state.get_state()
        for router in self.routers:
            observer = getattr(router, kind)
            if not all(match(f, event, current) for f in observer.router_filters):
                continue
            for filters, func in observer.handlers:
                extra = {}
                ok = True
                for f in filters:
                    res = match(f, event, current)
                    if not res:
                        ok = False
                        break
                    if isinstance(res, dict):
                        extra.update(res)
                if not ok:
                    continue
                avail = dict(self.workflow, state=state, bot=bot, **extra)
                params = list(inspect.signature(func).parameters)
                kwargs = {p: avail[p] for p in params[1:] if p in avail}
                missing = [p for p in params[1:] if p not in avail]
                if missing:
                    raise TypeError(f"{func.__name__}: нет зависимостей {missing}")
                await func(event, **kwargs)
                return func.__name__
        return None
