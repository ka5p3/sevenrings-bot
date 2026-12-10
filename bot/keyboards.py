"""Клавиатуры. Inline-кнопки собираются вручную построчно — так проще держать аккуратную сетку."""
from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton as B,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    WebAppInfo,
)

from . import texts as T
from .callbacks import (
    NOOP, Admin, Card, CardPhotos, CardQty, CartOp, Cat, Confirm, Delivery, Menu, Orders, Pay,
)
from .catalog import Category, Group, Variant


WEBAPP_URL: str | None = None


def configure(webapp_url: str | None) -> None:
    """С мини-приложением постоянная клавиатура не нужна — магазин открывается кнопкой «Магазин»."""
    global WEBAPP_URL
    WEBAPP_URL = webapp_url


def ik(rows: list[list[B]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


# ---------------------------------------------------------------- reply-меню
def main_menu() -> ReplyKeyboardMarkup | ReplyKeyboardRemove:
    if WEBAPP_URL:
        return ReplyKeyboardRemove()
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=T.BTN_CATALOG), KeyboardButton(text=T.BTN_CATEGORIES)],
            [KeyboardButton(text=T.BTN_CART), KeyboardButton(text=T.BTN_ORDERS)],
            [KeyboardButton(text=T.BTN_CASHBACK), KeyboardButton(text=T.BTN_SUPPORT)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Название или артикул товара…",
    )


def phone_request(saved_phone: str | None = None) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=T.BTN_SEND_PHONE, request_contact=True)]]
    if saved_phone:
        rows.append([KeyboardButton(text=saved_phone)])
    rows.append([KeyboardButton(text=T.BTN_CANCEL)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True)


def answer_options(*options: str) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=o)] for o in options if o]
    rows.append([KeyboardButton(text=T.BTN_CANCEL)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True)


def location_request() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=T.BTN_SEND_LOCATION, request_location=True)],
            [KeyboardButton(text=T.BTN_CANCEL)],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Район, улица, дом, ориентир",
    )


# ---------------------------------------------------------------- приветствие / поддержка
def menu_button() -> MenuButtonWebApp | None:
    return MenuButtonWebApp(text="Магазин", web_app=WebAppInfo(url=WEBAPP_URL)) if WEBAPP_URL else None


def open_shop(text: str = "🛍 Открыть магазин", path: str = "") -> InlineKeyboardMarkup | None:
    if not WEBAPP_URL:
        return None
    return ik([
        [B(text=text, web_app=WebAppInfo(url=WEBAPP_URL + path))],
        [B(text="💎 Кэшбек", callback_data=Menu(a="cashback").pack()),
         B(text="💬 Поддержка", callback_data=Menu(a="support").pack())],
    ])


def support(url: str) -> InlineKeyboardMarkup:
    return ik([
        [B(text="✈️ Написать в Telegram", url=url)],
        [B(text="📞 Контакт для звонка", callback_data=Menu(a="contact").pack())],
    ])


def to_catalog() -> InlineKeyboardMarkup:
    return ik([[B(text="🛍 Открыть каталог", callback_data=Menu(a="catalog").pack()),
                B(text="🗂 Категории", callback_data=Menu(a="categories").pack())]])


# ---------------------------------------------------------------- категории
def categories(items: list[Category], parent: Category | None, parent_back: str | None) -> InlineKeyboardMarkup:
    rows: list[list[B]] = []
    if parent is not None:
        rows.append([B(text=f"✨ Все товары раздела · {len(parent.groups)}",
                       callback_data=Card(s="c" + parent.key, i=0).pack())])
    buttons = [B(text=f"{c.name} · {len(c.groups)}", callback_data=Cat(k=c.key).pack()) for c in items]
    two_cols = all(len(c.name) <= 14 for c in items)
    step = 2 if two_cols else 1
    rows += [buttons[i:i + step] for i in range(0, len(buttons), step)]
    if parent_back is not None:
        rows.append([B(text="↩️ Назад", callback_data=Cat(k=parent_back).pack())])
    return ik(rows)


