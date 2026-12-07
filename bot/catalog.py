"""Кэш каталога BILLZ: товары, варианты (размеры/цвета), дерево категорий.

Модуль не зависит от Telegram и HTTP — его легко тестировать на фейковых данных.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol

log = logging.getLogger(__name__)

ROOT = "root"


def short_key(value: str, length: int = 10) -> str:
    """Короткий стабильный ключ для callback_data (лимит Telegram — 64 байта)."""
    return hashlib.sha1(value.encode()).hexdigest()[:length]


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _natural_key(text: str) -> tuple:
    """Сортировка «как человек»: 16 < 16.5 < 17 < 17.5 < S < M."""
    cleaned = text.strip().replace(",", ".")
    try:
        return (0, float(cleaned), "")
    except ValueError:
        pass
    sizes = ["xxs", "xs", "s", "m", "l", "xl", "xxl", "xxxl"]
    low = cleaned.lower()
    if low in sizes:
        return (1, float(sizes.index(low)), "")
    parts = re.split(r"(\d+(?:\.\d+)?)", low)
    return (2, 0.0, tuple((0, float(p)) if re.fullmatch(r"\d+(?:\.\d+)?", p) else (1, p) for p in parts if p))


# ---------------------------------------------------------------------------
# Модели
# ---------------------------------------------------------------------------
@dataclass
class Variant:
    id: str
    name: str
    sku: str
    price: int
    old_price: int | None
    stock: float
    photos: list[str]
    attrs: list[tuple[str, str]]
    description: str
    category_ids: list[str]
    parent_id: str | None
    label: str = ""

    @property
    def key(self) -> str:
        return short_key(self.id)


@dataclass
class Group:
    """Карточка товара. Если в BILLZ есть варианты (размеры и т.п.) — они внутри."""

    key: str
    name: str
    variants: list[Variant]

    @property
    def photos(self) -> list[str]:
        for v in self.variants:
            if v.photos:
                return v.photos
        return []

    @property
    def min_price(self) -> int:
        return min(v.price for v in self.variants)

    @property
    def has_choice(self) -> bool:
        return len(self.variants) > 1

    @property
    def description(self) -> str:
        for v in self.variants:
            if v.description:
                return v.description
        return ""

    @property
    def category_ids(self) -> set[str]:
        out: set[str] = set()
        for v in self.variants:
            out.update(v.category_ids)
        return out

    def variant(self, vkey: str | None) -> Variant:
        if vkey:
            for v in self.variants:
                if v.key == vkey:
                    return v
        return self.variants[0]


@dataclass
class Category:
    id: str
    name: str
    parent_id: str | None
    children: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)  # ключи групп, вкл. подкатегории

    @property
    def key(self) -> str:
        return short_key(self.id, 8)


# ---------------------------------------------------------------------------
# Разбор ответа BILLZ
# ---------------------------------------------------------------------------
def parse_product(raw: dict, shop_ids: Iterable[str] = (), shop_names: Iterable[str] = ()) -> Variant | None:
    pid = raw.get("id")
    if not pid:
        return None
    ids = set(shop_ids)
    names = {n.casefold() for n in shop_names}

    def shop_ok(entry: dict) -> bool:
        if not ids and not names:
            return True
        return entry.get("shop_id") in ids or str(entry.get("shop_name") or "").strip().casefold() in names

    stock = 0.0
    for m in raw.get("shop_measurement_values") or []:
        if not shop_ok(m):
            continue
        stock += _num(m.get("active_measurement_value"))

    price: float | None = None
    old_price: float | None = None
    for sp in raw.get("shop_prices") or []:
        if not shop_ok(sp):
            continue
        retail = _num(sp.get("retail_price"))
        if retail <= 0:
            continue
        promo = _num(sp.get("promo_price"))
        if 0 < promo < retail:
            price, old_price = promo, retail
        else:
            price, old_price = retail, None
        break
    if price is None:
        return None

    photos_raw = sorted(
        (p for p in raw.get("photos") or [] if isinstance(p, dict) and p.get("photo_url")),
        key=lambda p: (not p.get("is_main"), _num(p.get("sequence"))),
    )
    photos = [p["photo_url"] for p in photos_raw]
    if not photos:
        for k in ("main_image_url_full", "main_image_url"):
            if raw.get(k):
                photos = [raw[k]]
                break

    attrs = [
        (str(a.get("attribute_name")).strip(), str(a.get("attribute_value")).strip())
        for a in raw.get("product_attributes") or []
        if isinstance(a, dict) and a.get("attribute_name") and a.get("attribute_value") not in (None, "")
    ]

    return Variant(
        id=str(pid),
        name=(raw.get("name") or "").strip() or "Без названия",
        sku=str(raw.get("sku") or "").strip(),
        price=int(round(price)),
        old_price=int(round(old_price)) if old_price else None,
        stock=stock,
        photos=photos,
        attrs=attrs,
        description=(raw.get("description") or "").strip(),
        category_ids=[str(c["id"]) for c in raw.get("categories") or [] if isinstance(c, dict) and c.get("id")],
        parent_id=str(raw["parent_id"]) if raw.get("parent_id") else None,
    )


def _common_words(names: list[str]) -> str:
    split = [n.split() for n in names]
    common: list[str] = []
    for words in zip(*split, strict=False):
        if all(w == words[0] for w in words):
            common.append(words[0])
        else:
            break
    return " ".join(common).strip(" -–—/,·|(")


def group_variants(variants: list[Variant], enabled: bool = True) -> list[Group]:
    buckets: dict[str, list[Variant]] = {}
    for v in variants:
        key = v.parent_id if (enabled and v.parent_id) else v.id
        buckets.setdefault(key, []).append(v)

    groups: list[Group] = []
    for gid, vs in buckets.items():
        if len(vs) == 1:
            vs[0].label = ""
            groups.append(Group(key=short_key(gid), name=vs[0].name, variants=vs))
            continue

        prefix = _common_words([v.name for v in vs])
        name = prefix if len(prefix) >= 3 else vs[0].name

        attr_names: list[str] = []
        for v in vs:
            for n, _ in v.attrs:
                if n not in attr_names:
                    attr_names.append(n)
        differing = [n for n in attr_names if len({dict(v.attrs).get(n) for v in vs}) > 1]

        for i, v in enumerate(vs):
            if differing:
                v.label = " · ".join(dict(v.attrs).get(n, "—") for n in differing)
            else:
                suffix = v.name[len(prefix):].strip(" -–—/,·|()") if v.name.startswith(prefix) else ""
                v.label = suffix or v.sku or f"Вариант {i + 1}"
        vs.sort(key=lambda v: _natural_key(v.label))
        groups.append(Group(key=short_key(gid), name=name, variants=vs))
    return groups


def build_categories(raw_categories: list[dict], products_raw: list[dict]) -> dict[str, Category]:
    cats: dict[str, Category] = {}

    def add(c: dict, parent: str | None = None) -> None:
        if not isinstance(c, dict) or not c.get("id"):
            return
        cid = str(c["id"])
        pid = c.get("parent_id") or parent
        pid = str(pid) if pid else None
        if cid not in cats:
            cats[cid] = Category(cid, (c.get("name") or "").strip() or "Без названия", pid)
        elif pid and not cats[cid].parent_id:
            cats[cid].parent_id = pid
        for sub in c.get("subRows") or c.get("sub_rows") or c.get("children") or []:
            add(sub, cid)

    for c in raw_categories:
        add(c)
    for p in products_raw:
        for c in p.get("categories") or []:
            add(c)

    for c in cats.values():  # «висячие» родители и петли -> корень
        if c.parent_id == c.id or (c.parent_id and c.parent_id not in cats):
            c.parent_id = None
    return cats


# ---------------------------------------------------------------------------
# Каталог
# ---------------------------------------------------------------------------
class ProductSource(Protocol):
    async def get_products(self) -> list[dict]: ...
    async def get_categories(self) -> list[dict]: ...


class Catalog:
    def __init__(
        self,
        source: ProductSource,
        *,
        shop_ids: Iterable[str] = (),
        shop_names: Iterable[str] = (),
        hide_out_of_stock: bool = True,
        group_variations: bool = True,
        ttl: int = 300,
        first_seen: Callable[[list[str]], dict[str, int]] | None = None,
    ) -> None:
        self.source = source
        self.shop_ids = tuple(shop_ids)
        self.shop_names = tuple(shop_names)
        self.hide_out_of_stock = hide_out_of_stock
        self.group_variations = group_variations
        self.ttl = ttl
        # id товаров BILLZ -> когда появились впервые (хранилище даёт бот; без него новизна = порядок BILLZ)
        self._first_seen_fn = first_seen
        self.updated_at = 0.0
        self.stats: dict[str, int] = {}
        self._lock = asyncio.Lock()
        self._clear()

    def _clear(self) -> None:
        self.groups: list[Group] = []
        self.group_by_key: dict[str, Group] = {}
        self.variant_by_id: dict[str, Variant] = {}
        self.variant_by_key: dict[str, Variant] = {}
        self.group_of_variant: dict[str, Group] = {}
        self.categories: dict[str, Category] = {}
        self.category_by_key: dict[str, Category] = {}
        self.roots: list[str] = []
        self.first_seen: dict[str, int] = {}

    def added_at(self, group: Group) -> int:
        """Когда карточка появилась в магазине: по самому раннему варианту (новый размер не делает кольцо новинкой)."""
        return min((self.first_seen.get(v.id, 0) for v in group.variants), default=0)

    # ----------------------------------------------------------- refreshing
    def _usable(self) -> bool:
        # каталог обновляется в фоне; покупатель ждёт загрузку, только если данных нет
        # или фоновое обновление давно не срабатывало
        return bool(self.updated_at) and time.monotonic() - self.updated_at < self.ttl * 3

    async def ensure_fresh(self) -> None:
        if self._usable():
            return
        async with self._lock:
            if self._usable():
                return
            try:
                await self.refresh()
            except Exception:
                if not self.updated_at:
                    raise
                log.exception("Не удалось обновить каталог BILLZ, показываю прошлую версию")
                self.updated_at = time.monotonic() - self.ttl * 3 + 60  # повторим через минуту

    async def refresh_locked(self) -> None:
        async with self._lock:
            await self.refresh()

    async def refresh(self) -> None:
        started = time.monotonic()
        products = await self.source.get_products()
        try:
            categories = await self.source.get_categories()
        except Exception:
            log.exception("Не удалось загрузить категории, строю дерево по товарам")
            categories = []
        self.load(products, categories)
        log.info(
            "Каталог обновлён: %s карточек, %s категорий за %.1f c",
            len(self.groups), len(self.categories), time.monotonic() - started,
        )

    def load(self, products_raw: list[dict], categories_raw: list[dict]) -> None:
        variants: list[Variant] = []
        stats = {"raw": len(products_raw), "no_price": 0, "no_stock": 0, "with_photo": 0}
        for raw in products_raw:
            v = parse_product(raw, self.shop_ids, self.shop_names)
            if v is None:
                stats["no_price"] += 1
                continue
            if self.hide_out_of_stock and v.stock <= 0:
                stats["no_stock"] += 1
                continue
            if v.photos:
                stats["with_photo"] += 1
            variants.append(v)
        self.stats = stats

        groups = group_variants(variants, self.group_variations)
        cats = build_categories(categories_raw, products_raw)

        # Отмечаем все товары из ответа, а не только видимые: вернувшийся в наличие товар — не новинка.
        first_seen: dict[str, int] = {}
        if self._first_seen_fn:
            try:
                first_seen = self._first_seen_fn([str(r["id"]) for r in products_raw if r.get("id")])
            except Exception:
                log.exception("Не удалось отметить даты появления товаров")

        # Привязываем карточки к категориям и всем их родителям
        for g in groups:
            seen: set[str] = set()
            for cid in g.category_ids:
                cur: str | None = cid
                while cur and cur in cats and cur not in seen:
                    seen.add(cur)
                    cats[cur].groups.append(g.key)
                    cur = cats[cur].parent_id

        visible = {cid: c for cid, c in cats.items() if c.groups}
        for c in visible.values():
            c.children = []
        roots: list[str] = []
        for c in visible.values():
            if c.parent_id and c.parent_id in visible:
                visible[c.parent_id].children.append(c.id)
            else:
                roots.append(c.id)
        sort = lambda ids: sorted(ids, key=lambda i: _natural_key(visible[i].name))  # noqa: E731
        for c in visible.values():
            c.children = sort(c.children)

        # атомарная подмена
        self._clear()
        self.groups = groups
        self.group_by_key = {g.key: g for g in groups}
        for g in groups:
            for v in g.variants:
                self.variant_by_id[v.id] = v
                self.variant_by_key[v.key] = v
                self.group_of_variant[v.id] = g
        self.categories = visible
        self.category_by_key = {c.key: c for c in visible.values()}
        self.roots = sort(roots)
        self.first_seen = first_seen
        self.updated_at = time.monotonic()

    # ----------------------------------------------------------- navigation
    def scope_groups(self, scope: str, search_keys: list[str] | None = None) -> list[Group]:
        """scope: 'a' — все товары, 'c<key>' — категория, 'q' — результаты поиска."""
        if scope == "a":
            return self.groups
        if scope.startswith("c"):
            cat = self.category_by_key.get(scope[1:])
            if not cat:
                return []
            return [self.group_by_key[k] for k in cat.groups if k in self.group_by_key]
        if scope == "q":
            return [self.group_by_key[k] for k in search_keys or [] if k in self.group_by_key]
        return []

    def children_of(self, cat_key: str | None) -> list[Category]:
        if not cat_key or cat_key == ROOT:
            return [self.categories[i] for i in self.roots]
        cat = self.category_by_key.get(cat_key)
        return [self.categories[i] for i in cat.children] if cat else []

    def parent_key(self, cat_key: str) -> str:
        cat = self.category_by_key.get(cat_key)
        if cat and cat.parent_id and cat.parent_id in self.categories:
            return self.categories[cat.parent_id].key
        return ROOT

    def search(self, query: str, limit: int = 50) -> list[Group]:
        words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
        if not words:
            return []
        out: list[Group] = []
        for g in self.groups:
            hay = " ".join([g.name, *(v.sku for v in g.variants), *(v.name for v in g.variants)]).lower()
            if all(w in hay for w in words):
                out.append(g)
                if len(out) >= limit:
                    break
        return out
