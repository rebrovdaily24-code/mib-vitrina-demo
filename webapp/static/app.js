/* Мини-магазин: каталог, избранное, корзина, профиль. Без фреймворков.
   Тема/нативность — Telegram.WebApp, данные — /api/*, состояние — localStorage.
   Файл разбит на секции; для разбивки на модули нужен <script type="module">. */
(() => {
  "use strict";

  const tg = window.Telegram ? window.Telegram.WebApp : null;
  const $ = (id) => document.getElementById(id);

  const el = {
    shopName: $("shop-name"),
    tagline: $("tagline"),
    searchBox: $("search-box"),
    searchToggle: $("search-toggle"),
    search: $("q"),
    searchClear: $("q-clear"),
    catalogCount: $("catalog-count"),
    chips: $("chips"),
    grid: $("grid"),
    skeleton: $("skeleton-card"),
    favGrid: $("fav-grid"),
    favCount: $("fav-count"),
    cartBody: $("cart-body"),
    cartCount: $("cart-count"),
    cartSummary: $("cart-summary"),
    cartActions: $("cart-actions"),
    checkout: $("cart-checkout"),
    sumItemsLabel: $("sum-items-label"),
    sumItems: $("sum-items"),
    sumDiscount: $("sum-discount"),
    sumDiscountRow: $("sum-discount-row"),
    sumTotal: $("sum-total"),
    promoForm: $("promo-form"),
    promoCode: $("promo-code"),
    promoApply: $("promo-apply"),
    promoNote: $("promo-note"),
    profile: $("profile"),
    orders: $("orders"),
    ordersRefresh: $("orders-refresh"),
    tabbar: $("tabbar"),
    badgeCart: $("badge-cart"),
    badgeFav: $("badge-fav"),
    sheet: $("sheet"),
    sheetGrip: $("sheet-grip"),
    sheetBody: $("sheet-body"),
    sheetClose: $("sheet-close"),
    backdrop: $("sheet-backdrop"),
    filtersOpen: $("filters-open"),
    filtersBadge: $("filters-badge"),
    filtersBackdrop: $("filters-backdrop"),
    filtersSheet: $("filters-sheet"),
    filtersClose: $("filters-close"),
    filtersForm: $("filters-form"),
    filtersReset: $("filters-reset"),
    fMin: $("f-min"),
    fMax: $("f-max"),
    fBrand: $("f-brand"),
    fSize: $("f-size"),
    sort: $("sort"),
    toast: $("toast"),
  };

  const MAX_QTY = 99;
  const SKELETON_COUNT = 6;
  const SCREENS = ["catalog", "favorites", "cart", "profile"];
  const STATUS_BAD = new Set(["cancelled", "returned"]);
  const STATUS_DONE = new Set(["delivered", "closed"]);

  const state = {
    screen: "catalog",
    brand: { shop_name: "Магазин", tagline: "Каталог" },
    me: null,
    products: [],
    categories: [],
    category: "",
    query: "",
    filters: { min_price: "", max_price: "", brand: "", size: "" },
    sort: "",
    reviews: null, // {summary, items, can_review, loading?, error?}
    requestId: 0,
    cache: new Map(),
    fav: loadStore("fav", []).filter(validProduct),
    cart: loadStore("cart", []).filter(validLine),
    promo: loadStore("promo", { code: "", discount: 0 }),
    productsReady: false,
    promoSupport: "unknown", // unknown | ok | off
    sheet: null, // {product,size,qty,loading?,error?}
    orders: null,
    ordersError: null,
    ordersLoading: false,
    lastFocus: null,
  };

  /* ---------- хранилище ---------- */

  function loadStore(key, fallback) {
    try {
      const raw = localStorage.getItem(`shop.${key}`);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) { return fallback; }
  }

  function saveStore(key, value) {
    try { localStorage.setItem(`shop.${key}`, JSON.stringify(value)); } catch (_) { /* приватный режим */ }
  }

  function validProduct(p) {
    return p && Number(p.id) > 0 && typeof p.name === "string";
  }

  function validLine(l) {
    return l && Number(l.id) > 0 && typeof l.size === "string" && Number(l.qty) > 0;
  }

  /* ---------- Telegram: тема, haptics, кнопки ---------- */

  function haptic(kind) {
    try {
      const h = tg && tg.HapticFeedback;
      if (!h) return;
      if (kind === "error") h.notificationOccurred("error");
      else if (kind === "success") h.notificationOccurred("success");
      else if (kind === "warning") h.notificationOccurred("warning");
      else if (kind === "medium") h.impactOccurred("medium");
      else if (kind === "heavy") h.impactOccurred("heavy");
      else h.impactOccurred("light");
    } catch (_) { /* старые клиенты без haptics */ }
  }

  function applyTheme() {
    if (!tg) { setScheme("light"); return; }
    try {
      const dark = tg.colorScheme === "dark";
      setScheme(dark ? "dark" : "light");
      const p = tg.themeParams || {};
      const v = (name, value) => { if (value) document.documentElement.style.setProperty(name, value); };
      v("--bg", p.bg_color);
      v("--surface", p.secondary_bg_color || p.section_bg_color);
      v("--text", p.text_color);
      v("--text-2", p.subtitle_text_color);
      v("--muted", p.hint_color);
      v("--line", p.section_separator_color);
      v("--accent", p.button_color);
      v("--on-accent", p.button_text_color);
      v("--danger", p.destructive_text_color);
      v("--link", p.link_color);
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute("content", p.header_bg_color || p.bg_color || (dark ? "#131315" : "#f5f5f4"));
      tg.setHeaderColor?.("bg_color");
      tg.setBackgroundColor?.("bg_color");
    } catch (_) { /* noop */ }
  }

  function setScheme(scheme) {
    document.documentElement.dataset.scheme = scheme;
    document.documentElement.style.colorScheme = scheme;
  }

  function applyViewport() {
    if (!tg) return;
    try {
      const vh = tg.viewportStableHeight || window.innerHeight;
      document.documentElement.style.setProperty("--vh", `${vh}px`);
      const ins = tg.safeAreaInset || {};
      const root = document.documentElement;
      if (ins.top != null) root.style.setProperty("--safe-top", `${ins.top}px`);
      if (ins.bottom != null) root.style.setProperty("--safe-bottom", `${ins.bottom}px`);
      const content = tg.contentSafeAreaInset || {};
      if (content.top != null) root.style.setProperty("--safe-content-top", `${content.top}px`);
      if (content.bottom != null) root.style.setProperty("--safe-content-bottom", `${content.bottom}px`);
    } catch (_) { /* noop */ }
  }

  function initTelegram() {
    if (!tg) return;
    try {
      tg.init?.();
      tg.ready();
      tg.expand();
      tg.disableVerticalSwipes?.();
      applyTheme();
      applyViewport();
      tg.onEvent?.("themeChanged", applyTheme);
      tg.onEvent?.("viewportChanged", applyViewport);
      tg.BackButton?.onClick(onBack);
      tg.MainButton?.onClick(onMainButton);
    } catch (_) { /* вне Telegram — работает как обычный сайт */ }
  }

  function syncChrome() {
    if (!tg) return;
    let main = null;
    if (state.sheet && state.sheet.product) {
      const s = state.sheet;
      main = {
        text: `В корзину · ${fmtPrice(s.product.price * s.qty)}`,
        active: !!s.size,
      };
    } else if (state.screen === "cart" && state.cart.length) {
      main = { text: `Оформить · ${fmtPrice(cartTotals().grand)}`, active: canOrder() };
    }
    try {
      const mb = tg.MainButton;
      if (mb && main) {
        mb.setParams({ text: main.text, is_visible: true });
        if (main.active) mb.enable(); else mb.disable();
      } else if (mb) {
        mb.hide();
      }
      const bb = tg.BackButton;
      if (bb) {
        if (state.sheet || state.screen !== "catalog") bb.show(); else bb.hide();
      }
    } catch (_) { /* noop */ }
  }

  function onMainButton() {
    haptic("medium");
    if (state.sheet && state.sheet.product) { addToCartFromSheet(); return; }
    if (state.screen === "cart") checkout();
  }

  function canOrder() {
    return !(state.me && state.me.active === false);
  }

  function tgConfirm(message, onOk) {
    if (tg && tg.showConfirm) {
      try { tg.showConfirm(message, (ok) => { if (ok) onOk(); }); return; } catch (_) { /* noop */ }
    }
    if (window.confirm(message)) onOk();
  }

  function notify(title, message, ok) {
    if (tg && tg.showPopup) {
      try {
        tg.showPopup({ title, message, buttons: [{ id: "ok", type: "default", text: "Хорошо" }] }, () => {});
        return;
      } catch (_) { /* noop */ }
    }
    showToast(ok ? title : `${title}. ${message}`, !ok);
  }

  /* ---------- сеть ---------- */

  async function api(path, options = {}) {
    const headers = { Accept: "application/json" };
    if (tg && tg.initData) headers["X-Init-Data"] = tg.initData;
    if (options.body) headers["Content-Type"] = "application/json";
    const res = await fetch(path, { ...options, headers: { ...headers, ...(options.headers || {}) } });
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) {
      const err = new Error((data && data.error) || `HTTP ${res.status}`);
      err.status = res.status;
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  const isMissing = (err) => err && (err.status === 404 || err.status === 405);
  const isAuth = (err) => err && (err.status === 401 || err.status === 403);

  function debounce(fn, ms) {
    let t = 0;
    return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
  }

  /* ---------- кэш для stale-while-revalidate ---------- */

  // Версия схемы кэша; bump — и старая запись игнорируется.
  const CACHE_KEY = "shop.cache.v1";

  function loadCache() {
    const c = loadStore(CACHE_KEY, null);
    return c && typeof c === "object" ? c : {};
  }

  function saveCache(patch) {
    try {
      saveStore(CACHE_KEY, { ...loadCache(), ...patch, at: Date.now() });
    } catch (_) { /* переполнение localStorage — не критично */ }
  }

  /* ---------- индикатор «Обновление» ---------- */

  let refreshing = 0;
  const refreshBar = $("refresh-bar");

  function setRefreshing(on) {
    refreshing = Math.max(0, refreshing + (on ? 1 : -1));
    if (refreshBar) refreshBar.hidden = refreshing === 0;
    document.body.classList.toggle("is-refreshing", refreshing > 0);
  }

  /* ---------- навигация: кнопка в ожидании ---------- */

  const busyButtons = new WeakMap();

  function setBusy(button, busy, text) {
    if (!button) return;
    if (busy) {
      busyButtons.set(button, button.textContent);
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      if (text) button.textContent = text;
    } else {
      const prev = busyButtons.get(button);
      button.disabled = false;
      button.removeAttribute("aria-busy");
      if (prev != null) button.textContent = prev;
      busyButtons.delete(button);
    }
  }

  /* ---------- формат и DOM-помощники ---------- */

  const money = new Intl.NumberFormat("ru-RU", {
    style: "currency", currency: "RUB", maximumFractionDigits: 0,
  });
  const fmtPrice = (v) => money.format(Number(v) || 0);

  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso.includes("T") ? iso : `${String(iso).replace(" ", "T")}Z`);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "short", year: "numeric" });
  }

  const STATUS_RU = {
    created: "Оформлен",
    confirmed: "Подтверждён",
    packed: "Упакован",
    shipped: "В пути",
    delivered: "Доставлен",
    closed: "Закрыт",
    cancelled: "Отменён",
    returned: "Возврат",
  };

  function statusLabel(order) {
    if (order && order.status_label) return String(order.status_label);
    return STATUS_RU[order && order.status] || "В обработке";
  }

  function h(tag, props, children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k === "html") node.innerHTML = v;
        else if (k === "dataset") Object.assign(node.dataset, v);
        else if (k === "hidden" && v) node.hidden = true;
        else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v);
      }
    }
    for (const child of [].concat(children || [])) {
      if (child == null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  const ICONS = {
    search: ["M8.5 3a5.5 5.5 0 013.9 9.4l3.6 3.6-1.4 1.4-3.6-3.6A5.5 5.5 0 118.5 3zm0 2a3.5 3.5 0 100 7 3.5 3.5 0 000-7z", "fill"],
    alert: ["M10 2.5l7.5 14h-15L10 2.5zm0 4.5v4.5m0 2.5v.01", "stroke"],
    heart: ["M10 16.2 3.9 10a3.9 3.9 0 0 1 5.5-5.5l.6.6.6-.6A3.9 3.9 0 0 1 16.1 10z", "stroke"],
    cart: ["M3 3h2l1.6 9.2a1.5 1.5 0 0 0 1.5 1.3h6.4a1.5 1.5 0 0 0 1.5-1.2L17 7H6", "stroke"],
    trash: ["M4 6h12M8 6V4h4v2M6 6l.8 10h6.4L14 6", "stroke"],
    box: ["M3 6.5 10 3l7 3.5v7L10 17l-7-3.5zM3 6.5 10 10l7-3.5M10 10v7", "stroke"],
    plus: ["M10 4v12M4 10h12", "stroke"],
    minus: ["M4 10h12", "stroke"],
    share: ["M10 3v9m0-9 3.2 3.2M10 3 6.8 6.2M4 11v5h12v-5", "stroke"],
    user: ["M10 3.6a3.2 3.2 0 100 6.4 3.2 3.2 0 000-6.4zM4 17c.8-3 3.1-4.6 6-4.6s5.2 1.6 6 4.6", "stroke"],
    wifi: ["M3 8a10 10 0 0114 0M6 11.5a6.4 6.4 0 018 0M10 15v.01", "stroke"],
  };

  function icon(name) {
    const [d, mode] = ICONS[name] || ICONS.alert;
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    if (mode === "stroke") {
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", "currentColor");
      p.setAttribute("stroke-width", "1.6");
      p.setAttribute("stroke-linejoin", "round");
      p.setAttribute("stroke-linecap", "round");
    } else {
      p.setAttribute("fill", "currentColor");
    }
    svg.append(p);
    return svg;
  }

  function monogram(text) {
    const word = String(text || "").trim().split(/\s+/)[0] || "?";
    return word.slice(0, 1).toUpperCase();
  }

  function mediaBlock(product, cls) {
    const wrap = h("div", { class: cls });
    if (product.photo) {
      const img = h("img", {
        src: product.photo, alt: product.name, loading: "lazy", decoding: "async",
        width: "480", height: "600", "fetchpriority": "low",
      });
      // плавное появление поверх плейсхолдера-фона .card-media
      if (img.complete) img.classList.add("is-loaded");
      else img.addEventListener("load", () => img.classList.add("is-loaded"), { once: true });
      img.addEventListener("error", () => {
        img.remove();
        wrap.append(h("span", { class: "monogram", text: monogram(product.brand || product.name) }));
      });
      wrap.append(img);
    } else {
      wrap.append(h("span", { class: "monogram", text: monogram(product.brand || product.name) }));
    }
    return wrap;
  }

  function showToast(text, isError = false) {
    el.toast.textContent = text;
    el.toast.classList.toggle("is-error", !!isError);
    el.toast.hidden = false;
    requestAnimationFrame(() => el.toast.classList.add("is-open"));
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      el.toast.classList.remove("is-open");
      setTimeout(() => { el.toast.hidden = true; }, 200);
    }, 2400);
  }

  function stateBlock({ title, text, action, kind }) {
    return h("div", { class: "state" }, [
      h("div", { class: "state-icon" }, [icon(kind || "alert")]),
      h("h3", { text: title }),
      text ? h("p", { text }) : null,
      action ? h("button", { class: "btn", type: "button", text: action.label, onclick: action.onClick }) : null,
    ]);
  }

  function skeletonCards(count = SKELETON_COUNT) {
    const cards = [];
    for (let i = 0; i < count; i += 1) cards.push(el.skeleton.content.cloneNode(true));
    return cards;
  }

  function clearStates(root) {
    root.querySelectorAll(":scope > .state").forEach((n) => n.remove());
  }

  /* ---------- навигация ---------- */

  function go(screen, { focus = false } = {}) {
    if (!SCREENS.includes(screen)) return;
    const changed = state.screen !== screen;
    state.screen = screen;
    document.body.dataset.screen = screen;
    for (const s of SCREENS) {
      const node = $(`screen-${s}`);
      if (node) node.hidden = s !== screen;
    }
    el.tabbar.querySelectorAll(".tab").forEach((t) => {
      t.setAttribute("aria-selected", String(t.dataset.tab === screen));
    });
    if (changed) haptic("light");
    if (screen === "favorites") renderFavorites();
    if (screen === "cart") renderCart();
    if (screen === "profile") { renderProfile(); loadProfileData(); }
    if (state.sheet) closeSheet();
    window.scrollTo({ top: 0 });
    if (focus) $("screen-" + screen)?.focus?.();
    syncChrome();
  }

  function onBack() {
    if (state.sheet) { closeSheet(); return; }
    if (state.screen !== "catalog") { go("catalog"); return; }
    try { tg && tg.close(); } catch (_) { /* noop */ }
  }

  /* ---------- избранное ---------- */

  const favHas = (id) => state.fav.some((f) => Number(f.id) === Number(id));

  function toggleFav(product) {
    const id = Number(product.id);
    if (favHas(id)) {
      state.fav = state.fav.filter((f) => Number(f.id) !== id);
      showToast("Убрано из избранного");
    } else {
      state.fav = [{
        id, name: product.name, brand: product.brand || "", price: Number(product.price) || 0,
        photo: product.photo || "", sizes: Array.isArray(product.sizes) ? product.sizes : [],
      }, ...state.fav];
      haptic("success");
      showToast("В избранном");
    }
    saveStore("fav", state.fav);
    renderBadges();
    if (state.screen === "favorites") renderFavorites();
    syncChrome();
  }

  function favButton(product, small) {
    const on = favHas(product.id);
    return h("button", {
      class: small ? "fav-btn" : "btn",
      type: "button",
      "aria-pressed": String(on),
      "aria-label": on ? "Убрать из избранного" : "В избранное",
      onclick: (ev) => { ev.stopPropagation(); toggleFav(product); },
    }, small ? [icon("heart")] : [icon("heart"), on ? "В избранном" : "В избранное"]);
  }

  function renderBadges() {
    const count = state.cart.reduce((sum, l) => sum + Number(l.qty), 0);
    el.badgeCart.hidden = !count;
    el.badgeCart.textContent = count > 99 ? "99+" : String(count);
    el.badgeFav.hidden = !state.fav.length;
    el.badgeFav.textContent = state.fav.length > 99 ? "99+" : String(state.fav.length);
  }

  /* ---------- карточка товара в сетке ---------- */

  function productCard(p) {
    const sizes = Array.isArray(p.sizes) ? p.sizes.filter((s) => Number(s.qty) > 0) : [];
    const visible = sizes.slice(0, 4);
    const rest = sizes.length - visible.length;
    const sizeRow = h("div", { class: "sizes" }, [
      ...visible.map((s) => h("span", { class: "size-pill", text: s.size })),
      rest > 0 ? h("span", { class: "size-pill is-more", text: `+${rest}` }) : null,
    ]);
    return h("article", {
      class: "card",
      tabindex: "0",
      role: "button",
      "aria-label": `${p.name}, ${fmtPrice(p.price)}`,
      dataset: { id: String(p.id) },
      onclick: () => openSheet(p.id),
      onkeydown: (ev) => {
        if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openSheet(p.id); }
      },
    }, [
      mediaBlock(p, "card-media"),
      favButton(p, true),
      h("div", { class: "card-info" }, [
        h("span", { class: "brand-line", text: p.brand || "—" }),
        h("span", { class: "card-name", text: p.name }),
        h("span", { class: "price", text: fmtPrice(p.price) }),
        ratingLine(p),
        sizes.length ? sizeRow : null,
      ]),
    ]);
  }

  /* ---------- каталог ---------- */

  function starSvg() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", "M10 2.8l2.2 4.6 5 .7-3.6 3.5.9 5-4.5-2.4-4.5 2.4.9-5L2.8 8.1l5-.7z");
    svg.append(p);
    return svg;
  }

  function starsBlock(avg) {
    const rounded = Math.round(Number(avg) || 0);
    const box = h("span", { class: "stars", "aria-hidden": "true" });
    for (let i = 1; i <= 5; i += 1) {
      box.append(h("span", { class: i <= rounded ? "is-on" : "" }, [starSvg()]));
    }
    return box;
  }

  function ratingLine(p) {
    const count = Number(p.rating_count) || 0;
    if (!count) return null;
    const avg = Number(p.rating_avg) || 0;
    return h("span", { class: "rating-line", "aria-label": `Рейтинг ${avg} из 5, отзывов ${count}` }, [
      starsBlock(avg),
      h("span", { text: `${avg.toFixed(1)} · ${count}` }),
    ]);
  }

  function activeFilterCount() {
    const f = state.filters || {};
    return ["min_price", "max_price", "brand", "size"].filter((k) => String(f[k] || "").trim()).length;
  }

  function syncFiltersUI() {
    const n = activeFilterCount();
    el.filtersOpen.classList.toggle("is-active", n > 0);
    el.filtersBadge.hidden = n === 0;
    el.filtersBadge.textContent = String(n);
    el.sort.value = state.sort || "";
    el.fMin.value = state.filters.min_price || "";
    el.fMax.value = state.filters.max_price || "";
    el.fBrand.value = state.filters.brand || "";
    el.fSize.value = state.filters.size || "";
  }

  function openFilters() {
    if (state.screen !== "catalog") return;
    syncFiltersUI();
    haptic("light");
    el.filtersBackdrop.hidden = false;
    el.filtersSheet.hidden = false;
    el.filtersOpen.setAttribute("aria-expanded", "true");
    requestAnimationFrame(() => {
      el.filtersBackdrop.classList.add("is-open");
      el.filtersSheet.classList.add("is-open");
    });
  }

  function closeFilters() {
    if (el.filtersSheet.hidden) return;
    el.filtersOpen.setAttribute("aria-expanded", "false");
    el.filtersSheet.classList.remove("is-open");
    el.filtersBackdrop.classList.remove("is-open");
    setTimeout(() => {
      el.filtersSheet.hidden = true;
      el.filtersBackdrop.hidden = true;
    }, 260);
  }

  function applyFilters(ev) {
    if (ev) ev.preventDefault();
    const num = (v) => { const s = String(v || "").trim(); return s ? String(Math.max(0, Number(s.replace(",", ".")) || 0)) : ""; };
    state.filters = {
      min_price: num(el.fMin.value),
      max_price: num(el.fMax.value),
      brand: el.fBrand.value.trim(),
      size: el.fSize.value.trim(),
    };
    haptic("medium");
    closeFilters();
    syncFiltersUI();
    loadCatalog();
  }

  function resetFilters() {
    state.filters = { min_price: "", max_price: "", brand: "", size: "" };
    el.fMin.value = ""; el.fMax.value = ""; el.fBrand.value = ""; el.fSize.value = "";
    haptic("light");
    syncFiltersUI();
    loadCatalog();
  }

  function renderHeader() {
    el.shopName.textContent = state.brand.shop_name;
    el.tagline.textContent = state.brand.tagline;
    document.title = `${state.brand.shop_name} · ${state.brand.tagline}`;
  }

  function renderChips() {
    const cats = state.categories;
    if (!cats.length) { el.chips.hidden = true; return; }
    const total = cats.reduce((sum, c) => sum + (Number(c.count) || 0), 0);
    const activeIsExtra = state.category && !cats.some((c) => c.name === state.category);
    el.chips.hidden = false;
    el.chips.replaceChildren(
      chip("", "Все", total || null),
      ...(activeIsExtra ? [chip(state.category, state.category, null)] : []),
      ...cats.map((c) => chip(c.name, c.name, c.count)),
    );
  }

  function chip(value, label, count) {
    return h("button", {
      class: "chip",
      type: "button",
      "aria-pressed": String(state.category === value && !state.query),
      onclick: () => selectCategory(value),
    }, [label, count ? h("span", { class: "count", text: String(count) }) : null]);
  }

  function selectCategory(value) {
    if (state.category === value && !state.query) return;
    state.category = value;
    state.query = "";
    el.search.value = "";
    el.searchClear.hidden = true;
    closeSearch();
    haptic("light");
    loadCatalog();
  }

  async function loadCatalog({ silent = false, background = false } = {}) {
    const requestId = ++state.requestId;
    const useSkeleton = !background && !silent && !state.products.length;
    if (useSkeleton) {
      el.grid.setAttribute("aria-busy", "true");
      el.grid.replaceChildren(...skeletonCards());
      el.catalogCount.textContent = "";
      clearStates($("screen-catalog"));
    } else {
      // stale-while-revalidate: держим текущий список, показываем ненавязчивый индикатор
      el.grid.setAttribute("aria-busy", "false");
    }
    if (!silent) setRefreshing(true);
    try {
      const params = new URLSearchParams();
      if (state.query) params.set("q", state.query);
      else if (state.category) params.set("category", state.category);
      const f = state.filters || {};
      for (const key of ["min_price", "max_price", "brand", "size"]) {
        const value = String(f[key] || "").trim();
        if (value) params.set(key, value);
      }
      if (state.sort) params.set("sort", state.sort);
      const data = await api(`/api/catalog?${params.toString()}`);
      if (requestId !== state.requestId) return;
      state.products = (data.products || []).filter(validProduct);
      state.categories = data.categories || [];
      state.products.forEach((p) => state.cache.set(Number(p.id), p));
      if (!params.toString()) saveCache({ products: state.products, categories: state.categories });
      renderChips();
      renderCatalog();
    } catch (err) {
      if (requestId !== state.requestId) return;
      if (state.products.length) {
        // есть что показать — не ломаем экран, только сообщаем
        showToast(isAuth(err) ? "Нужен вход через Telegram" : "Каталог не обновился", true);
        return;
      }
      el.grid.replaceChildren();
      el.grid.setAttribute("aria-busy", "false");
      renderCatalogError(err);
    } finally {
      if (requestId === state.requestId && !silent) setRefreshing(false);
    }
  }

  const CHUNK = 60;
  let gridTimer = 0;

  function renderCatalog() {
    state.productsReady = true;
    el.grid.setAttribute("aria-busy", "false");
    clearStates($("screen-catalog"));
    if (!state.products.length) { renderCatalogEmpty(); return; }
    el.catalogCount.textContent = `${state.products.length} шт.`;
    renderGridChunked(el.grid, state.products, productCard);
  }

  // Батчим тяжёлый рендер больших списков по кадрам, чтобы UI не подвисал.
  function renderGridChunked(container, items, makeCard) {
    clearTimeout(gridTimer);
    if (items.length <= CHUNK) {
      container.replaceChildren(...items.map(makeCard));
      return;
    }
    const frag = document.createDocumentFragment();
    let i = 0;
    container.replaceChildren();
    const step = () => {
      const limit = Math.min(i + CHUNK, items.length);
      for (; i < limit; i += 1) frag.append(makeCard(items[i]));
      container.append(frag);
      if (i < items.length) gridTimer = setTimeout(step, 0);
    };
    gridTimer = setTimeout(step, 0);
  }

  function renderCatalogEmpty() {
    const filtered = state.query || state.category || activeFilterCount() > 0;
    el.grid.replaceChildren();
    el.catalogCount.textContent = "";
    $("screen-catalog").append(stateBlock({
      kind: "search",
      title: filtered ? "Ничего не нашлось" : "Каталог пока пуст",
      text: filtered
        ? "Попробуйте другое название, бренд или артикул."
        : "Товары появятся здесь, как только их добавят в бот.",
      action: filtered ? {
        label: "Сбросить фильтры",
        onClick: () => {
          state.query = ""; state.category = "";
          state.filters = { min_price: "", max_price: "", brand: "", size: "" };
          el.search.value = ""; el.searchClear.hidden = true;
          syncFiltersUI();
          closeSearch();
          loadCatalog();
        },
      } : null,
    }));
  }

  function renderCatalogError(err) {
    const noAccess = isAuth(err);
    $("screen-catalog").append(stateBlock({
      kind: noAccess ? "user" : "wifi",
      title: noAccess ? "Нужен вход через Telegram" : "Не удалось загрузить",
      text: noAccess
        ? "Откройте витрину кнопкой в боте — так мы проверим доступ."
        : "Проверьте соединение и попробуйте ещё раз.",
      action: noAccess ? null : { label: "Повторить", onClick: loadCatalog },
    }));
  }

  const onSearch = debounce(() => {
    const q = el.search.value.trim();
    if (q === state.query) return;
    state.query = q;
    state.category = "";
    el.searchClear.hidden = !q;
    if (state.productsReady || q) loadCatalog();
  }, 280);

  function openSearch() {
    if (state.screen !== "catalog") return;
    document.body.classList.add("is-search-open");
    el.searchToggle.setAttribute("aria-expanded", "true");
    el.search.focus();
  }

  function closeSearch() {
    document.body.classList.remove("is-search-open");
    el.searchToggle.setAttribute("aria-expanded", "false");
    if (document.activeElement === el.search) el.search.blur();
  }

  /* ---------- корзина: данные ---------- */

  const lineKey = (id, size) => `${id}::${size}`;

  function cartTotals() {
    const items = state.cart.reduce((sum, l) => sum + Number(l.price || 0) * Number(l.qty), 0);
    const discount = Math.min(Number(state.promo.discount) || 0, items);
    return { items, discount, grand: Math.max(0, items - discount) };
  }

  function persistCart() {
    saveStore("cart", state.cart);
    saveStore("promo", state.promo);
    renderBadges();
  }

  function resetPromo() {
    if (state.promo.code || state.promo.discount) {
      state.promo = { code: "", discount: 0 };
      el.promoCode.value = "";
    }
  }

  function addToCart(product, size, qty) {
    if (!product || !size) return false;
    const key = lineKey(product.id, size);
    const existing = state.cart.find((l) => lineKey(l.id, l.size) === key);
    if (existing) existing.qty = Math.min(MAX_QTY, existing.qty + qty);
    else state.cart.push({
      id: Number(product.id), name: product.name, brand: product.brand || "",
      price: Number(product.price) || 0, photo: product.photo || "", size, qty,
    });
    resetPromo();
    persistCart();
    haptic("success");
    return true;
  }

  function setQty(key, delta) {
    const line = state.cart.find((l) => lineKey(l.id, l.size) === key);
    if (!line) return;
    const next = Math.max(0, Math.min(MAX_QTY, Number(line.qty) + delta));
    if (next === 0) { removeLine(key, { silent: true }); return; }
    line.qty = next;
    resetPromo();
    persistCart();
    haptic("light");
    renderCart();
    syncChrome();
  }

  function removeLine(key, { silent = false } = {}) {
    state.cart = state.cart.filter((l) => lineKey(l.id, l.size) !== key);
    resetPromo();
    persistCart();
    renderCart();
    syncChrome();
    if (!silent) haptic("medium");
  }

  function confirmRemove(line) {
    tgConfirm(`Удалить «${line.name}» (${line.size}) из корзины?`,
      () => removeLine(lineKey(line.id, line.size)));
  }

  /* ---------- корзина: экран ---------- */

  function renderCart() {
    renderBadges();
    const qty = state.cart.reduce((s, l) => s + Number(l.qty), 0);
    el.cartCount.textContent = qty ? `${qty} шт.` : "";
    clearStates($("screen-cart"));
    if (!state.cart.length) {
      el.cartBody.replaceChildren();
      el.cartSummary.hidden = true;
      el.cartActions.hidden = true;
      el.promoForm.hidden = true;
      $("screen-cart").append(stateBlock({
        kind: "cart",
        title: "Корзина пуста",
        text: "Добавьте товары из каталога — они сохранятся на этом устройстве.",
        action: { label: "В каталог", onClick: () => go("catalog") },
      }));
      syncChrome();
      return;
    }
    el.promoForm.hidden = false;
    el.cartSummary.hidden = false;
    el.cartActions.hidden = false;
    el.cartBody.replaceChildren(h("ul", { class: "cart-list" }, state.cart.map(cartRow)));
    el.checkout.disabled = !canOrder();
    renderPromoNote();
    renderSummary();
    syncChrome();
  }

  function cartRow(line) {
    const key = lineKey(line.id, line.size);
    const thumb = h("div", { class: "cart-thumb" });
    if (line.photo) {
      const img = h("img", { src: line.photo, alt: line.name, loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => {
        img.remove();
        thumb.textContent = monogram(line.brand || line.name);
      });
      thumb.append(img);
    } else {
      thumb.textContent = monogram(line.brand || line.name);
    }

    return h("li", { class: "cart-item" }, [
      thumb,
      h("div", { class: "cart-main" }, [
        h("span", { class: "cart-name", text: line.name }),
        h("span", { class: "cart-sub", text: [line.brand, `размер ${line.size}`].filter(Boolean).join(" · ") }),
        h("span", { class: "cart-price", text: fmtPrice(Number(line.price) * Number(line.qty)) }),
      ]),
      h("div", { class: "cart-side" }, [
        h("div", { class: "stepper" }, [
          h("button", {
            type: "button",
            "aria-label": "Уменьшить количество",
            disabled: line.qty <= 1 ? "disabled" : null,
            onclick: () => setQty(key, -1),
          }, [icon("minus")]),
          h("output", { text: String(line.qty), "aria-label": "Количество" }),
          h("button", {
            type: "button",
            "aria-label": "Увеличить количество",
            disabled: line.qty >= MAX_QTY ? "disabled" : null,
            onclick: () => setQty(key, 1),
          }, [icon("plus")]),
        ]),
        h("button", {
          class: "icon-btn",
          type: "button",
          "aria-label": `Удалить ${line.name}`,
          onclick: () => confirmRemove(line),
        }, [icon("trash")]),
      ]),
    ]);
  }

  function renderSummary() {
    const t = cartTotals();
    const qty = state.cart.reduce((s, l) => s + Number(l.qty), 0);
    el.sumItemsLabel.textContent = `Товары · ${qty} шт.`;
    el.sumItems.textContent = fmtPrice(t.items);
    el.sumDiscountRow.hidden = !t.discount;
    el.sumDiscount.textContent = `−${fmtPrice(t.discount)}`;
    el.sumTotal.textContent = fmtPrice(t.grand);
  }

  function renderPromoNote() {
    const p = state.promo;
    if (!p.code) { el.promoNote.hidden = true; el.promoNote.textContent = ""; return; }
    el.promoNote.hidden = false;
    el.promoNote.classList.toggle("is-ok", !!p.discount);
    el.promoNote.classList.toggle("is-err", !p.discount);
    el.promoNote.textContent = p.discount
      ? `Промокод ${p.code}: −${fmtPrice(p.discount)}`
      : `Промокод ${p.code} не подошёл`;
  }

  async function applyPromo(ev) {
    if (ev) ev.preventDefault();
    const code = el.promoCode.value.trim();
    if (!code) { el.promoCode.focus(); return; }
    if (state.promoSupport === "off") {
      showToast("Промокоды пока недоступны", true);
      renderPromoNote();
      return;
    }
    el.promoApply.disabled = true;
    el.promoApply.textContent = "Проверяем";
    const total = cartTotals().items;
    try {
      const res = await api("/api/promo", {
        method: "POST",
        body: JSON.stringify({
          code,
          total,
          items: state.cart.map((l) => ({ product_id: l.id, size: l.size, qty: l.qty })),
        }),
      });
      state.promoSupport = "ok";
      if (res && res.ok) {
        state.promo = { code: res.code || code.toUpperCase(), discount: Number(res.discount) || 0 };
        haptic("success");
        showToast(`Скидка ${fmtPrice(state.promo.discount)}`);
      } else {
        state.promo = { code: "", discount: 0 };
        haptic("error");
        showToast((res && res.error) || "Промокод не подходит", true);
      }
      persistCart();
      renderPromoNote();
      renderSummary();
      syncChrome();
    } catch (err) {
      if (isMissing(err)) {
        state.promoSupport = "off";
        state.promo = { code: "", discount: 0 };
        persistCart();
        el.promoNote.hidden = false;
        el.promoNote.classList.remove("is-ok");
        el.promoNote.classList.add("is-err");
        el.promoNote.textContent = "Промокоды пока недоступны";
        renderSummary();
        syncChrome();
        return;
      }
      haptic("error");
      showToast(isAuth(err) ? "Нужен вход через Telegram" : "Не удалось проверить промокод", true);
    } finally {
      el.promoApply.disabled = false;
      el.promoApply.textContent = "Применить";
    }
  }

  /* ---------- оформление ---------- */

  function clearCart() {
    state.cart = [];
    state.promo = { code: "", discount: 0 };
    el.promoCode.value = "";
    persistCart();
    renderCart();
  }

  function orderErrorMessage(err) {
    if (err.status === 404 || err.status === 405) return "Оформление заказов пока недоступно.";
    if (err.status === 403) return "Заказы доступны только активным партнёрам.";
    if (err.status === 409) return err.message || "Товар закончился или снят с продажи.";
    if (err.status === 401) return "Откройте витрину через Telegram.";
    return "Не удалось оформить заказ.";
  }

  async function placeOrder(lines, { label } = {}) {
    const payload = { items: lines.map((l) => ({ product_id: l.id, size: l.size, qty: l.qty })) };
    if (state.promo.code) payload.promo = state.promo.code;
    try {
      const order = await api("/api/order", { method: "POST", body: JSON.stringify(payload) });
      haptic("success");
      return order;
    } catch (err) {
      haptic("error");
      notify(label || "Заказ не создан", orderErrorMessage(err), false);
      throw err;
    }
  }

  async function checkout() {
    if (!state.cart.length) return;
    if (!canOrder()) {
      notify("Заказ недоступен", "Оформление доступно активным партнёрам после подтверждения.", false);
      return;
    }
    el.checkout.disabled = true;
    setBusy(el.checkout, true, "Оформляем…");
    try {
      const order = await placeOrder(state.cart, { label: "Оформление" });
      const lines = [`Заказ ${order.number} создан.`];
      if (order.discount) lines.push(`Скидка: ${fmtPrice(order.discount)}.`);
      if (order.promo_error) lines.push(`Промокод не применён: ${order.promo_error}`);
      clearCart();
      notify("Готово", lines.join(" "), true);
      state.orders = null;
      go("profile");
    } catch (_) { /* сообщение уже показано */ } finally {
      setBusy(el.checkout, false);
      el.checkout.disabled = !canOrder();
      syncChrome();
    }
  }

  /* ---------- карточка товара (bottom sheet) ---------- */

  function openSheet(id) {
    state.lastFocus = document.activeElement;
    haptic("light");
    state.sheet = { product: null, size: "", qty: 1, loading: true };
    el.backdrop.hidden = false;
    el.sheet.hidden = false;
    el.sheet.setAttribute("aria-busy", "true");
    requestAnimationFrame(() => {
      el.backdrop.classList.add("is-open");
      el.sheet.classList.add("is-open");
    });
    const cached = state.cache.get(Number(id));
    // Мгновенно показываем то, что уже знаем (из каталога), запрос — в фоне.
    if (cached && cached.name) {
      const sizes = (cached.sizes || []).filter((s) => Number(s.qty) > 0);
      state.sheet = {
        product: cached,
        size: sizes.length === 1 ? sizes[0].size : "",
        qty: 1,
        reviews: { loading: true, items: [], can_review: false },
      };
      el.sheet.removeAttribute("aria-busy");
      renderSheet();
      syncChrome();
    } else {
      el.sheetBody.replaceChildren(
        h("div", { class: "sheet-hero is-skeleton", "aria-hidden": "true" }, [h("div", { class: "skeleton line w-40" })]),
        h("div", { class: "skeleton", style: "height:12px;width:40%" }),
        h("div", { class: "skeleton", style: "height:20px;width:80%;margin-top:8px" }),
        h("div", { class: "skeleton", style: "height:40px;margin-top:16px" }),
      );
      syncChrome();
    }

    const req = api(`/api/product/${encodeURIComponent(id)}`)
      .then((product) => {
        state.cache.set(Number(product.id), { ...(cached || {}), ...product });
        return product;
      })
      .catch((err) => {
        if (cached && cached.sizes && cached.sizes.length) return cached;
        throw err;
      });

    req.then((product) => {
      if (!state.sheet) return;
      const fresh = product !== cached;
      if (!fresh && state.sheet.product) { refreshReviews(product.id); return; } // уже отрисовано из кэша
      const sizes = (product.sizes || []).filter((s) => Number(s.qty) > 0);
      const keep = state.sheet;
      state.sheet = {
        product,
        size: sizes.length === 1 ? sizes[0].size : (keep.size && sizes.some((s) => s.size === keep.size) ? keep.size : ""),
        qty: keep.qty || 1,
        reviews: { loading: true, items: [], can_review: false },
      };
      el.sheet.removeAttribute("aria-busy");
      renderSheet();
      syncChrome();
      refreshReviews(product.id);
    }).catch((err) => {
      if (!state.sheet) return;
      state.sheet = { product: null, error: err };
      el.sheet.removeAttribute("aria-busy");
      el.sheetBody.replaceChildren(stateBlock({
        title: isMissing(err) ? "Товар недоступен" : "Не удалось загрузить карточку",
        text: "Возможно, товар снят с продажи или закончился.",
        action: !isMissing(err) ? { label: "Повторить", onClick: () => openSheet(id) } : null,
      }));
      syncChrome();
    });
  }

  function fmtReviewDate(iso) {
    return fmtDate(iso) || "";
  }

  function renderReviewsBlock() {
    const s = state.sheet;
    if (!s) return null;
    const r = s.reviews;
    const box = h("div", { class: "reviews" });
    const product = s.product || {};
    const count = Number(product.rating_count) || 0;
    const avg = Number(product.rating_avg) || 0;
    box.append(h("div", { class: "reviews-head" }, [
      h("h3", { class: "reviews-title", text: "Отзывы" }),
      count
        ? h("span", { class: "reviews-summary" }, [starsBlock(avg), h("b", { text: avg.toFixed(1) }), h("span", { text: `· ${count}` })])
        : null,
    ]));

    if (!r || r.loading) {
      box.append(h("div", { class: "skeleton", style: "height:12px;width:60%;margin-top:12px" }));
      box.append(h("div", { class: "skeleton", style: "height:12px;width:40%;margin-top:8px" }));
      return box;
    }
    if (r.error) {
      box.append(h("p", { class: "reviews-empty", text: "Отзывы недоступны." }));
      return box;
    }
    if (!r.items.length) {
      box.append(h("p", { class: "reviews-empty", text: "Пока отзывов нет." }));
    } else {
      for (const item of r.items) {
        box.append(h("article", { class: "review" }, [
          h("div", { class: "review-meta" }, [
            h("b", { text: item.author || "Покупатель" }),
            starsBlock(item.rating),
            item.created_at ? h("span", { text: fmtReviewDate(item.created_at) }) : null,
          ]),
          item.text ? h("p", { class: "review-text", text: item.text }) : null,
        ]));
      }
    }

    if (r.can_review) box.append(buildReviewForm(r.items));
    return box;
  }

  function buildReviewForm(items) {
    const s = state.sheet;
    const mine = (items || []).filter((x) => x.mine).pop();
    const rating = Number(s.reviewDraft && s.reviewDraft.rating) || (mine ? Number(mine.rating) : 0);
    const rateRow = h("div", { class: "rate-row", role: "radiogroup", "aria-label": "Оценка" });
    const paint = () => {
      rateRow.querySelectorAll(".rate-btn").forEach((b, idx) => b.classList.toggle("is-on", idx < rating));
    };
    for (let i = 1; i <= 5; i += 1) {
      rateRow.append(h("button", {
        class: "rate-btn", type: "button", "aria-label": `${i} из 5`,
        onclick: () => { s.reviewDraft = { rating: i }; haptic("light"); paint(); },
      }, [starSvg()]));
    }
    paint();
    const text = h("textarea", { placeholder: "Как товар в жизни?", maxlength: "1000", "aria-label": "Текст отзыва" });
    if (mine && mine.text) text.value = mine.text;
    const submit = h("button", {
      class: "btn btn-primary btn-lg btn-block", type: "submit",
      text: mine ? "Обновить отзыв" : "Отправить отзыв",
    });
    const form = h("form", {
      class: "review-form", novalidate: "novalidate", autocomplete: "off",
      onsubmit: (ev) => { ev.preventDefault(); sendReview(rating, text.value, submit); },
    }, [rateRow, text, submit]);
    return form;
  }

  async function sendReview(rating, text, button) {
    const s = state.sheet;
    if (!s || !s.product) return;
    const value = Number(rating) || 0;
    if (value < 1 || value > 5) { notify("Оценка", "Поставьте от 1 до 5 звёзд.", false); return; }
    if (button) setBusy(button, true);
    try {
      await api("/api/reviews", {
        method: "POST",
        body: JSON.stringify({ product_id: s.product.id, rating: value, text: String(text || "").trim() }),
      });
      haptic("success");
      showToast("Спасибо за отзыв");
      // не ждём повторной загрузки — обновим отзывы в фоне
      refreshReviews(s.product.id);
    } catch (err) {
      haptic("error");
      notify("Отзыв не отправлен", err && err.status === 403
        ? "Отзыв можно оставить после получения заказа."
        : (err && err.message) || "Попробуйте позже.", false);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function refreshReviews(pid) {
    const s = state.sheet;
    try {
      const data = await api(`/api/reviews/${encodeURIComponent(pid)}`);
      if (!state.sheet || !s.product || Number(s.product.id) !== Number(pid)) return;
      s.reviews = { summary: data.summary || { avg: 0, count: 0 }, items: data.items || [], can_review: !!data.can_review };
      s.product.rating_avg = s.reviews.summary.avg;
      s.product.rating_count = s.reviews.summary.count;
      if (s.product.id) state.cache.set(Number(s.product.id), { ...(state.cache.get(Number(s.product.id)) || {}), rating_avg: s.reviews.summary.avg, rating_count: s.reviews.summary.count });
      renderSheet();
    } catch (err) {
      if (!state.sheet) return;
      s.reviews = { loading: false, error: err, items: [], can_review: false };
      renderSheet();
    }
  }

  function renderSheet() {
    const s = state.sheet;
    const product = s.product;
    const bySize = new Map((product.sizes || []).map((x) => [x.size, Number(x.qty)]));

    const sizesBox = h("div", { class: "sheet-sizes" },
      (product.sizes || []).map((x) => {
        const soldOut = Number(x.qty) <= 0;
        return h("button", {
          class: "size-btn",
          type: "button",
          disabled: soldOut ? "disabled" : null,
          "aria-pressed": String(s.size === x.size),
          "aria-label": `${x.size}${soldOut ? ", нет в наличии" : `, осталось ${x.qty}`}`,
          onclick: () => {
            if (soldOut) return;
            s.size = x.size;
            s.qty = Math.min(s.qty, Math.max(1, Number(x.qty)));
            haptic("light");
            renderSheet();
            syncChrome();
          },
        }, [
          x.size,
          h("small", { text: soldOut ? "нет" : `ост. ${x.qty}` }),
        ]);
      }));

    const maxQty = Math.max(1, Math.min(MAX_QTY, bySize.get(s.size) || MAX_QTY));
    if (s.qty > maxQty) s.qty = maxQty;
    const qtyBox = h("div", { class: "stepper", "data-size": "lg" }, [
      h("button", {
        type: "button", "aria-label": "Меньше",
        disabled: !s.size || s.qty <= 1 ? "disabled" : null,
        onclick: () => { s.qty = Math.max(1, s.qty - 1); haptic("light"); renderSheet(); syncChrome(); },
      }, [icon("minus")]),
      h("output", { text: String(s.qty), "aria-label": "Количество" }),
      h("button", {
        type: "button", "aria-label": "Больше",
        disabled: !s.size || s.qty >= maxQty ? "disabled" : null,
        onclick: () => { s.qty = Math.min(maxQty, s.qty + 1); haptic("light"); renderSheet(); syncChrome(); },
      }, [icon("plus")]),
    ]);

    const canBuy = !!s.size && canOrder();

    el.sheetBody.replaceChildren(
      mediaBlock(product, "sheet-hero"),
      h("div", { class: "sheet-row" }, [
        h("p", { class: "sheet-kicker", text: [product.brand, product.category].filter(Boolean).join(" · ") || "Товар" }),
        h("button", {
          class: "icon-btn", type: "button", "aria-label": "Поделиться",
          onclick: () => shareProduct(product),
        }, [icon("share")]),
      ]),
      h("h2", { class: "sheet-title", id: "sheet-title", text: product.name }),
      h("div", { class: "sheet-meta" }, [
        h("span", { class: "price", text: fmtPrice(product.price) }),
        product.sku ? h("span", { class: "sku", text: `Арт. ${product.sku}` }) : null,
      ]),
      ratingLine(product),
      h("div", { class: "sheet-section" }, [
        h("div", { class: "sheet-label" }, [
          h("span", { text: "Размер" }),
          h("span", { class: "hint", text: s.size ? "выбран" : "выберите" }),
        ]),
        sizesBox,
      ]),
      h("div", { class: "sheet-section sheet-row" }, [
        h("span", { class: "sheet-label", style: "margin:0", text: "Количество" }),
        qtyBox,
      ]),
      h("div", { class: "sheet-actions" }, [
        h("button", {
          class: "btn btn-primary btn-lg btn-block",
          type: "button",
          disabled: !s.size ? "disabled" : null,
          text: "В корзину",
          onclick: addToCartFromSheet,
        }),
        h("div", { class: "sheet-actions-row" }, [
          h("button", {
            class: "btn", type: "button",
            disabled: !canBuy ? "disabled" : null,
            text: "Купить сейчас", onclick: buyNow,
            dataset: { action: "buy" },
          }),
          favButton(product, false),
        ]),
      ]),
      renderReviewsBlock(),
    );
  }

  function addToCartFromSheet() {
    const s = state.sheet;
    if (!s || !s.product || !s.size) return;
    addToCart(s.product, s.size, s.qty);
    showToast("Добавлено в корзину");
    closeSheet();
  }

  async function buyNow() {
    const s = state.sheet;
    if (!s || !s.product || !s.size) return;
    if (!canOrder()) {
      notify("Заказ недоступен", "Оформление доступно активным партнёрам после подтверждения.", false);
      return;
    }
    const line = {
      id: s.product.id, name: s.product.name, brand: s.product.brand || "",
      price: s.product.price, photo: s.product.photo || "", size: s.size, qty: s.qty,
    };
    const promo = state.promo.code;
    const buyBtn = el.sheetBody.querySelector('[data-action="buy"]');
    setBusy(buyBtn, true, "Оформляем…");
    try {
      const payload = { items: [line].map((l) => ({ product_id: l.id, size: l.size, qty: l.qty })) };
      if (promo) payload.promo = promo;
      const order = await api("/api/order", { method: "POST", body: JSON.stringify(payload) });
      haptic("success");
      closeSheet();
      notify("Готово", `Заказ ${order.number} создан на сумму ${fmtPrice(order.grand_total || order.total)}.`, true);
      state.orders = null;
      go("profile");
    } catch (err) {
      haptic("error");
      notify("Покупка не завершена", orderErrorMessage(err), false);
    } finally {
      setBusy(buyBtn, false);
    }
  }

  function shareProduct(product) {
    const link = `${location.origin}/?p=${encodeURIComponent(product.id)}`;
    const text = `${product.brand ? `${product.brand} · ` : ""}${product.name} — ${fmtPrice(product.price)}`;
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(text)}`;
    try {
      if (tg && tg.openTelegramLink) { tg.openTelegramLink(shareUrl); haptic("light"); return; }
    } catch (_) { /* fallback ниже */ }
    if (navigator.share) {
      navigator.share({ title: product.name, text, url: link }).catch(() => {});
      return;
    }
    try {
      navigator.clipboard.writeText(link);
      showToast("Ссылка скопирована");
    } catch (_) {
      showToast("Поделиться не получилось", true);
    }
  }

  function closeSheet() {
    if (!state.sheet) return;
    state.sheet = null;
    el.sheet.setAttribute("aria-busy", "false");
    el.sheet.classList.remove("is-open");
    el.backdrop.classList.remove("is-open");
    setTimeout(() => {
      if (state.sheet) return;
      el.sheet.hidden = true;
      el.backdrop.hidden = true;
      el.sheetBody.replaceChildren();
      const last = state.lastFocus;
      state.lastFocus = null;
      if (last && last.isConnected) last.focus();
    }, 260);
    syncChrome();
  }

  /* ---------- свайп вниз, чтобы закрыть sheet ---------- */

  function initSheetDrag() {
    let startY = 0;
    let dy = 0;
    let dragging = false;
    const onDown = (ev) => {
      if (!state.sheet) return;
      dragging = true;
      startY = ev.clientY;
      dy = 0;
      el.sheet.style.transition = "none";
    };
    const onMove = (ev) => {
      if (!dragging) return;
      dy = Math.max(0, ev.clientY - startY);
      el.sheet.style.transform = `translateY(${dy}px)`;
    };
    const onUp = () => {
      if (!dragging) return;
      dragging = false;
      el.sheet.style.transition = "";
      el.sheet.style.transform = "";
      if (dy > 96) closeSheet();
    };
    el.sheetGrip.addEventListener("pointerdown", onDown);
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }

  /* ---------- профиль ---------- */

  function renderProfile() {
    const me = state.me;
    if (!me) {
      el.profile.setAttribute("aria-busy", "false");
      el.profile.replaceChildren(stateBlock({
        kind: "user",
        title: "Профиль недоступен",
        text: "Аккаунт не найден в боте — откройте витрину кнопкой в боте.",
        action: { label: "Повторить", onClick: loadMe },
      }));
      return;
    }
    el.profile.setAttribute("aria-busy", "false");
    const name = me.full_name || (me.username ? `@${me.username}` : "Пользователь");
    const bal = me.balance || {};
    const active = me.active !== false;
    el.profile.replaceChildren(
      h("div", { class: "profile-card" }, [
        h("div", { class: "avatar", text: monogram(name) }),
        h("div", { style: "min-width:0" }, [
          h("p", { class: "profile-name", text: name }),
          me.username ? h("p", { class: "profile-handle", text: `@${me.username}` }) : null,
          h("span", {
            class: `pill${active ? " is-active" : " is-bad"}`,
            text: me.status_label || me.status || "Неизвестно",
          }),
        ]),
      ]),
      h("div", { class: "stats" }, [
        h("div", { class: "stat" }, [
          h("span", { class: "stat-label", text: "Баланс" }),
          h("span", { class: "stat-value", text: fmtPrice(bal.available || 0) }),
        ]),
        h("div", { class: "stat" }, [
          h("span", { class: "stat-label", text: "Начислено" }),
          h("span", { class: "stat-value", text: fmtPrice(bal.accrued || 0) }),
        ]),
        h("div", { class: "stat" }, [
          h("span", { class: "stat-label", text: "Ставка" }),
          h("span", { class: "stat-value", text: `${Math.round((Number(me.rate) || 0) * 100)}%` }),
        ]),
        h("div", { class: "stat" }, [
          h("span", { class: "stat-label", text: "Партнёрский код" }),
          h("span", { class: "stat-value", text: me.partner_code || "—" }),
        ]),
      ]),
    );
  }

  function profileSkeleton() {
    el.profile.setAttribute("aria-busy", "true");
    el.profile.replaceChildren(
      h("div", { class: "profile-card is-skeleton", "aria-hidden": "true" }, [
        h("div", { class: "skeleton", style: "width:52px;height:52px;border-radius:50%" }),
        h("div", { style: "min-width:0" }, [
          h("div", { class: "skeleton", style: "height:14px;width:60%" }),
          h("div", { class: "skeleton", style: "height:12px;width:40%;margin-top:8px" }),
          h("div", { class: "skeleton", style: "height:20px;width:30%;margin-top:10px" }),
        ]),
      ]),
      h("div", { class: "stats" }, [0, 1, 2, 3].map(() => h("div", { class: "stat" }, [
        h("div", { class: "skeleton", style: "height:10px;width:50%" }),
        h("div", { class: "skeleton", style: "height:16px;width:70%;margin-top:8px" }),
      ]))),
    );
  }

  async function loadMe() {
    if (!state.me) profileSkeleton();
    setRefreshing(true);
    try {
      state.me = await api("/api/me");
    } catch (err) {
      state.me = null;
      renderProfile();
      if (!isAuth(err) && !isMissing(err)) showToast("Профиль не загрузился", true);
      return;
    } finally {
      setRefreshing(false);
    }
    renderProfile();
    syncChrome();
  }

  async function loadOrders(force = false) {
    if (state.ordersLoading) return;
    if (state.orders && !force) { renderOrders(); return; }
    state.ordersLoading = true;
    setRefreshing(true);
    el.orders.setAttribute("aria-busy", "true");
    if (!state.orders) el.orders.replaceChildren(...skeletonOrders());
    try {
      const data = await api("/api/me/orders");
      state.orders = (data && data.orders) || [];
      if (data && data.balance) state.me = state.me ? { ...state.me, balance: data.balance } : state.me;
      state.ordersError = null;
      renderOrders();
      if (state.screen === "profile" && state.me) renderProfile();
    } catch (err) {
      state.ordersError = err;
      if (isMissing(err)) { state.orders = []; state.ordersError = null; renderOrders(); return; }
      el.orders.setAttribute("aria-busy", "false");
      el.orders.replaceChildren(stateBlock({
        kind: isAuth(err) ? "user" : "wifi",
        title: isAuth(err) ? "Нужен вход через Telegram" : "Не удалось загрузить заказы",
        text: isAuth(err) ? "Откройте витрину кнопкой в боте." : "Проверьте соединение и попробуйте ещё раз.",
        action: isAuth(err) ? null : { label: "Повторить", onClick: () => loadOrders(true) },
      }));
    } finally {
      state.ordersLoading = false;
      setRefreshing(false);
    }
  }

  // Профиль: /api/me и /api/me/orders — параллельно, без последовательных ожиданий.
  function loadProfileData(force = false) {
    const needOrders = force || !state.orders;
    const meP = state.me ? Promise.resolve(state.me) : loadMe();
    if (!needOrders) { renderOrders(); return meP; }
    return Promise.all([meP, loadOrders(force)]);
  }

  function skeletonOrders() {
    return [0, 1].map(() => h("div", { class: "order is-skeleton", "aria-hidden": "true" }, [
      h("div", { class: "skeleton", style: "height:14px;width:40%" }),
      h("div", { class: "skeleton", style: "height:12px;width:70%;margin-top:8px" }),
      h("div", { class: "skeleton", style: "height:12px;width:50%;margin-top:8px" }),
    ]));
  }

  function renderOrders() {
    el.orders.setAttribute("aria-busy", "false");
    const list = state.orders || [];
    if (!list.length) {
      el.orders.replaceChildren(stateBlock({
        kind: "box",
        title: "Заказов пока нет",
        text: "Оформите первый заказ из корзины — он появится здесь со статусом.",
        action: { label: "В каталог", onClick: () => go("catalog") },
      }));
      return;
    }
    el.orders.replaceChildren(...list.map(orderRow));
  }

  function orderRow(o) {
    const status = String(o.status || "");
    const bad = STATUS_BAD.has(status);
    const done = STATUS_DONE.has(status);
    const names = (o.items || []).map((i) => {
      const name = state.cache.get(Number(i.product_id))?.name;
      return name ? `${name} · ${i.size} × ${i.qty}` : `#${i.product_id} · ${i.size} × ${i.qty}`;
    });
    const qty = o.items_count || 0;
    return h("article", { class: "order" }, [
      h("div", { class: "order-top" }, [
        h("span", { class: "order-number", text: `Заказ ${o.number}` }),
        h("span", { class: "order-date", text: fmtDate(o.created_at) }),
      ]),
      names.length ? h("span", { class: "order-items-line", text: names.join(", ") }) : null,
      h("div", { class: "order-bottom" }, [
        h("span", { class: `order-status${done ? " is-done" : ""}${bad ? " is-bad" : ""}`, text: statusLabel(o) }),
        h("span", {}, [
          h("span", { class: "order-sum", text: fmtPrice(o.grand_total || o.total) }),
          qty ? ` · ${qty} шт.` : "",
        ]),
      ]),
      o.track_no ? h("span", { class: "order-items-line", text: `Трек-номер: ${o.track_no}` }) : null,
    ]);
  }

  /* ---------- запуск ---------- */

  function initChromeEvents() {
    el.tabbar.addEventListener("click", (ev) => {
      const tab = ev.target.closest(".tab");
      if (tab) go(tab.dataset.tab);
    });

    el.searchToggle.addEventListener("click", () => {
      if (document.body.classList.contains("is-search-open")) closeSearch(); else openSearch();
    });
    el.search.addEventListener("input", onSearch);
    el.search.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      el.search.blur();
      onSearch();
    });
    el.searchClear.addEventListener("click", () => {
      el.search.value = "";
      el.searchClear.hidden = true;
      state.query = "";
      closeSearch();
      haptic("light");
      loadCatalog();
    });

    el.sheetClose.addEventListener("click", closeSheet);
    el.backdrop.addEventListener("click", closeSheet);
    el.promoForm.addEventListener("submit", applyPromo);
    el.checkout.addEventListener("click", checkout);
    el.ordersRefresh.addEventListener("click", () => { haptic("light"); loadOrders(true); });
    el.filtersOpen.addEventListener("click", openFilters);
    el.filtersClose.addEventListener("click", closeFilters);
    el.filtersBackdrop.addEventListener("click", closeFilters);
    el.filtersForm.addEventListener("submit", applyFilters);
    el.filtersReset.addEventListener("click", resetFilters);
    el.sort.addEventListener("change", () => {
      state.sort = el.sort.value || "";
      haptic("light");
      loadCatalog({ silent: true });
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      if (state.sheet) closeSheet();
      else if (!el.filtersSheet.hidden) closeFilters();
      else if (document.body.classList.contains("is-search-open")) closeSearch();
      else if (state.screen !== "catalog") go("catalog");
    });

    let ticking = false;
    window.addEventListener("scroll", () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => {
        document.body.classList.toggle("is-scrolled", window.scrollY > 4);
        ticking = false;
      });
    }, { passive: true });

    initSheetDrag();
  }

  /* ---------- старт: один запрос + stale-while-revalidate ---------- */

  function paintCached() {
    const c = loadCache();
    let painted = false;
    if (c.brand) { state.brand = { ...state.brand, ...c.brand }; painted = true; }
    if (Array.isArray(c.categories) && c.categories.length) { state.categories = c.categories; painted = true; }
    if (Array.isArray(c.products) && c.products.length) {
      state.products = c.products.filter(validProduct);
      state.products.forEach((p) => state.cache.set(Number(p.id), p));
      painted = true;
    }
    if (!painted && Array.isArray(c.products)) painted = true; // знаем, что каталог пуст — не показываем скелетон зря
    if (painted) {
      renderHeader();
      if (state.categories.length) renderChips();
      if (state.products.length || Array.isArray(c.products)) renderCatalog();
    }
    return painted;
  }

  async function boot() {
    initTelegram();
    go("catalog");
    initChromeEvents();
    renderBadges();

    // 1) Мгновенно — из кэша (stale), затем обновляем в фоне.
    paintCached();

    const fetches = {
      me: api("/api/me"),
      catalog: api("/api/catalog"),
      bootstrap: api("/api/bootstrap"),
    };

    // 2) Один round-trip: /api/bootstrap. Если бэк ещё без него — параллельный фолбэк.
    let fromBootstrap = false;
    setRefreshing(true);
    try {
      const data = await fetches.bootstrap;
      fromBootstrap = !!data;
      applyBootstrap(data);
    } catch (err) {
      if (!isMissing(err)) {
        showToast(isAuth(err) ? "Нужен вход через Telegram" : "Не удалось загрузить данные", true);
      }
      applyFallback(await Promise.all([
        fetches.catalog.then((d) => ({ ok: true, d }), (e) => ({ ok: false, e })),
        fetches.me.then((d) => ({ ok: true, d }), (e) => ({ ok: false, e })),
      ]));
    } finally {
      setRefreshing(false);
    }

    if (!fromBootstrap) {
      fetches.catalog.catch(() => {});
      fetches.me.catch(() => {});
    }

    // Диплинк на товар: /?p=<id>
    const pid = new URLSearchParams(location.search).get("p");
    if (pid) openSheet(pid);
  }

  function applyBootstrap(data) {
    if (!data) return;
    if (data.brand) state.brand = { ...state.brand, ...data.brand };
    renderHeader();
    if (Array.isArray(data.categories)) state.categories = data.categories;
    if (Array.isArray(data.products)) state.products = data.products.filter(validProduct);
    state.products.forEach((p) => state.cache.set(Number(p.id), p));
    if (data.me !== undefined) state.me = data.me || null;
    saveCache({ brand: state.brand, categories: state.categories, products: state.products });
    renderChips();
    renderCatalog();
    syncChrome();
  }

  function applyFallback([catalogRes, meRes]) {
    if (catalogRes.ok && catalogRes.d) {
      const d = catalogRes.d;
      state.categories = d.categories || [];
      state.products = (d.products || []).filter(validProduct);
      state.products.forEach((p) => state.cache.set(Number(p.id), p));
      saveCache({ categories: state.categories, products: state.products });
      renderChips();
      renderCatalog();
    } else if (!state.products.length) {
      el.grid.replaceChildren();
      el.grid.setAttribute("aria-busy", "false");
      renderCatalogError(catalogRes.e);
    }
    if (meRes.ok && meRes.d) {
      state.me = meRes.d;
      renderProfile();
      syncChrome();
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
