"""Все тексты бота и форматирование. Чтобы поменять формулировку — правьте здесь."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

TZ = timezone(timedelta(hours=5))  # Ташкент

# ---------------------------------------------------------------- меню
BTN_CATALOG = "🛍 Каталог"
BTN_CATEGORIES = "🗂 Категории"
BTN_CART = "🛒 Корзина"
BTN_ORDERS = "📦 Мои заказы"
BTN_SEARCH = "🔎 Поиск"
BTN_SUPPORT = "💬 Поддержка"
BTN_CASHBACK = "💎 Кэшбек"
BTN_CANCEL = "✖️ Отмена"
BTN_SEND_PHONE = "📱 Отправить мой номер"
BTN_SEND_LOCATION = "📍 Отправить геолокацию"

MENU_BUTTONS = {BTN_CATALOG, BTN_CATEGORIES, BTN_CART, BTN_ORDERS, BTN_SEARCH, BTN_SUPPORT, BTN_CASHBACK}

# ---------------------------------------------------------------- справочники
STATUS = {
    "new": ("🆕", "Новый"),
    "confirmed": ("✅", "Подтверждён"),
    "paid": ("💳", "Оплачен"),
    "shipped": ("🚚", "В пути"),
    "ready": ("🏬", "Готов к выдаче"),
    "done": ("🎉", "Выполнен"),
    "cancelled": ("✖️", "Отменён"),
}

PAYMENT = {
    "payme": "💳 Payme",
    "click": "💳 Click",
    "cash": "💵 Наличными при получении",
    "cashback": "💎 Кэшбеком",
}


def payment_label(payment: str, cashback: int | float = 0) -> str:
    """«💎 Кэшбеком + 💳 Payme», если часть суммы списана кэшбеком, а остаток оплачивается иначе."""
    base = PAYMENT.get(payment, payment)
    if cashback and payment != "cashback":
        return f"{PAYMENT['cashback']} + {base}"
    return base


DELIVERY = {
    "delivery": "🚚 Доставка",
    "pickup": "🏬 Самовывоз",
}


# ---------------------------------------------------------------- форматирование
def money(amount: float, currency: str = "сум") -> str:
    return f"{int(round(amount)):,}".replace(",", " ") + f" {currency}"


def num(amount: float) -> str:
    return f"{int(round(amount)):,}".replace(",", " ")


def qty(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def status_line(code: str) -> str:
    icon, label = STATUS.get(code, ("•", code))
    return f"{icon} {label}"


def date(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y, %H:%M")


def short_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m")


def h(text: str | None) -> str:
    return escape(text or "", quote=False)


def cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------- приветствие
def welcome(shop: str, tagline: str, first_name: str) -> str:
    lines = [f"<b>{h(shop.upper())}</b>"]
    if tagline:
        lines.append(f"<i>{h(tagline)}</i>")
    lines += [
        "",
        f"Здравствуйте, {h(first_name)}! 👋",
        "Здесь можно посмотреть наличие, собрать корзину и оформить заказ за пару минут.",
        "",
        "🛍 <b>Каталог</b> — все товары подряд",
        "🗂 <b>Категории</b> — по разделам и подкатегориям",
        "🔎 <b>Поиск</b> — просто напишите название или артикул",
        "💎 <b>Кэшбек</b> — копите бонусы с каждой покупки",
    ]
    return "\n".join(lines)


OPEN_SHOP_HINT = "🛍 Каталог, корзина, кэшбек и заказы — в магазине Seven Rings"
IN_WEBAPP_CATALOG = "Каталог с фото, размерами и ценами теперь в мини-приложении магазина 👇"
IN_WEBAPP_CATEGORIES = "Категории и подкатегории магазина — в мини-приложении 👇"
IN_WEBAPP_CART = "Корзина теперь в мини-приложении магазина 👇"
IN_WEBAPP_ORDERS = "Заказы, их статусы и кэшбек — в профиле мини-приложения 👇"


def welcome_webapp(shop: str, tagline: str, first_name: str) -> str:
    lines = [f"<b>{h(shop.upper())}</b>"]
    if tagline:
        lines.append(f"<i>{h(tagline)}</i>")
    lines += [
        "",
        f"Здравствуйте, {h(first_name)}! 👋",
        "Весь каталог с фото, размерами и ценами — в нашем магазине прямо в Telegram.",
        "",
        "Нажмите «Открыть магазин» 👇",
    ]
    return "\n".join(lines)


PHONE_SAVED = "✓ Номер сохранён. Можно вернуться в магазин."


def support(shop: str, username: str, phone: str) -> str:
    return (
        f"<b>Поддержка {h(shop)}</b>\n\n"
        "Подскажем по наличию, размерам, доставке и оплате — пишите или звоните.\n\n"
        f"✈️ Telegram: {h(username)}\n"
        f"📞 Телефон: {h(phone)}"
    )


SEARCH_PROMPT = (
    "<b>Поиск</b>\n\n"
    "Напишите, что ищете — название, часть названия или артикул.\n"
    "<i>Например: «кольцо» или «SR-012»</i>"
)

CATALOG_UNAVAILABLE = (
    "Каталог сейчас обновляется ⏳\nПопробуйте ещё раз через минуту — или напишите нам в поддержку."
)

CATALOG_EMPTY = "В каталоге пока нет товаров в наличии. Загляните чуть позже ✨"


def nothing_found(query: str) -> str:
    return f"По запросу «{h(cut(query, 40))}» ничего не нашлось.\nПопробуйте другое слово или откройте категории."


# ---------------------------------------------------------------- категории
def categories_root() -> str:
    return "<b>Категории</b>\n\nВыберите раздел 👇"


def category_screen(name: str, total: int) -> str:
    return f"<b>{h(name)}</b>\n{total} {plural(total, 'товар', 'товара', 'товаров')} в наличии\n\nВыберите подкатегорию 👇"


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


# ---------------------------------------------------------------- карточка товара
def product_card(group, variant, currency: str, in_cart: float, title_hint: str = "") -> str:
    lines: list[str] = []
    if title_hint:
        lines.append(f"<i>{h(title_hint)}</i>")
    lines.append(f"<b>{h(group.name)}</b>")
    if variant.attrs:
        lines.append(h(" · ".join(f"{n}: {v}" for n, v in variant.attrs)))
    lines.append("")

    price = f"<b>{money(variant.price, currency)}</b>"
    if variant.old_price:
        off = round(100 - variant.price * 100 / variant.old_price)
        price += f"   <s>{num(variant.old_price)}</s>   🔥 −{off}%"
    lines.append(price)

    if group.description:
        lines += ["", h(cut(group.description, 450))]

    meta = []
    if variant.sku:
        meta.append(f"арт. {h(variant.sku)}")
    if variant.stock > 0:
        meta.append(f"осталось {qty(variant.stock)} шт" if variant.stock <= 3 else f"в наличии {qty(variant.stock)} шт")
    if meta:
        lines += ["", "<i>" + " · ".join(meta) + "</i>"]
    return "\n".join(lines)


# ---------------------------------------------------------------- корзина
CART_EMPTY = "<b>Корзина пуста</b>\n\nЗагляните в каталог — добавляйте товары кнопкой «🛒 В корзину»."


def cart(lines, currency: str) -> str:
    out = ["<b>Корзина</b>", ""]
    n = 0
    for idx, line in enumerate(lines, 1):
        if not line.available:
            out.append(f"<b>{idx}.</b> <s>{h(line.title)}</s>\n      <i>нет в наличии — уберите из корзины</i>")
            continue
        n += line.qty
        sum_line = (
            f"{num(line.price)} × {qty(line.qty)} = <b>{money(line.sum, currency)}</b>"
            if line.qty != 1
            else f"<b>{money(line.sum, currency)}</b>"
        )
        note = "\n      <i>больше нет в наличии</i>" if line.capped else ""
        out.append(f"<b>{idx}.</b> {h(line.title)}\n      {sum_line}{note}")
    total = sum(line.sum for line in lines if line.available)
    out += ["", f"Товаров: {qty(n)}", f"Итого: <b>{money(total, currency)}</b>"]
    return "\n".join(out)


# ---------------------------------------------------------------- оформление
def step(n: int, total: int, title: str) -> str:
    return f"<b>{title}</b>  ·  шаг {n} из {total}"


def ask_phone(n: int, total: int) -> str:
    return (
        step(n, total, "Контакт")
        + "\n\nНажмите «📱 Отправить мой номер» внизу или напишите номер в формате "
        "<code>+998 90 123 45 67</code>."
    )


BAD_PHONE = "Не получилось распознать номер 🙈\nНапишите его так: <code>+998 90 123 45 67</code>"


def ask_delivery(n: int, total: int, pickup_address: str) -> str:
    text = step(n, total, "Получение") + "\n\nКак удобнее получить заказ?"
    if pickup_address:
        text += f"\n\n🏬 Самовывоз: {h(pickup_address)}"
    return text


def ask_address(n: int, total: int) -> str:
    return (
        step(n, total, "Адрес доставки")
        + "\n\nНапишите адрес (район, улица, дом, ориентир) или отправьте геолокацию кнопкой внизу."
    )


def payment_screen(n: int, total: int, subtotal: int, cashback_available: int | None,
                   cashback_used: int, currency: str) -> str:
    lines = [step(n, total, "Оплата"), ""]
    if cashback_used:
        lines += [f"Сумма заказа: {money(subtotal, currency)}", f"💎 Кэшбек: −{money(cashback_used, currency)}"]
    lines.append(f"К оплате: <b>{money(subtotal - cashback_used, currency)}</b>")
    if not cashback_used and cashback_available:
        lines.append(f"💎 Можно списать кэшбеком: {money(cashback_available, currency)}")
    lines += ["", "Выберите способ оплаты 👇"]
    return "\n".join(lines)


CASHBACK_NEED_VERIFY = ("Чтобы списать кэшбек, подтвердите номер: начните оформление заново и нажмите "
                        "«📱 Отправить мой номер».")


def no_cashback(found: bool) -> str:
    if not found:
        return ("Карта клиента с вашим номером пока не найдена. "
                "Зарегистрируйтесь в программе лояльности кнопкой «💎 Кэшбек» в меню — "
                "и кэшбек начнёт копиться с покупок.")
    return "Кэшбек пока не накоплен. Он начисляется с каждой покупки и хранится в вашей карте клиента."


def map_url(address: str) -> str | None:
    if not address.startswith("geo:"):
        return None
    lat, lon = address[4:].split(",", 1)
    return f"https://yandex.uz/maps/?pt={lon},{lat}&z=17&l=map"


def address_line(delivery: str, address: str, pickup_address: str, admin: bool = False) -> str:
    if delivery == "pickup":
        return "🏬 Самовывоз" + (f": {h(pickup_address)}" if pickup_address else "")
    url = map_url(address)
    if url:
        if admin:
            return f'🚚 Доставка: <a href="{escape(url, quote=True)}">📍 точка на карте</a>'
        return "🚚 Доставка: 📍 по геолокации"
    return f"🚚 Доставка: {h(address)}"


def order_items(items: list[dict], currency: str, with_sku: bool = False) -> str:
    rows = []
    for i, it in enumerate(items, 1):
        title = it["name"] + (f" · {it['label']}" if it.get("label") else "")
        sku = f" <i>({h(it['sku'])})</i>" if with_sku and it.get("sku") else ""
        rows.append(f"{i}. {h(title)}{sku} × {qty(it['qty'])} — {num(it['price'] * it['qty'])}")
    return "\n".join(rows)


def confirm(draft: dict, currency: str, pickup_address: str) -> str:
    lines = ["<b>Проверьте заказ</b>", "", order_items(draft["items"], currency), ""]
    lines.append(f"📞 {h(draft['phone'])}")
    lines.append(address_line(draft["delivery"], draft.get("address", ""), pickup_address))
    lines.append(f"Оплата: {payment_label(draft['payment'], draft['cashback'])}")
    if draft["cashback"]:
        lines.append(f"💎 Кэшбек: −{money(draft['cashback'], currency)}")
    lines += ["", f"Итого к оплате: <b>{money(draft['total'], currency)}</b>"]
    return "\n".join(lines)


def order_placed(order_id: int, payment: str, has_link: bool) -> str:
    text = (
        f"<b>Заказ №{order_id} оформлен</b> 🎉\n\n"
        "Спасибо! Менеджер свяжется с вами, чтобы подтвердить заказ."
    )
    if payment in ("payme", "click"):
        name = "Payme" if payment == "payme" else "Click"
        text += (f"\n\nОплатить через {name} можно по кнопке ниже." if has_link
                 else f"\n\nСсылку на оплату через {name} пришлёт менеджер.")
    text += "\n\nСтатус заказа всегда можно посмотреть в «📦 Мои заказы»."
    return text


ORDER_CHANGED = "Пока вы оформляли заказ, наличие изменилось. Проверьте корзину 👇"
CHECKOUT_CANCELLED = "Оформление отменено. Корзина сохранена 🛒"
CHECKOUT_EXPIRED = "Сессия оформления устарела. Откройте корзину и начните заново."


# ---------------------------------------------------------------- мои заказы
def orders_list(total: int, cashback: int | None, currency: str) -> str:
    lines = ["<b>Мои заказы</b>"]
    if cashback is not None:
        lines.append(f"💎 Ваш кэшбек: <b>{money(cashback, currency)}</b>")
    lines += ["", f"Всего заказов: {total}. Нажмите на заказ, чтобы открыть детали."]
    return "\n".join(lines)


NO_ORDERS = "<b>Мои заказы</b>\n\nЗаказов пока нет. Самое время что-нибудь выбрать ✨"


def order_details(order: dict, currency: str, pickup_address: str) -> str:
    lines = [
        f"<b>Заказ №{order['id']}</b>",
        f"<i>{date(order['created_at'])}</i>",
        "",
        f"Статус: <b>{status_line(order['status'])}</b>",
        "",
        order_items(order["items"], currency),
        "",
        address_line(order["delivery"], order.get("address") or "", pickup_address),
        f"Оплата: {payment_label(order['payment'], order['cashback'])}",
    ]
    if order["cashback"]:
        lines.append(f"💎 Кэшбек: −{money(order['cashback'], currency)}")
    lines += ["", f"Итого: <b>{money(order['total'], currency)}</b>"]
    return "\n".join(lines)


def status_changed(order_id: int, status: str, shop: str, pickup_address: str, support_username: str) -> str:
    messages = {
        "confirmed": f"Заказ №{order_id} подтверждён ✅\nМы уже собираем его.",
        "paid": f"Оплата по заказу №{order_id} получена 💳\nСпасибо!",
        "shipped": f"Заказ №{order_id} в пути 🚚\nКурьер позвонит перед доставкой.",
        "ready": f"Заказ №{order_id} готов к выдаче 🏬"
                 + (f"\nЖдём вас: {h(pickup_address)}" if pickup_address else ""),
        "done": f"Заказ №{order_id} выполнен 🎉\nСпасибо, что выбираете {h(shop)}!",
        "cancelled": f"Заказ №{order_id} отменён.\nЕсли это ошибка — напишите нам: {h(support_username)}",
    }
    return messages.get(status, f"Статус заказа №{order_id}: {status_line(status)}")


# ---------------------------------------------------------------- админ
def admin_order(order: dict, user: dict | None, currency: str, pickup_address: str) -> str:
    who = h(order.get("name") or "Клиент")
    if user and user.get("username"):
        who += f" (@{h(user['username'])})"
    lines = [
        f"{STATUS.get(order['status'], ('•', ''))[0]} <b>Заказ №{order['id']}</b>",
        f"<i>{date(order['created_at'])}</i>",
        "",
        f"👤 <a href=\"tg://user?id={order['tg_id']}\">{who}</a>",
        f"📞 {h(order['phone'])}",
        address_line(order["delivery"], order.get("address") or "", pickup_address, admin=True),
        f"Оплата: {payment_label(order['payment'], order['cashback'])}",
        *([f"💬 {h(order['comment'])}"] if order.get("comment") else []),
        "",
        order_items(order["items"], currency, with_sku=True),
        "",
        f"Сумма: {money(order['subtotal'], currency)}",
    ]
    if order["cashback"]:
        lines.append(f"💎 Кэшбек: −{money(order['cashback'], currency)}")
    lines += [f"<b>К оплате: {money(order['total'], currency)}</b>", "", f"Статус: <b>{status_line(order['status'])}</b>"]
    if order.get("billz_order_id"):
        lines.append(f"BILLZ: проведён ✓ <code>{h(order['billz_order_id'])}</code>")
    return "\n".join(lines)


# ---------------------------------------------------------------- программа лояльности
def loyalty_intro(shop: str) -> str:
    return (
        f"<b>Программа лояльности {h(shop)}</b>\n\n"
        "Копите кэшбек с каждой покупки — в магазине и здесь, в боте — "
        "и оплачивайте им следующие заказы.\n\n"
        "Чтобы зарегистрироваться, нажмите «📱 Отправить мой номер» внизу."
    )


LOYALTY_ASK_FIRST = "Как вас зовут? Напишите имя 🙂"
LOYALTY_ASK_LAST = "И фамилию, пожалуйста."
LOYALTY_SKIP = "Пропустить"
LOYALTY_OWN_CONTACT = "Отправьте, пожалуйста, свой номер — кнопкой «📱 Отправить мой номер» внизу."
LOYALTY_UNAVAILABLE = "Не получилось связаться с программой лояльности. Попробуйте чуть позже 🙏"
LOYALTY_CANCELLED = "Регистрацию можно пройти в любой момент — кнопка «💎 Кэшбек» в меню."


def loyalty_card(name: str, phone: str, balance: int | None, currency: str, new: bool = False) -> str:
    lines = [f"<b>Готово, {h(name)}!</b> 🎉" if new else "<b>Мой кэшбек</b>", ""]
    if new:
        lines += ["Вы участник программы лояльности.", ""]
    lines.append(f"💎 На счёте: <b>{money(balance, currency)}</b>" if balance is not None
                 else "💎 Баланс сейчас недоступен — загляните чуть позже")
    lines += [
        f"📞 Карта привязана к номеру {h(phone)}",
        "",
        "Кэшбек начисляется с покупок и списывается при оформлении заказа.",
    ]
    return "\n".join(lines)


def group_connected(title: str, chat_id: int, is_admin_chat: bool) -> str:
    text = f"👋 Бот подключён к группе «{h(title)}».\nID группы: <code>{chat_id}</code>"
    if is_admin_chat:
        return text + "\n\nНовые заказы будут приходить сюда ✓"
    return text + "\n\nЧтобы заказы приходили сюда, этот ID нужно указать в настройках бота (ADMIN_CHAT_ID)."
