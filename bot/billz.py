"""Асинхронный клиент BILLZ 2.0 API.

Документация: https://docs.billz.io
- Токен: POST /v1/auth/login {"secret_token": ...} -> access_token (живёт 15 дней).
- Лимит: 2 запроса в секунду на всю интеграцию, при 429 — повтор с паузой.
- Методы записи асинхронные: шлём заголовок Billz-Response-Channel: HTTP,
  чтобы получить результат, а не только correlation_id.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, AsyncIterator

import aiohttp

log = logging.getLogger(__name__)

# Отчёты BILLZ ждут заголовок platform-id; для интеграций это одно постоянное значение из документации.
PLATFORM_ID = "7d4a4c38-dd84-4902-b744-0488b80a4c01"


class BillzError(Exception):
    def __init__(self, status: int, message: str, payload: Any = None) -> None:
        super().__init__(f"BILLZ {status}: {message}")
        self.status = status
        self.message = message
        self.payload = payload


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def phone_queries(phone: str) -> list[tuple[str, str]]:
    """Как искать номер в BILLZ: phone_number — точное совпадение, а записан номер может по-разному."""
    tail = _digits(phone)[-9:]
    if len(tail) < 9:
        return []
    full = "998" + tail
    return [("phone_number", "+" + full), ("phone_number", full), ("phone_number", tail),
            ("search", full), ("search", tail)]


def _error_text(body: Any) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and (err.get("message") or err.get("code")):
            return f"{err.get('code', '')} {err.get('message', '')}".strip()
        data = body.get("data")
        if isinstance(data, dict) and data.get("error_code"):
            return f"error_code={data.get('error_code')} {data.get('message', '')}".strip()
        if body.get("message"):
            return str(body["message"])
    return str(body)[:300]


def _extract_id(body: Any) -> str | None:
    """Достаёт id созданного объекта из разных вариантов ответа BILLZ."""
    if not isinstance(body, dict):
        return None
    for key in ("id", "order_id"):
        if isinstance(body.get(key), str):
            return body[key]
    for wrap in ("data", "result", "response"):
        inner = body.get(wrap)
        if isinstance(inner, dict):
            found = _extract_id(inner)
            if found:
                return found
    return None


class BillzClient:
    MIN_INTERVAL = 0.55  # чуть больше 0.5 c, чтобы гарантированно уложиться в 2 rps

    def __init__(self, secret_token: str, base_url: str = "https://api-admin.billz.ai", timeout: float = 40) -> None:
        self._secret = secret_token
        self._base = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._token_exp = 0.0
        self._auth_lock = asyncio.Lock()
        self._rate_lock = asyncio.Lock()
        self._last_call = 0.0
        self.products_total = 0
        self.products_pages = 0

    # ------------------------------------------------------------------ infra
    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _throttle(self) -> None:
        async with self._rate_lock:
            wait = self._last_call + self.MIN_INTERVAL - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()

    @staticmethod
    async def _read(resp: aiohttp.ClientResponse) -> Any:
        try:
            return await resp.json(content_type=None)
        except Exception:  # noqa: BLE001 — BILLZ иногда отдаёт текст
            return {"message": (await resp.text())[:500]}

    async def _login(self, force: bool = False) -> str:
        async with self._auth_lock:
            if not force and self._token and time.time() < self._token_exp - 3600:
                return self._token
            await self._throttle()
            session = await self._get_session()
            async with session.post(f"{self._base}/v1/auth/login", json={"secret_token": self._secret}) as resp:
                status = resp.status
                body = await self._read(resp)
            if status >= 400:
                raise BillzError(status, "не удалось войти по секретному ключу: " + _error_text(body), body)
            data = body.get("data", body) if isinstance(body, dict) else {}
            token = data.get("access_token") if isinstance(data, dict) else None
            if not token:
                raise BillzError(status, "в ответе нет access_token", body)
            self._token = token
            self._token_exp = time.time() + float(data.get("expires_in") or 86400)
            log.info("BILLZ: получен токен доступа")
            return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        write = method.upper() != "GET"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        extra_headers = dict(headers or {})
        attempts_429 = 0
        reauthed = False
        while True:
            token = await self._login()
            await self._throttle()
            headers = {**extra_headers, "Authorization": f"Bearer {token}"}
            if write:
                headers["Billz-Response-Channel"] = "HTTP"
            session = await self._get_session()
            async with session.request(
                method, self._base + path, params=clean_params, json=json, headers=headers
            ) as resp:
                status = resp.status
                body = await self._read(resp)

            if status == 401 and not reauthed:
                reauthed = True
                await self._login(force=True)
                continue
            if status == 429 and attempts_429 < 5:
                await asyncio.sleep(min(2**attempts_429, 16))
                attempts_429 += 1
                continue
            if status >= 400:
                # 408 на записи: операция могла пройти — повторять вслепую нельзя.
                raise BillzError(status, _error_text(body), body)
            if write and isinstance(body, dict):
                code = body.get("status_code")
                if isinstance(code, int) and code >= 400:
                    raise BillzError(code, _error_text(body), body)
            return body

    # ---------------------------------------------------------------- catalog
    async def iter_products(self, page_size: int = 200) -> AsyncIterator[dict]:
        page, seen = 1, 0
        while True:
            body = await self.request("GET", "/v2/products", params={"limit": page_size, "page": page})
            items = (body or {}).get("products") or []
            total = int((body or {}).get("count") or 0)
            self.products_total = total
            for item in items:
                yield item
            seen += len(items)
            # count — общее число товаров; короткая страница тоже значит «дальше пусто»
            if not items or (total and seen >= total) or (not total and len(items) < page_size):
                self.products_pages = page
                return
            page += 1

    async def get_products(self) -> list[dict]:
        return [p async for p in self.iter_products()]

    async def get_categories(self) -> list[dict]:
        out: list[dict] = []
        page, size = 1, 200
        while True:
            body = await self.request("GET", "/v2/category", params={"limit": size, "page": page})
            items = (body or {}).get("categories") or []
            out.extend(items)
            total = int((body or {}).get("count") or 0)
            if not items or len(out) >= total or len(items) < size:
                return out
            page += 1

    # -------------------------------------------------------------- customers
    async def find_client_by_phone(self, phone: str) -> dict | None:
        """Ищет клиента BILLZ по номеру. В ответе есть balance — кэшбек.

        Фильтр phone_number в BILLZ — «точный телефон», а в базе номер может быть записан
        с плюсом, без него или без кода страны. Поэтому пробуем записи по очереди, затем общий поиск,
        и сверяем последние 9 цифр сами.
        """
        for param, value in phone_queries(phone):
            for client in await self.clients_matching(phone, param, value):
                log.info("BILLZ: клиент найден по %s=%s…", param, value[:4])
                return client
        return None

    async def clients_matching(self, phone: str, param: str, value: str) -> list[dict]:
        """Клиенты из одного запроса /v1/client, у которых последние 9 цифр номера совпадают."""
        tail = _digits(phone)[-9:]
        body = await self.request("GET", "/v1/client", params={param: value, "limit": 10, "page": 1})
        out = []
        for client in (body or {}).get("clients") or []:
            phones = client.get("phone_numbers") or client.get("phone_number") or []
            if isinstance(phones, str):
                phones = [phones]
            if any(_digits(p).endswith(tail) for p in phones):
                out.append(client)
        return out

    async def get_cashback_balance(self, phone: str) -> tuple[str | None, int]:
        client = await self.find_client_by_phone(phone)
        if not client:
            return None, 0
        try:
            balance = int(float(client.get("balance") or 0))
        except (TypeError, ValueError):
            balance = 0
        return client.get("id"), max(balance, 0)

    async def create_client(self, first_name: str, last_name: str, phone: str) -> str:
        """Создаёт клиента (карту лояльности). Дубли BILLZ не проверяет — сначала ищите по телефону."""
        body = await self.request(
            "POST",
            "/v1/client",
            json={"first_name": first_name, "last_name": last_name, "phone_number": "+" + _digits(phone)},
        )
        client_id = _extract_id(body)
        if not client_id:
            raise BillzError(200, "BILLZ не вернул id клиента", body)
        return client_id

    async def get_client_balance(self, client_id: str) -> int:
        body = await self.request("GET", f"/v1/customer/{client_id}")
        data = body.get("data", body) if isinstance(body, dict) else {}
        if isinstance(data, dict) and isinstance(data.get("customer"), dict):
            data = data["customer"]
        try:
            return max(int(float((data or {}).get("balance") or 0)), 0)
        except (TypeError, ValueError):
            return 0

    # ------------------------------------------------------- покупки клиентов
    async def customer_purchases(self, start_date: str, end_date: str, *, page: int = 1,
                                 limit: int = 200) -> tuple[list[dict], int]:
        """Одна страница отчёта «Покупки клиентов»: строка = товар в чеке клиента.

        Фильтра по клиенту в отчёте нет — он отдаёт покупки всех клиентов за период (даты YYYY-MM-DD).
        """
        body = await self.request(
            "GET",
            "/v1/customer-purchases-table",
            params={"start_date": start_date, "end_date": end_date, "page": page, "limit": limit,
                    "with_customers": "true"},
            headers={"platform-id": PLATFORM_ID},
        )
        body = body if isinstance(body, dict) else {}
        rows = body.get("purchases") or []
        try:
            total = int(body.get("count") or 0)
        except (TypeError, ValueError):
            total = 0
        return [r for r in rows if isinstance(r, dict)], total

    async def iter_customer_purchases(self, start_date: str, end_date: str,
                                      page_size: int = 200) -> AsyncIterator[dict]:
        page, seen = 1, 0
        while True:
            rows, total = await self.customer_purchases(start_date, end_date, page=page, limit=page_size)
            for row in rows:
                yield row
            seen += len(rows)
            # count — всего строк; без него короткая страница значит «дальше пусто»
            if not rows or (total and seen >= total) or (not total and len(rows) < page_size) or page >= 2000:
                return
            page += 1

    # -------------------------------------------------------------- reference
    async def get_shops(self) -> list[dict]:
        body = await self.request("GET", "/v1/shop", params={"limit": 100, "page": 1})
        return (body or {}).get("shops") or []

    async def get_payment_types(self) -> list[dict]:
        body = await self.request("GET", "/v1/company-payment-type", params={"limit": 100, "page": 1})
        return (body or {}).get("company_payment_types") or []

    # ------------------------------------------------------------------ sales
    async def create_sale(
        self,
        *,
        shop_id: str,
        cashbox_id: str,
        items: list[tuple[str, float]],
        customer_id: str | None,
        payments: list[dict],
        with_cashback: int,
        comment: str,
    ) -> str:
        """Проводит продажу в BILLZ: создать → товары → клиент → пересчёт → оплата.

        Кэшбек списывается полем with_cashback (сумма, а не флаг).
        """
        body = await self.request("POST", "/v2/order", json={"shop_id": shop_id, "cashbox_id": cashbox_id})
        order_id = _extract_id(body)
        if not order_id:
            raise BillzError(200, "BILLZ не вернул id продажи", body)
        for product_id, qty in items:
            await self.request(
                "POST",
                f"/v2/order-product/{order_id}",
                json={"product_id": product_id, "sold_measurement_value": qty, "used_wholesale_price": False},
            )
        if customer_id:
            await self.request(
                "PUT",
                f"/v2/order-customer-new/{order_id}",
                json={"customer_id": customer_id, "check_auth_code": False},
            )
        await self.request("POST", f"/v1/recalculate-order-bill/{order_id}")
        payload: dict[str, Any] = {"payments": payments, "comment": comment}
        if with_cashback > 0:
            payload["with_cashback"] = with_cashback
        await self.request("POST", f"/v2/order-payment/{order_id}", json=payload)
        return order_id