# ---------------------------------------------------------------- карточка товара
def card(
    scope: str,
    index: int,
    total: int,
    group: Group,
    variant: Variant,
    in_cart: float,
    cart_count: int,
    back_cat: str | None,
    currency: str,
) -> InlineKeyboardMarkup:
    rows: list[list[B]] = []

    if group.has_choice:
        chips = [
            B(text=("✓ " + v.label) if v.id == variant.id else v.label,
              callback_data=Card(s=scope, i=index, k=v.key).pack())
            for v in group.variants
        ]
        per_row = 4 if max(len(v.label) for v in group.variants) <= 6 else 2
        rows += [chips[i:i + per_row] for i in range(0, len(chips), per_row)]

    if in_cart:
        rows.append([
            B(text="➖", callback_data=CardQty(s=scope, i=index, k=variant.key, d=-1).pack()),
            B(text=f"В корзине: {T.qty(in_cart)}", callback_data=CartOp(op="show").pack()),
            B(text="➕", callback_data=CardQty(s=scope, i=index, k=variant.key, d=1).pack()),
        ])
    else:
        rows.append([B(text=f"🛒 В корзину · {T.num(variant.price)}",
                       callback_data=CardQty(s=scope, i=index, k=variant.key, d=1).pack())])

    if total > 1:
        prev_i = (index - 1) % total
        next_i = (index + 1) % total
        rows.append([
            B(text="◀️", callback_data=Card(s=scope, i=prev_i).pack()),
            B(text=f"{index + 1} / {total}", callback_data=NOOP),
            B(text="▶️", callback_data=Card(s=scope, i=next_i).pack()),
        ])

    extra: list[B] = []
    if len(group.photos) > 1:
        extra.append(B(text=f"🖼 Фото · {len(group.photos)}",
                       callback_data=CardPhotos(s=scope, i=index, k=variant.key).pack()))
    extra.append(B(text=f"🛒 Корзина · {cart_count}" if cart_count else "🛒 Корзина",
                   callback_data=CartOp(op="show").pack()))
    rows.append(extra)

    if back_cat is not None:
        rows.append([B(text="↩️ К категориям", callback_data=Cat(k=back_cat).pack())])
    return ik(rows)


# ---------------------------------------------------------------- корзина
def cart(lines) -> InlineKeyboardMarkup:
    rows: list[list[B]] = []
    for idx, line in enumerate(lines, 1):
        if not line.available:
            rows.append([B(text=f"✖️ Убрать «{T.cut(line.title, 22)}»",
                           callback_data=CartOp(op="del", k=line.key).pack())])
            continue
        rows.append([
            B(text="➖", callback_data=CartOp(op="dec", k=line.key).pack()),
            B(text=f"№{idx} · {T.qty(line.qty)} шт", callback_data=CartOp(op="open", k=line.key).pack()),
            B(text="➕", callback_data=CartOp(op="inc", k=line.key).pack()),
        ])
    rows.append([B(text="🗑 Очистить", callback_data=CartOp(op="clear").pack()),
                 B(text="🛍 Продолжить", callback_data=Menu(a="catalog").pack())])
    if any(line.available for line in lines):
        rows.append([B(text="✅ Оформить заказ", callback_data=CartOp(op="checkout").pack())])
    return ik(rows)


def cart_empty() -> InlineKeyboardMarkup:
    return to_catalog()


# ---------------------------------------------------------------- оформление
def delivery(enabled: bool) -> InlineKeyboardMarkup:
    rows = []
    if enabled:
        rows.append([B(text="🚚 Доставка", callback_data=Delivery(m="delivery").pack()),
                     B(text="🏬 Самовывоз", callback_data=Delivery(m="pickup").pack())])
    else:
        rows.append([B(text="🏬 Самовывоз", callback_data=Delivery(m="pickup").pack())])
    rows.append([B(text="✖️ Отменить", callback_data=Confirm(a="cancel").pack())])
    return ik(rows)


