"""Самообучение памяти: Бина сама замечает в репликах пользователя устойчивые факты о нём
и пожелания к своему стилю и записывает их в memory.txt.

Модуль без зависимостей: модель вызывается снаружи (engine.py), здесь только отбор реплик,
текст задания, разбор ответа модели и применение изменений к списку фактов.
"""
from __future__ import annotations

import difflib
import json
import re

MAX_FACT_LEN = 200  # длиннее факт не сохраняется
MAX_ADD = 3  # не больше трёх новых фактов за одну реплику
MAX_SHOWN = 40  # сколько последних фактов показываем модели для обновления и удаления
SIMILAR = 0.85  # порог похожести: почти одинаковые факты не дублируются

# Реплика стоит проверки, только если пользователь говорит о себе или о том, как с ним общаться.
# Так модель не вызывается на каждый вопрос вроде «сколько весит Луна».
_PERSONAL = re.compile(
    r"(?<!\w)(я|мне|меня|мной|мой|моя|моё|мое|мои|моего|моей|моих|мою|мы|нас|нам|наш|наша|наши|"
    r"у меня|зовут|люблю|нравится|не нравится|предпочитаю|работаю|учусь|живу|"
    r"называй|обращайся|отвечай|говори|пиши|не называй|не говори|не пиши|"
    r"забудь|забыть|запомни|"
    r"i|i'm|im|i've|i'd|me|my|mine|we|our|call me|answer|reply|speak|talk to me|don't call|forget|remember)(?!\w)",
    re.I)
_FORGET = re.compile(r"(?<!\w)(забудь|забыть|забудешь|удали|сотри|не помни|forget|delete|remove)", re.I)
# Номера карт, документов, телефоны и пароли в память не попадают.
_SENSITIVE = re.compile(r"\d[\d \-]{7,}\d|парол|password|пин-?код|pin code|cvv|паспорт\w* (номер|серия)", re.I)


def worth_checking(text: str) -> bool:
    text = (text or "").strip()
    return len(text) >= 8 and not text.startswith("/") and bool(_PERSONAL.search(text))


SYSTEM = (
    "Ты ведёшь записную книжку о пользователе голосового помощника. Тебе дают одну его реплику и уже "
    "сохранённые факты. Сохраняй только то, что пользователь прямо сказал о себе и что будет верно и через месяц: "
    "имя, учёбу, работу, город, интересы, близких, питомцев, привычки, а также его постоянные пожелания к тому, "
    "как с ним общаться (например, отвечать короче или не называть по имени). "
    "Не сохраняй: настроение и чувства, мнения и прогнозы, планы на сегодня и завтра, вопросы, просьбы что-то "
    "сделать, перевести или рассказать, сведения о других людях и темах, догадки. "
    "Не сохраняй пароли, номера документов, карт и телефонов, адреса. "
    "Факты пиши коротко, по-русски, в третьем лице, теми же словами, что у пользователя. "
    "update: если реплика меняет сохранённый факт (например, переезд), укажи номер факта и новый текст. "
    "remove: номера фактов, только если пользователь прямо просит их забыть или говорит, что они неверны. "
    'Отвечай только JSON: {"add": [...], "update": [{"n": номер, "text": "..."}], "remove": [номера]}. '
    "Чаще всего сохранять нечего: тогда все списки пустые."
)

# Короткие примеры заметно повышают точность маленьких моделей. Списать их не выйдет:
# каждый факт проверяется на совпадение со словами настоящей реплики (grounded).
EXAMPLES = [
    ("Меня зовут Олег, работаю поваром в кафе.", [],
     {"add": ["Зовут Олег", "Работает поваром в кафе"], "update": [], "remove": []}),
    ("Мне сегодня грустно, и, по-моему, завтра будет дождь.", ["Зовут Олег"],
     {"add": [], "update": [], "remove": []}),
    ("Переведи на английский: я люблю гулять с собакой.", ["Зовут Олег"],
     {"add": [], "update": [], "remove": []}),
    ("Не называй меня по имени, пожалуйста.", ["Зовут Олег"],
     {"add": ["Просит не называть его по имени"], "update": [], "remove": []}),
    ("Я переехал в Тверь.", ["Зовут Олег", "Живёт в Омске"],
     {"add": [], "update": [{"n": 2, "text": "Живёт в Твери"}], "remove": []}),
    ("Забудь, что я играю на гитаре.", ["Зовут Олег", "Играет на гитаре"],
     {"add": [], "update": [], "remove": [2]}),
]


def _listing(facts: list, start: int = 0) -> str:
    return "\n".join(f"{i}. {f}" for i, f in enumerate(facts[start:], start + 1)) or "(пусто)"


def _ask(user_text: str, facts: list, start: int = 0) -> str:
    return f"Сохранённые факты:\n{_listing(facts, start)}\n\nРеплика пользователя: «{user_text}»"


