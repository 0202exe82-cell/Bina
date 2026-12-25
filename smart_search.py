"""Умный поиск: Бина сама решает, когда заглянуть в интернет.

1. Явная просьба («поищи», «загугли», «посмотри в интернете») — ищет всегда.
2. Похоже на просьбу о помощи или на сложную/точную тему (как настроить, ошибка, характеристики, версия,
   сравни, почему…) — короткий запрос к модели: «нужен ли поиск, и что искать?». Модель отвечает
   «НЕТ» или «ПОИСК: запрос».
3. Болтовня, мнения, расчёты, простые вещи — без интернета и без лишнего запроса к модели.

Найденное: заголовки и выдержки из DuckDuckGo плюс текст двух первых страниц (самые подходящие абзацы).
В поисковик уходит только короткий запрос, а не весь разговор.
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SEARCH_ASK = re.compile(r"(?<![а-яё])(поищи|найди в интернете|найди в сети|загугли|погугли|посмотри в интернете|"
                        r"посмотри в сети|глянь в интернете|проверь в интернете|search the web|look it up|google it)"
                        r"(?![а-яё])", re.I)
HELP = re.compile(r"(помоги|подскажи|как\b[^.?!]{0,30}?(настроить|установить|подключить|исправить|починить|сделать|"
                  r"включить|отключить|обновить|прошить|собрать|удалить|перенести|ускорить)|не работает|не запускается|"
                  r"не включается|ошибк|error|exception|traceback|failed|не могу|что делать|"
                  r"что лучше|что выбрать|сравни|разница между|чем отличается|какой выбрать|стоит ли|"
                  r"характеристик|распиновк|даташит|datasheet|версия|совместим|драйвер|"
                  r"как работает|почему|объясни|расскажи (подробно|про|о)|что такое|кто такой|кто такая|история|"
                  r"how (do|to|can)|why|what is|explain|difference between|which is better)", re.I)
# Конкретные произведения и тексты: стихи, книги, песни, фильмы. Модель часто путает их содержание или вовсе
# не знает текста, поэтому ищем сразу, без вопроса «нужен ли поиск».
WORK = re.compile(r"(стих\w*|поэм\w*|басн\w*|рассказ[ае]?\b|повест\w*|роман[ае]?\b|новелл\w*|пьес\w*|сказк\w*|"
                  r"произведени\w*|текст (песни|стиха|стихотворения)|песн[яиюе]\b|"
                  r"анализ|разбор|кратк\w* содержани|пересказ|сочинени|о ч[её]м (стих|книга|рассказ|роман|песня|фильм)|"
                  r"кто (написал|автор)|главн\w* геро|геро(й|я|ю|ем|е|ев|ини|иня|иню)\b|персонаж\w*|эссе\b|"
                  r"характеристик\w* (геро|персонаж|образ|\w+а\b)|образ (геро|персонаж)\w*|цитат|биографи|"
                  r"poem|novel|short story|lyrics|summary of|analysis of)", re.I)
# Название в кавычках («Эхо», "Мастер и Маргарита"): почти всегда конкретная вещь, о которой стоит поискать.
# Просьба написать свой текст о произведении или герое: найденное в сети служит только справкой.
ESSAY = re.compile(r"(характеристик\w*|анализ\w*|разбор\w*|сочинени\w*|эссе\b|доклад\w*|реферат\w*|"
                   r"образ (геро|персонаж)\w*|опиши (геро|персонаж)\w*|геро(я|ю|ем|ев)\b|"
                   r"character (sketch|analysis)|essay on|analysis of)", re.I)
PROPER = re.compile(r"«[^»]{2,60}»|\"[^\"]{2,60}\"")
CHAT = re.compile(r"^\s*(привет|пока|спасибо|спс|ок|окей|ладно|хорошо|ага|да|нет|ну|круто|понятно|ясно|"
                  r"доброе утро|спокойной ночи|как дела|как ты)\b[\s!.?,)]*$", re.I)

ROUTER_SYSTEM = (
    "Ты решаешь, нужен ли поиск в интернете, чтобы ответить пользователю точно и полезно. "
    "Поиск НУЖЕН: конкретные программы, устройства, модели, версии и их настройки; ошибки и коды ошибок; "
    "характеристики, распиновки, совместимость; малоизвестные факты, люди, события; сложные темы, где легко "
    "ошибиться; всё, что могло измениться за последние годы. "
    "Поиск НУЖЕН и для конкретных произведений: стихотворений, книг, рассказов, песен, фильмов — их анализ, "
    "пересказ, текст, автор; без найденного текста легко перепутать содержание. "
    "Поиск НЕ НУЖЕН: разговор, мнения, чувства, шутки, общеизвестное, простые расчёты, общие советы, вопросы "
    "о самом собеседнике или о вашей переписке. "
    "Ответь строго одной строкой: НЕТ — или ПОИСК: короткий запрос для поисковика (3–8 слов, на языке, на котором "
    "лучше искать; без слов «найди», «подскажи»)."
)
ROUTER_EXAMPLES = [
    ("Как в KiCad 8 сделать полигон земли на обеих сторонах?", "ПОИСК: KiCad 8 заливка земли две стороны"),
    ("Почему небо голубое?", "НЕТ"),
    ("ESP32-C3 не прошивается, пишет Failed to connect: No serial data received", "ПОИСК: ESP32-C3 Failed to connect No serial data received"),
    ("Помоги придумать подарок другу", "НЕТ"),
    ("Чем отличается RTX 4060 от RTX 4060 Ti по производительности в играх?", "ПОИСК: RTX 4060 vs 4060 Ti тесты в играх"),
    ("Объясни, как работает транзистор", "НЕТ"),
    ("Составь краткий анализ стихотворения Эхо", "ПОИСК: стихотворение Эхо текст анализ"),
    ("Кто такой Ричард Фейнман?", "ПОИСК: Ричард Фейнман биография"),
]

PAGE_TIMEOUT = 5
PAGE_CHARS = 1500


def is_candidate(text: str) -> str:
    """'explicit' — просил поискать; 'work' — про конкретное произведение, ищем сразу;
    'check' — стоит спросить модель; '' — без интернета."""
    t = text.strip()
    if SEARCH_ASK.search(t):
        return "explicit"
    if len(t) < 12 or CHAT.match(t):
        return ""
    if WORK.search(t):
        return "work"
    return "check" if (HELP.search(t) or PROPER.search(t)) else ""


_IMPERATIVE = re.compile(r"^[\s,]*(пожалуйста|бина|слушай|а)?[\s,]*(составь|сделай|напиши|дай|проведи|подготовь|"
                         r"расскажи|объясни|перескажи|покажи|найди)?[\s,]*(мне|пожалуйста|нам)?[\s,]*", re.I)


def is_essay(text: str) -> bool:
    """Просят написать характеристику, анализ, сочинение: тогда найденное только справка, текст пишет она сама."""
    return bool(ESSAY.search(text)) and bool(WORK.search(text) or PROPER.search(text))


def work_query(text: str) -> str:
    """Запрос для поиска произведения: без «составь/напиши…», с пометкой «текст», чтобы попасть на сам текст."""
    q = _IMPERATIVE.sub("", text.strip())
    q = re.sub(r"\b(краткий|краткое|короткий|небольшой|подробный)\s+", "", q, flags=re.I)
    q = re.sub(r"\s+", " ", q).strip(" ,.?!:—-") or text.strip()
    if is_essay(text) and re.search(r"геро|персонаж|образ", q, re.I) and not re.search(r"содержани|сюжет", q, re.I):
        q += " краткое содержание"  # справка о сюжете и герое, а не только готовое сочинение
    if not re.search(r"\bтекст|lyrics", q, re.I) and re.search(r"стих|поэм|басн|песн|poem", q, re.I):
        q += " текст"
    return q[:120]


def explicit_query(text: str) -> str:
    q = SEARCH_ASK.sub(" ", text)
    q = re.sub(r"^[\s,.:—-]*(пожалуйста|бина|мне|для меня|в интернете|в сети|про|о|об|что|как)[\s,]+", " ", q, flags=re.I)
    return re.sub(r"\s+", " ", q).strip(" ,.?!:—-") or text.strip()


def router_messages(text: str) -> tuple:
    shots = "\n".join(f"Сообщение: {q}\nОтвет: {a}" for q, a in ROUTER_EXAMPLES)
    return ROUTER_SYSTEM, f"Примеры:\n{shots}\n\nСообщение: {text[:600]}\nОтвет:"


def parse_router(answer: str) -> str:
    """Запрос для поиска или ''."""
    a = (answer or "").strip().splitlines()[0] if (answer or "").strip() else ""
    m = re.match(r"^\s*(?:ПОИСК|SEARCH)\s*[:：-]\s*(.{3,120})$", a, re.I)
    return m.group(1).strip(" .«»\"") if m else ""


# ---------- страницы ----------

_TAGS = re.compile(r"<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>", re.S | re.I)


def page_text(raw: str) -> str:
    t = _TAGS.sub(" ", raw)
    t = re.sub(r"<(br|p|div|li|h\d|tr)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def best_parts(text: str, query: str, limit: int = PAGE_CHARS) -> str:
    """Абзацы, где больше всего слов из запроса, в исходном порядке."""
    words = {w for w in re.findall(r"\w{3,}", query.lower())}
    paras = [p.strip() for p in text.split("\n") if len(p.strip()) > 60]
    if not paras:
        return ""
    scored = sorted(range(len(paras)), key=lambda i: -sum(w in paras[i].lower() for w in words))
    keep, total = [], 0
    for i in scored:
        if total + len(paras[i]) > limit:
            continue
        keep.append(i)
        total += len(paras[i])
        if total > limit * 0.8:
            break
    return "\n".join(paras[i] for i in sorted(keep))


FAKE_DNS = ipaddress.ip_network("198.18.0.0/15")   # так отвечает DNS у VPN-клиентов (Happ, v2rayN): это не домашняя сеть


def public_url(url: str) -> bool:
    """Адрес в интернете, а не роутер, метеостанция или сама Бина: страница из выдачи не должна вести в домашнюю сеть."""
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").rstrip(".").lower()
    if u.scheme not in ("http", "https") or not host or host == "localhost" or host.endswith((".local", ".lan", ".home")):
        return False
    try:
        found = {i[4][0].split("%")[0] for i in socket.getaddrinfo(host, None)}
    except OSError:
        return "." in host and not host.replace(".", "").isdigit()   # имя узнает прокси
    ips = [ipaddress.ip_address(a) for a in found]
    return all(a.is_global or (a.version == 4 and a in FAKE_DNS) for a in ips)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_url(newurl):
            raise urllib.error.URLError("переадресация в домашнюю сеть")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, timeout: float = PAGE_TIMEOUT) -> str:
    if not public_url(url):
        raise urllib.error.URLError("это не адрес в интернете")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                                               "Accept-Language": "ru,en;q=0.8"})
    with urllib.request.build_opener(_Redirects).open(req, timeout=timeout) as r:
        if "html" not in (r.headers.get("Content-Type") or "html"):
            return ""
        raw = r.read(1_500_000)
        enc = r.headers.get_content_charset() or "utf-8"
    return raw.decode(enc, "replace")


def read_pages(urls: list, query: str, n: int = 2, limit: int = PAGE_CHARS) -> list:
    """[(url, выдержка)] для первых n страниц, которые удалось прочитать."""
    def one(u):
        try:
            return u, best_parts(page_text(fetch(u)), query, limit)
        except Exception:
            return u, ""
    with ThreadPoolExecutor(max_workers=n) as ex:
        got = list(ex.map(one, urls[:n]))
    return [(u, t) for u, t in got if t]


def prompt(question: str, ctx: str) -> str:
    if is_essay(question):
        return (f"Сообщение пользователя: {question}\n\nСправочный материал из интернета (только как справка):\n{ctx}\n\n"
                "Напиши текст сама, своими словами и в своей манере, как живой человек, а не как учебник и не как "
                "типичный ответ нейросети. Найденное используй только для проверки фактов: сюжет, поступки, связи "
                "героев, как произведение понимают. Не копируй фразы и построение источников, не пересказывай одну "
                "страницу. Цитируй только то, что реально есть в найденном тексте. Если не уверена в факте, скажи об "
                "этом прямо, а не выдумывай. Не называй ссылки и номера источников. Если под названием несколько "
                "произведений или героев, скажи, о каком говоришь, и не проси пользователя искать самому.")
    return (f"Сообщение пользователя: {question}\n\nЧто нашлось в интернете:\n{ctx}\n\n"
            "Ответь, опираясь на найденное и на свои знания; если они расходятся, верь найденному. Говори в своей "
            "обычной манере и длине. Не называй ссылки и номера источников. Если найденное не помогает, ответь из "
            "своих знаний и скажи, что точного ничего не нашлось. Если под этим названием есть несколько произведений "
            "или людей, скажи, о каком говоришь (например, чьё это стихотворение), и не проси пользователя искать самому.")
