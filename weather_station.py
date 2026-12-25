"""Домашняя метеостанция: Бина узнаёт погоду с собственных датчиков, а не из интернета.

Станция (ESP32-C3 с прошивкой из firmware/bina_meteo) отдаёт по Wi-Fi JSON по адресу http://<станция>/weather:
  {"t_out": 3.1, "h_out": 81, "t_in": 22.4, "h_in": 38, "p_hpa": 1001.3, "light": 12, ...}
Любое поле может отсутствовать или быть null — значит, такого датчика нет или он не ответил.

Этот модуль:
  * опрашивает станцию (без системного прокси: адрес в домашней сети);
  * раз в несколько минут пишет показания в журнал meteo.jsonl (для тренда давления и минимумов/максимумов);
  * по изменению давления за 3 часа даёт примерный прогноз (как стрелка обычного барометра);
  * собирает из этого текст для модели и короткую сводку для команды /метео.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HPA_TO_MMHG = 0.750062
POLL_SECONDS = 300          # как часто писать журнал
KEEP_DAYS = 30              # сколько дней журнала хранить
FRESH_SECONDS = 15 * 60     # если станция не ответила, можно взять запись журнала не старше этого
TIMEOUT = 2.5
FIELDS = ("t_out", "h_out", "t_in", "h_in", "p_hpa", "light")


class StationError(Exception):
    pass


# ---------- адрес и опрос ----------

def normalize_url(addr: str) -> str:
    """«192.168.1.50», «bina-meteo.local», «http://x/weather» → полный адрес страницы с данными."""
    addr = (addr or "").strip()
    if not addr:
        return ""
    if not re.match(r"^https?://", addr, re.I):
        addr = "http://" + addr
    parts = urllib.parse.urlsplit(addr)
    path = parts.path.rstrip("/") or "/weather"
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc, path, parts.query, ""))


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # VPN-прокси не должен ловить домашнюю сеть


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) < 1e5 else None  # NaN и мусор отбрасываем


def clean(raw: dict) -> dict:
    """Оставляет только известные поля с правдоподобными значениями."""
    if not isinstance(raw, dict):
        raise StationError("станция прислала не JSON-объект")
    out = {}
    limits = {"t_out": (-60, 60), "t_in": (-30, 60), "h_out": (0, 100), "h_in": (0, 100),
              "p_hpa": (850, 1100), "light": (0, 100)}
    for k in FIELDS:
        v = _num(raw.get(k))
        lo, hi = limits[k]
        if v is not None and lo <= v <= hi:
            out[k] = round(v, 1)
    return out


def fetch(url: str, timeout: float = TIMEOUT) -> dict:
    if not url:
        raise StationError("адрес станции не задан")
    try:
        with _opener.open(url, timeout=timeout) as r:
            data = json.loads(r.read(20000).decode("utf-8", "replace"))
    except (OSError, ValueError) as exc:
        raise StationError(str(exc)) from exc
    data = clean(data)
    if not data:
        raise StationError("станция ответила, но ни один датчик не прислал данных")
    return data


# ---------- журнал ----------

def append_log(path: Path, data: dict, ts: float | None = None) -> None:
    rec = {"ts": int(ts or time.time()), **{k: data[k] for k in FIELDS if k in data}}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_log(path: Path, since: float = 0) -> list:
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("ts", 0) >= since:
                    rows.append(rec)
    except OSError:
        pass
    return rows


def prune_log(path: Path, keep_days: int = KEEP_DAYS, now: float | None = None) -> None:
    now = now or time.time()
    rows = load_log(path, since=now - keep_days * 86400)
    if not Path(path).exists():
        return
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in rows:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.replace(path)


# ---------- прогноз и описание ----------

def pressure_change(rows: list, now: float, p_now: float | None = None, hours: float = 3.0):
    """Изменение давления (гПа) за последние hours часов; None, если журнал ещё короче 2,5 часа."""
    pts = [(r["ts"], r["p_hpa"]) for r in rows if r.get("p_hpa") is not None and r["ts"] <= now]
    if p_now is None:
        if not pts:
            return None
        p_now = pts[-1][1]
    target = now - hours * 3600
    old = [(abs(ts - target), p) for ts, p in pts if target - 1800 <= ts <= now - 2.5 * 3600]
    if not old:
        return None
    best = min(old)[1]  # запись, ближайшая к моменту «hours назад»
    return round(p_now - best, 1)


