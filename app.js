const $ = (s, root = document) => root.querySelector(s);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

const fmtDate = (ts) =>
  ts ? new Date(ts * 1000).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }) : "—";

let state = { steamid: null, tracked: false, pollTimer: null };

async function fetchJSON(path) {
  const r = await fetch(path);
  const text = await r.text();
  try { return JSON.parse(text); } catch { return { error: text }; }
}

function setHint(msg, isErr = false) {
  const el = $("#searchHint");
  el.textContent = msg;
  el.classList.toggle("err", isErr);
}

function toastOnSearchError(msg) { setHint(msg, true); }

// ------------------------------------------------------------- темы
const THEMES = [
  { id: "green", name: "Зелёный" },
  { id: "amber", name: "Янтарный" },
  { id: "red", name: "Красный" },
  { id: "blue", name: "Синий" },
  { id: "teal", name: "Бирюзовый" },
];
const THEME_KEY = "slt-theme";

function applyTheme(id) {
  const t = THEMES.find((x) => x.id === id) || THEMES[0];
  document.documentElement.setAttribute("data-theme", t.id);
  try { localStorage.setItem(THEME_KEY, t.id); } catch {}
  const n = $("#themeName");
  if (n) n.textContent = t.name;
}

function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem(THEME_KEY); } catch {}
  applyTheme(saved || THEMES[0].id);
  $("#themeBtn")?.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || THEMES[0].id;
    const i = THEMES.findIndex((t) => t.id === cur);
    applyTheme(THEMES[(i + 1) % THEMES.length].id);
  });
}

// ------------------------------------------------------------- избранное
const FAV_KEY = "slt-favorites";

function getFavs() {
  try {
    const v = JSON.parse(localStorage.getItem(FAV_KEY) || "[]");
    return Array.isArray(v) ? v.filter((f) => f && f.steamid) : [];
  } catch { return []; }
}
function saveFavs(list) { try { localStorage.setItem(FAV_KEY, JSON.stringify(list)); } catch {} }
function isFav(sid) { return getFavs().some((f) => f.steamid === sid); }

function renderFavs() {
  const box = $("#favBlock");
  if (!box) return;
  const favs = getFavs();
  if (!favs.length) { box.innerHTML = ""; return; }
  box.innerHTML = `<span class="lbl">Избранное</span>` + favs.map((f) =>
    `<span class="fav-chip"><button class="fav-open" data-sid="${esc(f.steamid)}" title="${esc(f.steamid)}">${esc(f.name || f.steamid)}</button><button class="fav-del" data-sid="${esc(f.steamid)}" title="Убрать из избранного">×</button></span>`
  ).join("");
  box.querySelectorAll(".fav-open").forEach((b) => b.addEventListener("click", () => {
    $("#searchInput").value = b.dataset.sid;
    searchCurrent();
  }));
  box.querySelectorAll(".fav-del").forEach((b) => b.addEventListener("click", () => {
    saveFavs(getFavs().filter((f) => f.steamid !== b.dataset.sid));
    renderFavs();
    refreshFavButton();
  }));
}

function toggleFavorite() {
  if (!state.steamid) return;
  const favs = getFavs();
  const i = favs.findIndex((f) => f.steamid === state.steamid);
  if (i >= 0) favs.splice(i, 1);
  else favs.unshift({ steamid: state.steamid, name: state.persona || "" });
  saveFavs(favs);
  renderFavs();
  refreshFavButton();
}

function refreshFavButton() {
  const b = $("#favBtn");
  if (!b) return;
  const on = !!state.steamid && isFav(state.steamid);
  b.textContent = on ? "★ В избранном" : "☆ В избранное";
  b.classList.toggle("active-fav", on);
}

