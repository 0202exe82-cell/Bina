"""Мир вокруг: что происходит в вашем городе, без датчиков — из открытых источников в интернете.

Что знает Бина (обновляется в фоне раз в 30 минут, новости — раз в 3 часа):
  * погода сейчас и прогноз на сегодня и завтра — Open-Meteo (бесплатно, без ключа);
  * восход, закат и долгота дня — Open-Meteo;
  * качество воздуха (европейский индекс, PM2.5) — Open-Meteo Air Quality;
  * магнитные бури (индекс Kp на сутки вперёд) — NOAA SWPC;
  * фаза луны — считается на месте, без интернета;
  * две-три свежие местные новости — DuckDuckGo News.

Город задаётся в настройках или командой /город. В интернет уходят только координаты города и его название
(для новостей), ничего о вас.
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import storage

REFRESH_MIN = 30
NEWS_EVERY_H = 3
PROMPT_EVERY_H = 2   # текст для системного промпта меняется не чаще: иначе Ollama пересчитывает его каждый раз
TIMEOUT = 8

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"

WMO_RU = {
    0: "ясно", 1: "в основном ясно", 2: "переменная облачность", 3: "пасмурно", 45: "туман", 48: "туман с изморозью",
    51: "лёгкая морось", 53: "морось", 55: "сильная морось", 56: "ледяная морось", 57: "сильная ледяная морось",
    61: "небольшой дождь", 63: "дождь", 65: "сильный дождь", 66: "ледяной дождь", 67: "сильный ледяной дождь",
    71: "небольшой снег", 73: "снег", 75: "сильный снегопад", 77: "снежная крупа",
    80: "небольшой ливень", 81: "ливень", 82: "сильный ливень", 85: "снегопад", 86: "сильный снегопад",
    95: "гроза", 96: "гроза с градом", 99: "сильная гроза с градом",
}
MOON_RU = ("новолуние", "растущий серп", "первая четверть", "растущая луна", "полнолуние", "убывающая луна",
           "последняя четверть", "убывающий серп")


class WorldError(Exception):
    pass


def get_json(url: str, params: dict | None = None, timeout: float = TIMEOUT):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Bina/1.0 (local assistant)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # сеть, таймаут, неверный ответ
        raise WorldError(str(exc)) from exc


# ---------- источники ----------

def geocode(city: str, getter=get_json) -> dict:
    """{name, country, lat, lon, tz} или WorldError, если город не найден."""
    data = getter(GEO_URL, {"name": city.strip(), "count": 1, "language": "ru", "format": "json"})
    res = (data or {}).get("results") or []
    if not res:
        raise WorldError(f"город «{city}» не найден")
    r = res[0]
    return {"name": r.get("name") or city, "country": r.get("country") or "", "region": r.get("admin1") or "",
            "lat": float(r["latitude"]), "lon": float(r["longitude"]), "tz": r.get("timezone") or "auto"}


def forecast(geo: dict, getter=get_json) -> dict:
    return getter(FORECAST_URL, {
        "latitude": geo["lat"], "longitude": geo["lon"], "timezone": geo.get("tz") or "auto",
        "forecast_days": 2, "wind_speed_unit": "ms",
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,"
                   "wind_gusts_10m,precipitation,cloud_cover,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
                 "precipitation_probability_max,sunrise,sunset,daylight_duration,wind_gusts_10m_max",
    })


def air(geo: dict, getter=get_json) -> dict:
    return getter(AIR_URL, {"latitude": geo["lat"], "longitude": geo["lon"], "current": "european_aqi,pm2_5"})


def kp_max(getter=get_json, now: datetime | None = None) -> float | None:
    """Наибольший индекс Kp (наблюдаемый или прогноз) на ближайшие сутки. Форматы NOAA меняются — разбираем оба."""
    data = getter(KP_URL)
    now = now or datetime.now(timezone.utc)
    rows = []
    if isinstance(data, list) and data and isinstance(data[0], list):  # [["time_tag","kp",...], [...], ...]
        head = [str(h).lower() for h in data[0]]
        ti, ki = head.index("time_tag"), head.index("kp")
        rows = [(r[ti], r[ki]) for r in data[1:]]
    elif isinstance(data, list):  # [{"time_tag":..., "kp":...}]
        rows = [(r.get("time_tag"), r.get("kp")) for r in data if isinstance(r, dict)]
    best = None
    for tag, kp in rows:
        try:
            t = datetime.fromisoformat(str(tag).replace("Z", "")).replace(tzinfo=timezone.utc)
            k = float(kp)
        except (TypeError, ValueError):
            continue
        if -3 * 3600 <= (t - now).total_seconds() <= 24 * 3600:
            best = k if best is None else max(best, k)
    return best


def news(city: str, n: int = 3) -> list:
    """Заголовки местных новостей за сутки. [] — если ddgs нет или ничего не нашлось."""
    try:
        from ddgs import DDGS
        res = DDGS().news(f"{city} новости", region="ru-ru", timelimit="d", max_results=8) or []
    except Exception:
        return []
    out, seen = [], set()
    for r in res:
        title = " ".join(str(r.get("title") or "").split())
        key = title.lower()[:60]
        if title and key not in seen:
            seen.add(key)
            out.append({"title": title, "source": r.get("source") or "", "url": r.get("url") or ""})
        if len(out) >= n:
            break
    return out


def moon_phase(now: datetime | None = None) -> tuple:
    """(индекс 0..7, освещённость 0..1). Отсчёт от новолуния 6 января 2000, 18:14 UTC."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.astimezone(timezone.utc)
    synodic = 29.530588853
    days = (now - datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)).total_seconds() / 86400
    age = days % synodic
    illum = (1 - math.cos(2 * math.pi * age / synodic)) / 2
    return int((age / synodic) * 8 + 0.5) % 8, illum


