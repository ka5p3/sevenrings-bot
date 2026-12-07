"""Заглушка aiohttp: запросы уходят в подменяемый обработчик ClientSession.server(method, url, params, json, headers)."""


class ClientTimeout:
    def __init__(self, total=None):
        self.total = total


class ClientResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body

    async def text(self):
        return self._body if isinstance(self._body, str) else str(self._body)


class _Ctx:
    def __init__(self, coro):
        self._coro = coro

    async def __aenter__(self):
        return await self._coro

    async def __aexit__(self, *exc):
        return False


class ClientSession:
    server = None  # async def server(method, url, params, json, headers) -> (status, body)
    requests = []

    def __init__(self, timeout=None):
        self.closed = False

    def request(self, method, url, params=None, json=None, headers=None):
        async def run():
            ClientSession.requests.append((method, url, params, json, headers))
            status, body = await ClientSession.server(method, url, params, json, headers or {})
            return ClientResponse(status, body)
        return _Ctx(run())

    def post(self, url, json=None, headers=None):
        return self.request("POST", url, json=json, headers=headers)

    def get(self, url, params=None, headers=None):
        return self.request("GET", url, params=params, headers=headers)

    async def close(self):
        self.closed = True