// ----------------------------------------------------------- recent
async function loadRecent() {
  const d = await fetchJSON("/api/recent").catch(() => ({}));
  const box = $("#recentBlock");
  if (!d.recent || !d.recent.length) { box.innerHTML = ""; return; }
  box.innerHTML = d.recent.map((r) =>
    `<button data-sid="${esc(r.steamid)}" title="${esc(r.steamid)}">${esc(r.name || r.steamid)}</button>`
  ).join("");
  box.querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => { $("#searchInput").value = b.dataset.sid; searchCurrent(); })
  );
}

// ------------------------------------------------------------- render
function presenceBlock(pr) {
  if (!pr) {
    return `<div class="note warn">Не удалось получить статус из Steam (нужен Steam API key).</div>`;
  }
  if (pr.in_rust) {
    return `
      <div class="kv"><span class="k">Статус</span><span class="v"><span class="dot ok"></span>Играет в Rust</span></div>
      <div class="kv"><span class="k">Сервер</span><span class="v">${esc(pr.server_name || "имя сервера не найдено в Steam")}</span></div>
      ${pr.server_addr ? `<div class="kv"><span class="k">Адрес</span><span class="v mono num">${esc(pr.server_addr)}</span></div>` : ""}
      ${pr.server_players != null ? `<div class="kv"><span class="k">Игроков на сервере</span><span class="v num">${pr.server_players}${pr.server_max ? " / " + pr.server_max : ""}</span></div>` : ""}
      <div class="note">Данные из Steam (у игрока должны быть открыты игровые данные профиля).</div>`;
  }
  if (pr.in_game) {
    return `
      <div class="kv"><span class="k">Статус</span><span class="v"><span class="dot off"></span>Играет в другую игру</span></div>
      <div class="kv"><span class="k">Игра</span><span class="v">${esc(pr.game || "—")}</span></div>`;
  }
  return `
    <div class="kv"><span class="k">Статус</span><span class="v"><span class="dot off"></span>Сейчас не в игре</span></div>
    <div class="note">Steam отдаёт «сейчас в Rust + адрес сервера», если у игрока открыты игровые данные профиля. Нажми «Следить» — сервер раз в минуту опрашивает Steam и копит график активности.</div>`;
}

function bansBlock(bans, err) {
  if (!bans) return `<div class="note warn">${esc(err || "Баны не получены (нужен бесплатный Steam API key)")}</div>`;
  const badge = (ok, text, small) => `<div class="badge ${ok ? "ok" : "bad"}">${ok ? "чистая" : text}<small>${esc(small || "")}</small></div>`;
  return `
    <div class="badges">
      ${badge(!bans.vac_banned, "VAC забанен", `банов: ${bans.vac_count}`)}
      ${badge(bans.game_bans === 0, "игровые баны", `банов: ${bans.game_bans}`)}
      ${badge(!bans.community_banned, "бан сообщества", "")}
      ${badge(bans.economy_ban === "none", `торговый бан: ${bans.economy_ban}`, "")}
    </div>
    <div class="big" style="margin-top:14px; color:${bans.clean ? "var(--ok)" : "var(--bad)"}">${bans.clean ? "ЧИСТЫЙ" : "ЗАБЛОКИРОВАН"}</div>
    <div class="note">Баны аккаунта Steam (VAC / сообщество / торговля). Баны отдельных Rust-серверов Steam не публикует.</div>`;
}