def forecast(delta) -> str:
    if delta is None:
        return ""
    table = [(-3.0, "давление быстро падает: скоро вероятна непогода — ветер, дождь или снег"),
             (-1.0, "давление падает: погода, скорее всего, ухудшится"),
             (1.0, "давление стабильное: больших перемен не ожидается"),
             (3.0, "давление растёт: погода улучшается"),
             (1e9, "давление быстро растёт: прояснение, но возможен ветер")]
    for limit, r in table:
        if delta < limit:
            return r
    return ""


def dew_point(t, h):
    """Точка росы по формуле Магнуса."""
    import math
    if t is None or not h:
        return None
    a, b = 17.62, 243.12
    g = a * t / (b + t) + math.log(h / 100.0)
    return round(b * g / (a - g), 1)


def light_word(v):
    if v is None:
        return None
    if v < 10:
        return "темно"
    if v < 40:
        return "сумрачно (сумерки или пасмурно)"
    return "светло"


def _deg(v) -> str:
    return f"{v:+.1f} °C".replace("+0.0", "0.0").replace("-0.0", "0.0")


def _whole(v) -> int:
    return int(round(v)) or 0  # без «-0»


def day_range(rows: list, now: float, key: str = "t_out"):
    vals = [r[key] for r in rows if r.get(key) is not None and r["ts"] >= now - 86400]
    return (min(vals), max(vals)) if len(vals) >= 3 else None


def describe(data: dict, rows: list, now: float, measured: float | None = None) -> str:
    """Показания станции текстом для модели."""
    when = time.strftime("%H:%M", time.localtime(measured or now))
    lines = []
    if "t_out" in data:
        lines.append(f"- на улице: {_deg(data['t_out'])}" +
                     (f", влажность {data['h_out']:.0f} %" if "h_out" in data else ""))
    if "t_in" in data:
        lines.append(f"- в комнате: {_deg(data['t_in'])}" +
                     (f", влажность {data['h_in']:.0f} %" if "h_in" in data else ""))
    rng = day_range(rows, now)
    if rng and "t_out" in data:
        lines.append((f"- на улице за последние сутки: от {_deg(rng[0])} до {_deg(rng[1])}"))
    p = data.get("p_hpa")
    delta = pressure_change(rows, now, p) if p is not None else None
    if p is not None:
        mm = round(p * HPA_TO_MMHG)
        trend = ""
        if delta is not None:
            trend = (f", за 3 часа: {delta:+.1f} гПа")
        lines.append((f"- давление: {mm} мм рт. ст. ({p:.0f} гПа){trend}"))
    dp = dew_point(data.get("t_out"), data.get("h_out"))
    if dp is not None and "t_out" in data and data["t_out"] - dp <= 2.5:
        lines.append("- воздух на улице почти насыщен влагой: возможны туман или роса")
    lw = light_word(data.get("light"))
    if lw:
        lines.append((f"- освещённость: {lw}"))
    fc = forecast(delta)
    head = f"Показания домашней метеостанции пользователя (его собственные датчики, не интернет), измерено в {when}:"
    tail = (f"\nПримерный прогноз по барометру: {fc}." if fc else
            "\nИстории давления для прогноза пока мало (нужно около трёх часов работы станции).")
    return head + "\n" + "\n".join(lines) + tail


def prompt(question: str, context: str) -> str:
    return (f"{context}\n\nВопрос пользователя: {question}\n\n"
            "Ответь по этим показаниям в двух-трёх предложениях своими словами; температуру округляй до целых "
            "градусов. Не выдумывай того, чего в показаниях нет (ветер, осадки прямо сейчас, погоду в других "
            "городах). Если спрашивают про другое место или на несколько дней вперёд, скажи, что станция меряет "
            "только у дома, а барометр даёт лишь примерный прогноз на ближайшие часы.")


def summary(data: dict, rows: list, now: float) -> str:
    """Короткая сводка для команды /метео — без модели, чтобы ответ был мгновенным."""
    parts = []
    if "t_out" in data:
        parts.append(f"На улице {_whole(data['t_out'])} °C" +
                     (f", влажность {data['h_out']:.0f} %" if "h_out" in data else ""))
    if "t_in" in data:
        parts.append(f"в комнате {_whole(data['t_in'])} °C")
    if "p_hpa" in data:
        parts.append(f"давление {round(data['p_hpa'] * HPA_TO_MMHG)} мм рт. ст.")
    text = ", ".join(parts)
    text = text[:1].upper() + text[1:] if text else ""
    if text and not text.endswith("."):
        text += "."
    fc = forecast(pressure_change(rows, now, data.get("p_hpa"))) if "p_hpa" in data else ""
    if fc:
        text += " " + fc[:1].upper() + fc[1:] + "."
    return text


