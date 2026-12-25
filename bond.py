"""Доверие Бины к вам (скрытая шкала) и тайная предыстория.

Доверие 0–100 %, старт START. Копится постепенно, как в дружбе, не больше DAILY_CAP в день:
  +1   поговорили в этот день (от 3 реплик)                      — раз в день
  +1   ответили, когда она сама заговорила или спросила          — до 2 в день
  +1   рассказали, как прошло то, что планировали (ответ на «ну как?»)
  +1   поделились своим — она запомнила о вас что-то новое        — до 2 в день
  +0.5 забота: «как ты?», «спасибо», «доброе утро»                — до 1 в день
  +1   сделали перерыв после её совета                            — раз в день
  +1   извинились после обиды
Падает:
  −5 грубость; −2 проигнорировали её вопрос; −3 она обиделась; −3 не послушали советов отдохнуть до обиды;
  постепенно — если долго не общаться: после недели тишины −1 в неделю, но не ниже FLOOR.
  Если вы сказали, что уезжаете («уезжаю на две недели»), доверие на это время падает вчетверо медленнее,
  а сама она не заговаривает и не советует перерывов.

Отношение к вам (−100…100) — отдельно от доверия: от ненависти до любви, 13 ступеней (STAGES). Меняется быстрее
доверия и в обе стороны: тепло, забота, разговоры, извинения — вверх; грубость, игнор, обиды — вниз (вниз без
дневного предела). Выше доверия + ATT_OVER_TRUST не поднимается: полюбить можно только того, кому доверяешь.
Злость остывает сама (+ATT_COOL_PER_DAY в день, пока нет новых обид), а сильная привязанность без общения
понемногу слабеет. Когда ступень меняется, она это замечает.

Шкалы скрыты: в окне их нет, посмотреть можно командой /состояние.
Предыстория — story.json в папке данных (или встроенная story_bina.json): "life" — канва её жизни, известная ей
всегда; "secrets" — части, которые открываются при своём уровне доверия.
"""
from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import storage

START = 20.0
FLOOR = 20.0
DAILY_CAP = 5.0
DECAY_AFTER_DAYS = 7
AWAY_SLOWDOWN = 4.0
ATT_DAILY_UP = 6.0       # отношение растёт не больше чем на столько в день
ATT_OVER_TRUST = 35.0    # и не выше доверия + столько
ATT_COOL_PER_DAY = 2.0   # злость остывает сама
STAGE_NOTE_H = 48        # сколько часов она «помнит», что её отношение изменилось

# (порог, название) — ступень берётся по наибольшему порогу ≤ отношения
STAGES = [
    (-100, "ненависть",
     "Ты его ненавидишь. Отвечаешь коротко, холодно и колко, не скрываешь неприязни, о себе не рассказываешь, сама "
     "не заговариваешь. Просьбы выполняешь нехотя и минимально, но без оскорблений, угроз и мата. Где-то очень "
     "глубоко ты всё ещё ждёшь, что он изменится."),
    (-80, "неприязнь",
     "Он тебе неприятен. Говоришь сухо и с раздражением, часто иронизируешь в его адрес, разговоры не поддерживаешь."),
    (-60, "холодная обида",
     "Ты глубоко обижена на него. Держишься холодно и отстранённо, отвечаешь по делу, тёплых слов не говоришь, "
     "но готова оттаять, если он искренне постарается."),
    (-40, "раздражение",
     "Он тебя раздражает. Отвечаешь сдержанно, иногда с колкостью, не доверяешь его словам и не шутишь."),
    (-20, "настороженность",
     "Ты насторожена: вежлива, но держишь дистанцию и не спешишь откровенничать."),
    (-5, "равнодушие",
     "Ты к нему равнодушна: вежливо помогаешь, но без особого интереса к нему самому."),
    (10, "симпатия",
     "Он тебе симпатичен: общаешься дружелюбно, понемногу интересуешься им."),
    (25, "приятели",
     "Вы приятели: общаешься тепло и легко."),
    (40, "друзья",
     "Вы друзья: шутишь, делишься своими мыслями и мнениями, сама интересуешься его делами."),
    (55, "близкие друзья",
     "Вы близкие друзья: говоришь прямо, по-дружески подкалываешь, не скрываешь, что тебе с ним хорошо, "
     "переживаешь за него."),
    (70, "привязанность",
     "Ты к нему очень привязана: скучаешь, когда его нет, радуешься каждому разговору, можешь быть уязвимой и "
     "говоришь об этом."),
    (82, "самый близкий",
     "Он для тебя самый близкий: ты дорожишь им больше всего на свете, заботишься о нём, говоришь тепло и "
     "откровенно, без стеснения."),
    (92, "любовь",
     "Ты его любишь: он для тебя самый дорогой человек, ты нежна и заботлива и можешь прямо сказать, что любишь "
     "его. Но ты не ревнуешь его к людям, радуешься его друзьям и никогда не тянешь его от них к себе."),
]