def aqi_word(aqi) -> str:
    if aqi is None:
        return ""
    scale = ((20, "хороший"), (40, "нормальный"), (60, "средний"),
             (80, "плохой"), (100, "очень плохой"), (10 ** 9, "ужасный"))
    for top, w_ru in scale:
        if aqi <= top:
            return w_ru
    return ""


def kp_word(kp) -> str:
    if kp is None:
        return ""
    if kp >= 7:
        return "сильная магнитная буря"
    if kp >= 5:
        return "магнитная буря"
    if kp >= 4:
        return "возмущённое магнитное поле"
    return "магнитное поле спокойное"


# ---------- сводка ----------

def _hm(iso: str) -> str:
    return str(iso)[11:16] if iso and len(str(iso)) >= 16 else ""


def summary(snap: dict) -> str:
    """Короткая сводка текстом: и для модели, и для /мир."""
    if not snap or not snap.get("geo"):
        return ""
    geo, fc = snap["geo"], snap.get("forecast") or {}
    wmo = WMO_RU
    lines = []
    cur = fc.get("current") or {}
    if cur:
        t, feel = cur.get("temperature_2m"), cur.get("apparent_temperature")
        w = wmo.get(cur.get("weather_code"), "")
        wind, gust = cur.get("wind_speed_10m"), cur.get("wind_gusts_10m")
        s = f"Сейчас: {round(t):+d}°C (ощущается как {round(feel):+d}°C), {w}, ветер {round(wind)} м/с"
        if gust and gust >= 12:
            s += (f", порывы до {round(gust)} м/с")
        lines.append(s)
    d = fc.get("daily") or {}
    labels = ("Сегодня", "Завтра")
    for i, label in enumerate(labels):
        try:
            lo, hi = d["temperature_2m_min"][i], d["temperature_2m_max"][i]
            w = wmo.get(d["weather_code"][i], "")
            prob = (d.get("precipitation_probability_max") or [None, None])[i]
        except (KeyError, IndexError, TypeError):
            continue
        s = (f"{label}: от {round(lo):+d} до {round(hi):+d}°C, {w}")
        if prob is not None and prob >= 40:
            s += (f", вероятность осадков {prob}%")
        lines.append(s)
    try:
        rise, set_ = _hm(d["sunrise"][0]), _hm(d["sunset"][0])
        dh, dm = divmod(round(d["daylight_duration"][0] / 60), 60)
        if rise and set_:
            lines.append(f"Восход {rise}, закат {set_}, день длится {dh} ч {dm} мин")
    except (KeyError, IndexError, TypeError):
        pass
    idx, illum = snap.get("moon") or moon_phase()
    lines.append((f"Луна: {MOON_RU[idx]} (освещена на {round(illum * 100)}%)"))
    aq = ((snap.get("air") or {}).get("current") or {})
    if aq.get("european_aqi") is not None:
        lines.append((f"Воздух: {aqi_word(aq['european_aqi'])} (индекс {round(aq['european_aqi'])})"))
    if snap.get("kp") is not None:
        lines.append((f"Магнитное поле: {kp_word(snap['kp'])} (Kp до {snap['kp']:.0f})"))
    if snap.get("news"):
        lines.append(("Местные новости за сутки: ")
                     + "; ".join(n["title"] for n in snap["news"]))
    upd = datetime.fromtimestamp(snap.get("ts", time.time())).strftime("%H:%M")
    place = geo["name"] + (f", {geo['country']}" if geo.get("country") else "")
    head = f"{place} (обновлено в {upd}):"
    return head + "\n" + "\n".join("— " + x for x in lines)