function activityBlock(act) {
  const obs = (act?.observations || []).filter((o) => o.online === true);
  const total = act?.count_observations ?? 0;
  const online = act?.count_online ?? 0;
  const bins = new Array(24).fill(0);
  obs.forEach((o) => { bins[new Date(o.ts * 1000).getHours()] += 1; });
  const max = Math.max(1, ...bins);
  const hot = bins.map((v) => (v === max && v > 0 ? "hot" : ""));
  const bars = bins.map((v, h) =>
    `<div class="bar ${hot[h]}" title="${h}:00 — ${v}"><i style="height:${Math.max(2, (v / max) * 100)}%"></i></div>`
  ).join("");
  const axis = bins.map((_, h) => `<span>${h % 3 === 0 ? h : ""}</span>`).join("");
  const sessions = deriveSessions(act?.observations || []);
  const sessionRows = sessions.slice(-5).reverse().map((s) => `
    <div class="kv"><span class="k">${esc(s.server || "—")}</span><span class="v">${fmtDate(s.start)} → ${fmtDate(s.end)}<small style="color:var(--muted);font-weight:400"> · ${Math.round(s.duration / 60)} мин</small></span></div>`
  ).join("");
  return `
    <div class="kv"><span class="k">Наблюдаем</span><span class="v">${total} срезов</span></div>
    <div class="kv"><span class="k">онлайн</span><span class="v" style="color:var(--ok)">${online}</span></div>
    <div class="chart">${bars}</div>
    <div class="axis">${axis}</div>
    <div class="note ${online ? "" : "warn"}">${online ? "В какие часы чаще всего онлайн (твоя локальная зона)." : "Данных мало: включи «Следить за игроком» — сервер раз в минуту опрашивает Steam, и график появится после первых наблюдений."}</div>
    ${sessionRows ? `<h3 style="margin-top:14px">Последние сессии</h3>${sessionRows}` : ""}`;
}

function deriveSessions(observations) {
  const sorted = [...observations].sort((a, b) => a.ts - b.ts);
  const sessions = [];
  let cur = null;
  for (const o of sorted) {
    if (o.online && !cur) cur = { start: o.ts, server: o.server || null };
    else if (o.online && cur) { cur.server = o.server || cur.server; }
    else if (!o.online && cur) { sessions.push({ start: cur.start, end: o.ts, duration: o.ts - cur.start, server: cur.server }); cur = null; }
  }
  if (cur) sessions.push({ start: cur.start, end: Date.now() / 1000, duration: Date.now() / 1000 - cur.start, server: cur.server });
  return sessions;
}

function inventoryBlock(inv, err) {
  if (err || !inv) {
    return `<div class="note warn">${esc(err || "Инвентарь недоступен")}</div>`;
  }
  if (!inv.items || !inv.items.length) {
    return `<div class="note ${inv.note ? "" : "warn"}">${esc(inv.note || "Инвентарь пуст или скрыт настройками приватности")}</div>
            <div class="kv"><span class="k">Предметов на странице</span><span class="v">${inv.total_items ?? 0}</span></div>`;
  }
  const rows = inv.items.slice(0, 12).map((i) =>
    `<li data-name="${esc(i.name)}" data-count="${i.count}"><span title="${esc(i.name)}">${esc(i.name)}</span><span>× ${i.count}</span></li>`
  ).join("");
  return `
    <div class="kv"><span class="k">Предметов</span><span class="v">${inv.total_items}</span></div>
    <div class="kv"><span class="k">Уникальных</span><span class="v">${inv.unique}</span></div>
    <div id="priceBox" class="price-box"></div>
    <ul class="inv-list" id="invList" style="margin-top:10px">${rows}</ul>
    ${inv.items.length > 12 ? `<div class="note">показано 12 из ${inv.items.length}</div>` : ""}
    <div class="note">Стоимость предметов и цены — оценка из рынка, не официальные данные.</div>`;
}

function achievementsBlock(ach, err) {
  if (err || !ach) return `<div class="note warn">${esc(err || "Достижения недоступны")}</div>`;
  const recent = (ach.recent || []).map((a) => `<li><b>${esc(a.name)}</b> — ${esc(a.unlocked)}</li>`).join("");
  return `
    <div class="kv"><span class="k">Заработано</span><span class="v num" style="color:var(--accent-2)">${ach.earned}</span></div>
    <div class="kv"><span class="k">Всего</span><span class="v">${ach.total}</span></div>
    <div class="kv"><span class="k">Прогресс</span><span class="v">${ach.total ? Math.round((ach.earned / ach.total) * 100) : 0}%</span></div>
    ${recent ? `<ul class="ach-list" style="margin-top:10px">${recent}</ul>` : ""}`;
}