def build_messages(user_text: str, facts: list) -> list:
    """Отдельный короткий запрос для самообучения: инструкция, примеры, реплика и последние факты."""
    msgs = [{"role": "system", "content": SYSTEM}]
    for text, ex_facts, answer in EXAMPLES:
        msgs.append({"role": "user", "content": _ask(text, ex_facts)})
        msgs.append({"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)})
    start = max(0, len(facts) - MAX_SHOWN)
    msgs.append({"role": "user", "content": _ask(user_text, facts, start)})
    return msgs


# Даже если модель решит иначе: настроение, мнения и разовые планы постоянными фактами не бывают.
_TRANSIENT = re.compile(r"(грус|печал|тоск|весел|радуется|устал|скуча|злит|злится|настроени|"
                        r"думает|считает|кажется|полагает|сегодня|завтра|вчера|сейчас|только что|"
                        r"скорее всего|возможно|вероятно|наверн|видимо|не указан|неверн|неизвестн|не уточн|"
                        r"^(был|была|ходил|ходила|сходил|сходила|ездил|ездила) )", re.I)


def _norm(s: str) -> str:
    s = (s or "").lower().replace("ё", "е")
    return " ".join(re.findall(r"\w+", s))


def _clean(fact) -> str:
    if not isinstance(fact, str):
        return ""
    fact = " ".join(fact.replace("\r", " ").split()).strip(" -•*.;")
    if not fact or len(fact) > MAX_FACT_LEN or _SENSITIVE.search(fact) or _TRANSIENT.search(fact):
        return ""
    return fact[0].upper() + fact[1:]


def _stems(text: str) -> set:
    return {w[:4] for w in _norm(text).split() if len(w) >= 4}


def grounded(fact: str, user_text: str) -> bool:
    """Факт должен опираться на слова реплики: хотя бы одна основа слова факта встречается в ней.
    Так отсекаются факты, которые модель придумала или списала из примера в задании.
    Для реплик латиницей (факты записываются по-русски) проверка не применяется."""
    user = _norm(user_text)
    if not re.search(r"[а-я]", user):
        return True
    return any(stem in user for stem in _stems(fact))


def similar(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 12 and (a in b or b in a)) or \
        difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR


def parse(raw: str) -> dict:
    """Ответ модели -> {"add": [...], "update": [(n, text)], "remove": [n]}; мусор отбрасывается."""
    try:
        data = json.loads(raw or "")
    except ValueError:
        m = re.search(r"\{.*\}", raw or "", flags=re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}

    def lst(key):
        v = data.get(key, [])
        return v if isinstance(v, list) else []

    add = [f for f in (_clean(x) for x in lst("add")) if f]
    update = []
    for item in lst("update"):
        if isinstance(item, dict) and isinstance(item.get("n"), int) and not isinstance(item.get("n"), bool):
            text = _clean(item.get("text"))
            if text:
                update.append((item["n"], text))
    remove = [n for n in lst("remove") if isinstance(n, int) and not isinstance(n, bool)]
    return {"add": add, "update": update, "remove": remove}


def apply(facts: list, changes: dict, user_text: str) -> tuple:
    """Применяет изменения к копии списка фактов. Возвращает (новый список, описание изменений для чата)."""
    facts = list(facts)
    shown_from = max(1, len(facts) - MAX_SHOWN + 1)  # трогать можно только то, что модель видела
    log = []

    removed = set()
    if _FORGET.search(user_text or ""):  # удаление только по прямой просьбе пользователя
        for n in changes.get("remove", []):
            if shown_from <= n <= len(facts) and n not in removed:
                removed.add(n)
                log.append(("-", facts[n - 1]))

    for n, text in changes.get("update", []):
        if shown_from <= n <= len(facts) and n not in removed and facts[n - 1] != text and grounded(text, user_text):
            others = [f for i, f in enumerate(facts, 1) if i != n and i not in removed]
            if any(similar(text, f) for f in others):
                continue
            log.append(("~", text))
            facts[n - 1] = text

    facts = [f for i, f in enumerate(facts, 1) if i not in removed]

    added = 0
    for text in changes.get("add", []):
        if added >= MAX_ADD:
            break
        if not grounded(text, user_text) or any(similar(text, f) for f in facts):
            continue
        facts.append(text)
        log.append(("+", text))
        added += 1
    return facts, log


def describe(log: list, facts: list) -> str:
    """Короткая заметка для чата: что запомнено, изменено или забыто, и как это отменить."""
    lines = []
    for kind, text in log:
        if kind == "+":
            lines.append(f"запомнила: {text} (/забудь {facts.index(text) + 1})" if text in facts else f"запомнила: {text}")
        elif kind == "~":
            lines.append(f"обновила: {text}")
        else:
            lines.append(f"забыла: {text}")
    return "[" + "; ".join(lines) + "]" if lines else ""