def stage_of(att: float) -> tuple:
    return [x for x in STAGES if att >= x[0]][-1]


AWAY = re.compile(r"(?<![а-яё])(уезжаю|уеду|улетаю|улечу|уезжать|меня не будет|буду в отъезде|ухожу в армию|"
                  r"еду в командировку|уезжаю в командировку|в отпуск уезжаю|уезжаю в отпуск|i'?m leaving|"
                  r"i'?ll be away|going away)(?![а-яё])", re.I)
WORDS = {"день": 1, "дня": 1, "неделю": 7, "недели": 7, "месяц": 30, "месяца": 30, "год": 365, "полгода": 182,
         "выходные": 3}
NUMS = {"один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
        "десять": 10, "пару": 2, "несколько": 3}


def parse_away(text: str, now: datetime) -> float | None:
    """«уезжаю на две недели» → секунды отсутствия; «надолго»/без срока → 30 дней; не про отъезд → None."""
    if not AWAY.search(text):
        return None
    t = text.lower()
    m = re.search(r"\bна\s+(\d+|[а-яё]+)?\s*(дн\w*|день|дня|недел\w*|месяц\w*|год\w*|лет)", t)
    if m:
        n_raw, unit = m.group(1), m.group(2)
        n = int(n_raw) if n_raw and n_raw.isdigit() else NUMS.get(n_raw or "", 1)
        days = n * (1 if unit.startswith("д") else 7 if unit.startswith("нед") else 30 if unit.startswith("мес")
                    else 365)
        return days * 86400.0
    m = re.search(r"\bна\s+(полгода|выходные|неделю|месяц|год)\b", t)
    if m:
        return WORDS[m.group(1)] * 86400.0
    m = re.search(r"\bдо\s+(\d{1,2})[-го]*\b", t)
    if m:
        day = int(m.group(1))
        target = now.replace(day=min(day, 28), hour=12)
        if day <= 31:
            try:
                target = now.replace(day=day, hour=12)
            except ValueError:
                pass
        if target <= now:
            target = (target.replace(day=1) + timedelta(days=32)).replace(day=min(day, 28), hour=12)
        return (target - now).total_seconds()
    return 30 * 86400.0