function profileBlock(p) {
  const s = p.summary || {};
  const avatarUrl = s.avatar || `https://avatars.steamstatic.com/pavatars/${state.steamid}.jpg`;
  const name = s.personaname || "—";
  const created = s.created_str ? `с ${s.created_str}` : (s.created ? fmtDate(s.created) : "");
  const fav = isFav(state.steamid);
  return `
    <img class="avatar" src="${esc(avatarUrl)}" alt="" onerror="this.style.display='none'">
    <div class="who">
      <div class="name">${esc(name)}</div>
      <div class="meta">
        SteamID64: <b class="mono num">${esc(state.steamid)}</b><br>
        ${created ? `Создан аккаунт: <b class="num">${esc(created)}</b><br>` : ""}
        ${s.profile_url ? `<a class="btn" href="${esc(s.profile_url)}" target="_blank" rel="noopener" style="margin-top:8px">Открыть в Steam</a>` : ""}
      </div>
    </div>
    <div class="actions">
      <button class="btn${fav ? " active-fav" : ""}" id="favBtn">${fav ? "★ В избранном" : "☆ В избранное"}</button>
      <button class="btn" id="copyBtn" title="Скопировать SteamID64">Копировать ID</button>
      <button class="btn primary" id="trackBtn">${state.tracked ? "Остановить следить" : "Следить"}</button>
      <button class="btn" id="exportBtn">Экспорт</button>
    </div>`;
}

function fullReport(p, inv, ach, act) {
  const dem = `
    <section class="card profile">${profileBlock(p)}</section>
    <section class="card ban-card"><h3>Баны Steam</h3>${bansBlock(p.bans, p.errors?.find((e) => e.includes("Баны")))}</section>
    <section class="card hours-card"><h3>Часы в Rust</h3>
      <div class="big mono num">${p.hours_rust != null ? p.hours_rust.toLocaleString("ru-RU") : "—"}<small>ч</small></div>
      <div class="note ${p.hours_rust == null ? "warn" : ""}">${p.hours_rust != null ? esc(p.hours_source ? "Источник: " + p.hours_source : "") : "Не удалось получить часы (нужен бесплатный Steam API key)"}</div>
    </section>
    <section class="card bm-card"><h3>Сейчас в Rust</h3>${presenceBlock(p.presence)}</section>
    <section class="card act-card"><h3>Активность по часам</h3>${activityBlock(act)}</section>
    <section class="card inv-card"><h3>Инвентарь${inv?.inventory?.note ? " (частично)" : ""}</h3>${inventoryBlock(inv?.inventory, inv?.error)}</section>
    <section class="card ach-card"><h3>Достижения Rust</h3>${achievementsBlock(ach?.achievements, ach?.error)}</section>
    <section class="card hist-card"><h3>История серверов</h3><div id="histBox" class="hist-box"><div class="note">Загружаю…</div></div></section>`;
  if (p.errors?.length) {
    return `<div class="note bad" style="margin-bottom:16px">Ошибки: ${p.errors.map(esc).join(" · ")}</div><div class="grid">${dem}</div>`;
  }
  return `<div class="grid">${dem}</div>`;
}