def payment(cashback_available: int | None, cashback_used: int, fully_covered: bool, currency: str) -> InlineKeyboardMarkup:
    rows: list[list[B]] = []
    if cashback_used:
        rows.append([B(text=f"✓ Кэшбек −{T.num(cashback_used)} · отменить", callback_data=Pay(m="cb_off").pack())])
    elif cashback_available:
        rows.append([B(text=f"💎 Списать кэшбек · {T.num(cashback_available)}", callback_data=Pay(m="cb_on").pack())])
    else:
        rows.append([B(text="💎 Кэшбек", callback_data=Pay(m="cashback").pack())])

    if fully_covered:
        rows.append([B(text="💎 Оплатить кэшбеком", callback_data=Pay(m="cashback").pack())])
    else:
        rows.append([B(text="💳 Payme", callback_data=Pay(m="payme").pack()),
                     B(text="💳 Click", callback_data=Pay(m="click").pack())])
        rows.append([B(text="💵 Наличными при получении", callback_data=Pay(m="cash").pack())])
    rows.append([B(text="✖️ Отменить", callback_data=Confirm(a="cancel").pack())])
    return ik(rows)


def confirm() -> InlineKeyboardMarkup:
    return ik([
        [B(text="✅ Подтвердить заказ", callback_data=Confirm(a="ok").pack())],
        [B(text="↩️ Изменить оплату", callback_data=Confirm(a="pay").pack()),
         B(text="✖️ Отменить", callback_data=Confirm(a="cancel").pack())],
    ])


def order_placed(pay_url: str | None, pay_name: str) -> InlineKeyboardMarkup:
    rows = []
    if pay_url:
        rows.append([B(text=f"💳 Оплатить через {pay_name}", url=pay_url)])
    if WEBAPP_URL:
        rows.append([B(text="📦 Мои заказы", web_app=WebAppInfo(url=WEBAPP_URL + "#profile/orders"))])
    else:
        rows.append([B(text="📦 Мои заказы", callback_data=Orders(a="list").pack()),
                     B(text="🛍 Каталог", callback_data=Menu(a="catalog").pack())])
    return ik(rows)


# ---------------------------------------------------------------- мои заказы
def orders_list(orders: list[dict], page: int, pages: int, currency: str) -> InlineKeyboardMarkup:
    rows = []
    for o in orders:
        icon = T.STATUS.get(o["status"], ("•", ""))[0]
        rows.append([B(
            text=f"{icon} №{o['id']} · {T.num(o['total'])} {currency} · {T.short_date(o['created_at'])}",
            callback_data=Orders(a="view", id=o["id"], p=page).pack(),
        )])
    if pages > 1:
        rows.append([
            B(text="◀️", callback_data=Orders(a="list", p=max(page - 1, 0)).pack()),
            B(text=f"{page + 1} / {pages}", callback_data=NOOP),
            B(text="▶️", callback_data=Orders(a="list", p=min(page + 1, pages - 1)).pack()),
        ])
    return ik(rows)


def order_details(order_id: int, page: int) -> InlineKeyboardMarkup:
    return ik([
        [B(text="🔁 Повторить заказ", callback_data=Orders(a="repeat", id=order_id, p=page).pack())],
        [B(text="↩️ К заказам", callback_data=Orders(a="list", p=page).pack()),
         B(text="💬 Поддержка", callback_data=Menu(a="support").pack())],
    ])


def no_orders() -> InlineKeyboardMarkup:
    return to_catalog()


# ---------------------------------------------------------------- админ
ADMIN_FLOW = ["confirmed", "paid", "shipped", "ready", "done", "cancelled"]


def admin_order(order: dict, push_enabled: bool) -> InlineKeyboardMarkup:
    status = order["status"]
    if status in ("done", "cancelled"):
        rows: list[list[B]] = []
    else:
        labels = {
            "confirmed": "✅ Подтвердить",
            "paid": "💳 Оплачен",
            "shipped": "🚚 В пути",
            "ready": "🏬 Готов к выдаче",
            "done": "🎉 Выполнен",
            "cancelled": "✖️ Отменить",
        }
        skip = {"ready"} if order["delivery"] == "delivery" else {"shipped"}
        rank = ["new", *ADMIN_FLOW[:-1]]  # cancelled доступен всегда
        current = rank.index(status) if status in rank else 0
        buttons = [
            B(text=labels[s], callback_data=Admin(id=order["id"], a=s).pack())
            for s in ADMIN_FLOW
            if s not in skip and (s == "cancelled" or rank.index(s) > current)
        ]
        rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if push_enabled and not order.get("billz_order_id") and status != "cancelled":
        rows.append([B(text="📤 Провести продажу в BILLZ", callback_data=Admin(id=order["id"], a="billz").pack())])
    return ik(rows)