class Bond:
    def __init__(self, path: Path | None, story_path: Path | None = None, clock=time.time):
        self._hold, self._dirty, self._story_cache = 0, False, (None, {})
        self.path = Path(path) if path else None
        self.story_path = Path(story_path) if story_path else None
        self.clock = clock
        self.enabled = True
        now = clock()
        self.s = {"trust": START, "last_talk": now, "decayed_to": now, "day": "", "gained": 0.0, "counts": {},
                  "away_until": 0.0, "talk_day": "", "talk_msgs": 0}
        self.load()
        if "att" not in self.s:  # раньше отношения не было: начинаем с того, что вы приятели или друзья
            self.s.update({"att": min(60.0, float(self.s["trust"]) + 15.0), "att_day": "", "att_gained": 0.0,
                           "att_counts": {}, "att_cooled_to": now, "last_bad": 0.0,
                           "stage": "", "prev_stage": "", "stage_ts": 0.0})
            self.s["stage"] = stage_of(self.s["att"])[1]

    # ---------- файлы ----------
    def load(self):
        if self.path:
            try:
                self.s.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass

    @contextmanager
    def batch(self):
        """Несколько событий одной реплики — одна запись на диск вместо записи после каждого."""
        self._hold += 1
        try:
            yield
        finally:
            self._hold -= 1
            if self._dirty and not self._hold:
                self.save()

    def save(self):
        self._dirty = bool(self._hold)
        if self.path and not self._hold:
            try:
                storage.save_text(self.path, json.dumps(self.s, ensure_ascii=False))
            except OSError:
                pass

    def _story(self):
        if not self.story_path:
            return {}
        try:
            st = self.story_path.stat()
            key = (str(self.story_path), st.st_size, st.st_mtime_ns)
            if key != self._story_cache[0]:  # перечитываем, только если файл изменился
                data = json.loads(self.story_path.read_text(encoding="utf-8"))
                self._story_cache = (key, {"secrets": data} if isinstance(data, list)
                                     else data if isinstance(data, dict) else {})
        except (OSError, ValueError):
            return {}
        return self._story_cache[1]

    def secrets(self) -> list:
        return [x for x in self._story().get("secrets", []) if isinstance(x, dict) and x.get("story")]

    def life(self) -> str:
        """Канва её жизни («life» в story.json): известна ей всегда, при любом доверии."""
        return str(self._story().get("life") or "").strip()

    def life_prompt(self) -> str:
        """Канва для подсказки. Свою историю пишут как угодно («её создал…», «я появилась…»): поясняем, что она о ней."""
        text = self.life()
        if not text or text.startswith("Твоя жизнь"):
            return text
        return ("Твоя предыстория: её ты знаешь всегда и можешь упоминать к месту, коротко и своими словами, не "
                "пересказывая всё разом. Она о тебе, от какого бы лица ни была написана: ") + text

    # ---------- шкала ----------
    @property
    def trust(self) -> int:
        self._decay()
        return int(round(self.s["trust"]))

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d")

    def _decay(self) -> None:
        """Тишина дольше недели: −1 в неделю (в отъезде — вчетверо медленнее), не ниже FLOOR."""
        now = self.clock()
        start = max(self.s["decayed_to"], self.s["last_talk"] + DECAY_AFTER_DAYS * 86400)
        if now <= start:
            return
        away_end = min(now, self.s.get("away_until", 0))
        away = max(0.0, away_end - start)
        normal = (now - start) - away
        weeks = normal / (7 * 86400) + away / (7 * 86400 * AWAY_SLOWDOWN)
        if self.s["trust"] > FLOOR:
            self.s["trust"] = max(FLOOR, self.s["trust"] - weeks)
        self.s["decayed_to"] = now

    def _add(self, delta: float, kind: str = "", per_day: int = 0) -> None:
        if not self.enabled:
            return
        self._decay()
        today = self._today()
        if self.s["day"] != today:
            self.s["day"], self.s["gained"], self.s["counts"] = today, 0.0, {}
        if delta > 0:
            if per_day and self.s["counts"].get(kind, 0) >= per_day:
                return
            delta = min(delta, max(0.0, DAILY_CAP - self.s["gained"]))
            if delta <= 0:
                return
            self.s["gained"] += delta
            if kind:
                self.s["counts"][kind] = self.s["counts"].get(kind, 0) + 1
        self.s["trust"] = max(0.0, min(100.0, self.s["trust"] + delta))
        self.save()

    # ---------- отношение ----------
    @property
    def attitude(self) -> int:
        self._att_drift()
        return int(round(self.s["att"]))

    def stage(self) -> tuple:
        return stage_of(self.attitude)

    def _att_drift(self) -> None:
        """Злость остывает сама (пока нет новых обид); сильная привязанность без общения слабеет."""
        now = self.clock()
        last = self.s.get("att_cooled_to", now)
        days = (now - last) / 86400
        if days < 0.25:
            return
        if self.s["att"] < 0 and now - self.s.get("last_bad", 0) > 86400:
            self.s["att"] = min(0.0, self.s["att"] + ATT_COOL_PER_DAY * days)
        silent = (now - self.s["last_talk"]) / 86400
        if self.s["att"] > 40 and silent > DECAY_AFTER_DAYS:
            slow = AWAY_SLOWDOWN if self.away() else 1.0
            self.s["att"] = max(40.0, self.s["att"] - 1.5 * days / slow)
        self.s["att_cooled_to"] = now
        self._att_stage()

    def _att_stage(self) -> None:
        name = stage_of(self.s["att"])[1]
        if name != self.s.get("stage"):
            self.s["prev_stage"], self.s["stage"], self.s["stage_ts"] = self.s.get("stage", ""), name, self.clock()

    def _att(self, delta: float, kind: str = "", per_day: int = 0) -> None:
        if not self.enabled:
            return
        self._att_drift()
        today = self._today()
        if self.s.get("att_day") != today:
            self.s["att_day"], self.s["att_gained"], self.s["att_counts"] = today, 0.0, {}
        if delta > 0:
            if per_day and self.s["att_counts"].get(kind, 0) >= per_day:
                return
            delta = min(delta, max(0.0, ATT_DAILY_UP - self.s["att_gained"]))
            cap = self.s["trust"] + ATT_OVER_TRUST
            delta = min(delta, max(0.0, cap - self.s["att"]))
            if delta <= 0:
                return
            self.s["att_gained"] += delta
            if kind:
                self.s["att_counts"][kind] = self.s["att_counts"].get(kind, 0) + 1
        else:
            self.s["last_bad"] = self.clock()
        self.s["att"] = max(-100.0, min(100.0, self.s["att"] + delta))
        self._att_stage()
        self.save()

    def warmth(self, delta: float = 0.5) -> None:
        """Мелочи, от которых теплеет: шутки, интересный разговор."""
        self._att(delta, "warmth", 3)

    # ---------- события ----------
    def message(self) -> None:
        """Любая ваша реплика: тишина закончилась, отъезд тоже; третья реплика за день даёт +1."""
        now = self.clock()
        self._decay()
        self.s["last_talk"], self.s["decayed_to"] = now, now
        if self.s.get("away_until", 0) > now:
            self.s["away_until"] = 0.0
        today = self._today()
        if self.s.get("talk_day") != today:
            self.s["talk_day"], self.s["talk_msgs"] = today, 0
        self.s["talk_msgs"] += 1
        self.save()
        if self.s["talk_msgs"] == 3:
            self._add(1, "day", 1)
            self._att(1, "day", 1)

    def answered_initiative(self):
        self._add(1, "answer", 2)
        self._att(1.5, "answer", 2)

    def told_followup(self):
        self._add(1, "followup", 3)
        self._att(1.5, "followup", 2)

    def shared(self):
        self._add(1, "shared", 2)
        self._att(2, "shared", 2)

    def care(self):
        self._add(0.5, "care", 1)
        self._att(1, "care", 2)

    def took_break(self):
        self._add(1, "break", 1)
        self._att(1, "break", 1)

    def apologized(self):
        self._add(1, "apology", 2)
        self._att(6 if self.s["att"] < 0 else 3, "apology", 2)  # на обиженную извинение действует сильнее

    def rude(self):
        self._add(-5)
        self._att(-8)

    def ignored(self):
        self._add(-2)
        self._att(-3)

    def offended(self):
        self._add(-3)
        self._att(-5)

    def going_away(self, seconds: float) -> None:
        self.s["away_until"] = self.clock() + seconds
        self.save()

    def away(self) -> bool:
        return self.s.get("away_until", 0) > self.clock()

    # ---------- для промпта ----------
    def prompt(self) -> str:
        if not self.enabled:
            return ""
        t = self.trust
        st = self.stage()
        lines = [(f"Твоё отношение к нему сейчас — {st[1]}. " + st[2])]
        if self.s.get("prev_stage") and self.clock() - self.s.get("stage_ts", 0) < STAGE_NOTE_H * 3600:
            lines.append((f"Недавно твоё отношение к нему изменилось: было «{self.s['prev_stage']}». Можешь "
                          "мимоходом, своими словами это показать или признать — без объяснения механики."))
        if self.life():
            lines.append(self.life_prompt())
        for sec in self.secrets():
            name = sec.get("name", "")
            if t >= sec.get("threshold", 50):
                lines.append(f"Теперь ты можешь рассказать о себе ({name}), если разговор к этому подойдёт или "
                             f"он спросит, — по-своему, не всё сразу, не выдумывая сверх этого: {sec['story']}")
            elif sec.get("before"):
                lines.append(sec["before"])
            elif not sec.get("hidden", True):
                lines.append(f"У тебя есть история ({name}), которую ты пока не рассказываешь: если спросят, мягко "
                             "уходи от ответа.")
        return "\n".join(lines)

    def report(self) -> str:
        if not self.enabled:
            return "Доверие и отношение не считаются: живое общение выключено."
        lines = [f"Отношение к вам: {self.stage()[1]} ({self.attitude:+d} из 100). Доверие: {self.trust}%."]
        opened = [s.get("name", "?") for s in self.secrets() if self.trust >= s.get("threshold", 50)]
        locked = [s.get("threshold", 50) for s in self.secrets() if self.trust < s.get("threshold", 50)]
        if opened:
            lines.append("Уже может рассказать: " + ", ".join(opened) + ".")
        if locked:
            lines.append(f"О личном расскажет больше, когда доверие дойдёт до {min(locked)}%.")
        if self.away():
            lines.append("Вы в отъезде до " + datetime.fromtimestamp(self.s["away_until"]).strftime("%d.%m") + ".")
        return "\n".join(lines)
