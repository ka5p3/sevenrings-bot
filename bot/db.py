"""SQLite-хранилище: пользователи, корзины, заказы."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id           INTEGER PRIMARY KEY,
    name            TEXT,
    username        TEXT,
    phone           TEXT,
    billz_client_id TEXT,
    created_at      INTEGER,
    updated_at      INTEGER
);
CREATE TABLE IF NOT EXISTS cart (
    tg_id      INTEGER NOT NULL,
    product_id TEXT    NOT NULL,
    qty        REAL    NOT NULL,
    added_at   INTEGER NOT NULL,
    PRIMARY KEY (tg_id, product_id)
);
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER NOT NULL,
    name            TEXT,
    phone           TEXT,
    delivery        TEXT,
    address         TEXT,
    payment         TEXT,
    items           TEXT    NOT NULL,
    subtotal        INTEGER NOT NULL,
    cashback        INTEGER NOT NULL DEFAULT 0,
    total           INTEGER NOT NULL,
    status          TEXT    NOT NULL,
    comment         TEXT,
    billz_client_id TEXT,
    billz_order_id  TEXT,
    admin_chat_id   INTEGER,
    admin_msg_id    INTEGER,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (tg_id, id DESC);
-- Когда товар впервые появился в каталоге: в BILLZ API нет даты создания, а сортировке «Сначала новые» она нужна
CREATE TABLE IF NOT EXISTS product_seen (
    product_id TEXT    PRIMARY KEY,
    first_seen INTEGER NOT NULL
);
"""

FIRST_ORDER_NUMBER = 1001


class Database:
    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(users)")}
            if "phone_verified" not in cols:  # миграция: номер, которым клиент поделился сам
                self._conn.execute("ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0")
            if "kb_removed" not in cols:  # миграция: клавиатура чат-версии уже снята (мини-приложение)
                self._conn.execute("ALTER TABLE users ADD COLUMN kb_removed INTEGER NOT NULL DEFAULT 0")
            # Номера заказов начинаются с 1001 — выглядит солиднее, чем «№1»
            self._conn.execute(
                "INSERT INTO sqlite_sequence(name, seq) SELECT 'orders', ? "
                "WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'orders')",
                (FIRST_ORDER_NUMBER - 1,),
            )

    def close(self) -> None:
        self._conn.close()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, args)

    def _one(self, sql: str, args: tuple = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    # ------------------------------------------------------------------ users
    def touch_user(self, tg_id: int, name: str, username: str | None) -> None:
        now = int(time.time())
        self._exec(
            "INSERT INTO users (tg_id, name, username, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(tg_id) DO UPDATE SET username = excluded.username, updated_at = excluded.updated_at",
            (tg_id, name, username, now, now),
        )

    def get_user(self, tg_id: int) -> dict | None:
        return self._one("SELECT * FROM users WHERE tg_id = ?", (tg_id,))

    def update_user(self, tg_id: int, **fields: Any) -> None:
        allowed = {"name", "phone", "billz_client_id", "phone_verified", "kb_removed"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(
            f"UPDATE users SET {cols}, updated_at = ? WHERE tg_id = ?",
            (*fields.values(), int(time.time()), tg_id),
        )

    # ------------------------------------------------------------------- cart
    def cart_items(self, tg_id: int) -> list[tuple[str, float]]:
        rows = self._all("SELECT product_id, qty FROM cart WHERE tg_id = ? ORDER BY added_at, rowid", (tg_id,))
        return [(r["product_id"], r["qty"]) for r in rows]

    def cart_qty(self, tg_id: int, product_id: str) -> float:
        row = self._one("SELECT qty FROM cart WHERE tg_id = ? AND product_id = ?", (tg_id, product_id))
        return row["qty"] if row else 0

    def cart_set(self, tg_id: int, product_id: str, qty: float) -> float:
        if qty <= 0:
            self._exec("DELETE FROM cart WHERE tg_id = ? AND product_id = ?", (tg_id, product_id))
            return 0
        self._exec(
            "INSERT INTO cart (tg_id, product_id, qty, added_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(tg_id, product_id) DO UPDATE SET qty = excluded.qty",
            (tg_id, product_id, qty, int(time.time())),
        )
        return qty

    def cart_add(self, tg_id: int, product_id: str, delta: float, max_qty: float | None = None) -> float:
        qty = self.cart_qty(tg_id, product_id) + delta
        if max_qty is not None:
            qty = min(qty, max_qty)
        return self.cart_set(tg_id, product_id, qty)

    def cart_count(self, tg_id: int) -> int:
        row = self._one("SELECT COALESCE(SUM(qty), 0) AS n FROM cart WHERE tg_id = ?", (tg_id,))
        return int(row["n"]) if row else 0

    def cart_clear(self, tg_id: int) -> None:
        self._exec("DELETE FROM cart WHERE tg_id = ?", (tg_id,))

    # --------------------------------------------------------------- products
    def first_seen(self, product_ids: list[str]) -> dict[str, int]:
        """Отмечает новые id товаров BILLZ текущим временем и возвращает, когда каждый появился впервые."""
        now = int(time.time())
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR IGNORE INTO product_seen (product_id, first_seen) VALUES (?, ?)",
                [(pid, now) for pid in product_ids],
            )
            rows = self._conn.execute("SELECT product_id, first_seen FROM product_seen").fetchall()
        wanted = set(product_ids)
        return {r["product_id"]: r["first_seen"] for r in rows if r["product_id"] in wanted}

    # ----------------------------------------------------------------- orders
    def create_order(
        self,
        *,
        tg_id: int,
        name: str,
        phone: str,
        delivery: str,
        address: str,
        payment: str,
        items: list[dict],
        subtotal: int,
        cashback: int,
        total: int,
        comment: str = "",
        billz_client_id: str | None = None,
        status: str = "new",
    ) -> int:
        now = int(time.time())
        cur = self._exec(
            "INSERT INTO orders (tg_id, name, phone, delivery, address, payment, items, subtotal, cashback, "
            "total, status, comment, billz_client_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tg_id, name, phone, delivery, address, payment, json.dumps(items, ensure_ascii=False),
             subtotal, cashback, total, status, comment, billz_client_id, now, now),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _order(row: dict | None) -> dict | None:
        if row:
            row["items"] = json.loads(row["items"])
        return row

    def get_order(self, order_id: int) -> dict | None:
        return self._order(self._one("SELECT * FROM orders WHERE id = ?", (order_id,)))

    def user_orders(self, tg_id: int, limit: int = 5, offset: int = 0) -> list[dict]:
        rows = self._all(
            "SELECT * FROM orders WHERE tg_id = ? ORDER BY id DESC LIMIT ? OFFSET ?", (tg_id, limit, offset)
        )
        return [self._order(r) for r in rows]  # type: ignore[misc]

    def count_user_orders(self, tg_id: int) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM orders WHERE tg_id = ?", (tg_id,))
        return int(row["n"]) if row else 0

    def update_order(self, order_id: int, **fields: Any) -> None:
        allowed = {"status", "admin_chat_id", "admin_msg_id", "billz_order_id", "payment"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._exec(
            f"UPDATE orders SET {cols}, updated_at = ? WHERE id = ?",
            (*fields.values(), int(time.time()), order_id),
        )