# ---------- какие вопросы про погоду у дома ----------

WEATHER_ASK = re.compile(
    r"(погод|температур|градус\w* (на улице|за окном|снаружи|дома|в комнате)|холодно|тепло ли|жарко|"
    r"на улице|за окном|снаружи|давлени\w*(?! (в шинах|крови))|влажност|барометр|"
    r"будет ли дождь|пойд[её]т ли (дождь|снег)|нужен ли зонт|брать ли зонт|что надеть|как одеться|"
    r"метеостанц|weather|temperature|outside|humidity|barometer|umbrella)", re.I)
HOME_WORDS = r"(доме|дому|квартире|комнате|городе у нас|нашем городе|наших краях|районе|округе|окрестностях)"
# «погода в Москве», «в Питере завтра», «in London» — это не у дома: пусть работает обычный путь (поиск)
TIME_WORDS = r"(неделе|выходные|ближайшее|ближайшие|целом|среднем|итоге|начале|конце|понедельник|среду|пятницу|субботу|воскресенье)"
ELSEWHERE = re.compile(r"(\b(?:в|во|на|под)\s+(?!" + HOME_WORDS + r"\b)[А-ЯЁ][а-яё-]+"
                       r"|\b(?:в|во)\s+(?!" + HOME_WORDS + r"\b)(?!" + TIME_WORDS + r"\b)[а-яё]{3,}е\b"
                       r"|\b(?:in|at) (?!home\b)[A-Z][a-z]+)")
NOT_WEATHER = re.compile(r"(давлени\w* (в шинах|крови|артериальн)|артериальн|температур\w* (процессор|видеокарт|"
                         r"тела|у ребёнка|у ребенка|двигател|пайк|жал)|cpu|gpu)", re.I)


def is_local_weather(text: str) -> bool:
    """Вопрос про погоду или микроклимат у дома (а не про другой город или температуру процессора)."""
    if not WEATHER_ASK.search(text) or NOT_WEATHER.search(text):
        return False
    t = re.sub(r"\b(на|в|во) (улице|окне|комнате|доме|квартире)\b", "", text, flags=re.I)  # «на улице» — это у дома
    return not ELSEWHERE.search(t)


# ---------- фоновое ведение журнала ----------

class Station:
    """Держит адрес, последние показания и фоновый журнал. Один экземпляр на программу."""

    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.url = ""
        self.last: dict = {}
        self.last_ts = 0.0
        self.error = ""
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def configure(self, addr: str) -> None:
        self.url = normalize_url(addr)
        self.last, self.last_ts, self.error = {}, 0.0, ""
        if self.url:
            self.start()

    def read(self, now: float | None = None):
        """Свежие показания: (данные, время измерения). Если станция молчит — недавняя запись журнала или None."""
        now = now or time.time()
        if not self.url:
            return None, 0
        try:
            data = fetch(self.url)
            with self._lock:
                self.last, self.last_ts, self.error = data, now, ""
            return data, now
        except StationError as exc:
            self.error = str(exc)
        if self.last and now - self.last_ts <= FRESH_SECONDS:
            return self.last, self.last_ts
        rows = load_log(self.log_path, since=now - FRESH_SECONDS)
        if rows:
            rec = rows[-1]
            return {k: rec[k] for k in FIELDS if rec.get(k) is not None}, rec["ts"]
        return None, 0

    def history(self, now: float | None = None) -> list:
        now = now or time.time()
        return load_log(self.log_path, since=now - 2 * 86400)

    def poll_once(self, now: float | None = None) -> bool:
        now = now or time.time()
        try:
            data = fetch(self.url)
        except StationError as exc:
            self.error = str(exc)
            return False
        with self._lock:
            self.last, self.last_ts, self.error = data, now, ""
        try:
            append_log(self.log_path, data, now)
        except OSError:
            pass
        return True

    def _loop(self) -> None:
        try:
            prune_log(self.log_path)
        except OSError:
            pass
        while not self._stop.is_set():
            if self.url:
                self.poll_once()
            self._stop.wait(POLL_SECONDS)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="meteo", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
