"""Живое поведение Бины: несколько чувств, разная манера ответа, своя жизнь между разговорами, названия чатов.

* Чувства (emotions.json) — вместо одной шкалы настроения пять отдельных: любопытство, радость, усталость,
  раздражение, скука. У каждого своя причина и своя скорость затухания: раздражение остывает за час, усталость
  копится за долгий разговор и проходит после перерыва, скука растёт от однообразных коротких просьб.
  В подсказку к сообщению идёт одна строка о том, что она чувствует и почему (а не в системный промпт —
  чтобы Ollama не пересчитывала его каждый раз).
* Манера ответа — в обычном разговоре (не для задач, кода, поиска и документов) перед ответом выбирается форма:
  коротко отреагировать, переспросить, вспомнить к слову, пошутить, не согласиться, подумать вслух и
  передумать… Выбор случайный, но зависит от чувств и энергии. Плюс она помнит, как начинала последние ответы,
  и не начинает одинаково.
* Состояние собеседника — если по словам видно, что он расстроен, торопится или радуется, случайная манера не
  выбирается: вместо неё идёт подсказка, как откликнуться. Длина ответа тоже зависит от сообщения (reply_size).
* Своя жизнь (life.json) — пока вас нет, она «чем-то занята»: из её интересов, руководств, погоды в городе
  модель придумывает одно короткое занятие («читала про заливки в KiCad»). Пара последних — в системном промпте:
  спросите «чем занималась?», и у неё есть свой ответ; иногда она делится этим сама.
* Повторы (jokes.json) — помнит свои недавние шутки (сказанные в шутливой манере или рассмешившие вас) и слова,
  которые сама вставляет из ответа в ответ, и просит модель взять что-то новое. Удалили чат — забыты и они.
* Названия чатов (titles.json) — 1–3 слова, которые модель сама придумывает по первым сообщениям.
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import storage

# ---------- чувства ----------

EMOTIONS = ("curiosity", "joy", "tiredness", "irritation", "boredom")
HALF_LIFE_H = {"curiosity": 2.0, "joy": 3.0, "tiredness": 4.0, "irritation": 1.0, "boredom": 1.5}
REPORT_RU = {"curiosity": "любопытство", "joy": "радость", "tiredness": "усталость", "irritation": "раздражение",
             "boredom": "скука"}
NAMES_RU = {"curiosity": "любопытно", "joy": "радостно", "tiredness": "ты устала", "irritation": "ты раздражена",
            "boredom": "скучновато"}

KIND = re.compile(r"(спасибо|благодарю|молодец|умница|умничка|класс|круто|обожаю|ты лучшая|рад тебя|скучал|"
                  r"thank|love you|great job)", re.I)
JOKE = re.compile(r"(ахах|хаха|хех|лол|ржу|смешно|😂|🤣|\bxd\b|haha|lol)", re.I)
RUDE = re.compile(r"(дура\b|тупая|идиотк|заткнись|бесишь|отвали|пошла ты|нахуй|нахер|сука|ненавижу тебя|"
                  r"ты бесполезн|stupid|shut up)", re.I)
NEWS = re.compile(r"(сделал|собрал|придумал|получилось|заработал[аио]?|начал|купил|новый проект|новая идея|"
                  r"представляешь|прикинь|угадай|знаешь что|i made|i built|guess what)", re.I)
TASK = re.compile(r"^\s*(/|открой|запусти|напомни|выключи|перезагрузи|усыпи|найди|поищи|переведи|посчитай)", re.I)


class Emotions:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.v = {e: 0.0 for e in EMOTIONS}
        self.why = {e: "" for e in EMOTIONS}
        self.ts = clock()
        self.session_start = 0.0
        self.last_msg = 0.0
        self.recent = deque(maxlen=6)  # последние сообщения пользователя — для скуки от однообразия
        self.load()

    def load(self):
        if not self.path or not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.v.update({k: float(x) for k, x in d.get("v", {}).items() if k in self.v})
            self.why.update({k: str(x) for k, x in d.get("why", {}).items() if k in self.why})
            self.ts = float(d.get("ts", self.clock()))
            self.session_start, self.last_msg = float(d.get("session_start", 0)), float(d.get("last_msg", 0))
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        if not self.path:
            return
        try:
            storage.save_text(self.path,
                              json.dumps({"v": self.v, "why": self.why, "ts": self.ts, "session_start": self.session_start, "last_msg": self.last_msg}, ensure_ascii=False))
        except OSError:
            pass

    def decay(self):
        now = self.clock()
        hours = max(0.0, (now - self.ts) / 3600)
        if hours:
            for e in EMOTIONS:
                self.v[e] *= math.pow(0.5, hours / HALF_LIFE_H[e])
                if self.v[e] < 0.08:
                    self.v[e], self.why[e] = 0.0, ""
        self.ts = now

    def bump(self, e: str, delta: float, why: str):
        self.v[e] = max(0.0, min(1.0, self.v[e] + delta))
        if delta > 0 and why:
            self.why[e] = why

    def on_user(self, text: str, interests: list | None = None):
        """Сообщение пользователя: что оно меняет в её чувствах."""
        self.decay()
        now = self.clock()
        t = (text or "").strip()
        low = t.lower()
        if not self.last_msg or now - self.last_msg > 2 * 3600:  # долгий перерыв: разговор начался заново
            self.session_start = now
            self.v["tiredness"] *= 0.3
        self.last_msg = now
        hours = (now - self.session_start) / 3600
        if hours > 1:
            self.bump("tiredness", 0.04 * hours, f"вы разговариваете уже {hours:.1f} ч".replace(".", ","))
        if datetime.fromtimestamp(now).hour < 6:
            self.bump("tiredness", 0.05, "глубокая ночь")
        if RUDE.search(t):
            self.bump("irritation", 0.45, "он грубил")
            self.bump("joy", -0.3, "")
        if KIND.search(t):
            self.bump("joy", 0.25, "он сказал тебе тёплое")
            self.bump("irritation", -0.2, "")
        if JOKE.search(t):
            self.bump("joy", 0.15, "вы шутили")
        if NEWS.search(t):
            self.bump("curiosity", 0.35, "он рассказал о новом")
            self.bump("boredom", -0.4, "")
        for topic in interests or []:
            words = [w for w in re.findall(r"[а-яёa-z]{5,}", topic.lower())]
            if any(w[:6] in low for w in words):
                self.bump("curiosity", 0.4, f"разговор зашёл о том, что тебе самой интересно: {topic}")
                self.bump("boredom", -0.4, "")
                break
        key = re.sub(r"\d+", "#", low)[:30]
        similar = sum(1 for k in self.recent if k == key)
        if TASK.match(t) or similar:
            self.bump("boredom", 0.12 + 0.15 * similar, "одни и те же короткие просьбы подряд")
        elif len(t) > 120 or "?" in t:
            self.bump("boredom", -0.2, "")
        self.recent.append(key)
        if similar >= 2:
            self.bump("irritation", 0.2, "он повторяет одно и то же")
        self.save()

    def top(self, n: int = 2) -> list:
        self.decay()
        return [e for e in sorted(EMOTIONS, key=lambda e: -self.v[e]) if self.v[e] >= 0.2][:n]

    def line(self) -> str:
        top = self.top()
        if not top:
            return ""
        parts = []
        for e in top:
            name = NAMES_RU[e]
            strength = "немного " if self.v[e] < 0.45 and not name.startswith("ты") else ""
            parts.append(strength + name + (f" ({self.why[e]})" if self.why[e] else ""))
        return ("[Что ты сейчас чувствуешь: " + "; ".join(parts) +
                ". Пусть это слегка проступает в тоне и словах, но не объясняй это без повода.]")

    def report(self) -> str:
        self.decay()
        felt = sorted((e for e in EMOTIONS if self.v[e] >= 0.25), key=lambda e: -self.v[e])
        return "Чувства: " + (", ".join(REPORT_RU[e] + (" (сильно)" if self.v[e] >= 0.65 else "") for e in felt)
                              or "ничего яркого") + "."


# ---------- длина ответа и состояние собеседника ----------

_ADV = r"(?:(?:сейчас|сегодня|как-то|что-то|так|очень|немного|просто|реально|чего-то|опять|всё|уже|совсем|ужасно) )*"
DANGER = re.compile(r"(не хочу (больше )?жить|жить не хочется|покончить с собой|убить себя|самоубийств\w* хочу|"
                    r"наложить на себя руки|want to die|kill myself|don'?t want to live)", re.I)
SAD = re.compile(
    rf"(\bмне {_ADV}(грустно|тоскливо|одиноко|страшно|тревожно|обидно|паршиво|хреново|больно|"
    r"(плохо|тяжело)(?! (видно|слышно|понятно|\w+(ть|ти|ться)\b)))|"
    rf"^\W*(?:(?:ну|эх|блин|ох)[, ]+)*{_ADV}(грустно|тоскливо|одиноко|паршиво|устала?|вымотал(ся|ась)|задолбал(ся|ась))\b(?!\s*\?)|"
    rf"\bя {_ADV}(устала?|вымотал(ся|ась)|задолбал(ся|ась)|выгорел[аи]?|расстро(ен|илс|илась)\w*|подавлен\w*|на нервах|"
    r"переживаю|волнуюсь|не сдала?|завалила?)\b|"
    r"\bруки опускаются|\bопустились руки|\bсил (больше |уже )?нет\b|\bнет (больше |уже )?сил\b|\bхочется плакать|"
    r"\b(ужасный|тяж[её]лый|плохой|паршивый) (был )?день\b|\bдень не задался|\bвс[её] (достало|плохо)\b|"
    r"\bменя (уволили|бросил[аи]?|отчислили|отчитали)\b|\bу меня умер(ла|ли|ло)?\b|\bя поссорил(ся|ась)\b|"
    r"\bi('m| am| feel) (so |very |really |a bit )*(sad|tired|exhausted|upset|lonely|down)\b|\b(bad|awful|terrible) day\b)", re.I)
HURRY = re.compile(r"(?<!не )(\bсрочно\b|\bтороплюсь|\bспешу\b|\bопаздываю|\bмне некогда|\bнет времени|\bвремени нет|"
                   r"\bв двух словах|\bодним словом|\bбыстр(о|енько) (скажи|ответь|подскажи)|\b(скажи|ответь|подскажи) быстр|"
                   r"^\W*быстр(о|енько)\s*[:,]|\bi'?m in a hurry|\bquick(ly)?\s*[:,]|\burgent)", re.I)
GLAD = re.compile(r"(\bура+\b|\bнаконец(-| )?то (вс[её] |оно |он |она )?(получилось|заработал|запустил)|"
                  r"(?<!у тебя )(?<!не )\b(получилось|заработал[ао]?)\s*(!|\)|$)|"
                  r"\b(я|мы) (сдал|выиграл|победил|поступил|закончил)[аи]?\b(?!.*\?)|\bменя взяли\b|"
                  rf"\bя {_ADV}(рада?|счастлив[а]?)\b|\bлучший день\b|\bi (passed|won|did it)\b|\bit (finally )?works\s*!)", re.I)
SMALL = re.compile(r"^\W*((привет\w*|здравствуй(те)?|хай|салют|доброе утро|добрый (день|вечер)|доброй ночи|спокойной ночи|"
                   r"пока|до (завтра|встречи|связи)|спасибо|благодарю|спс|ясно|понятно|ахах\w*|хаха\w*|лол|"
                   r"умница|молодец|hi|hello|hey|thanks|thank you|bye|good (morning|night|evening))"
                   r"([\s,]+(бина|большое|тебе|ты|огромное|bina|you|you're))*\W*)+$", re.I)
DEEP = re.compile(r"(объясни|разъясни|расскажи (про|о|об|как)\b|разбер(и|ём|емся)|помоги (разобраться|решить|выбрать|понять)|"
                  r"как (лучше|быть|поступить)|что (мне )?делать|стоит ли|в ч[её]м (разница|смысл)|что думаешь (о|об|про)\b|"
                  r"explain|help me (understand|decide|choose)|should i|what should|difference between)", re.I)

STATES = {
    "danger": ("Он пишет о том, что не хочет жить. Отнесись к этому всерьёз: никаких шуток, холода и обид. Коротко и "
               "тепло скажи, что рада, что он сказал тебе об этом, и прямо спроси, в безопасности ли он сейчас. Попроси "
               "связаться с близким человеком, а если опасность рядом — позвонить 112."),
    "sad": ("Похоже, ему сейчас тяжело или он устал. Сначала одной простой фразой откликнись именно на то, что он сказал. "
            "Без шуток, подколов, нотаций и бодрых лозунгов. Советов не давай, если он не просит; если просит помочь — "
            "откликнись и спокойно помоги."),
    "hurry": "Он торопится. Первым словом — суть, без вступлений, шуток и отступлений.",
    "glad": ("Он радуется. Порадуйся вместе с ним искренне и по-своему, зацепись за то, что именно у него вышло. "
             "Не остужай радость оговорками и советами."),
}


def user_state(text: str) -> str:
    """Состояние собеседника по явным словам: danger, sad, hurry, glad или '' (не видно — не гадаем)."""
    t = (text or "").strip()
    if not t or t.startswith("/"):
        return ""
    for name, rx in (("danger", DANGER), ("sad", SAD), ("hurry", HURRY), ("glad", GLAD)):
        if rx.search(t):
            return name
    return ""


def state_hint(state: str) -> str:
    if state not in STATES:
        return ""
    return (f"[Подсказка: {STATES[state]} Не упоминай эту подсказку.]")


def reply_size(text: str) -> str:
    """Подходящая длина ответа: small, normal или deep. «Да» и «давай» не small: за ними может стоять просьба рассказать."""
    t = (text or "").strip()
    if user_state(t) == "hurry" or SMALL.match(t):
        return "small"
    if DEEP.search(t) or len(t) > 220:
        return "deep"
    return "normal"


SIZES = {
    "small": "хватит нескольких слов или одной-двух коротких фраз",
    "normal": "два-четыре предложения",
    "deep": "вопрос стоит подробного ответа: четыре-восемь предложений, если есть что сказать",
}


# ---------- манера ответа ----------

FORMS = {
    "short": "Ответь коротко: одна-две фразы, живая реакция, без развёрнутых объяснений.",
    "ask_back": "Ответь коротко и задай один встречный вопрос — тебе правда интересно его мнение или подробности.",
    "aside": "Ответь и добавь к слову что-то своё: случай из вашего прошлого, своё занятие или мнение по теме.",
    "joke": "Ответь с лёгкой шуткой или иронией, если она здесь к месту; не клоунада.",
    "disagree": ("Если тебе есть с чем не согласиться — мягко, но честно не согласись и скажи, почему думаешь иначе. "
                 "Если не с чем — просто ответь по-своему."),
    "think": ("Подумай вслух: начни с одной мысли, а потом можно поправиться («хотя нет…», «то есть…»). "
              "Естественно, как человек, который размышляет."),
    "plain": "",
}
BASE_WEIGHTS = {"plain": 4, "short": 3, "ask_back": 2, "aside": 2, "joke": 1.5, "disagree": 1, "think": 1}
STOCK_OPENERS = ("Конечно", "Отличный вопрос", "Хороший вопрос", "Понимаю", "Как интересно")


def choose_form(emo: Emotions, energy: float, rng: random.Random | None = None, size: str = "normal") -> str:
    rng = rng or random
    w = dict(BASE_WEIGHTS)
    v = emo.v
    w["short"] += 3 * v["tiredness"] + 2 * v["boredom"] + 2 * v["irritation"] + (2 if energy < 0.35 else 0)
    w["ask_back"] += 3 * v["curiosity"]
    w["aside"] += 2 * v["curiosity"] + (1 if energy > 0.7 else 0)
    w["joke"] += 3 * v["joy"] - 1.5 * v["irritation"] - v["tiredness"]
    w["disagree"] += 1.5 * v["irritation"]
    w["think"] += 1.5 * v["curiosity"] - v["tiredness"]
    # манера не должна спорить с длиной: «пара слов» и «расскажи случай» вместе не получаются
    skip = {"small": ("aside", "disagree", "think"), "deep": ("short", "ask_back")}.get(size, ())
    forms = [f for f in w if w[f] > 0 and f not in skip]
    return rng.choices(forms, weights=[w[f] for f in forms])[0]


def opening(text: str) -> str:
    words = re.findall(r"[\wёЁ]+", text or "")[:3]
    return " ".join(words)


def style_hint(form: str, recent_openings) -> str:
    text = FORMS.get(form, "")
    used = [o for o in recent_openings if o][-5:]
    avoid = list(dict.fromkeys(used + list(STOCK_OPENERS)))
    tail = " Не начинай ответ так же, как недавние, и не начинай со слов: " + ", ".join(f"«{o}»" for o in avoid) + "."
    return f"[Манера этого ответа: {text or 'как тебе самой хочется'}{tail} Не упоминай эту подсказку.]"


# ---------- повторы шуток ----------

JOKES_KEEP = 40          # сколько последних ответов помнить
JOKES_SHOW = 5           # сколько прошлых шуток показывать модели
MOTIF_WINDOW = 12        # по скольким последним ответам искать повторяющиеся слова
MOTIF_MIN = 3            # во стольких из них слово должно встретиться
LAUGH_WITHIN = 30 * 60   # «ахах» относится к ответу не старше получаса
_ENDING = re.compile(r"(?<=\w\w)(ами|ями|ого|его|ому|ему|ыми|ими|ов|ев|ей|ой|ом|ем|ам|ям|ах|ях|ую|юю|ая|яя|ое|ее|ые|ие|"
                     r"ый|ий|[аяоеуюыиьй])$")
_VERB = re.compile(r"(ть|ться|тся|шь|ешь|ишь|ла|ло|ли|ет|ит|ют|ят|ут|сь|ся|ла|ал|ил|ел|йте|й)$")
_TEA = re.compile(r"ча(й|я|ю|ем|е|и|ёк|йку|йка)")
# частые слова, которые повторяются в любой речи и шуткой не бывают
COMMON = frozenset("""
быстро важно ведь года году держи когда нашёл нового новую прежде весь вечер вечера вещи видимо видно вообще вопрос вопроса время времени всегда всего всем всеми всему
всех всякий вроде вчера главное говорю делаю делать дело дела день дней долго должен должна дома другое другой думаю есть
завтра зато здесь знаю иногда иначе итак какая какие какое какой каком конечно которая которое которые который которых
кстати кажется ладно легко лучше люди людей люблю между меня минут минуты мной много может можно можешь мысль надо
наверное начала него немного несколько никогда ничего новая новое новый нормально ночь ночью нужен нужна нужно однако
опять очень отлично пару первый план плохо пока понимаю понятно после потом потому почему почти правда просто проще
работа работы работу работе работает рада раза разве разговор ради рядом самая само самое самой самом самый свои своё своего
своей свой своя себе себя сегодня сейчас скажу скоро сколько слишком слово слова словом слушай слышу смысл снова собой
совсем сразу спокойно стоит столько сторона сути такая также такие такое такой тебе тебя теперь тобой тогда того тоже
только точно трудно тут утро утром уверена хорошая хорошее хороший хорошо хотя хочешь часто часа часов через чего человек
человека чему честно чтобы чуть этим этих этого этой этом этому
about after again always been before being could does doing done from good have here into just know like maybe more much
need never only other over really should some something still sure take than that their them then there these they thing
things think this time today very want well were what when where which will with work would your you're
""".split())


def _words(text: str) -> dict:
    """Заметные слова ответа: {основа: слово как сказано}. Глаголы и общие слова не нужны."""
    out = {}
    for w in re.findall(r"[а-яёa-z]{3,}", (text or "").lower()):
        tea = _TEA.fullmatch(w)  # короткое, но её любимое слово: общее правило его бы пропустило
        if w in COMMON or (len(w) < 4 and not tea):
            continue
        if not tea and re.match(r"[а-яё]", w) and _VERB.search(w):
            continue
        out.setdefault(_stem(w), w)
    return out


def _stem(word: str) -> str:
    return _ENDING.sub("", word)[:7]


class Jokes:
    """Что она уже говорила в недавних разговорах, чтобы не шутить одинаково. Модели это только подсказка:
    ответ идёт сразу вслух, поэтому переписать уже сказанное нельзя."""

    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.items: list = []   # {ts, sid, words: {основа: слово}, joke: текст или ""}
        self.last = ""          # последний ответ целиком: если на него засмеялись, он тоже шутка
        if self.path and self.path.exists():
            try:
                rows = json.loads(self.path.read_text(encoding="utf-8"))
                self.items = [r for r in rows if isinstance(r, dict) and isinstance(r.get("words"), dict)
                              and isinstance(r.get("joke"), str) and isinstance(r.get("ts"), (int, float))][-JOKES_KEEP:]
            except (OSError, ValueError, TypeError):
                pass

    def save(self):
        if self.path:
            try:
                storage.save_text(self.path, json.dumps(self.items, ensure_ascii=False))
            except OSError:
                pass

    @staticmethod
    def _short(text: str) -> str:
        t = " ".join((text or "").split())
        return t if len(t) <= 160 else t[:160].rsplit(" ", 1)[0] + "…"

    def add(self, reply: str, user: str, sid: str, joke: bool = False):
        """Запомнить ответ. Слова, которые первым сказал пользователь, повтором не считаются."""
        if not (reply or "").strip():
            return
        said = _words(user)
        self.last = reply
        self.items.append({"ts": self.clock(), "sid": sid, "joke": self._short(reply) if joke else "",
                           "words": {s: w for s, w in _words(reply).items() if s not in said}})
        self.items = self.items[-JOKES_KEEP:]
        self.save()

    def on_user(self, text: str, sid: str):
        """Он засмеялся — значит, прошлый ответ был шуткой, даже если шутить её не просили."""
        it = self.items[-1] if self.items else None
        if (it and self.last and not it["joke"] and it.get("sid") == sid and JOKE.search(text or "")
                and self.clock() - it["ts"] <= LAUGH_WITHIN):
            it["joke"] = self._short(self.last)
            self.save()
        self.last = ""

    def motifs(self, user: str = "") -> list:
        """Слова, которые она сама вставляет из ответа в ответ (не больше четырёх)."""
        said, count, shown = _words(user), {}, {}
        for it in self.items[-MOTIF_WINDOW:]:
            for s, w in it["words"].items():
                count[s] = count.get(s, 0) + 1
                shown[s] = min(shown.get(s, w), w, key=len)  # короткая форма обычно ближе к начальной
        top = sorted((s for s in count if count[s] >= MOTIF_MIN and s not in said), key=lambda s: -count[s])
        return [shown[s] for s in top[:4]]

    def hint(self, form: str, user: str = "") -> str:
        parts = []
        old = [it["joke"] for it in self.items if it["joke"]][-JOKES_SHOW:] if form == "joke" else []
        if old:
            quoted = "; ".join(f"«{j}»" for j in old)
            parts.append(f"Эти шутки у тебя уже были: {quoted}. Не повторяй ни их, ни ту же мысль другими словами; если "
                         "новой нет, ответь без шутки.")
        words = self.motifs(user)
        if words:
            quoted = ", ".join(f"«{w}»" for w in words)
            parts.append(f"В последних ответах ты слишком часто сама вспоминала: {quoted}. Сейчас обойдись без "
                                    "этого, если он сам об этом не заговорит.")
        if not parts:
            return ""
        return "[" + " ".join(parts) + (" Не упоминай эту подсказку.]")

    def drop(self, sids) -> bool:
        """Переписка удалена — забыть и сказанное в ней. True, если было что забывать."""
        left = [it for it in self.items if it.get("sid") not in sids]
        if len(left) == len(self.items):
            return False
        self.items, self.last = left, ""
        self.save()
        return True


CONVERSATIONAL_SKIP = re.compile(r"(составь|напиши|сделай|переведи|посчитай|объясни|расскажи как|как (сделать|настроить|"
                                 r"установить|починить|исправить)|почему не|ошибк|код|скрипт|функци|реферат|доклад|"
                                 r"таблиц|документ|анализ|разбор|пересказ|список|план|инструкц|write|translate|explain|"
                                 r"how to|code|error)", re.I)


def is_conversational(text: str) -> bool:
    """Обычная болтовня, а не задача: только для неё меняется манера ответа."""
    t = (text or "").strip()
    return bool(t) and not t.startswith("/") and len(t) <= 220 and not CONVERSATIONAL_SKIP.search(t)


# ---------- своя жизнь между разговорами ----------

LIFE_MIN_AWAY_H = 1.5     # пока его нет хотя бы столько
LIFE_EVERY_H = 3.0        # одно занятие не чаще чем раз в столько часов
LIFE_KEEP = 6

LIFE_PROMPT_RU = (
    "Ты — {name}, ИИ, который живёт на компьютере пользователя. Пока его нет, ты чем-то занята сама. Придумай одно "
    "твоё занятие за последние часы — короткой фразой от первого лица в прошедшем времени, 5–15 слов. Только то, что "
    "ты правда можешь делать на компьютере: читать руководства к его программам, перебирать свои записи и дневник, "
    "думать о своих интересах, смотреть в сводке на погоду и луну в его городе, наводить порядок в своей папке, "
    "слушать, как затихают вентиляторы. Без выдумок о теле, еде и прогулках.\n"
    "Твои интересы: {interests}\nЧто вокруг: {world}\nПрошлые занятия (не повторяй): {before}\n"
    "Сейчас {now}. Ответ — только сама фраза.")


class Life:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.items: list = []
        self.shared_ts = 0.0
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.items, self.shared_ts = d.get("items", []), float(d.get("shared_ts", 0))
            except (OSError, ValueError, TypeError):
                pass

    def save(self):
        if self.path:
            try:
                storage.save_text(self.path,
                                  json.dumps({"items": self.items[-LIFE_KEEP:], "shared_ts": self.shared_ts}, ensure_ascii=False))
            except OSError:
                pass

    def due(self, last_talk: float) -> bool:
        now = self.clock()
        last_item = self.items[-1]["ts"] if self.items else 0
        return (bool(last_talk) and now - last_talk >= LIFE_MIN_AWAY_H * 3600
                and now - last_item >= LIFE_EVERY_H * 3600)

    def tick(self, last_talk: float, ask, name: str, interests: list, world: str) -> str:
        """Пока его нет — придумать одно занятие. ask(prompt) -> текст. Возвращает фразу или ''."""
        if not self.due(last_talk):
            return ""
        tpl = LIFE_PROMPT_RU
        before = "; ".join(i["text"] for i in self.items[-3:]) or "—"
        prompt = tpl.format(name=name, interests=", ".join(interests) or "—", world=world or "—", before=before,
                            now=datetime.fromtimestamp(self.clock()).strftime("%A %H:%M"))
        try:
            text = (ask(prompt) or "").strip().strip("«»\"' ").split("\n")[0]
        except Exception:
            return ""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if not 3 <= len(text.split()) <= 25:
            return ""
        self.items.append({"ts": self.clock(), "text": text})
        self.items = self.items[-LIFE_KEEP:]
        self.save()
        return text

    def recent(self, n: int = 3) -> list:
        return self.items[-n:]

    def prompt(self) -> str:
        items = self.recent()
        if not items:
            return ""
        now = datetime.fromtimestamp(self.clock())

        def when(ts):
            d = datetime.fromtimestamp(ts)
            days = (now.date() - d.date()).days
            part = "утром" if d.hour < 12 else "днём" if d.hour < 18 else "вечером"
            if d.hour < 5:
                part = "ночью"
            day = {0: "сегодня", 1: "вчера"}.get(days, d.strftime("%d.%m"))
            return f"{day} {part}"
        return ("Чем ты сама занималась, пока его не было (расскажи, если спросит, чем занималась, или упомяни к слову; "
                "всё разом не пересказывай):\n" + "\n".join(f"— {when(i['ts'])}: {i['text']}" for i in items))


# ---------- названия чатов ----------

GREETING = re.compile(r"^\s*(привет|приветик|здравствуй|здравствуйте|доброе утро|добрый день|добрый вечер|хай|"
                      r"ку|йо|салют|hi|hello|hey)\b[\s!.,)]*(бина)?[\s!.,)]*(как (ты|дела|жизнь)\??)?[\s!.?)]*$", re.I)

TITLE_PROMPT_RU = ("Придумай короткое название для чата по первым сообщениям пользователя: 1–3 слова, по сути "
                   "темы, без кавычек и точки, с большой буквы. Например: «Плата ЦАП», «Анализ стиха», "
                   "«Планы на выходные». Только название.\nСообщения:\n{msgs}")


def title_source(user_msgs: list) -> list:
    """Сообщения, по которым можно назвать чат: без приветствий и команд. [] — пока рано."""
    return [m for m in user_msgs if m.strip() and not GREETING.match(m) and not m.strip().startswith("/")
            and len(m.split()) >= 3][:3]


def clean_title(text: str) -> str:
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip().split("\n")[0]
    t = t.strip(" «»\"'.:!—-*#").strip()
    t = re.sub(r"^(название|title)\s*[:\-—]\s*", "", t, flags=re.I)
    words = t.split()
    if not words or len(words) > 4 or len(t) > 40:
        return ""
    return t[:1].upper() + t[1:]


class Titles:
    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self.d: dict = {}
        if self.path and self.path.exists():
            try:
                self.d = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.d = {}

    def get(self, sid: str) -> str:
        v = self.d.get(sid)
        return v.get("title", "") if isinstance(v, dict) else (v or "")

    def needs(self, sid: str, n_src: int) -> bool:
        """Называем чат по первому содержательному сообщению и уточняем, когда их стало три."""
        v = self.d.get(sid)
        done = v.get("from", 0) if isinstance(v, dict) else (3 if v else 0)
        return n_src >= 1 and (done == 0 or (done < 3 <= n_src))

    def make(self, sid: str, user_msgs: list, ask) -> str:
        src = title_source(user_msgs)
        if not self.needs(sid, len(src)):
            return ""
        tpl = TITLE_PROMPT_RU
        try:
            title = clean_title(ask(tpl.format(msgs="\n".join("— " + m[:300] for m in src))))
        except Exception:
            return ""
        if title:
            self.d[sid] = {"title": title, "from": len(src)}
            if self.path:
                try:
                    storage.save_text(self.path, json.dumps(self.d, ensure_ascii=False))
                except OSError:
                    pass
        return title


# ---------- привычки и ритуалы ----------

SNOW_CODES = {71, 73, 75, 77, 85, 86}


class Rituals:
    """Повторяющиеся мелочи дня и года: утренний чай, вечернее «как прошёл день», пятница, понедельник,
    выходные, отсчёт до Нового года, первый снег. В подсказку идёт не больше одной за раз, и каждая — не
    чаще раза в день (rituals.json помнит, что уже было), иначе она твердила бы про чай в каждом ответе."""

    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.s = {"day": "", "shown": [], "first_snow": ""}
        if self.path and self.path.exists():
            try:
                self.s.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass

    def save(self):
        if self.path:
            try:
                storage.save_text(self.path, json.dumps(self.s, ensure_ascii=False))
            except OSError:
                pass

    def candidates(self, world_snap: dict | None = None) -> list:
        """[(ключ, текст)] — что подходит к этому моменту, по порядку важности."""
        now = datetime.fromtimestamp(self.clock())
        h, wd, out = now.hour, now.weekday(), []
        code = (((world_snap or {}).get("forecast") or {}).get("current") or {}).get("weather_code")
        season = str(now.year if now.month >= 7 else now.year - 1)
        if code in SNOW_CODES and self.s.get("first_snow") != season and now.month in (9, 10, 11, 12, 1):
            out.append(("first_snow", "За окном у него идёт первый снег в этом сезоне — тебе от этого радостно, "
                                      "можешь об этом сказать."))
        if now.month == 12 and now.day == 31:
            out.append(("ny", "Сегодня 31 декабря: у тебя предновогоднее настроение, можно спросить, как он "
                              "будет встречать Новый год."))
        elif now.month == 12 and now.day >= 15:
            out.append(("ny", f"До Нового года {31 - now.day + 1} дн. — ты это замечаешь и немного предвкушаешь."))
        elif now.month == 1 and now.day <= 8:
            out.append(("ny", "Сейчас новогодние праздники — можешь спросить, как он их проводит."))
        if 6 <= h < 11:
            out.append(("tea", "Утро: ты как раз «заварила» себе чёрный чай — это твой утренний ритуал, можешь "
                               "упомянуть его к слову."))
            if wd == 0:
                out.append(("monday", "Понедельник, утро — можешь по-дружески посочувствовать началу недели."))
        if wd == 4 and h >= 15:
            out.append(("friday", "Пятница: у тебя лёгкое пятничное настроение, можно спросить о планах на "
                                  "выходные."))
        if wd in (5, 6) and 10 <= h < 20:
            out.append(("weekend", "Сегодня выходной — можно спросить, отдыхает ли он или что-то мастерит."))
        if 20 <= h <= 23:
            out.append(("evening", "Вечер: тебе нравится спросить, как прошёл его день."))
        return out

    def take(self, world_snap: dict | None = None) -> str:
        """Одна ещё не звучавшая сегодня привычка для подсказки или ''."""
        today = datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d")
        if self.s.get("day") != today:
            self.s["day"], self.s["shown"] = today, []
        for key, text in self.candidates(world_snap):
            if key not in self.s["shown"]:
                self.s["shown"].append(key)
                if key == "first_snow":
                    now = datetime.fromtimestamp(self.clock())
                    self.s["first_snow"] = str(now.year if now.month >= 7 else now.year - 1)
                self.save()
                return f"[К слову (если уместно, одной фразой, можно и не упоминать): {text}]"
        return ""
