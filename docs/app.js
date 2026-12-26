const $ = (s, root = document) => root.querySelector(s);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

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

// ------------------------------------------------------------- избранное / недавние
const FAV_KEY = "slt-favorites";
const RECENT_KEY = "slt-recent";

const readList = (key) => {
  try {
    const v = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(v) ? v.filter((f) => f && f.steamid) : [];
  } catch { return []; }
};
const writeList = (key, list) => { try { localStorage.setItem(key, JSON.stringify(list)); } catch {} };

const getFavs = () => readList(FAV_KEY);
const isFav = (sid) => getFavs().some((f) => f.steamid === sid);

function addRecent(sid) {
  const list = readList(RECENT_KEY).filter((r) => r.steamid !== sid);
  list.unshift({ steamid: sid, ts: Date.now() });
  writeList(RECENT_KEY, list.slice(0, 12));
  renderRecent();
}

function renderRecent() {
  const box = $("#recentBlock");
  if (!box) return;
  const list = readList(RECENT_KEY).slice(0, 12);
  box.innerHTML = list.map((r) =>
    `<button data-sid="${esc(r.steamid)}" title="${esc(r.steamid)}">${esc(r.steamid)}</button>`
  ).join("");
  box.querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => { $("#searchInput").value = b.dataset.sid; search(); })
  );
}

function renderFavs() {
  const box = $("#favBlock");
  if (!box) return;
  const favs = getFavs();
  if (!favs.length) { box.innerHTML = ""; return; }
  box.innerHTML = `<span class="lbl">Избранное</span>` + favs.map((f) =>
    `<span class="fav-chip"><button class="fav-open" data-sid="${esc(f.steamid)}" title="${esc(f.steamid)}">${esc(f.name || f.steamid)}</button><button class="fav-del" data-sid="${esc(f.steamid)}" title="Убрать из избранного">×</button></span>`
  ).join("");
  box.querySelectorAll(".fav-open").forEach((b) => b.addEventListener("click", () => {
    $("#searchInput").value = b.dataset.sid; search();
  }));
  box.querySelectorAll(".fav-del").forEach((b) => b.addEventListener("click", () => {
    writeList(FAV_KEY, getFavs().filter((f) => f.steamid !== b.dataset.sid));
    renderFavs();
    refreshFavButton();
  }));
}

function toggleFavorite() {
  if (!state.steamid) return;
  const favs = getFavs();
  const i = favs.findIndex((f) => f.steamid === state.steamid);
  if (i >= 0) favs.splice(i, 1);
  else favs.unshift({ steamid: state.steamid, name: "" });
  writeList(FAV_KEY, favs);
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

// ------------------------------------------------------------- разбор SteamID
function parseSteamId(q) {
  q = (q || "").trim();
  if (!q) return null;
  if (/^\d{17}$/.test(q)) return q;
  let m = q.match(/steamcommunity\.com\/profiles\/(\d{17})/i);
  if (m) return m[1];
  m = q.match(/^STEAM_[0-5]:([01]):(\d+)$/i);
  if (m) return String(76561197960265728 + Number(m[2]) * 2 + Number(m[1]));
  m = q.match(/^\[?U:1:(\d+)\]?$/i);
  if (m) return String(76561197960265728 + Number(m[1]));
  return null;
}

const state = { steamid: null };

function setHint(msg, isErr = false) {
  const el = $("#searchHint");
  el.textContent = msg;
  el.classList.toggle("err", isErr);
}

const LINKS = (sid) => [
  { name: "RustStats — часы и K/D", href: `https://ruststats.cc/profile/${sid}` },
  { name: "RustRadar — баны и часы", href: `https://rustradar.gg/players/${sid}` },
  { name: "RustRecon — серверы и активность", href: `https://rustrecon.ru/ru/profiles/${sid}` },
  { name: "RustBans — проверить", href: "https://rustbans.ru/rust-player-stats" },
  { name: "RustWho — поиск игрока", href: "https://www.rustwho.com/ru/rust-player-search" },
];

function renderReport() {
  const sid = state.steamid;
  const rep = $("#report");
  rep.innerHTML = `
    <div class="grid">
      <section class="card profile">
        <div class="who">
          <div class="name">Игрок Rust</div>
          <div class="meta">SteamID64: <b class="mono num">${esc(sid)}</b></div>
        </div>
        <div class="actions">
          <button class="btn${isFav(sid) ? " active-fav" : ""}" id="favBtn">${isFav(sid) ? "★ В избранном" : "☆ В избранное"}</button>
          <button class="btn" id="copyBtn">Копировать ID</button>
          <a class="btn primary" href="https://steamcommunity.com/profiles/${esc(sid)}" target="_blank" rel="noopener">Профиль Steam</a>
        </div>
      </section>
      <section class="card hist-card">
        <h3>Проверить игрока на сайтах</h3>
        <div class="note" style="margin-top:0">Первые три сайта открывают этого игрока сразу по SteamID. RustBans и RustWho — страницы поиска, туда SteamID нужно вставить вручную.</div>
        <div class="actions" style="margin-top:16px">${LINKS(sid).map((l) => `<a class="btn" href="${esc(l.href)}" target="_blank" rel="noopener">${esc(l.name)}</a>`).join("")}</div>
      </section>
      <section class="card hist-card">
        <h3>Полный отчёт</h3>
        <div class="note" style="margin-top:0">Баны Steam, часы в Rust, инвентарь с ценами, «сейчас в Rust» и график активности работают в локальной версии: запустите <code>python server.py</code> в папке Slt Checker и откройте <a href="http://127.0.0.1:8787" target="_blank" rel="noopener" style="color:var(--accent-2)">http://127.0.0.1:8787</a>. Эта страница на GitHub Pages — статическая: Steam Web API не разрешает браузерные запросы с чужих доменов (CORS).</div>
      </section>
    </div>`;
  rep.classList.remove("hidden");
  $("#copyBtn")?.addEventListener("click", () => {
    navigator.clipboard?.writeText(sid).then(() => {
      const b = $("#copyBtn");
      if (b) b.textContent = "Скопировано";
      setTimeout(() => { const b2 = $("#copyBtn"); if (b2) b2.textContent = "Копировать ID"; }, 1400);
    }, () => {});
  });
  $("#favBtn")?.addEventListener("click", toggleFavorite);
  refreshFavButton();
  rep.scrollIntoView({ behavior: "smooth", block: "start" });
}

function search() {
  const q = $("#searchInput").value.trim();
  const sid = parseSteamId(q);
  if (!sid) {
    setHint("Нужен SteamID64 (17 цифр) или ссылка steamcommunity.com/profiles/…", true);
    return;
  }
  setHint("Выберите сайт для проверки игрока", false);
  state.steamid = sid;
  addRecent(sid);
  renderReport();
}

// ------------------------------------------------------------- init
$("#searchForm").addEventListener("submit", (e) => { e.preventDefault(); search(); });
initTheme();
renderFavs();
renderRecent();
