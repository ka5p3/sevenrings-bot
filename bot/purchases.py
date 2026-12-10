"""История покупок клиентов из BILLZ.

В BILLZ API нет метода «покупки одного клиента»: отчёт «Покупки клиентов»
(GET /v1/customer-purchases-table) отдаёт строки всех клиентов за период. Поэтому бот держит
копию отчёта за последний год у себя в базе и обновляет её в фоне: каждые несколько минут —
последние дни, раз в сутки — весь период (так подтягиваются и поздние правки чеков, например возвраты).
Профиль показывает клиенту только его чеки — по карте BILLZ и по подтверждённому номеру.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .catalog import short_key
from .db import Database

log = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=5))  # Ташкент, перехода на летнее время нет
STATE_KEY = "purchases_sync"

_TIME_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\s*(Z|[+-]\d{2}:?\d{2})?$"
)
_TIME_DMY_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})(?:[ ,]+(\d{2}):(\d{2})(?::(\d{2}))?)?$")


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def parse_time(value: Any) -> datetime | None:
    """Время чека из BILLZ. Без часового пояса — это местное время магазина (Ташкент)."""
    text = str(value or "").strip()
    m = _TIME_RE.match(text)
    if m:
        y, mo, d, hh, mm, ss, tz = m.groups()
        tzinfo = TZ
        if tz == "Z":
            tzinfo = timezone.utc
        elif tz:
            sign = -1 if tz[0] == "-" else 1
            digits = tz[1:].replace(":", "")
            tzinfo = timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
    else:
        m = _TIME_DMY_RE.match(text)
        if not m:
            return None
        d, mo, y, hh, mm, ss = m.groups()
        tzinfo = TZ
    try:
        dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=tzinfo)
    except ValueError:
        return None
    return dt.astimezone(TZ)


def phone_tail(phone: str | None) -> str:
    d = _digits(phone)
    return d[-9:] if len(d) >= 9 else ""


def normalize_row(raw: dict) -> dict | None:
    """Строка отчёта BILLZ → строка таблицы billz_purchases (без row_key)."""
    order_id = str(raw.get("order_id") or "").strip()
    when = parse_time(raw.get("created_at"))
    if not order_id or not when:
        return None
    phones = raw.get("phone_numbers") or []
    if isinstance(phones, str):
        phones = [phones]
    tails = sorted({t for t in (phone_tail(p) for p in phones) if t})
    return {
        "order_id": order_id,
        "order_number": str(raw.get("order_number") or "").strip(),
        "order_type": str(raw.get("order_type") or "").strip().upper(),
        "customer_id": str(raw.get("customer_id") or "").strip(),
        "phones": "," + ",".join(tails) + "," if tails else "",
        "sold_at": int(when.timestamp()),
        "day": when.date().isoformat(),
        "shop_name": str(raw.get("shop_name") or "").strip(),
        "product_id": str(raw.get("product_id") or "").strip(),
        "product_name": str(raw.get("product_name") or raw.get("product_base_name") or "").strip() or "Товар",
        "sku": str(raw.get("product_sku") or "").strip(),
        "qty": _num(raw.get("sold_measurement_value")),
        "returned": _num(raw.get("returned_measurement_value")),
        "gross": _num(raw.get("gross_sales")),
        "net": _num(raw.get("net_sales")),
    }


def with_keys(rows: list[dict]) -> list[dict]:
    """Стабильный ключ строки: чек + товар + номер повтора этого товара в чеке.

    Один и тот же чек может прийти и при обновлении «последних дней», и при полной перезагрузке —
    по ключу строка заменяется, а не дублируется.
    """
    seen: dict[tuple, int] = {}
    for r in rows:
        ident = (r["order_id"], r["order_type"], r["product_id"])
        n = seen.get(ident, 0)
        seen[ident] = n + 1
        r["row_key"] = hashlib.sha1("|".join([*ident, str(n)]).encode()).hexdigest()
    return rows


# ---------------------------------------------------------------- отображение
def _qty(value: float) -> float | int:
    return int(value) if float(value).is_integer() else round(value, 3)


def _kind(order_type: str) -> str:
    t = order_type.upper()
    if "RETURN" in t:
        return "return"
    if "EXCHANGE" in t:
        return "exchange"
    return "sale"


def line_amount(row: dict) -> float:
    """Сколько стоила позиция: чистые продажи (со скидкой и за вычетом возврата), иначе валовые."""
    net, gross = row["net"], row["gross"]
    if net:
        return net
    if row["returned"] and row["returned"] >= row["qty"] > 0:
        return 0.0  # позицию вернули целиком
    return gross


def receipts(rows: list[dict], limit: int = 30) -> list[dict]:
    """Строки (уже по убыванию времени) → чеки для профиля."""
    out: list[dict] = []
    by_id: dict[str, dict] = {}
    for r in rows:
        rec = by_id.get(r["order_id"])
        if rec is None:
            if len(out) >= limit:
                continue
            rec = {
                "id": r["order_id"],
                "no": r["order_number"],
                "date": r["sold_at"],
                "shop": r["shop_name"],
                "kind": _kind(r["order_type"] or ""),
                "items": [],
                "total": 0,
            }
            by_id[r["order_id"]] = rec
            out.append(rec)
        amount = line_amount(r)
        rec["items"].append({
            "n": r["product_name"],
            "q": _qty(abs(r["qty"]) or abs(r["returned"])),
            "r": _qty(abs(r["returned"])) if rec["kind"] == "sale" else 0,
            "s": int(round(abs(amount))),
            "v": short_key(r["product_id"]) if r["product_id"] else "",  # ключ варианта в каталоге мини-приложения
        })
        rec["total"] += int(round(abs(amount)))
    return out


def purchases_view(db: Database, *, enabled: bool, verified: bool, phone: str | None,
                   client_ids: list[str | None], limit: int = 30) -> dict:
    """Блок «Покупки» для профиля мини-приложения."""
    if not enabled:
        return {"state": "off"}
    if not verified:
        return {"state": "need_phone"}
    st = db.kv_get(STATE_KEY) or {}
    if not st.get("synced_at"):
        return {"state": "error" if st.get("error") else "loading"}
    rows = db.purchases_for([c for c in client_ids if c], phone_tail(phone))
    return {"state": "ok", "since": st.get("since") or "", "list": receipts(rows, limit)}


# ---------------------------------------------------------------- фоновая загрузка
class PurchaseSync:
    def __init__(self, billz: Any, db: Database, *, days: int = 365, every: int = 600, full_every: int = 86400,
                 clock: Callable[[], float] = time.time) -> None:
        self.billz = billz
        self.db = db
        self.days = days
        self.every = every
        self.full_every = full_every
        self.clock = clock
        self._failed = False

    def state(self) -> dict:
        return dict(self.db.kv_get(STATE_KEY) or {})

    def _window(self, st: dict, today: date) -> tuple[date, bool]:
        now = self.clock()
        full = (not st.get("full_at") or now - float(st["full_at"]) >= self.full_every
                or st.get("days") != self.days)
        if full:
            return today - timedelta(days=self.days - 1), True
        try:
            last = date.fromisoformat(str(st.get("last_day")))
        except ValueError:
            last = today
        # пару дней с запасом: чек могли поправить, а бот мог быть выключен
        return min(last, today) - timedelta(days=2), False

    async def sync_once(self) -> int:
        now = self.clock()
        today = datetime.fromtimestamp(now, TZ).date()
        st = self.state()
        start, full = self._window(st, today)
        started = time.monotonic()
        rows: list[dict] = []
        async for raw in self.billz.iter_customer_purchases(start.isoformat(), today.isoformat()):
            row = normalize_row(raw)
            if row:
                rows.append(row)
        with_keys(rows)
        self.db.replace_purchases(start.isoformat(), rows, drop_before=start.isoformat() if full else None)
        st.update(last_day=today.isoformat(), synced_at=int(now), error="", days=self.days)
        if full:
            st.update(full_at=int(now), since=start.isoformat())
        self.db.kv_set(STATE_KEY, st)
        log.info("Покупки BILLZ: %s строк с %s (%s) за %.1f c", len(rows), start.isoformat(),
                 "весь период" if full else "последние дни", time.monotonic() - started)
        return len(rows)

    def _remember_error(self, err: Exception) -> None:
        st = self.state()
        st.update(error=str(err)[:200] or type(err).__name__, error_at=int(self.clock()))
        self.db.kv_set(STATE_KEY, st)

    async def run_forever(self, start_delay: float = 20) -> None:
        # Сначала даём загрузиться каталогу: у BILLZ один лимит запросов на всю интеграцию.
        await asyncio.sleep(start_delay)
        while True:
            try:
                await self.sync_once()
                self._failed = False
                await asyncio.sleep(self.every)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 — фоновая задача не должна падать
                if self._failed:
                    log.warning("Покупки BILLZ всё ещё не загружаются: %s", err)
                else:
                    log.exception("Не удалось загрузить покупки клиентов из BILLZ")
                self._failed = True
                self._remember_error(err)
                await asyncio.sleep(max(self.every, 900))
