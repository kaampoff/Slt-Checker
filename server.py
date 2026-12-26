#!/usr/bin/env python3
"""
Slt Checker — бесплатный отчёт об игроке Rust по SteamID.

Сервер на стандартной библиотеке Python — никаких pip-зависимостей.
Запуск:
    python server.py
Открой в браузере: http://127.0.0.1:8787

Необязательные ключи (всё бесплатно, просто дают больше данных):
    - Steam Web API key   -> config.json {"steam_api_key": "..."} или env STEAM_API_KEY
    - BattleMetrics token -> config.json {"battlemetrics_token": "..."} или env BATTLEMETRICS_TOKEN
Без ключей сайт работает (профиль, баны, часы — по мере лимитов Steam), но часть
блоков будет помечена как недоступная.
"""
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data.db"
CONFIG_PATH = BASE_DIR / "config.json"
RUST_APPID = 252490
PORT = int(os.environ.get("PORT", "8787"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "60"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RustCheck/1.0"

CONFIG = {}
if CONFIG_PATH.exists():
    try:
        CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        CONFIG = {}
CONFIG.setdefault("steam_api_key", os.environ.get("STEAM_API_KEY", ""))
CONFIG.setdefault("battlemetrics_token", os.environ.get("BATTLEMETRICS_TOKEN", ""))

_DB_LOCK = threading.Lock()


# --------------------------------------------------------------------------- db
def db_get():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def db_init():
    with _DB_LOCK, db_get() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                steamid TEXT NOT NULL,
                ts REAL NOT NULL,
                source TEXT NOT NULL,
                online INTEGER,
                server TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_obs_steamid ON observations(steamid, ts);
            CREATE TABLE IF NOT EXISTS tracked (
                steamid TEXT PRIMARY KEY,
                created_ts REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS prices (
                name TEXT PRIMARY KEY,
                lowest_rub REAL,
                median_rub REAL,
                volume INTEGER,
                updated_ts REAL NOT NULL
            );
            """
        )


def db_observe(steamid, source, online=None, server=None, ts=None):
    ts = time.time() if ts is None else ts
    with _DB_LOCK, db_get() as conn:
        conn.execute(
            "INSERT INTO observations(steamid, ts, source, online, server) VALUES (?,?,?,?,?)",
            (steamid, ts, source, None if online is None else int(bool(online)), server),
        )


def db_tracked():
    with _DB_LOCK, db_get() as conn:
        return [r["steamid"] for r in conn.execute("SELECT steamid FROM tracked")]


# ------------------------------------------------------------------------ http
_CACHE = {}
_CACHE_LOCK = threading.Lock()


def cache_get(key, ttl):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    return None


def cache_set(key, value):
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), value)


def http_get(url, headers=None, timeout=20, use_cache=0):
    if use_cache:
        hit = cache_get(url + "|" + json.dumps(headers or {}, sort_keys=True), use_cache)
        if hit is not None:
            return hit
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            data = (resp.status, body)
    except urllib.error.HTTPError as e:
        data = (e.code, e.read())
    except Exception as e:  # сеть, таймаут и т.п.
        data = (0, str(e).encode("utf-8", "ignore"))
    if use_cache and data[0] == 200:
        cache_set(url + "|" + json.dumps(headers or {}, sort_keys=True), data)
    return data


def http_json(url, headers=None, timeout=20, use_cache=0):
    status, body = http_get(url, headers=headers, timeout=timeout, use_cache=use_cache)
    if not body:
        return status, None
    try:
        return status, json.loads(body.decode("utf-8", "ignore"))
    except Exception:
        return status, None


def steam_api(method, params, use_cache=0):
    key = CONFIG.get("steam_api_key", "")
    if key:
        params = {"key": key, **params}
    url = f"https://api.steampowered.com/{method}?" + urllib.parse.urlencode(params)
    status, data = http_json(url, use_cache=use_cache)
    return status, data


# ---------------------------------------------------------------------- steam
STEAMID64_RE = re.compile(r"^\d{17}$")


def steamid_from_steamid2(v):
    """STEAM_X:Y:Z -> SteamID64."""
    m = re.fullmatch(r"STEAM_[0-5]:([01]):(\d+)", v.strip(), re.I)
    if not m:
        return None
    y, z = int(m.group(1)), int(m.group(2))
    return str(76561197960265728 + z * 2 + y)


def steamid_from_steamid3(v):
    """[U:1:12345] -> SteamID64."""
    m = re.fullmatch(r"\[?U:1:(\d+)\]?", v.strip(), re.I)
    if not m:
        return None
    return str(76561197960265728 + int(m.group(1)))


def resolve_vanity(nick):
    nick = urllib.parse.unquote(nick.strip())
    key = CONFIG.get("steam_api_key", "")
    if key:
        status, data = steam_api(
            "ISteamUser/ResolveVanityURL/v1/",
            {"vanityurl": nick},
            use_cache=3600,
        )
        if data and data.get("response", {}).get("success") == 1:
            return data["response"]["steamid"], None
    # фолбэк без ключа: редирект steamcommunity.com/id/<nick>
    url = "https://steamcommunity.com/id/" + urllib.parse.quote(nick)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            final_url = resp.geturl()
            html = resp.read().decode("utf-8", "ignore")
        m = re.search(r"steamcommunity\.com/profiles/(\d{17})", final_url)
        if m:
            return m.group(1), None
        # страницы сообществ бывают без редиректа — ищем id в разметке
        m = re.search(r"g_steamID\s*=\s*\"(\d{17})\"", html)
        if m:
            return m.group(1), None
        return None, "Не удалось найти профиль по этому нику (нужен бесплатный Steam API key для поиска по нику)"
    except Exception as e:
        return None, f"Steam не ответил: {e}"


def resolve_input(q):
    q = (q or "").strip()
    if not q:
        return None, "Пустое значение"
    if STEAMID64_RE.fullmatch(q):
        return q, None
    for conv in (steamid_from_steamid2, steamid_from_steamid3):
        sid = conv(q)
        if sid:
            return sid, None
    m = re.search(r"steamcommunity\.com/profiles/(\d{17})", q)
    if m:
        return m.group(1), None
    m = re.search(r"steamcommunity\.com/id/([^/?#]+)", q)
    if m:
        return resolve_vanity(m.group(1))
    if "/" not in q and " " not in q and not q.startswith("http"):
        return resolve_vanity(q)
    return None, "Не понял формат. Вставь SteamID64, ссылку на профиль Steam или ник"


def summary_fallback(steamid):
    """Профиль без API-ключа: тянем публичную страницу профиля."""
    status, body = http_get(f"https://steamcommunity.com/profiles/{steamid}", use_cache=300)
    if status != 200:
        return None
    html = body.decode("utf-8", "ignore")
    name = None
    m = re.search(r"<title>([^<]+)</title>", html)
    if m:
        title = re.sub(r"^Steam Community\s*::\s*", "", m.group(1).strip())
        if title and title.lower() != "onerror":
            name = title
    avatar = None
    m = re.search(r"property=\"og:image\"\s+content=\"([^\"]+)\"", html)
    if m:
        avatar = m.group(1)
    if not name and not avatar:
        return None
    return {"personaname": name, "avatarfull": avatar, "fallback": True}


def get_summary(steamid):
    status, data = steam_api(
        "ISteamUser/GetPlayerSummaries/v2/",
        {"steamids": steamid},
        use_cache=300,
    )
    players = ((data or {}).get("response") or {}).get("players") or []
    if players:
        return players[0], None
    fb = summary_fallback(steamid)
    if fb:
        return fb, "Steam API недоступен — данные из публичной страницы (возможности описаны в документации)"
    return None, "Не удалось получить данные Steam (возможно, нужен бесплатный Steam API key)"


def get_bans(steamid):
    status, data = steam_api(
        "ISteamUser/GetPlayerBans/v1/", {"steamids": steamid}, use_cache=300
    )
    players = (data or {}).get("players") or []
    if not players:
        return None, "Баны не получены (нужен бесплатный Steam API key)"
    p = players[0]
    vac = bool(p.get("VACBanned"))
    community = bool(p.get("CommunityBanned"))
    economy = p.get("EconomyBan", "none") or "none"
    return {
        "vac_banned": vac,
        "vac_count": int(p.get("NumberOfVACBans", 0) or 0),
        "days_since_last_ban": int(p.get("DaysSinceLastBan", 0) or 0),
        "game_bans": int(p.get("NumberOfGameBans", 0) or 0),
        "community_banned": community,
        "economy_ban": economy,  # none / probation / banned
        "trade_banned": economy == "banned",
        "clean": not vac and not community and economy == "none" and int(p.get("NumberOfGameBans", 0) or 0) == 0,
    }, None


def get_owned_games(steamid):
    status, data = steam_api(
        "IPlayerService/GetOwnedGames/v1/",
        {"steamid": steamid, "include_appinfo": 0, "include_played_free_games": 1},
        use_cache=600,
    )
    games = ((data or {}).get("response") or {}).get("games") or []
    for g in games:
        if int(g.get("appid", 0)) == RUST_APPID:
            return int(g.get("playtime_forever", 0) or 0), "owned_games"
    return None, None


def get_profile_hours(steamid):
    status, data = steam_api(
        "ISteamUserStats/GetPlayerStatsForGame/v1/",
        {"appid": RUST_APPID, "steamid": steamid},
        use_cache=600,
    )
    stats = ((data or {}).get("playerstats") or {}).get("stats") or []
    for s in stats:
        if s.get("name") in ("seconds_played", "TotalTimePlayed", "total_time_played"):
            try:
                return round(float(s["value"]) / 3600, 1), "playerstats"
            except Exception:
                pass
    return None, None


def get_rust_hours(steamid):
    minutes, src = get_owned_games(steamid)
    if minutes is not None:
        return round(minutes / 60, 1), "Steam"
    hours, src = get_profile_hours(steamid)
    if hours is not None:
        return hours, "игровая статистика"
    return None, None


def get_achievements(steamid):
    status, data = steam_api(
        "ISteamUserStats/GetPlayerAchievements/v1/",
        {"appid": RUST_APPID, "steamid": steamid},
        use_cache=600,
    )
    ps = (data or {}).get("playerstats") or {}
    ach = ps.get("achievements")
    if not ach:
        return None, ps.get("error") or "Достижения недоступны (нужен ключ Steam или профиль скрыт)"
    earned = [a for a in ach if int(a.get("achieved", 0) or 0) == 1]
    recent = sorted(
        [a for a in earned if a.get("unlocktime")],
        key=lambda a: a["unlocktime"],
        reverse=True,
    )[:10]
    return {
        "total": len(ach),
        "earned": len(earned),
        "recent": [
            {
                "name": a.get("apiname"),
                "unlocked": datetime.fromtimestamp(
                    a["unlocktime"], timezone.utc
                ).strftime("%d.%m.%Y"),
            }
            for a in recent
        ],
    }, None


# ------------------------------------------------------------------ inventory
INV_ITEM_RE = re.compile(
    r'<div[^>]*class="[^"]*\bitem\b[^"]*"[^>]*data-assetid="(\d+)"', re.S
)


def get_inventory(steamid):
    url = f"https://steamcommunity.com/inventory/{steamid}/{RUST_APPID}/2?l=english&count=200"
    status, body = http_get(url, use_cache=120)
    if status == 429:
        return None, "Steam временно ограничил запросы (429). Попробуй чуть позже"
    if status == 403:
        return None, "Инвентарь закрыт или профиль скрыт"
    if status != 200:
        return None, f"Инвентарь недоступен (HTTP {status})"
    html = body.decode("utf-8", "ignore")
    if re.search(r'"success"\s*:\s*1', html):
        try:
            payload = json.loads(html)
            assets = payload.get("assets") or []
            descs = payload.get("descriptions") or []
            by_id = {d.get("classid", "") + "_" + d.get("instanceid", ""): d for d in descs}
            counts = {}
            for a in assets:
                key = str(a.get("classid", "")) + "_" + str(a.get("instanceid", ""))
                d = by_id.get(key, {})
                name = d.get("market_hash_name") or d.get("name") or "Предмет"
                counts[name] = counts.get(name, 0) + int(a.get("amount", 1) or 1)
            items = sorted(
                [{"name": k, "count": v} for k, v in counts.items()],
                key=lambda x: -x["count"],
            )
            return {"items": items, "total_items": sum(counts.values()), "unique": len(items)}, None
        except Exception:
            pass
    asset_ids = INV_ITEM_RE.findall(html)
    if asset_ids:
        return {
            "items": [],
            "total_items": len(asset_ids),
            "unique": None,
            "note": "Найдено предметов на странице (полный список зависит от прогрузки)",
        }, None
    if "inventory" not in html.lower() and "ошибка" in html.lower():
        return None, "Инвентарь недоступен"
    return None, "Инвентарь пуст или скрыт настройками приватности"


# ------------------------------------------------------------- market prices
_PRICE_LOCK = threading.Lock()
_PRICE_LAST = [0.0]
PRICE_DELAY = 0.9  # пауза между запросами к Steam Market, чтобы не словить 429
PRICE_TTL = 24 * 3600


def parse_rub(text):
    """'12,87 руб.' / '1 234,56 руб.' -> float"""
    if not text:
        return None
    t = str(text).replace("\xa0", " ").replace("&nbsp;", " ")
    m = re.search(r"(\d[\d\s]*)(?:[.,](\d+))?", t)
    if not m:
        return None
    whole = m.group(1).replace(" ", "")
    frac = m.group(2) or "0"
    try:
        return round(float(whole + "." + frac), 2)
    except Exception:
        return None


def get_price_cached(name):
    with _DB_LOCK, db_get() as conn:
        r = conn.execute("SELECT * FROM prices WHERE name=?", (name,)).fetchone()
    if r and time.time() - r["updated_ts"] < PRICE_TTL:
        return {
            "lowest": r["lowest_rub"],
            "median": r["median_rub"],
            "volume": r["volume"],
            "cached": True,
        }
    return None


def fetch_market_price(name):
    with _PRICE_LOCK:
        wait = PRICE_DELAY - (time.time() - _PRICE_LAST[0])
        if wait > 0:
            time.sleep(wait)
        _PRICE_LAST[0] = time.time()
        url = "https://steamcommunity.com/market/priceoverview/?" + urllib.parse.urlencode(
            {"appid": RUST_APPID, "currency": 5, "market_hash_name": name}
        )
        status, data = http_json(url, timeout=15)
    if status == 429:
        return None, "rate_limit"
    lowest = median = None
    volume = None
    if status == 200 and isinstance(data, dict) and data.get("success"):
        lowest = parse_rub(data.get("lowest_price"))
        median = parse_rub(data.get("median_price"))
        try:
            volume = int(str(data.get("volume", "0")).replace(" ", "").replace(",", ""))
        except Exception:
            volume = None
    with _DB_LOCK, db_get() as conn:
        conn.execute(
            "INSERT INTO prices(name, lowest_rub, median_rub, volume, updated_ts) VALUES (?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET lowest_rub=excluded.lowest_rub, median_rub=excluded.median_rub, "
            "volume=excluded.volume, updated_ts=excluded.updated_ts",
            (name, lowest, median, volume, time.time()),
        )
    return {"lowest": lowest, "median": median, "volume": volume, "cached": False}, None


def api_prices(steamid, limit):
    inv, err = get_inventory(steamid)
    if not inv or not inv.get("items"):
        return {
            "error": err or "Нет предметов для оценки",
            "prices": {},
            "priced": 0,
            "total_names": 0,
            "total_rub": 0,
            "complete": True,
        }
    items = inv["items"]
    prices = {}
    fetched = 0
    rate_limited = False
    for it in items:
        name = it["name"]
        cached = get_price_cached(name)
        if cached:
            prices[name] = cached
            continue
        if fetched >= limit or rate_limited:
            continue
        res, e = fetch_market_price(name)
        fetched += 1
        if e == "rate_limit":
            rate_limited = True
            continue
        prices[name] = res
    total_rub = 0.0
    priced_names = 0
    for it in items:
        p = prices.get(it["name"])
        if p is None:
            p = get_price_cached(it["name"])
            if p:
                prices[it["name"]] = p
        if p and p.get("lowest") is not None:
            priced_names += 1
            total_rub += p["lowest"] * it["count"]
    return {
        "prices": {
            k: {"lowest": v.get("lowest"), "median": v.get("median")}
            for k, v in prices.items()
        },
        "priced": priced_names,
        "total_names": len(items),
        "total_rub": round(total_rub, 2),
        "complete": priced_names >= len(items),
        "fetched_now": fetched,
        "rate_limited": rate_limited,
    }


# -------------------------------------------------------------- battlemetrics
def bm_fetch_player(steamid):
    token = CONFIG.get("battlemetrics_token", "")
    if not token:
        return None, "BattleMetrics не подключён: добавь бесплатный токен в config.json (battlemetrics_token)"
    headers = {"X-Auth-Token": token, "Authorization": f"Bearer {token}", "Accept": "application/json"}
    url = f"https://api.battlemetrics.com/player/{steamid}"
    status, data = http_json(url, headers=headers, use_cache=60)
    if status == 401 or status == 403:
        return None, "BattleMetrics отклонил токен (проверь battlemetrics_token)"
    if status != 200 or not isinstance(data, dict):
        return None, f"BattleMetrics не вернул данные (HTTP {status})"
    attrs = (data.get("data") or {}).get("attributes") or {}
    out = {
        "name": attrs.get("name"),
        "state": attrs.get("state") or ("online" if attrs.get("online") else None),
        "online": bool(attrs.get("online")) or attrs.get("state") == "online",
        "last_seen": attrs.get("lastSeen") or attrs.get("lastSeenAt"),
        "first_seen": attrs.get("createdAt"),
        "server": attrs.get("server") or attrs.get("serverName"),
        "raw_keys": sorted(attrs.keys())[:30],
    }
    # некоторые версии отдают активную сессию в связях (included)
    for inc in data.get("included") or []:
        if inc.get("type") == "server":
            out["server"] = (inc.get("attributes") or {}).get("name") or out.get("server")
    return out, None


# --------------------------------------------------- battlemetrics history
def bm_request(method, path, params=None, body=None, timeout=20):
    token = CONFIG.get("battlemetrics_token", "")
    if not token:
        return None, "BattleMetrics не подключён: впиши battlemetrics_token в config.json"
    url = "https://api.battlemetrics.com" + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data_bytes = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return (json.loads(raw) if raw else {}), None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return None, f"BattleMetrics отклонил запрос (HTTP {e.code}) — нужен действующий токен с подпиской"
        if e.code == 429:
            return None, "BattleMetrics: превышен лимит запросов (429), попробуй позже"
        return None, f"BattleMetrics: ошибка HTTP {e.code}"
    except Exception as e:
        return None, f"BattleMetrics не ответил: {e}"


def bm_match_player(steamid):
    payload = {"data": [{"type": "identifier", "attributes": {"type": "steamID", "identifier": str(steamid)}}]}
    data, err = bm_request("POST", "/players/match", body=payload)
    if err:
        return None, err
    for it in data.get("data") or []:
        rel = ((it.get("relationships") or {}).get("player") or {}).get("data") or {}
        if rel.get("id"):
            return rel.get("id"), None
    return None, "Игрок не найден в BattleMetrics (возможно, его нет в открытых данных)"


def bm_history(steamid, max_sessions=300):
    pid, err = bm_match_player(steamid)
    if err:
        return {"available": False, "error": err}
    info, err = bm_request(
        "GET", f"/players/{pid}",
        {"include": "server", "fields[server]": "name,ip,port"},
    )
    if err:
        return {"available": False, "error": err}
    data = info.get("data") or {}
    attrs = data.get("attributes") or {}
    servers_names = {}
    for inc in info.get("included") or []:
        if inc.get("type") == "server":
            sa = inc.get("attributes") or {}
            servers_names[str(inc.get("id"))] = {"name": sa.get("name"), "ip": sa.get("ip"), "port": sa.get("port")}
    servers = []
    for s in ((data.get("relationships") or {}).get("servers") or {}).get("data") or []:
        meta = s.get("meta") or {}
        base = servers_names.get(str(s.get("id")), {})
        servers.append({
            "id": s.get("id"),
            "name": base.get("name") or f"Сервер {s.get('id')}",
            "ip": base.get("ip"),
            "port": base.get("port"),
            "time_played": int(meta.get("timePlayed") or 0),
            "first_seen": meta.get("firstSeen"),
            "last_seen": meta.get("lastSeen"),
            "online": bool(meta.get("online")),
        })
    servers.sort(key=lambda x: -x["time_played"])

    sessions = []
    params = {
        "page[size]": 100,
        "include": "server",
        "fields[session]": "start,stop,name",
        "fields[server]": "name,ip,port",
    }
    path_next = f"/players/{pid}/relationships/sessions"
    while path_next and len(sessions) < max_sessions:
        js, err = bm_request("GET", path_next, params)
        if err:
            if not sessions:
                return {"available": False, "error": err}
            break
        inc_servers = {}
        for inc in js.get("included") or []:
            if inc.get("type") == "server":
                sa = inc.get("attributes") or {}
                inc_servers[str(inc.get("id"))] = sa.get("name")
        for s in js.get("data") or []:
            a = s.get("attributes") or {}
            rel_srv = ((s.get("relationships") or {}).get("server") or {}).get("data") or {}
            sessions.append({
                "start": a.get("start"),
                "stop": a.get("stop"),
                "server": inc_servers.get(str(rel_srv.get("id"))) or "",
            })
        nxt = (js.get("links") or {}).get("next")
        if not nxt:
            break
        u = urllib.parse.urlparse(nxt)
        path_next = u.path
        params = dict(urllib.parse.parse_qsl(u.query))
    sessions.sort(key=lambda x: x.get("start") or "")

    total_seconds = sum(s["time_played"] for s in servers)
    first_seen = min([s["first_seen"] for s in servers if s["first_seen"]], default=None)
    last_seen = max([s["last_seen"] for s in servers if s["last_seen"]], default=None)
    return {
        "available": True,
        "player_id": pid,
        "name": attrs.get("name"),
        "servers": servers,
        "sessions": sessions,
        "total_seconds": total_seconds,
        "first_seen": first_seen,
        "last_seen": last_seen,
    }


def bm_history_cached(steamid):
    key = "bmhist:" + steamid
    hit = cache_get(key, 180)
    if hit is not None:
        return hit
    res = bm_history(steamid)
    if res.get("available"):
        cache_set(key, res)
    return res


# ------------------------------------------------------------------ activity
def get_activity(steamid):
    with _DB_LOCK, db_get() as conn:
        rows = conn.execute(
            "SELECT ts, source, online, server FROM observations WHERE steamid=? AND online IS NOT NULL ORDER BY ts",
            (steamid,),
        ).fetchall()
    online_obs = [r for r in rows if r["online"] == 1]
    return {
        "count_observations": len(rows),
        "count_online": len(online_obs),
        "observations": [
            {"ts": r["ts"], "online": None if r["online"] is None else bool(r["online"]), "server": r["server"]}
            for r in rows[-3000:]
        ],
        "note": "Накопленная статистика слежки (Steam, опрос раз в "
        f"{POLL_SECONDS} с): сколько раз игрок был онлайн в каждый час суток.",
    }


# ------------------------------------------------------- steam presence
_PRESENCE_LOCK = threading.Lock()
_PRESENCE_TTL = 30
_SERVER_LIST_CACHE = {}


def steam_servers_by_ip(ip):
    """Rust-серверы на IP из Steam GetServerList (чтобы получить имя сервера)."""
    now = time.time()
    with _PRESENCE_LOCK:
        hit = _SERVER_LIST_CACHE.get(ip)
        if hit and now - hit[0] < 300:
            return hit[1]
    key = CONFIG.get("steam_api_key", "")
    if not key:
        return []
    params = {"key": key, "limit": "100", "filter": rf"\appid\{RUST_APPID}\addr\{ip}"}
    url = "https://api.steampowered.com/IGameServersService/GetServerList/v1/?" + urllib.parse.urlencode(params)
    status, data = http_json(url, timeout=15)
    srvs = []
    for s in ((data or {}).get("response") or {}).get("servers") or []:
        srvs.append({
            "addr": s.get("addr"),
            "name": s.get("name"),
            "players": s.get("players"),
            "max_players": s.get("max_players"),
            "map": s.get("map"),
        })
    with _PRESENCE_LOCK:
        _SERVER_LIST_CACHE[ip] = (now, srvs)
    return srvs


def resolve_presence_server(server_addr):
    """'ip:port' из Steam presence -> строка сервера из Steam GetServerList."""
    if not server_addr or ":" not in server_addr:
        return None
    ip, _, port_s = server_addr.rpartition(":")
    if not port_s.isdigit():
        return None
    port = int(port_s)
    servers = steam_servers_by_ip(ip)

    def port_of(s):
        a = s.get("addr") or ""
        p = a.rpartition(":")[2]
        return int(p) if p.isdigit() else None

    exact = [s for s in servers if port_of(s) == port]
    if exact:
        return exact[0]
    near = [s for s in servers if port_of(s) == port + 1]
    if len(near) == 1:
        return near[0]
    if len(servers) == 1:
        return servers[0]
    return None


def presence_from_player(p):
    if not p:
        return None
    in_rust = str(p.get("gameid") or "") == str(RUST_APPID)
    addr = (p.get("gameserverip") or "").strip() or None
    out = {
        "in_game": bool(p.get("gameid")),
        "game": p.get("gameextrainfo"),
        "in_rust": in_rust,
        "server_addr": addr if in_rust else None,
        "server_name": None,
        "server_game_addr": None,
        "server_players": None,
        "server_max": None,
    }
    if in_rust and addr:
        srv = resolve_presence_server(addr)
        if srv:
            out["server_name"] = srv.get("name")
            out["server_game_addr"] = srv.get("addr")
            out["server_players"] = srv.get("players")
            out["server_max"] = srv.get("max_players")
    return out


def get_presence(steamid):
    status, data = steam_api(
        "ISteamUser/GetPlayerSummaries/v2/", {"steamids": steamid}, use_cache=_PRESENCE_TTL
    )
    players = ((data or {}).get("response") or {}).get("players") or []
    return presence_from_player(players[0]) if players else None


def poller_loop():
    """Каждые POLL_SECONDS опрашивает Steam presence отслеживаемых игроков."""
    while True:
        try:
            ids = db_tracked()
            for i in range(0, len(ids), 100):
                chunk = ids[i:i + 100]
                status, data = steam_api(
                    "ISteamUser/GetPlayerSummaries/v2/", {"steamids": ",".join(chunk)}
                )
                by_id = {}
                for p in ((data or {}).get("response") or {}).get("players") or []:
                    by_id[str(p.get("steamid"))] = p
                for sid in chunk:
                    pr = presence_from_player(by_id.get(sid))
                    if pr:
                        server = pr.get("server_name") or pr.get("server_addr")
                        db_observe(sid, "steam", online=pr.get("in_rust"), server=server)
        except Exception:
            pass
        time.sleep(POLL_SECONDS)


# ---------------------------------------------------------------------- api
def api_status():
    return {
        "steam_key": bool(CONFIG.get("steam_api_key")),
        "battlemetrics": bool(CONFIG.get("battlemetrics_token")),
        "poll_seconds": POLL_SECONDS,
    }


def api_player(steamid):
    out = {"steamid": steamid, "errors": []}
    summary, err = get_summary(steamid)
    if summary:
        out["summary"] = {
            "personaname": summary.get("personaname"),
            "avatar": summary.get("avatarfull"),
            "profile_url": summary.get("profileurl") or f"https://steamcommunity.com/profiles/{steamid}",
            "created": summary.get("timecreated"),
            "created_str": datetime.fromtimestamp(summary["timecreated"], timezone.utc).strftime("%d.%m.%Y")
            if summary.get("timecreated")
            else None,
            "country": summary.get("loccountrycode"),
            "visibility": summary.get("communityvisibilitystate"),
            "realname": summary.get("realname"),
        }
    else:
        out["errors"].append(err)
    bans, err = get_bans(steamid)
    if bans:
        out["bans"] = bans
    else:
        out["errors"].append(err)
    hours, src = get_rust_hours(steamid)
    out["hours_rust"] = hours
    out["hours_source"] = src
    bm, err = bm_fetch_player(steamid)
    if bm:
        out["battlemetrics"] = bm
    else:
        out["battlemetrics_error"] = err
    out["presence"] = get_presence(steamid)
    return out


# ------------------------------------------------------------------ handler
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(BASE_DIR), **kw)

    def log_message(self, fmt, *args):
        print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), fmt % args))

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        try:
            ln = int(self.headers.get("Content-Length", 0) or 0)
            if ln <= 0 or ln > 100_000:
                return {}
            return json.loads(self.rfile.read(ln).decode("utf-8", "ignore"))
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        q = lambda k: (qs.get(k) or [""])[0].strip()

        try:
            if path == "/api/status":
                return self._send_json(api_status())
            if path == "/api/resolve":
                sid, err = resolve_input(q("q"))
                return self._send_json({"steamid": sid, "error": err})
            if path == "/api/player":
                sid = q("steamid")
                if not STEAMID64_RE.fullmatch(sid):
                    return self._send_json({"error": "Нужен SteamID64"}, 400)
                db_observe(sid, "browser")
                return self._send_json(api_player(sid))
            if path == "/api/inventory":
                sid = q("steamid")
                if not STEAMID64_RE.fullmatch(sid):
                    return self._send_json({"error": "Нужен SteamID64"}, 400)
                inv, err = get_inventory(sid)
                return self._send_json({"inventory": inv, "error": err})
            if path == "/api/prices":
                sid = q("steamid")
                if not STEAMID64_RE.fullmatch(sid):
                    return self._send_json({"error": "Нужен SteamID64"}, 400)
                try:
                    limit = max(1, min(25, int(q("limit") or "12")))
                except ValueError:
                    limit = 12
                return self._send_json(api_prices(sid, limit))
            if path == "/api/achievements":
                sid = q("steamid")
                if not STEAMID64_RE.fullmatch(sid):
                    return self._send_json({"error": "Нужен SteamID64"}, 400)
                ach, err = get_achievements(sid)
                return self._send_json({"achievements": ach, "error": err})
            if path == "/api/activity":
                sid = q("steamid")
                return self._send_json(get_activity(sid))
            if path == "/api/history":
                sid = q("steamid")
                if not STEAMID64_RE.fullmatch(sid):
                    return self._send_json({"error": "Нужен SteamID64"}, 400)
                return self._send_json(bm_history_cached(sid))
            if path == "/api/tracked":
                return self._send_json({"tracked": db_tracked()})
            if path == "/api/recent":
                with _DB_LOCK, db_get() as conn:
                    rows = conn.execute(
                        "SELECT steamid, MAX(ts) AS last_ts, COUNT(*) AS checks FROM observations WHERE source='browser' GROUP BY steamid ORDER BY last_ts DESC LIMIT 12"
                    ).fetchall()
                ids = [r["steamid"] for r in rows]
                names = {}
                if ids:
                    try:
                        status, data = steam_api(
                            "ISteamUser/GetPlayerSummaries/v2/",
                            {"steamids": ",".join(ids)},
                            use_cache=300,
                        )
                        for p in ((data or {}).get("response") or {}).get("players") or []:
                            names[str(p.get("steamid"))] = p.get("personaname")
                    except Exception:
                        pass
                return self._send_json(
                    {
                        "recent": [
                            {
                                "steamid": r["steamid"],
                                "name": names.get(r["steamid"]),
                                "last_ts": r["last_ts"],
                                "checks": r["checks"],
                            }
                            for r in rows
                        ]
                    }
                )
        except Exception as e:
            return self._send_json({"error": f"Ошибка сервера: {e}"}, 500)

        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        body = self._read_json_body()
        if parsed.path == "/api/track":
            sid = (body.get("steamid") or "").strip()
            action = body.get("action") or "start"
            if not STEAMID64_RE.fullmatch(sid):
                return self._send_json({"error": "Нужен SteamID64"}, 400)
            with _DB_LOCK, db_get() as conn:
                if action == "stop":
                    conn.execute("DELETE FROM tracked WHERE steamid=?", (sid,))
                else:
                    conn.execute(
                        "INSERT OR IGNORE INTO tracked(steamid, created_ts) VALUES (?,?)",
                        (sid, time.time()),
                    )
            return self._send_json({"ok": True, "tracked": db_tracked()})
        if parsed.path == "/api/observe":
            sid = (body.get("steamid") or "").strip()
            if not STEAMID64_RE.fullmatch(sid):
                return self._send_json({"error": "Нужен SteamID64"}, 400)
            db_observe(sid, "browser")
            return self._send_json({"ok": True})
        return self._send_json({"error": "Неизвестный маршрут"}, 404)


def main():
    db_init()
    threading.Thread(target=poller_loop, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Slt Checker запущен: http://127.0.0.1:{PORT}")
    print("Steam API key:", "есть" if CONFIG.get("steam_api_key") else "нет (часть данных будет недоступна)")
    print("BattleMetrics:", "подключён" if CONFIG.get("battlemetrics_token") else "нет (мониторинг отключён)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")


if __name__ == "__main__":
    main()