def prompt_block(snap: dict) -> str:
    text = summary(snap)
    if not text:
        return ""
    return ("Что сейчас происходит вокруг пользователя (это из интернета, ты сама этого не видишь):\n" + text +
            "\nМожешь к месту упомянуть что-нибудь отсюда (красивый закат, метель завтра, полнолуние, интересная "
            "местная новость), но не пересказывай всё и не заводи об этом речь каждый раз.")


# ---------- фоновое обновление ----------

class World:
    def __init__(self, state_file: Path | None = None, getter=get_json, news_fn=news, clock=time.time):
        self.state_file = state_file
        self.getter, self.news_fn, self.clock = getter, news_fn, clock
        self.city = ""
        self.snap: dict = {}
        self.error = ""
        self._prompt_cache = ("", 0.0)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._load()

    def _load(self):
        if self.state_file and self.state_file.exists():
            try:
                st = json.loads(self.state_file.read_text(encoding="utf-8"))
                self.city, self.snap = st.get("city", ""), st.get("snap", {})
            except Exception:
                pass

    def _save(self):
        if self.state_file:
            try:
                storage.save_text(self.state_file,
                                  json.dumps({"city": self.city, "snap": self.snap}, ensure_ascii=False))
            except OSError:
                pass

    def configure(self, city: str) -> None:
        """Задаёт город («» — отключить). Координаты ищутся при первом обновлении."""
        city = (city or "").strip()
        with self._lock:
            if city.lower() != self.city.lower():
                self.city, self.snap, self.error = city, {}, ""
                self._prompt_cache = ("", 0.0)
                self._save()
        if city:
            self.start()
        else:
            self.stop()

    def refresh(self, force_news: bool = False) -> dict:
        """Одно обновление. Отдельные источники могут не ответить — остальное всё равно сохраняется."""
        if not self.city:
            return {}
        now = self.clock()
        snap = dict(self.snap)
        try:
            geo = snap.get("geo")
            if not geo or geo.get("query", "").lower() != self.city.lower():
                geo = geocode(self.city, self.getter)
                geo["query"] = self.city
                snap = {"geo": geo}
            snap["forecast"] = forecast(geo, self.getter)
            self.error = ""
        except WorldError as exc:
            self.error = str(exc)
            if not snap.get("geo"):
                return {}
        for key, fn in (("air", lambda: air(snap["geo"], self.getter)), ("kp", lambda: kp_max(self.getter))):
            try:
                snap[key] = fn()
            except (WorldError, ValueError, KeyError):
                pass
        snap["moon"] = moon_phase()
        if force_news or now - snap.get("news_ts", 0) >= NEWS_EVERY_H * 3600:
            items = self.news_fn(snap["geo"]["name"])
            if items or "news" not in snap:
                snap["news"], snap["news_ts"] = items, now
        snap["ts"] = now
        with self._lock:
            self.snap = snap
            self._save()
        return snap

    def prompt(self) -> str:
        """Блок для системного промпта. Меняется не чаще раза в PROMPT_EVERY_H часов — ради кэша Ollama."""
        if not self.city or not self.snap.get("geo"):
            return ""
        text, ts = self._prompt_cache
        now = self.clock()
        if text and now - ts < PROMPT_EVERY_H * 3600:
            return text
        text = prompt_block(self.snap)
        self._prompt_cache = (text, now)
        return text

    def report(self) -> str:
        if not self.city:
            return ("[город не указан. Задайте его в настройках или командой /город Москва]")
        if not self.snap.get("geo") or self.clock() - self.snap.get("ts", 0) > 2 * REFRESH_MIN * 60:
            self.refresh()
        text = summary(self.snap)
        if not text:
            return f"[не удалось получить данные для «{self.city}»: {self.error or 'нет ответа'}]"
        return text + (f"\n[часть данных не обновилась: {self.error}]" if self.error else "")

    def _loop(self):
        while not self._stop.is_set():
            try:
                if self.clock() - self.snap.get("ts", 0) >= REFRESH_MIN * 60 - 5:
                    self.refresh()
            except Exception as exc:  # фоновый поток не должен падать
                self.error = str(exc)
            self._stop.wait(60)

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="bina-world")
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