function render(p, inv, ach, act) {
  state.persona = (p.summary && p.summary.personaname) || "";
  $("#report").innerHTML = fullReport(p, inv, ach, act);
  $("#report").classList.remove("hidden");
  $("#copyBtn")?.addEventListener("click", () => {
    navigator.clipboard?.writeText(state.steamid).then(
      () => {
        const b = $("#copyBtn");
        if (b) b.textContent = "Скопировано";
        setTimeout(() => { const b2 = $("#copyBtn"); if (b2) b2.textContent = "Копировать ID"; }, 1400);
      },
      () => {}
    );
  });
  $("#favBtn")?.addEventListener("click", toggleFavorite);
  refreshFavButton();
  const favs = getFavs();
  const fi = favs.findIndex((f) => f.steamid === state.steamid);
  if (fi >= 0 && !favs[fi].name && state.persona) { favs[fi].name = state.persona; saveFavs(favs); renderFavs(); }
  $("#trackBtn")?.addEventListener("click", toggleTrack);
  $("#exportBtn")?.addEventListener("click", () => exportReport(p, inv, ach, act));
  state.invItems = inv?.inventory?.items?.length ? inv.inventory.items : null;
  state.prices = {};
  state.pricesLoaded = false;
  if (state.invItems) loadPrices();
  loadHistory();
  $("#report").scrollIntoView({ behavior: "smooth", block: "start" });
}

const fmtIso = (iso) => (iso ? new Date(iso).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }) : "—");
const fmtDur = (sec) => (sec >= 3600 ? (sec / 3600).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " ч" : Math.round(sec / 60) + " мин");

function loadHistory() {
  const box = $("#histBox");
  if (!box) return;
  const sid = encodeURIComponent(state.steamid || "");
  const links = [
    { name: "RustStats — часы и K/D", href: `https://ruststats.cc/profile/${sid}` },
    { name: "RustRadar — баны и часы", href: `https://rustradar.gg/players/${sid}` },
    { name: "RustRecon — серверы и активность", href: `https://rustrecon.ru/ru/profiles/${sid}` },
    { name: "RustBans — проверить", href: "https://rustbans.ru/rust-player-stats" },
    { name: "RustWho — поиск игрока", href: "https://www.rustwho.com/ru/rust-player-search" },
  ];
  box.innerHTML = `
    <div class="note" style="margin-top:0">Первые три сайта открывают этого игрока сразу по SteamID. RustBans и RustWho — страницы поиска, туда SteamID нужно вставить вручную. У бесплатных проверок бывают суточные лимиты.</div>
    <div class="actions" style="margin-top:16px">${links.map((l) => `<a class="btn" href="${esc(l.href)}" target="_blank" rel="noopener">${esc(l.name)}</a>`).join("")}</div>`;
}

const fmtRub = (n) => (n == null ? "—" : n.toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " ₽");

async function loadPrices() {
  const box = $("#priceBox");
  if (!box || !state.steamid || !state.invItems) return;
  if (!state.pricesLoaded) box.innerHTML = `<div class="note">Считаю цены Steam Market…</div>`;
  const r = await fetchJSON(`/api/prices?steamid=${encodeURIComponent(state.steamid)}&limit=12`).catch((e) => ({ error: e.message }));
  if (r.error && !r.prices) {
    box.innerHTML = `<div class="note warn">${esc(r.error)}</div>`;
    return;
  }
  state.pricesLoaded = true;
  state.prices = Object.assign({}, state.prices, r.prices || {});
  box.innerHTML = `
    <div class="price-total">≈ ${fmtRub(r.total_rub)} <small>по ${r.priced} из ${r.total_names} позиций</small></div>
    ${r.rate_limited ? `<div class="note warn">Steam временно ограничил запросы (429) — остальные цены досчитаем позже.</div>` : ""}
    ${!r.complete ? `<button class="btn" id="morePrices">Досчитать ещё цены (+12)</button>` : `<div class="note">Цены посчитаны по всем позициям.</div>`}
    <div class="note">Минимальные цены Steam Market в рублях (кэш 24 ч). Оценка справочная.</div>`;
  document.querySelectorAll("#invList li").forEach((li) => {
    const p = state.prices[li.dataset.name];
    const right = li.querySelector("span:last-child");
    const cnt = Number(li.dataset.count || 1);
    if (right && p && p.lowest != null) right.textContent = `× ${cnt} · ${fmtRub(p.lowest * cnt)}`;
  });
  const more = $("#morePrices");
  if (more) more.addEventListener("click", () => {
    more.disabled = true;
    more.textContent = "Считаю…";
    loadPrices();
  });
}

