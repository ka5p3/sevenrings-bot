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
-- Служебные значения (состояние фоновой загрузки покупок и т.п.)
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Копия отчёта BILLZ «Покупки клиентов»: строка = товар в чеке. В API нет покупок одного клиента,
-- поэтому бот держит покупки всех клиентов за период и показывает каждому его чеки.
CREATE TABLE IF NOT EXISTS billz_purchases (
    row_key      TEXT    PRIMARY KEY,
    order_id     TEXT    NOT NULL,
    order_number TEXT,
    order_type   TEXT,
    customer_id  TEXT,
    phones       TEXT,              -- последние 9 цифр номеров через запятую: ",977759700,"
    sold_at      INTEGER NOT NULL,
    day          TEXT    NOT NULL,  -- YYYY-MM-DD по Ташкенту
    shop_name    TEXT,
    product_id   TEXT,
    product_name TEXT,
    sku          TEXT,
    qty          REAL    NOT NULL DEFAULT 0,
    returned     REAL    NOT NULL DEFAULT 0,
    gross        REAL    NOT NULL DEFAULT 0,
    net          REAL    NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_purchases_customer ON billz_purchases (customer_id, sold_at DESC);
CREATE INDEX IF NOT EXISTS idx_purchases_day ON billz_purchases (day);
-- Рассылки новостей и акций: пост лежит в группе менеджеров, покупателям уходит его копия
CREATE TABLE IF NOT EXISTS broadcasts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id        INTEGER NOT NULL,             -- где лежит пост
    message_id     INTEGER NOT NULL DEFAULT 0,   -- сам пост (0 — ещё ждём его)
    prompt_msg_id  INTEGER,                      -- подсказка «пришлите пост ответом»
    control_msg_id INTEGER,                      -- сообщение с кнопками и ходом рассылки
    button_text    TEXT,
    button_path    TEXT,
    created_by     INTEGER,
    created_name   TEXT,
    created_at     INTEGER NOT NULL,
    status         TEXT    NOT NULL,             -- await_post | draft | sending | stopping | done | stopped | cancelled | failed
    cursor         INTEGER NOT NULL DEFAULT 0,   -- последний tg_id, до кого дошла очередь
    total          INTEGER NOT NULL DEFAULT 0,
    sent           INTEGER NOT NULL DEFAULT 0,
    blocked        INTEGER NOT NULL DEFAULT 0,
    failed         INTEGER NOT NULL DEFAULT 0,
    error          TEXT,
    started_at     INTEGER,
    finished_at    INTEGER
);
"""

BROADCAST_FIELDS = {"message_id", "prompt_msg_id", "control_msg_id", "button_text", "button_path", "status",
                    "cursor", "total", "sent", "blocked", "failed", "error", "started_at", "finished_at"}

PURCHASE_COLUMNS = ("row_key", "order_id", "order_number", "order_type", "customer_id", "phones", "sold_at", "day",
                    "shop_name", "product_id", "product_name", "sku", "qty", "returned", "gross", "net")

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
            if "blocked" not in cols:  # миграция: покупатель заблокировал бота — рассылки его пропускают
                self._conn.execute("ALTER TABLE users ADD COLUMN blocked INTEGER NOT NULL DEFAULT 0")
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
            # покупатель снова пишет боту — значит, разблокировал: рассылки опять до него доходят
            "ON CONFLICT(tg_id) DO UPDATE SET username = excluded.username, updated_at = excluded.updated_at, "
            "blocked = 0",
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

    # --------------------------------------------------------------------- kv
    def kv_get(self, key: str) -> Any:
        row = self._one("SELECT value FROM kv WHERE key = ?", (key,))
        if not row:
            return None
        try:
            return json.loads(row["value"])
        except ValueError:
            return None

    def kv_set(self, key: str, value: Any) -> None:
        self._exec(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # --------------------------------------------------------------- рассылки
    def create_broadcast(self, *, chat_id: int, message_id: int = 0, prompt_msg_id: int | None = None,
                         button_text: str | None = None, button_path: str | None = None,
                         created_by: int | None = None, created_name: str = "", status: str = "draft") -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO broadcasts (chat_id, message_id, prompt_msg_id, button_text, button_path, created_by, "
                "created_name, created_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (chat_id, message_id, prompt_msg_id, button_text, button_path, created_by, created_name,
                 int(time.time()), status),
            )
            return int(cur.lastrowid)

    def get_broadcast(self, bc_id: int) -> dict | None:
        return self._one("SELECT * FROM broadcasts WHERE id = ?", (bc_id,))

    def broadcast_by_prompt(self, chat_id: int, prompt_msg_id: int) -> dict | None:
        return self._one("SELECT * FROM broadcasts WHERE chat_id = ? AND prompt_msg_id = ? ORDER BY id DESC LIMIT 1",
                         (chat_id, prompt_msg_id))

    def update_broadcast(self, bc_id: int, **fields: Any) -> None:
        fields = {k: v for k, v in fields.items() if k in BROADCAST_FIELDS}
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self._exec(f"UPDATE broadcasts SET {sets} WHERE id = ?", (*fields.values(), bc_id))

    def broadcasts_in_progress(self) -> list[dict]:
        return self._all("SELECT * FROM broadcasts WHERE status IN ('sending', 'stopping') ORDER BY id")

    def count_recipients(self) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM users WHERE blocked = 0 AND tg_id > 0")
        return int(row["n"]) if row else 0

    def recipients_after(self, tg_id: int, limit: int = 500) -> list[int]:
        rows = self._all("SELECT tg_id FROM users WHERE blocked = 0 AND tg_id > ? ORDER BY tg_id LIMIT ?",
                         (max(tg_id, 0), limit))
        return [int(r["tg_id"]) for r in rows]

    def mark_blocked(self, tg_id: int) -> None:
        self._exec("UPDATE users SET blocked = 1 WHERE tg_id = ?", (tg_id,))

    # -------------------------------------------------------- покупки в BILLZ
    def replace_purchases(self, from_day: str, rows: list[dict], drop_before: str | None = None) -> None:
        """Заменяет покупки начиная с from_day свежими из BILLZ (одной транзакцией).

        drop_before — заодно убрать всё старше этой даты (при полной перезагрузке периода).
        """
        cols = ", ".join(PURCHASE_COLUMNS)
        marks = ", ".join("?" for _ in PURCHASE_COLUMNS)
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM billz_purchases WHERE day >= ?", (from_day,))
            if drop_before:
                self._conn.execute("DELETE FROM billz_purchases WHERE day < ?", (drop_before,))
            self._conn.executemany(
                f"INSERT OR REPLACE INTO billz_purchases ({cols}) VALUES ({marks})",
                [tuple(r.get(c) for c in PURCHASE_COLUMNS) for r in rows],
            )

    def purchases_for(self, customer_ids: list[str], phone_tail: str = "", limit: int = 600) -> list[dict]:
        """Строки покупок клиента: по id карт BILLZ или по номеру телефона (последние 9 цифр)."""
        ids = [i for i in dict.fromkeys(customer_ids) if i]
        where, args = [], []
        if ids:
            where.append(f"customer_id IN ({', '.join('?' for _ in ids)})")
            args.extend(ids)
        if len(phone_tail) == 9 and phone_tail.isdigit():
            where.append("phones LIKE ?")
            args.append(f"%,{phone_tail},%")
        if not where:
            return []
        return self._all(
            f"SELECT * FROM billz_purchases WHERE {' OR '.join(where)} ORDER BY sold_at DESC, order_id, rowid LIMIT ?",
            (*args, limit),
        )

    def count_purchase_rows(self) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM billz_purchases")
        return int(row["n"]) if row else 0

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
