/* Seven Rings — мини-приложение магазина. Без сборки и зависимостей: один файл, ES2019. */
(() => {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  const inTelegram = !!(tg && tg.initData);
  const $app = document.getElementById("app");
  const $tabs = document.getElementById("tabs");
  const $fab = document.getElementById("fab");
  const $toast = document.getElementById("toast");
  const CART_KEY = "sr-cart-v1";
  const FORM_KEY = "sr-form-v1";
  const SORT_KEY = "sr-sort-v1";
  const HIST_KEY = "sr-hist-v1";
  const THEME_KEY = "sr-theme-v1";
  // Тема в профиле: светлая, тёмная или как в Telegram (по умолчанию)
  const THEMES = [["light", "Светлая"], ["dark", "Тёмная"], ["auto", "Как в Telegram"]];
  const PAGE = 24;
  const PAY = { payme: "Payme", click: "Click", cash: "Наличными", cashback: "Кэшбеком" };
  const METHODS = ["payme", "click", "cash"]; // чем оплатить заказ или остаток после кэшбека
  const REST_WAY = { payme: "через Payme", click: "через Click", cash: "наличными при получении" };
  const payLabel = (payment, cashback) =>
    (cashback && payment !== "cashback" ? `Кэшбек + ${PAY[payment] || payment}` : PAY[payment] || payment);

  const state = {
    data: null,
    loadedAt: 0,
    byKey: new Map(),
    variant: new Map(),
    kids: new Map(),
    me: null,
    meLoading: false,
    cart: loadJSON(CART_KEY, []).filter((l) => l && typeof l.v === "string" && l.q > 0),
    form: Object.assign({ name: "", phone: "", address: "", comment: "", payment: "", delivery: "delivery", useCb: false },
      loadJSON(FORM_KEY, {})),
    errors: {},
    catSub: {},
    shownBy: {},
    q: "",
    sort: loadJSON(SORT_KEY, ""),
    hist: loadJSON(HIST_KEY, "buys"),
    theme: loadJSON(THEME_KEY, "auto"),
    histFrom: "",
    picked: {},
    pending: false,
    lastOrder: null,
    scroll: {},
    restoring: false,
    routeKey: "",
  };
  state.form.useCb = false;

  // ------------------------------------------------------------ утилиты
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const nf = new Intl.NumberFormat("ru-RU");
  const money = (n) => `${nf.format(Math.round(n || 0))} ${state.data ? esc(state.data.currency) : "сум"}`;
  const plainMoney = (n) => `${nf.format(Math.round(n || 0)).replace(/\s/g, " ")} ${state.data ? state.data.currency : "сум"}`;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const digits = (s) => String(s || "").replace(/\D/g, "");

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
  }

  function loadJSON(key, fallback) {
    try { const v = JSON.parse(localStorage.getItem(key) || "null"); return v == null ? fallback : v; } catch (_) { return fallback; }
  }
  function saveJSON(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* приватный режим — живём без памяти */ }
  }

  function normPhone(raw) {
    let d = digits(raw);
    if (d.length === 9) d = "998" + d;
    return d.length === 12 && d.startsWith("998") ? d : "";
  }
  function prettyPhone(raw) {
    const d = normPhone(raw);
    return d ? `+998 ${d.slice(3, 5)} ${d.slice(5, 8)} ${d.slice(8, 10)} ${d.slice(10)}` : String(raw || "");
  }
  const samePhone = (a, b) => !!normPhone(a) && normPhone(a) === normPhone(b);

  function fmtDate(ts) {
    try {
      return new Date(ts * 1000).toLocaleString("ru-RU", {
        day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Tashkent",
      });
    } catch (_) { return new Date(ts * 1000).toLocaleString("ru-RU"); }
  }

  const supports = (ver) => !!(tg && tg.isVersionAtLeast && tg.isVersionAtLeast(ver));
  const haptic = {
    tap() { if (supports("6.1")) try { tg.HapticFeedback.selectionChanged(); } catch (_) {} },
    ok() { if (supports("6.1")) try { tg.HapticFeedback.notificationOccurred("success"); } catch (_) {} },
    warn() { if (supports("6.1")) try { tg.HapticFeedback.notificationOccurred("warning"); } catch (_) {} },
    err() { if (supports("6.1")) try { tg.HapticFeedback.notificationOccurred("error"); } catch (_) {} },
  };

  let toastTimer = 0;
  function toast(msg) {
    $toast.textContent = msg;
    $toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $toast.hidden = true; }, 2600);
  }

  // ------------------------------------------------------------ API
  async function api(path, body) {
    const opts = { headers: { "X-Init-Data": (tg && tg.initData) || "" } };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try { res = await fetch(path, opts); } catch (_) {
      throw { status: 0, error: "network", message: "Нет связи. Проверьте интернет и попробуйте ещё раз" };
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* пустой ответ */ }
    if (!res.ok) {
      throw Object.assign({ status: res.status }, data || {}, {
        message: (data && data.message) || "Что-то пошло не так. Попробуйте ещё раз",
      });
    }
    return data;
  }

  async function loadCatalog() {
    indexCatalog(await api("/api/catalog"));
    state.loadedAt = Date.now();
  }

  async function refreshMe() {
    if (!inTelegram) return null;
    state.meLoading = true;
    try { state.me = await api("/api/me"); prefillForm(); } catch (_) { /* профиль покажет, что данных нет */ }
    state.meLoading = false;
    return state.me;
  }

  function indexCatalog(data) {
    // Порядок BILLZ запоминаем до перестановки: по нему разбираются равные даты в сортировке «новые/старые».
    data.products.forEach((p, i) => { p.ord = i; p.t = p.t || 0; });
    // Новинки в BILLZ часто приходят без фото — показываем их после товаров с фото (порядок внутри сохраняется).
    data.products.sort((a, b) => (b.i.length ? 1 : 0) - (a.i.length ? 1 : 0));
    state.data = data;
    state.byKey.clear(); state.variant.clear(); state.kids.clear();
    for (const c of data.categories) {
      const parent = c.p || "";
      if (!state.kids.has(parent)) state.kids.set(parent, []);
      state.kids.get(parent).push(c);
    }
    for (const p of data.products) {
      p.inStock = p.v.filter((v) => v.s > 0);
      const pool = p.inStock.length ? p.inStock : p.v;
      p.min = Math.min(...pool.map((v) => v.p));
      p.max = Math.max(...pool.map((v) => v.p));
      const cheapest = pool.find((v) => v.p === p.min);
      p.old = cheapest && cheapest.o && cheapest.o > cheapest.p ? cheapest.o : 0;
      p.search = `${p.n} ${p.v.map((v) => v.a || "").join(" ")}`.toLowerCase();
      state.byKey.set(p.k, p);
      for (const v of p.v) state.variant.set(v.k, { p, v });
    }
    for (const c of data.categories) {
      const inCat = data.products.filter((p) => p.c.includes(c.k));
      c.count = inCat.length;
      const withPhoto = inCat.find((p) => p.i.length);
      c.img = withPhoto ? withPhoto.i[0] : "";
    }
    // Наличие могло уменьшиться — не даём держать в корзине больше, чем есть.
    state.cart = state.cart.filter((l) => state.variant.has(l.v)).map((l) => {
      const s = state.variant.get(l.v).v.s;
      return s > 0 && l.q > s ? { v: l.v, q: s } : l;
    });
    saveCart();
  }

  // ------------------------------------------------------------ корзина и форма
  function saveCart() { saveJSON(CART_KEY, state.cart); updateBadge(); }
  const cartQty = (vk) => { const l = state.cart.find((x) => x.v === vk); return l ? l.q : 0; };
  function setQty(vk, q) {
    const hit = state.variant.get(vk);
    const max = hit ? hit.v.s : 0;
    q = Math.max(0, Math.min(q, max));
    const i = state.cart.findIndex((x) => x.v === vk);
    if (q <= 0) { if (i >= 0) state.cart.splice(i, 1); }
    else if (i >= 0) state.cart[i].q = q;
    else state.cart.push({ v: vk, q });
    saveCart();
  }
  function cartLines() {
    return state.cart.map((l) => {
      const hit = state.variant.get(l.v);
      return { v: l.v, q: l.q, p: hit && hit.p, x: hit && hit.v, ok: !!hit && hit.v.s > 0 };
    }).filter((l) => l.p);
  }
  const okLines = () => cartLines().filter((l) => l.ok);
  const subtotal = () => okLines().reduce((s, l) => s + l.x.p * l.q, 0);
  function updateBadge() {
    const n = state.cart.reduce((s, l) => s + l.q, 0);
    const b = $tabs.querySelector(".count");
    b.hidden = n === 0;
    b.textContent = n > 99 ? "99+" : String(n);
  }

  function saveForm() {
    const f = state.form;
    saveJSON(FORM_KEY, { name: f.name, phone: f.phone, address: f.address, payment: f.payment, delivery: f.delivery });
  }
  let prefilled = false;
  function prefillForm() {
    const u = state.me && state.me.user;
    if (!u) return;
    if (!state.form.name && u.name) state.form.name = u.name;
    // Подтверждённый номер подставляем один раз за сессию: он даёт кэшбек, но заказ может быть и на другой номер.
    if (u.phone && (!state.form.phone || (u.phone_verified && !prefilled))) state.form.phone = u.phone;
    prefilled = true;
  }

  // Можно ли оплатить заказ кэшбеком. kind: ok — можно; остальное — почему нельзя (подсказка в строке «Кэшбек»).
  function cashbackState() {
    const me = state.me;
    if (!inTelegram) return { kind: "off" };
    if (!me) return { kind: state.meLoading ? "loading" : "unavailable" };
    const u = me.user, c = me.cashback;
    if (!u.phone_verified) return { kind: "need_phone" };
    if (c.unavailable || (c.registered && c.balance == null)) return { kind: "unavailable" };
    if (!c.registered) return { kind: "no_card" };
    if (!(c.balance > 0)) return { kind: "zero", balance: 0, usable: 0 };
    if (!samePhone(state.form.phone, u.phone)) return { kind: "other_phone", balance: c.balance, usable: 0 };
    const pct = state.data.cb_pct == null ? 100 : state.data.cb_pct;
    const limit = Math.floor((subtotal() * Math.max(0, Math.min(pct, 100))) / 100);
    const usable = Math.max(0, Math.min(c.balance, limit));
    return { kind: usable > 0 ? "ok" : "no_limit", balance: c.balance, usable };
  }
  function cbHint(cb) {
    switch (cb.kind) {
      case "ok": return `На счёте ${plainMoney(cb.balance)}${cb.usable < cb.balance ? `, к этому заказу — до ${plainMoney(cb.usable)}` : ""}`;
      case "loading": return "Проверяем баланс…";
      case "need_phone": return "Подтвердите номер из Telegram, чтобы списать кэшбек";
      case "no_card": return "Вы ещё не в программе лояльности — вступить можно в профиле";
      case "zero": return `На счёте 0 ${state.data.currency} — кэшбек начисляется с покупок`;
      case "other_phone": return `На счёте ${plainMoney(cb.balance)}. Списывается с номера ${state.me.user.phone} — нажмите, чтобы подставить его`;
      case "no_limit": return "Этот заказ нельзя оплатить кэшбеком";
      default: return "Баланс сейчас не загрузился — попробуйте чуть позже";
    }
  }
  const usingCb = (cb) => cb.kind === "ok" && !!state.form.useCb;
  function checkoutSig() {
    const me = state.me;
    const verified = !!(me && me.user.phone_verified && samePhone(state.form.phone, me.user.phone));
    return `${verified}|${cashbackState().kind}`;
  }

  // ------------------------------------------------------------ главная кнопка
  let mainSpec = null;
  function setMain(spec) { mainSpec = spec; paintMain(); }
  function paintMain() {
    const dark = document.documentElement.dataset.theme === "dark";
    const spec = mainSpec;
    if (inTelegram && tg.MainButton) {
      const mb = tg.MainButton;
      if (!spec) { mb.hideProgress(); mb.hide(); }
      else {
        mb.setParams({
          text: spec.text, color: dark ? "#eceef2" : "#17181c", text_color: dark ? "#17181c" : "#ffffff",
          is_active: !spec.progress, is_visible: true,
        });
        if (spec.progress) mb.showProgress(false); else mb.hideProgress();
      }
      $fab.hidden = true;
      document.body.classList.remove("has-fab");
      return;
    }
    $fab.hidden = !spec;
    document.body.classList.toggle("has-fab", !!spec);
    if (spec) { $fab.textContent = spec.progress ? "Отправляем…" : spec.text; $fab.disabled = !!spec.progress; }
  }
  function onMain() { if (mainSpec && !mainSpec.progress) mainSpec.onClick(); }

  function applyTheme() {
    if (!THEMES.some(([k]) => k === state.theme)) state.theme = "auto";
    const system = tg && tg.colorScheme ? tg.colorScheme === "dark"
      : !!(window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
    const dark = state.theme === "auto" ? system : state.theme === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    const bg = dark ? "#121317" : "#eef0f3";
    if (supports("6.1")) {
      try { tg.setHeaderColor(bg); tg.setBackgroundColor(bg); } catch (_) {}
    }
    if (supports("7.10")) try { tg.setBottomBarColor(dark ? "#1c1d22" : "#ffffff"); } catch (_) {}
    paintMain();
  }

  // ------------------------------------------------------------ навигация
  function route() {
    const h = (location.hash || "").replace(/^#/, "") || "home";
    const i = h.indexOf("/");
    return i < 0 ? { name: h, arg: "" } : { name: h.slice(0, i), arg: decodeURIComponent(h.slice(i + 1)) };
  }
  let depth = 0;
  function go(hash, opts) {
    state.scroll[state.routeKey] = window.scrollY;
    if (opts && opts.replace) { history.replaceState(null, "", "#" + hash); render(); return; }
    depth += 1;
    location.hash = hash;
  }
  function back() {
    haptic.tap();
    state.scroll[state.routeKey] = window.scrollY;
    if (depth > 0) { depth -= 1; state.restoring = true; history.back(); } else go("home", { replace: true });
  }
  window.addEventListener("hashchange", () => render());

  const TAB_OF = { home: "home", p: "home", cats: "cats", cat: "cats", cart: "cart", checkout: "cart", profile: "profile", done: "profile" };
  const WITH_TABS = new Set(["home", "cats", "cat", "cart", "profile"]);
  const WITH_BACK = new Set(["p", "cat", "checkout"]);

  function render() {
    if (!state.data) return;
    const r = route();
    const key = `${r.name}/${r.arg}`;
    const changed = key !== state.routeKey;
    state.routeKey = key;
    const views = { home: viewHome, cats: viewCats, cat: viewCat, p: viewProduct, cart: viewCart, checkout: viewCheckout, done: viewDone, profile: viewProfile };
    const active = document.activeElement;
    const focusId = !changed && active && active.id && $app.contains(active) ? active.id : "";
    const caret = focusId && typeof active.selectionStart === "number" ? active.selectionStart : null;
    (views[r.name] || viewHome)(r.arg);
    if (state.routeKey !== key) return; // вид перенаправил на другой экран — тот уже отрисован
    if (focusId) {
      const el = document.getElementById(focusId);
      if (el && el !== document.activeElement) {
        el.focus({ preventScroll: true });
        if (caret != null) try { el.setSelectionRange(caret, caret); } catch (_) { /* tel/number */ }
      }
    }

    for (const b of $tabs.querySelectorAll("[data-tab]")) {
      if (b.dataset.tab === TAB_OF[r.name]) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    }
    document.body.classList.toggle("no-tabs", !WITH_TABS.has(r.name) && r.name in TAB_OF);
    if (tg && supports("6.1")) { if (WITH_BACK.has(r.name)) tg.BackButton.show(); else tg.BackButton.hide(); }
    if (changed) {
      const y = state.restoring ? state.scroll[key] || 0 : 0;
      state.restoring = false;
      window.scrollTo(0, y);
    }
  }
  const rerender = render;

  // ------------------------------------------------------------ общие куски
  const RINGS = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="12" r="5.25"/><circle cx="15" cy="12" r="5.25"/></svg>';
  const blank = (cls) => `<span class="blank ${cls || ""}">${RINGS}</span>`;
  const img = (src, alt, eager) => src
    ? `<img src="${esc(src)}" alt="${esc(alt || "")}" ${eager ? "" : 'loading="lazy"'} decoding="async">`
    : blank();
  const discount = (price, old) => (old && old > price ? Math.round((1 - price / old) * 100) : 0);
  const choiceWord = (p, n) => (/размер/i.test(p.vn || "")
    ? plural(n, "размер", "размера", "размеров") : plural(n, "вариант", "варианта", "вариантов"));

  function stepper(vk, q, max) {
    return `<span class="stepper">
      <button type="button" data-act="dec" data-v="${esc(vk)}" aria-label="Меньше">−</button>
      <output aria-live="polite">${q}</output>
      <button type="button" data-act="inc" data-v="${esc(vk)}" aria-label="Больше" ${q >= max ? "disabled" : ""}>+</button>
    </span>`;
  }

  // ------------------------------------------------------------ каталог
  // Названия категорий в BILLZ набраны капсом — в заголовках и подписях показываем «Для волос», а не «ДЛЯ ВОЛОС».
  function catName(n) {
    const s = String(n || "");
    return /[А-ЯЁ]/.test(s) && s === s.toUpperCase() ? s.charAt(0) + s.slice(1).toLowerCase() : s;
  }
  const inCat = (key) => state.data.products.filter((p) => p.c.includes(key));

  function card(p) {
    const off = discount(p.min, p.old);
    const n = p.inStock.length;
    return `<a class="card" href="#p/${esc(p.k)}" data-go="p/${esc(p.k)}">
      <span class="ph">${img(p.i[0], p.n)}${off >= 5 ? `<span class="badge">−${off}%</span>` : ""}</span>
      <span class="nm">${esc(p.n)}</span>
      <span class="price"><b>${p.max > p.min ? "от " : ""}${money(p.min)}</b>${p.old ? `<s>${money(p.old)}</s>` : ""}</span>
      ${n > 1 && p.vn ? `<span class="sz">${n} ${choiceWord(p, n)}</span>` : ""}
    </a>`;
  }

  function ring(act, key, name, src, on, attrs) {
    const inner = src ? `<img src="${esc(src)}" alt="" decoding="async">` : key ? `<span class="mono">${esc(name.slice(0, 1))}</span>` : RINGS;
    return `<button type="button" class="ring" data-act="${act}" data-k="${esc(key || "")}" ${attrs || ""} aria-pressed="${on}">
      <span class="disc">${inner}</span><span class="lbl">${esc(name)}</span></button>`;
  }

  const SEARCH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.25"/><path d="m15.25 15.25 4.5 4.5"/></svg>';

  // Каталог: все товары подряд и поиск.
  function viewHome() {
    const d = state.data;
    $app.innerHTML = `
      <header class="top">
        <h1 class="word">${esc(d.shop)}</h1>
        ${d.tagline ? `<p class="tagline">${esc(d.tagline)}</p>` : ""}
        <label class="search">${SEARCH_ICON}
          <input id="q" type="search" placeholder="Название или артикул" value="${esc(state.q)}"
                 enterkeyhint="search" autocomplete="off" aria-label="Поиск по каталогу">
        </label>
      </header>
      <div id="gridwrap"></div>`;
    renderHomeGrid();
    setMain(null);
  }
  function renderHomeGrid() {
    const q = state.q.trim().toLowerCase();
    const list = q ? state.data.products.filter((p) => p.search.includes(q)) : state.data.products;
    renderGrid(list, q ? `Найдено: ${list.length}` : null, q ? "Ничего не нашли. Попробуйте другое слово или артикул." : "");
  }

  // Категории — как в BILLZ: раздел, внутри подкатегории.
  function viewCats() {
    const roots = (state.kids.get("") || []).slice().sort((a, b) => b.count - a.count);
    $app.innerHTML = `
      <h1 class="h1">Категории</h1>
      <div class="cats">${roots.map((c) => {
        const subs = state.kids.get(c.k) || [];
        const hint = subs.length ? subs.slice(0, 3).map((x) => catName(x.n)).join(", ") + (subs.length > 3 ? " и ещё " + (subs.length - 3) : "") : "";
        return `<a class="cat" href="#cat/${esc(c.k)}" data-go="cat/${esc(c.k)}">
          <span class="disc">${c.img ? `<img src="${esc(c.img)}" alt="" loading="lazy" decoding="async">` : `<span class="mono">${esc(catName(c.n).slice(0, 1))}</span>`}</span>
          <span class="t"><b>${esc(catName(c.n))}</b>${hint ? `<small>${esc(hint)}</small>` : ""}</span>
          <span class="n">${c.count}</span>
          <svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9.5 6 6 6-6 6"/></svg>
        </a>`;
      }).join("")}</div>`;
    setMain(null);
  }

  function viewCat(key) {
    const cat = state.data.categories.find((c) => c.k === key);
    if (!cat) { go("cats", { replace: true }); return; }
    const subs = state.kids.get(cat.k) || [];
    let sub = state.catSub[cat.k] || null;
    if (sub && !subs.some((x) => x.k === sub)) sub = null;
    const list = inCat(sub || cat.k);
    $app.innerHTML = `
      <header class="cat-head">
        <h1 class="h1">${esc(catName(cat.n))}</h1>
        ${cat.p && state.data.categories.some((c) => c.k === cat.p)
          ? `<p class="sub">${esc(catName(state.data.categories.find((c) => c.k === cat.p).n))}</p>` : ""}
      </header>
      ${subs.length ? `<div class="rings">${ring("sub", "", "Все", "", !sub, `data-c="${esc(cat.k)}"`)}${subs
        .map((x) => ring("sub", x.k, catName(x.n), x.img, sub === x.k, `data-c="${esc(cat.k)}"`)).join("")}</div>` : ""}
      <div id="gridwrap"></div>`;
    renderGrid(list, null, "В этом разделе пока пусто.");
    setMain(null);
  }

  // ------------------------------------------------------------ сортировка
  // Две кнопки над сеткой (и в каталоге, и в категориях):
  //   «Новинки» — нажатие включает, повторное возвращает обычный порядок;
  //   «Цена» — первое нажатие: сначала дорогие, второе: сначала дешёвые, третье: обычный порядок.
  // Новизна — дата, когда товар появился в магазине (её запоминает бот); товары без фото — после
  // товаров с фото, при равной дате — порядок BILLZ. Цена — та, что на карточке: самая низкая в наличии.
  const SORT_NOTE = { new: "сначала новинки", desc: "сначала дорогие", asc: "сначала дешёвые" };
  const PRICE_NEXT = { desc: "asc", asc: "" }; // «Цена»: дорогие → дешёвые → обычный порядок
  const ARROW_DOWN = '<svg class="dir" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14m0 0-5-5m5 5 5-5"/></svg>';
  const ARROW_UP = '<svg class="dir" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5m0 0-5 5m5-5 5 5"/></svg>';
  const withPhoto = (p) => (p.i.length ? 1 : 0);
  const SORT_BY = {
    new: (a, b) => withPhoto(b) - withPhoto(a) || b.t - a.t || a.ord - b.ord,
    asc: (a, b) => a.min - b.min || a.ord - b.ord,
    desc: (a, b) => b.min - a.min || a.ord - b.ord,
  };
  if (!SORT_BY[state.sort]) state.sort = "";
  const sortList = (list) => (SORT_BY[state.sort] ? list.slice().sort(SORT_BY[state.sort]) : list);
  const SORT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14m0 0-3-3m3 3 3-3M16 19V5m0 0-3 3m3-3 3 3"/></svg>';

  function sortChips() {
    const s = state.sort;
    const price = s === "desc" || s === "asc";
    const priceLabel = s === "desc" ? "Цена: сначала дорогие" : s === "asc" ? "Цена: сначала дешёвые" : "Цена: сначала дорогие";
    return `<div class="sorts" role="group" aria-label="Сортировка">${SORT_ICON}
      <button type="button" class="chip" data-act="sort" data-val="new" aria-pressed="${s === "new"}" aria-label="Сначала новинки">Новинки</button>
      <button type="button" class="chip" data-act="sort" data-val="price" aria-pressed="${price}" aria-label="${priceLabel}">Цена${
        s === "desc" ? ARROW_DOWN : s === "asc" ? ARROW_UP : ""}</button></div>`;
  }

  let moreObserver = null;
  let lastGrid = null;
  function renderGrid(rawList, head, emptyText) {
    const wrap = document.getElementById("gridwrap");
    if (!wrap) return;
    lastGrid = [rawList, head, emptyText];
    const list = sortList(rawList);
    const n = list.length;
    const key = state.routeKey;
    const shown = Math.min(n, state.shownBy[key] || PAGE);
    if (moreObserver) { moreObserver.disconnect(); moreObserver = null; }
    if (!n) { wrap.innerHTML = `<p class="empty-grid">${esc(emptyText || "Здесь пока пусто.")}</p>`; return; }
    const note = SORT_NOTE[state.sort] ? ` · ${SORT_NOTE[state.sort]}` : "";
    wrap.innerHTML = `${sortChips()}<div class="count-line"><span>${head || `${n} ${plural(n, "товар", "товара", "товаров")}`}${note}</span></div>
      <div class="grid">${list.slice(0, shown).map(card).join("")}</div>
      ${n > shown ? '<div id="more" class="more" aria-hidden="true"></div>' : ""}`;
    state.shownBy[key] = shown;
    const sentinel = document.getElementById("more");
    if (!sentinel || !("IntersectionObserver" in window)) return;
    moreObserver = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      const from = state.shownBy[key];
      const to = Math.min(n, from + PAGE);
      state.shownBy[key] = to;
      wrap.querySelector(".grid").insertAdjacentHTML("beforeend", list.slice(from, to).map(card).join(""));
      if (to >= n) { moreObserver.disconnect(); sentinel.remove(); }
    }, { rootMargin: "800px 0px" });
    moreObserver.observe(sentinel);
  }

  // ------------------------------------------------------------ товар
  function pickedVariant(p) {
    const saved = state.picked[p.k];
    if (saved && state.variant.has(saved)) return state.variant.get(saved).v;
    if (p.v.length === 1) return p.v[0];
    return p.inStock.length === 1 ? p.inStock[0] : null;
  }

  function viewProduct(key) {
    const p = state.byKey.get(key);
    if (!p) {
      $app.innerHTML = `<div class="empty">${RINGS}<h2>Товара больше нет в каталоге</h2>
        <p>Возможно, его уже раскупили.</p><button type="button" class="btn" data-tab="home">Открыть каталог</button></div>`;
      setMain(null);
      return;
    }
    const v = pickedVariant(p);
    const shown = v || p.inStock[0] || p.v[0];
    const photos = (v && v.i) || p.i;
    const multi = p.v.length > 1;
    const vnNames = (p.vn || "").split(" · ");
    const price = v ? v.p : p.min;
    const old = v ? (v.o && v.o > v.p ? v.o : 0) : p.old;
    const off = discount(price, old);
    const inCart = v ? cartQty(v.k) : 0;
    const attrs = (shown.t || []).filter(([n]) => !vnNames.includes(n));
    if (shown.a && (v || !multi)) attrs.push(["Артикул", shown.a]); // у кольца без размера артикула ещё нет
    const desc = (p.d || "").replace(/<br\s*\/?>/gi, "\n").replace(/<[^>]+>/g, "").trim();

    let stock = "";
    if (v) stock = v.s <= 0 ? "Нет в наличии" : v.s <= 3 ? `Осталось ${v.s} шт.` : "В наличии";
    else if (!p.inStock.length) stock = "Нет в наличии";

    $app.innerHTML = `
      <div class="gallery" aria-label="Фото">${photos.length
        ? photos.map((src, i) => `<div class="slide">${img(src, p.n, i === 0)}</div>`).join("")
        : `<div class="slide blank-slide">${blank("big")}</div>`}</div>
      ${photos.length > 1 ? `<div class="dots" aria-hidden="true">${photos.map((_, i) => `<i class="${i ? "" : "on"}"></i>`).join("")}</div>` : ""}
      <section class="pbody">
        <h1 class="pname">${esc(p.n)}</h1>
        <div class="pprice"><b>${!v && p.max > p.min ? "от " : ""}${money(price)}</b>${old ? `<s>${money(old)}</s>` : ""}${off >= 5 ? `<span class="badge">−${off}%</span>` : ""}</div>
        ${multi ? `<p class="label" id="pick-label">${esc(p.vn || "Вариант")}</p>
          <div class="sizes" id="sizes">${p.v.map((x) => `<button type="button" class="size${x.s > 0 ? "" : " out"}" data-act="size"
              data-p="${esc(p.k)}" data-v="${esc(x.k)}" aria-pressed="${!!v && v.k === x.k}" ${x.s > 0 ? "" : "disabled"}>${esc(x.l || "—")}</button>`).join("")}</div>` : ""}
        ${stock ? `<p class="stock">${stock}</p>` : ""}
        ${inCart ? `<div class="incart"><span>В корзине</span>${stepper(v.k, inCart, v.s)}</div>` : ""}
        ${attrs.length ? `<dl class="attrs">${attrs.map(([n, val]) => `<dt>${esc(n)}</dt><dd>${esc(val)}</dd>`).join("")}</dl>` : ""}
        ${desc ? `<p class="desc">${esc(desc)}</p>` : ""}
      </section>`;

    if (!p.inStock.length || (v && v.s <= 0)) setMain(null);
    else if (!v) {
      setMain({ text: `Выберите ${(p.vn || "вариант").split(" · ")[0].toLowerCase()}`, onClick: () => {
        haptic.warn();
        const box = document.getElementById("sizes");
        if (box) { box.scrollIntoView({ block: "center", behavior: "smooth" }); box.classList.remove("nudge"); void box.offsetWidth; box.classList.add("nudge"); }
      } });
    } else if (inCart) setMain({ text: "Перейти в корзину", onClick: () => go("cart", { replace: true }) });
    else {
      setMain({ text: "Добавить в корзину", onClick: () => {
        setQty(v.k, 1);
        haptic.ok();
        toast("Добавлено в корзину");
        rerenderKeepGallery();
      } });
    }
  }

  function rerenderKeepGallery() {
    const g = document.querySelector(".gallery");
    const x = g ? g.scrollLeft : 0;
    render();
    const g2 = document.querySelector(".gallery");
    if (g2 && x) { g2.scrollLeft = x; syncDots(g2); }
  }

  function syncDots(g) {
    const dots = document.querySelectorAll(".dots i");
    if (!dots.length) return;
    const i = Math.round(g.scrollLeft / Math.max(1, g.clientWidth));
    dots.forEach((d, j) => d.classList.toggle("on", j === i));
  }
  document.addEventListener("scroll", (e) => {
    if (e.target && e.target.classList && e.target.classList.contains("gallery")) syncDots(e.target);
  }, true);

  // ------------------------------------------------------------ корзина
  function viewCart() {
    const lines = cartLines();
    if (!lines.length) {
      $app.innerHTML = `<div class="empty">${RINGS}<h2>В корзине пока пусто</h2>
        <p>Выберите украшения или одежду в каталоге — они появятся здесь.</p>
        <button type="button" class="btn" data-tab="home">Открыть каталог</button></div>`;
      setMain(null);
      return;
    }
    const ok = lines.filter((l) => l.ok);
    const count = ok.reduce((s, l) => s + l.q, 0);
    const sum = subtotal();
    $app.innerHTML = `
      <h1 class="h1">Корзина</h1>
      <p class="sub">${count} ${plural(count, "товар", "товара", "товаров")}</p>
      <div class="lines">${lines.map((l) => `
        <div class="line${l.ok ? "" : " off"}">
          <a class="th" href="#p/${esc(l.p.k)}" data-go="p/${esc(l.p.k)}">${img((l.x.i || l.p.i)[0], l.p.n)}</a>
          <div class="info">
            <a class="nm" href="#p/${esc(l.p.k)}" data-go="p/${esc(l.p.k)}">${esc(l.p.n)}</a>
            ${l.x.l ? `<span class="vr">${esc((l.p.vn || "Вариант").split(" · ")[0])}: ${esc(l.x.l)}</span>` : ""}
            ${l.ok ? "" : '<span class="vr warn">Закончился — в заказ не попадёт</span>'}
            <div class="row">${l.ok
              ? `<b>${money(l.x.p * l.q)}</b>${stepper(l.v, l.q, l.x.s)}`
              : `<span></span><button type="button" class="linkish" data-act="remove" data-v="${esc(l.v)}">Убрать</button>`}</div>
          </div>
        </div>`).join("")}
      </div>
      <div class="totals"><div class="big"><span>Итого</span><span>${money(sum)}</span></div></div>`;
    setMain(ok.length ? { text: `Оформить на ${plainMoney(sum)}`, onClick: () => go("checkout") } : null);
  }

  // ------------------------------------------------------------ оформление
  function field(id, label, value, opts) {
    const o = opts || {};
    const err = state.errors[id];
    const tag = o.area
      ? `<textarea id="f-${id}" data-f="${id}" rows="${o.rows || 2}" placeholder="${esc(o.ph || "")}" maxlength="300">${esc(value)}</textarea>`
      : `<input id="f-${id}" data-f="${id}" value="${esc(value)}" placeholder="${esc(o.ph || "")}" ${o.attrs || ""}>`;
    return `<label class="field${err ? " bad" : ""}"><span>${esc(label)}</span>${tag}${err ? `<div class="err">${esc(err)}</div>` : ""}</label>`;
  }
  const opt = (act, value, on, title, hint) =>
    `<button type="button" class="opt" role="radio" data-act="${act}" data-val="${value}" aria-checked="${on}">
      <span class="dot"></span><span class="t">${esc(title)}${hint ? `<small>${esc(hint)}</small>` : ""}</span></button>`;

  function viewCheckout() {
    if (!okLines().length) { go("cart", { replace: true }); return; }
    const d = state.data, f = state.form, me = state.me;
    if (inTelegram && !me && !state.meLoading) refreshMe().then(() => route().name === "checkout" && render());
    if (!d.delivery) f.delivery = "pickup";
    else if (!d.pickup) f.delivery = "delivery";
    const sum = subtotal();
    const cb = cashbackState();
    const useCb = usingCb(cb);
    const cbAmount = useCb ? cb.usable : 0;
    const total = sum - cbAmount;
    const verified = !!(me && me.user.phone_verified && samePhone(f.phone, me.user.phone));
    const canShare = inTelegram && supports("6.9");

    // Кэшбек — первый способ оплаты: отмечаешь — сумма сразу уменьшается, остаток оплачивается Payme, Click или наличными.
    const cbRow = cb.kind === "off" ? "" : `
      <button type="button" class="opt pick${cb.kind === "ok" ? "" : " off"}" role="checkbox" data-act="cb"
              aria-checked="${useCb}"${cb.kind === "ok" ? "" : ' aria-disabled="true"'}>
        <span class="box"></span><span class="t">Кэшбек<small>${esc(cbHint(cb))}</small></span>
        ${useCb ? `<b class="minus">−${money(cbAmount)}</b>` : ""}</button>`;
    const methods = `<div role="radiogroup" aria-label="${useCb ? "Чем оплатить остаток" : "Способ оплаты"}">
      ${opt("pay", "payme", f.payment === "payme", "Payme", "Ссылка на оплату придёт в чат")}
      ${opt("pay", "click", f.payment === "click", "Click", "Ссылка на оплату придёт в чат")}
      ${opt("pay", "cash", f.payment === "cash", "Наличными", f.delivery === "pickup" ? "При получении в магазине" : "Курьеру при получении")}
    </div>`;
    let payBlock = methods;
    if (useCb && total <= 0) payBlock = '<p class="rest">Кэшбека хватает на весь заказ — доплачивать не нужно.</p>';
    else if (useCb) payBlock = `<p class="rest">Остаток <b>${money(total)}</b> — чем оплатить?</p>${methods}`;

    $app.innerHTML = `
      <h1 class="h1">Оформление</h1>
      <div class="group">
        <h2>Получатель</h2>
        ${field("name", "Имя", f.name, { ph: "Как к вам обращаться", attrs: 'autocomplete="name" maxlength="60"' })}
        ${field("phone", "Телефон", f.phone, { ph: "+998 90 123 45 67", attrs: 'type="tel" inputmode="tel" autocomplete="tel"' })}
        ${verified ? '<p class="ok-line">Номер подтверждён в Telegram</p>'
          : canShare ? '<button type="button" class="btn ghost share" data-act="share">Взять номер из Telegram</button>' : ""}
      </div>
      <div class="group">
        <h2>Получение</h2>
        ${d.delivery && d.pickup ? opt("delivery", "delivery", f.delivery === "delivery", "Доставка") +
          opt("delivery", "pickup", f.delivery === "pickup", "Самовывоз", d.pickup_address || "") : ""}
        ${f.delivery === "delivery" ? field("address", "Адрес доставки", f.address, { area: true, ph: "Район, улица, дом, ориентир" }) : ""}
        ${field("comment", "Комментарий", f.comment, { area: true, rows: 1, ph: "Удобное время, подъезд, пожелания" })}
      </div>
      <div class="group pay" id="pay">
        <h2>Оплата</h2>
        ${cbRow}
        ${state.errors.payment ? `<div class="err">${esc(state.errors.payment)}</div>` : ""}
        ${payBlock}
      </div>
      <div class="totals">
        <div><span>Товары</span><span>${money(sum)}</span></div>
        ${cbAmount ? `<div><span>Кэшбек</span><span>−${money(cbAmount)}</span></div>` : ""}
        <div class="big"><span>К оплате</span><span>${money(total)}</span></div>
      </div>
      <p class="note">После заказа менеджер свяжется с вами, чтобы подтвердить наличие и доставку.</p>`;

    const text = total <= 0 ? "Оплатить кэшбеком" : `Заказать за ${plainMoney(total)}`;
    state.coSig = checkoutSig();
    setMain({ text, progress: state.pending, onClick: submitOrder });
  }

  function validate() {
    const f = state.form, e = {};
    if (!normPhone(f.phone)) e.phone = "Нужен номер в формате +998 90 123 45 67";
    if (f.delivery === "delivery" && f.address.trim().length < 5) e.address = "Напишите район, улицу и дом";
    const cb = cashbackState();
    const useCb = usingCb(cb);
    const coveredByCb = useCb && cb.usable >= subtotal();
    if (!coveredByCb && !METHODS.includes(f.payment)) {
      e.payment = useCb ? "Выберите, как оплатить остаток" : "Выберите способ оплаты";
    }
    return e;
  }

  async function submitOrder() {
    if (!inTelegram) { toast("Откройте магазин в Telegram, чтобы оформить заказ"); return; }
    state.errors = validate();
    if (Object.keys(state.errors).length) {
      haptic.err();
      render();
      const first = document.querySelector(".field.bad, .err");
      if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    const f = state.form;
    const items = okLines().map((l) => ({ v: l.v, q: l.q }));
    const useCb = usingCb(cashbackState());
    state.pending = true;
    render();
    try {
      const res = await api("/api/order", {
        items, name: f.name.trim(), phone: f.phone, delivery: f.delivery, address: f.address.trim(),
        comment: f.comment.trim(), payment: METHODS.includes(f.payment) ? f.payment : "", use_cashback: useCb,
      });
      state.cart = state.cart.filter((l) => !items.some((i) => i.v === l.v));
      saveCart();
      state.lastOrder = res;
      f.comment = ""; f.useCb = false;
      saveForm();
      haptic.ok();
      state.pending = false;
      go(`done/${res.order_id}`, { replace: true });
      refreshMe();
    } catch (err) {
      state.pending = false;
      haptic.err();
      if (err.error === "items_changed") {
        try { await loadCatalog(); } catch (_) { /* покажем то, что есть */ }
        toast(err.message);
        go("cart", { replace: true });
        return;
      }
      if (err.error === "bad_phone") state.errors.phone = err.message;
      else if (err.error === "bad_address") state.errors.address = err.message;
      else if (err.error === "bad_payment") state.errors.payment = err.message;
      else toast(err.message);
      if (err.error === "cashback_unavailable") f.useCb = false;
      // баланс мог измениться (кэшбек потратили в магазине) — перечитываем, сумма к оплате пересчитается
      if (err.error === "cashback_unavailable" || (err.error === "bad_payment" && useCb)) {
        refreshMe().then(() => route().name === "checkout" && render());
      }
      render();
      const box = document.getElementById(err.error === "bad_payment" ? "pay" : "");
      if (box) box.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  function shareContact() {
    if (!inTelegram || !supports("6.9")) { toast("Обновите Telegram, чтобы поделиться номером"); return; }
    tg.requestContact((sent, resp) => {
      if (!sent) return;
      try {
        const ph = resp && resp.responseUnsafe && resp.responseUnsafe.contact && resp.responseUnsafe.contact.phone_number;
        if (ph) { state.form.phone = prettyPhone(ph); saveForm(); render(); }
      } catch (_) { /* старые клиенты не возвращают контакт — дождёмся бота */ }
      waitVerified();
    });
  }
  async function waitVerified() {
    // Бот получает контакт отдельным сообщением; ждём, пока он отметит номер подтверждённым.
    for (let i = 0; i < 8; i += 1) {
      await sleep(700 + i * 300);
      await refreshMe();
      if (state.me && state.me.user.phone_verified) {
        state.form.phone = state.me.user.phone;
        saveForm();
        haptic.ok();
        toast("Номер подтверждён");
        render();
        return;
      }
    }
    render();
  }

  // ------------------------------------------------------------ заказ принят
  function viewDone(id) {
    const res = state.lastOrder && String(state.lastOrder.order_id) === id ? state.lastOrder : null;
    const payUrl = res && res.payment_url;
    let payNote = "";
    if (res && res.payment === "cashback") payNote = "Заказ полностью оплачен кэшбеком. ";
    else if (res && res.cashback > 0) {
      payNote = `Кэшбеком списано ${money(res.cashback)}, остаток ${money(res.total)} — ${REST_WAY[res.payment] || esc(PAY[res.payment] || "")}. `;
    }
    $app.innerHTML = `
      <section class="done">
        <svg viewBox="0 0 120 120" aria-hidden="true">
          <circle class="track" cx="60" cy="60" r="54" fill="none" stroke-width="1.5"/>
          <circle class="arc" cx="60" cy="60" r="54" fill="none" stroke-width="2.5" stroke-linecap="round" transform="rotate(-90 60 60)"/>
          <text x="60" y="66" text-anchor="middle" class="no">№${esc(id)}</text>
        </svg>
        <h2>Заказ принят</h2>
        <p>${payNote}Менеджер свяжется с вами, чтобы подтвердить заказ и доставку. Статус можно смотреть в профиле.</p>
        <div class="stack">
          <button type="button" class="btn" data-act="myorders">Мои заказы</button>
          <button type="button" class="btn ghost" data-tab="home">Вернуться в каталог</button>
        </div>
      </section>`;
    setMain(payUrl ? { text: `Оплатить через ${PAY[res.payment] || "Payme"}`, onClick: () => tg.openLink(payUrl) } : null);
  }

  // ------------------------------------------------------------ профиль
  // Сверху имя и номер, ниже кэшбек из BILLZ, ниже история: покупки из BILLZ и рядом — заказы в боте.
  const HIST = { buys: "Покупки", orders: "Заказы в боте" };

  function fmtDay(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    if (!m) return "";
    try {
      return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], 12)).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
    } catch (_) { return `${m[3]}.${m[2]}.${m[1]}`; }
  }

  function ordersList(orders) {
    if (!orders.length) return '<p class="sub">Заказов в боте пока нет — оформите первый в каталоге.</p>';
    return `<div class="orders">${orders.map((o) => `
      <details class="order">
        <summary><span class="no">Заказ №${o.id}</span><span class="when">${fmtDate(o.created)}</span>
          <span class="st${o.status === "done" ? " done" : ""}">${esc(o.status_label)}</span></summary>
        <ul>
          ${o.items.map((it) => `<li><span>${esc(it.n)}${it.l ? `, ${esc(it.l)}` : ""}${it.q > 1 ? ` × ${it.q}` : ""}</span><span>${money(it.p * it.q)}</span></li>`).join("")}
          ${o.cashback ? `<li class="muted"><span>Кэшбек</span><span>−${money(o.cashback)}</span></li>` : ""}
          <li class="sum"><span>${o.cashback ? "К оплате" : "Итого"}</span><span>${money(o.total)}</span></li>
          <li class="muted"><span>Оплата</span><span>${esc(payLabel(o.payment, o.cashback))}</span></li>
          ${o.address ? `<li class="muted"><span>Адрес</span><span>${esc(o.address)}</span></li>` : ""}
        </ul>
      </details>`).join("")}</div>`;
  }

  // Покупки из BILLZ: чеки магазина (и онлайн-заказы, проведённые в BILLZ).
  function buysList(p) {
    if (!p || p.state === "loading") {
      return `<div class="loading-inline">${RINGS}</div><p class="sub center">Загружаем покупки из магазина…</p>`;
    }
    if (p.state === "need_phone") return '<p class="sub">Поделитесь номером из Telegram (кнопка выше) — и здесь появятся ваши покупки в магазине.</p>';
    if (p.state === "error") return '<p class="sub">История покупок сейчас недоступна. Загляните чуть позже.</p>';
    const since = fmtDay(p.since);
    if (!p.list.length) return `<p class="sub">Покупок в магазине${since ? ` с ${esc(since)}` : ""} пока нет.</p>`;
    const titles = { sale: "Покупка", return: "Возврат", exchange: "Обмен" };
    return `<div class="orders">${p.list.map((r) => {
      const minus = r.kind === "return" ? "−" : "";
      return `<details class="order buy${r.kind === "return" ? " ret" : ""}">
        <summary><span class="no">${titles[r.kind] || "Покупка"}${r.no ? ` №${esc(r.no)}` : ""}</span>
          <span class="when">${fmtDate(r.date)}${r.shop ? ` · ${esc(r.shop)}` : ""}</span>
          <span class="amt">${minus}${money(r.total)}</span></summary>
        <ul>
          ${r.items.map((it) => {
            const hit = it.v && state.variant.get(it.v);
            const name = hit ? `<a class="lnk" href="#p/${esc(hit.p.k)}" data-go="p/${esc(hit.p.k)}">${esc(it.n)}</a>` : esc(it.n);
            const back = it.r ? ` <em class="back">${it.r >= it.q ? "возврат" : `возврат ${it.r} шт.`}</em>` : "";
            return `<li><span>${name}${it.q !== 1 ? ` × ${it.q}` : ""}${back}</span><span>${minus}${money(it.s)}</span></li>`;
          }).join("")}
          <li class="sum"><span>Итого</span><span>${minus}${money(r.total)}</span></li>
        </ul>
      </details>`;
    }).join("")}</div>${since ? `<p class="note">Покупки в магазине с ${esc(since)} — по данным BILLZ.</p>` : ""}`;
  }

  function historyBlock(me) {
    const p = me.purchases || { state: "off" };
    if (p.state === "off") return `<h2 class="section-h">Мои заказы</h2>${ordersList(me.orders)}`;
    if (!HIST[state.hist]) state.hist = "buys";
    const counts = { buys: p.state === "ok" ? p.list.length : 0, orders: me.orders.length };
    return `<div class="seg" role="tablist" aria-label="История">${Object.keys(HIST).map((k) =>
      `<button type="button" role="tab" data-act="hist" data-val="${k}" aria-selected="${state.hist === k}">${HIST[k]}${counts[k] ? `<i>${counts[k]}</i>` : ""}</button>`).join("")}</div>
      <div role="tabpanel">${state.hist === "orders" ? ordersList(me.orders) : buysList(p)}</div>`;
  }

  let buysTimer = 0;
  function viewProfile(arg) {
    // #profile/orders (кнопка «Мои заказы» из чата) сразу открывает заказы в боте
    if (state.histFrom !== state.routeKey && HIST[arg]) state.hist = arg;
    state.histFrom = state.routeKey;
    const me = state.me;
    const d = state.data;
    const u = me && me.user;
    if (inTelegram && !me && !state.meLoading) refreshMe().then(() => route().name === "profile" && render());
    // Первая загрузка покупок из BILLZ идёт в фоне — заглянем ещё раз через несколько секунд.
    if (me && me.purchases && me.purchases.state === "loading" && !buysTimer) {
      buysTimer = setTimeout(() => {
        buysTimer = 0;
        if (route().name === "profile") refreshMe().then(() => route().name === "profile" && render());
      }, 12000);
    }
    const hello = u ? u.first_name || u.name : "Профиль";

    let cash;
    if (!inTelegram) {
      cash = '<div class="cash"><p class="full muted">Откройте магазин в Telegram, чтобы видеть кэшбек и свои заказы.</p></div>';
    } else if (!me) {
      cash = `<div class="cash"><div class="full loading-inline">${RINGS}</div></div>`;
    } else if (!u.phone_verified) {
      cash = `<div class="cash"><div class="full">
        <h2>Кэшбек</h2>
        <p class="muted">Поделитесь номером из Telegram, и мы покажем баланс кэшбека в Seven Rings.</p>
        <button type="button" class="btn wide" data-act="share">Поделиться номером</button></div></div>`;
    } else if (me.cashback.unavailable) {
      cash = `<div class="cash"><span class="v">—</span>
        <span class="k">Кэшбек сейчас не загрузился. Загляните чуть позже.</span>${RINGS}</div>`;
    } else if (me.cashback.registered) {
      const bal = me.cashback.balance;
      cash = `<div class="cash">
        <span class="v">${bal == null ? "—" : money(bal)}</span>
        <span class="k">${bal == null ? "Баланс сейчас не загрузился. Загляните чуть позже." : "Кэшбек на счёте. Можно списать при оформлении заказа."}</span>
        ${RINGS}</div>`;
    } else {
      cash = `<div class="cash"><div class="full">
        <h2>Программа лояльности</h2>
        <p class="muted">Получайте кэшбек с покупок и оплачивайте им следующие заказы.</p>
        <div class="form">
          <input id="r-first" placeholder="Имя" autocomplete="given-name" maxlength="40" value="${esc(u.first_name || "")}">
          <input id="r-last" placeholder="Фамилия" autocomplete="family-name" maxlength="40" value="${esc(u.last_name || "")}">
          <button type="button" class="btn wide" data-act="register">Вступить в программу</button>
        </div></div></div>`;
    }

    const s = d.support || {};
    $app.innerHTML = `
      <header class="hello"><h1>${esc(hello)}</h1>${u && u.phone ? `<p>${esc(u.phone)}</p>` : ""}</header>
      ${cash}
      ${me ? historyBlock(me) : ""}
      <h2 class="section-h">Тема</h2>
      <div class="seg three" role="radiogroup" aria-label="Тема оформления">${THEMES.map(([k, t]) =>
        `<button type="button" role="radio" data-act="theme" data-val="${k}" aria-checked="${state.theme === k}">${t}</button>`).join("")}</div>
      <h2 class="section-h">Поддержка</h2>
      <div class="rows">
        ${s.url ? `<button type="button" data-act="support">Написать в Telegram<small>${esc(s.username)}</small></button>` : ""}
        ${s.phone ? `<a href="tel:+${digits(s.phone)}">Позвонить<small>${esc(prettyPhone(s.phone))}</small></a>` : ""}
      </div>`;
    setMain(null);
  }

  async function register(btn) {
    const first = (document.getElementById("r-first").value || "").trim();
    const last = (document.getElementById("r-last").value || "").trim();
    if (first.length < 2) { haptic.err(); toast("Напишите имя"); document.getElementById("r-first").focus(); return; }
    btn.disabled = true;
    btn.textContent = "Регистрируем…";
    try {
      state.me = await api("/api/register", { first_name: first, last_name: last });
      haptic.ok();
      toast("Готово, вы в программе лояльности");
    } catch (err) {
      haptic.err();
      toast(err.message);
    }
    render();
  }

  // ------------------------------------------------------------ события
  function goTab(name) {
    haptic.tap();
    if (route().name === name) { window.scrollTo({ top: 0, behavior: "smooth" }); return; }
    go(name, { replace: true });
  }

  const actions = {
    sort(t) {
      haptic.tap();
      if (t.dataset.val === "price") state.sort = state.sort in PRICE_NEXT ? PRICE_NEXT[state.sort] : "desc";
      else state.sort = state.sort === "new" ? "" : "new";
      saveJSON(SORT_KEY, state.sort);
      state.shownBy = {}; // другой порядок — снова показываем с начала
      if (lastGrid) renderGrid(...lastGrid);
      const bar = document.querySelector(".sorts");
      if (bar && bar.getBoundingClientRect().top < 0) bar.scrollIntoView({ block: "start" });
    },
    hist(t) {
      haptic.tap();
      state.hist = t.dataset.val;
      saveJSON(HIST_KEY, state.hist);
      render();
    },
    myorders() { state.hist = "orders"; saveJSON(HIST_KEY, state.hist); goTab("profile"); },
    theme(t) {
      haptic.tap();
      state.theme = t.dataset.val;
      saveJSON(THEME_KEY, state.theme);
      applyTheme();
      render();
    },
    sub(t) {
      haptic.tap();
      state.catSub[t.dataset.c] = t.dataset.k || null;
      delete state.shownBy[state.routeKey];
      render();
      const on = document.querySelector('.ring[aria-pressed="true"]');
      if (on) on.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    },
    size(t) { haptic.tap(); state.picked[t.dataset.p] = t.dataset.v; rerenderKeepGallery(); },
    inc(t) { haptic.tap(); setQty(t.dataset.v, cartQty(t.dataset.v) + 1); rerenderKeepGallery(); },
    dec(t) {
      haptic.tap();
      const q = cartQty(t.dataset.v) - 1;
      setQty(t.dataset.v, q);
      if (q <= 0) toast("Убрали из корзины");
      rerenderKeepGallery();
    },
    remove(t) { haptic.tap(); state.cart = state.cart.filter((l) => l.v !== t.dataset.v); saveCart(); render(); },
    pay(t) { haptic.tap(); state.form.payment = t.dataset.val; delete state.errors.payment; saveForm(); render(); },
    delivery(t) { haptic.tap(); state.form.delivery = t.dataset.val; saveForm(); render(); },
    cb() {
      const cb = cashbackState();
      if (cb.kind === "ok") {
        haptic.tap();
        state.form.useCb = !state.form.useCb;
        delete state.errors.payment;
        render();
        return;
      }
      haptic.warn();
      if (cb.kind === "need_phone") { shareContact(); return; }
      if (cb.kind === "other_phone") {
        // кэшбек списывается с карты подтверждённого номера — подставляем его и сразу списываем
        state.form.phone = state.me.user.phone;
        state.form.useCb = true;
        delete state.errors.phone; delete state.errors.payment;
        saveForm();
        render();
        toast("Подставили номер, к которому привязан кэшбек");
        return;
      }
      if (cb.kind === "unavailable") refreshMe().then(() => route().name === "checkout" && render());
      toast(cbHint(cb));
    },
    share() { shareContact(); },
    register(t) { register(t); },
    support() {
      const url = state.data.support.url;
      if (inTelegram && /^https:\/\/t\.me\//.test(url)) tg.openTelegramLink(url); else window.open(url, "_blank", "noopener");
    },
    reload() { boot(); },
  };

  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-go],[data-tab],[data-act]");
    if (!t || t.disabled) return;
    if (t.dataset.go) { e.preventDefault(); haptic.tap(); go(t.dataset.go); return; }
    if (t.dataset.tab) { e.preventDefault(); goTab(t.dataset.tab); return; }
    const fn = actions[t.dataset.act];
    if (fn) { e.preventDefault(); fn(t, e); }
  });

  let searchTimer = 0;
  document.addEventListener("input", (e) => {
    const t = e.target;
    if (t.id === "q") {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        state.q = t.value;
        delete state.shownBy[state.routeKey];
        renderHomeGrid();
      }, 140);
      return;
    }
    if (t.dataset && t.dataset.f) {
      state.form[t.dataset.f] = t.value;
      if (state.errors[t.dataset.f]) {
        delete state.errors[t.dataset.f];
        const box = t.closest(".field");
        if (box) { box.classList.remove("bad"); const er = box.querySelector(".err"); if (er) er.remove(); }
      }
      saveForm(); // кэшбек по смене номера пересчитываем на change, чтобы не мешать вводу
    }
  });
  document.addEventListener("change", (e) => {
    if (!(e.target.dataset && e.target.dataset.f === "phone" && route().name === "checkout")) return;
    if (checkoutSig() !== state.coSig) render(); // номер подтверждён / кэшбек стал доступен или нет
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.id === "q") e.target.blur();
  });

  $fab.addEventListener("click", onMain);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.data && Date.now() - state.loadedAt > 10 * 60 * 1000) {
      loadCatalog().then(() => { if (route().name !== "checkout") render(); }).catch(() => {});
    }
  });

  // ------------------------------------------------------------ старт
  async function boot() {
    $app.innerHTML = `<div class="loading">${RINGS}<p>Открываем витрину…</p></div>`;
    try {
      await loadCatalog();
    } catch (err) {
      $app.innerHTML = `<div class="empty">${RINGS}<h2>Витрина не загрузилась</h2><p>${esc(err.message)}</p>
        <button type="button" class="btn" data-act="reload">Повторить</button></div>`;
      setMain(null);
      return;
    }
    updateBadge();
    render();
    refreshMe().then(() => { if (["profile", "checkout"].includes(route().name)) render(); });
  }

  if (tg) {
    try { tg.ready(); tg.expand(); } catch (_) {}
    if (supports("7.7")) try { tg.disableVerticalSwipes(); } catch (_) {}
    try { tg.onEvent("themeChanged", applyTheme); } catch (_) {}
    if (supports("6.1")) try { tg.BackButton.onClick(back); } catch (_) {}
    try { tg.MainButton.onClick(onMain); } catch (_) {}
  }
  applyTheme();
  updateBadge();
  boot();
})();