function refreshActivity() {
  fetchJSON(`/api/activity?steamid=${state.steamid}`).then((act) => {
    const cur = state.lastAct;
    state.lastAct = act;
    const card = document.querySelector(".act-card");
    if (card) card.innerHTML = `<h3>Активность по часам</h3>${activityBlock(act)}`;
  }).catch(() => {});
}

function setTracked(v) {
  state.tracked = v;
  const b = $("#trackBtn");
  if (b) b.textContent = state.tracked ? "Остановить следить" : "Следить";
  if (state.tracked && !state.pollTimer) {
    state.pollTimer = setInterval(refreshActivity, 30_000);
  } else if (!state.tracked && state.pollTimer) {
    clearInterval(state.pollTimer); state.pollTimer = null;
  }
}

async function toggleTrack() {
  const action = state.tracked ? "stop" : "start";
  try {
    const r = await fetch("/api/track", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ steamid: state.steamid, action }),
    });
    const j = await r.json();
    setTracked(j.tracked?.includes(state.steamid) ?? (action === "start"));
    refreshActivity();
  } catch (e) { setHint("Не удалось обновить мониторинг: " + e.message, true); }
}

function exportReport(p, inv, ach, act) {
  const report = {
    steamid: state.steamid,
    generated_at: new Date().toISOString(),
    summary: p.summary || null,
    bans: p.bans || null,
    hours_rust: p.hours_rust,
    battlemetrics: p.battlemetrics || null,
    presence: p.presence || null,
    inventory: inv?.inventory || null,
    achievements: ach?.achievements || null,
    activity: { observations: act?.count_observations ?? 0, online: act?.count_online ?? 0 },
    errors: p.errors || [],
  };
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `sltchecker-${state.steamid}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ------------------------------------------------------------- flows
async function searchCurrent() {
  const q = $("#searchInput").value.trim();
  if (!q) return;
  $("#searchBtn").disabled = true;
  setHint("Ищу игрока…");
  try {
    const res = await fetchJSON("/api/resolve?q=" + encodeURIComponent(q));
    if (!res.steamid) { toastOnSearchError(res.error || "Не удалось найти игрока"); return; }
    state.steamid = res.steamid;
    const tracked = (await fetchJSON("/api/tracked").catch(() => ({ tracked: [] }))).tracked || [];
    state.tracked = tracked.includes(state.steamid);
    setHint("");
    await load(state.steamid);
  } catch (e) {
    toastOnSearchError("Ошибка: " + e.message);
  } finally {
    $("#searchBtn").disabled = false;
  }
}

async function load(sid) {
  $("#report").innerHTML = `<div class="card" style="text-align:center;padding:46px">Загружаю данные…</div>`;
  $("#report").classList.remove("hidden");
  const [player, inventory, achievements, activity] = await Promise.all([
    fetchJSON(`/api/player?steamid=${encodeURIComponent(sid)}`),
    fetchJSON(`/api/inventory?steamid=${encodeURIComponent(sid)}`),
    fetchJSON(`/api/achievements?steamid=${encodeURIComponent(sid)}`),
    fetchJSON(`/api/activity?steamid=${encodeURIComponent(sid)}`),
  ]);
  render(player, inventory, achievements, activity);
  loadRecent();
  refreshTrackButtonState();
}

function refreshTrackButtonState() {
  const b = $("#trackBtn");
  if (b) b.textContent = state.tracked ? "Остановить следить" : "Следить";
}

// ------------------------------------------------------------- init
$("#searchForm").addEventListener("submit", (e) => { e.preventDefault(); searchCurrent(); });
initTheme();
renderFavs();
loadRecent();
