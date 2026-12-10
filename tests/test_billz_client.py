"""Клиент BILLZ против фейкового сервера (только офлайн-заглушка aiohttp)."""
import asyncio

import pytest

from .conftest import STUBBED

pytestmark = pytest.mark.skipif(not STUBBED, reason="нужна офлайн-заглушка aiohttp")


@pytest.fixture
def server(monkeypatch):
    import aiohttp

    from bot import billz as billz_mod

    async def no_sleep(_):
        return None

    monkeypatch.setattr(billz_mod.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(billz_mod.BillzClient, "MIN_INTERVAL", 0)
    aiohttp.ClientSession.requests = []
    state = {"logins": 0, "fail_401": 0, "fail_429": 0}

    async def handler(method, url, params, json, headers):
        path = url.replace("https://api-admin.billz.ai", "")
        if path == "/v1/auth/login":
            state["logins"] += 1
            if json != {"secret_token": "secret"}:
                return 401, {"error": {"code": "unauthorized", "message": "bad key"}}
            return 200, {"data": {"access_token": f"tok{state['logins']}", "refresh_token": "r",
                                  "token_type": "Bearer", "expires_in": 1296000}}
        if state["fail_401"]:
            state["fail_401"] -= 1
            return 401, {"message": "token expired"}
        if state["fail_429"]:
            state["fail_429"] -= 1
            return 429, {"message": "too many"}
        assert headers["Authorization"].startswith("Bearer tok")
        if path == "/v2/products":
            page, limit = params["page"], params["limit"]
            allp = [{"id": f"p{i}"} for i in range(450)]
            return 200, {"count": 450, "products": allp[(page - 1) * limit: page * limit]}
        if path == "/v2/category":
            return 200, {"count": 1, "categories": [{"id": "c1", "name": "Кольца"}]}
        if path == "/v1/client":
            # phone_number в BILLZ — точное совпадение с тем, как номер записан в базе
            state.setdefault("client_queries", []).append(params)
            if params.get("phone_number") != "998977759700":
                return 200, {"count": 0, "clients": None}
            return 200, {"count": 2, "clients": [
                {"id": "other", "phone_numbers": ["+998901977759700"[:-1]], "balance": 1},
                {"id": "me", "phone_numbers": ["998977759700"], "balance": 45000.0, "first_name": "Азиз"},
            ]}
        if path == "/v2/order" and method == "POST":
            assert headers.get("Billz-Response-Channel") == "HTTP"
            return 200, {"status_code": 200, "data": {"id": "ord-1", "order_number": 77}}
        if path == "/v1/customer-purchases-table":
            assert headers.get("platform-id") == "7d4a4c38-dd84-4902-b744-0488b80a4c01"  # отчётам он нужен
            state.setdefault("purchase_queries", []).append(params)
            page, limit = params["page"], params["limit"]
            rows = [{"order_id": f"o{i}", "created_at": "2026-12-01 10:00:00"} for i in range(230)]
            return 200, {"count": 230, "purchases": rows[(page - 1) * limit: page * limit]}
        if path.startswith("/v2/order-payment/") and json.get("with_cashback") == 999:
            return 200, {"status_code": 400, "error": {"code": 20084, "message": "recalculate first"}}
        return 200, {"status_code": 200, "data": {}}

    aiohttp.ClientSession.server = handler
    return state


def test_login_pagination_and_retries(server):
    from bot.billz import BillzClient

    async def run():
        c = BillzClient("secret")
        products = await c.get_products()
        assert len(products) == 450 and server["logins"] == 1
        server["fail_401"] = 1
        assert (await c.get_categories())[0]["name"] == "Кольца"
        assert server["logins"] == 2  # 401 -> перелогин -> повтор
        server["fail_429"] = 2
        assert len(await c.get_categories()) == 1
        cid, balance = await c.get_cashback_balance("+998 97 775 97 00")
        assert (cid, balance) == ("me", 45000)
        # «+998…» не совпал, нашёлся по «998…» — дальше не ищем
        assert [q.get("phone_number") for q in server["client_queries"]] == ["+998977759700", "998977759700"]
        assert await c.get_cashback_balance("123") == (None, 0)
        server["client_queries"].clear()
        assert await c.get_cashback_balance("+998 90 111 22 33") == (None, 0)
        assert [(k, q[k]) for q in server["client_queries"] for k in ("phone_number", "search") if k in q] == [
            ("phone_number", "+998901112233"), ("phone_number", "998901112233"), ("phone_number", "901112233"),
            ("search", "998901112233"), ("search", "901112233")]

    asyncio.run(run())


def test_bad_secret():
    import aiohttp

    from bot.billz import BillzClient, BillzError

    async def handler(*a):
        return 401, {"error": {"code": "unauthorized", "message": "bad key"}}

    aiohttp.ClientSession.server = handler

    async def run():
        with pytest.raises(BillzError) as e:
            await BillzClient("wrong").get_products()
        assert "bad key" in str(e.value)

    asyncio.run(run())


def test_create_sale_flow(server):
    import aiohttp

    from bot.billz import BillzClient, BillzError

    async def run():
        c = BillzClient("secret")
        oid = await c.create_sale(shop_id="s", cashbox_id="cb", items=[("p1", 2)], customer_id="me",
                                  payments=[{"company_payment_type_id": "pt", "paid_amount": 10, "returned_amount": 0}],
                                  with_cashback=5, comment="tg")
        assert oid == "ord-1"
        paths = [(m, u.rsplit("billz.ai", 1)[1]) for m, u, *_ in aiohttp.ClientSession.requests if "auth" not in u]
        assert paths == [("POST", "/v2/order"), ("POST", "/v2/order-product/ord-1"),
                         ("PUT", "/v2/order-customer-new/ord-1"), ("POST", "/v1/recalculate-order-bill/ord-1"),
                         ("POST", "/v2/order-payment/ord-1")]
        pay_json = aiohttp.ClientSession.requests[-1][3]
        assert pay_json["with_cashback"] == 5
        with pytest.raises(BillzError) as e:  # ошибка внутри конверта с HTTP 200
            await c.create_sale(shop_id="s", cashbox_id="cb", items=[], customer_id=None, payments=[],
                                with_cashback=999, comment="")
        assert "20084" in str(e.value)

    asyncio.run(run())


def test_customer_purchases_report_pages(server):
    from bot.billz import BillzClient

    async def run():
        c = BillzClient("secret")
        rows = [r async for r in c.iter_customer_purchases("2025-12-11", "2026-12-10")]
        assert len(rows) == 230 and rows[-1]["order_id"] == "o229"
        q = server["purchase_queries"]
        assert [p["page"] for p in q] == [1, 2]  # 200 + 30, дальше count говорит «всё»
        assert q[0]["start_date"] == "2025-12-11" and q[0]["end_date"] == "2026-12-10"
        assert q[0]["with_customers"] == "true"

    asyncio.run(run())
