"""Подготовка русского текста к озвучке Silero: Silero не читает цифры, поэтому числа, проценты, градусы
и время переводятся в слова. Модель при этом пишет числа как обычно — цифрами, так она меньше ошибается в расчётах."""
from __future__ import annotations

import re

_UNITS_M = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_UNITS_F = ["ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_TEENS = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать",
          "семнадцать", "восемнадцать", "девятнадцать"]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
_HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
# (одна, две-четыре, пять и больше), род
_SCALES = [(("тысяча", "тысячи", "тысяч"), "f"), (("миллион", "миллиона", "миллионов"), "m"),
           (("миллиард", "миллиарда", "миллиардов"), "m"), (("триллион", "триллиона", "триллионов"), "m")]


def plural(n: int, forms: tuple) -> str:
    """Форма слова для числа: (1 час, 2 часа, 5 часов)."""
    n = abs(n) % 100
    if 11 <= n <= 19:
        return forms[2]
    n %= 10
    return forms[0] if n == 1 else forms[1] if 2 <= n <= 4 else forms[2]


def _triple(n: int, gender: str) -> list:
    words = []
    h, rest = divmod(n, 100)
    if h:
        words.append(_HUNDREDS[h])
    if 10 <= rest <= 19:
        words.append(_TEENS[rest - 10])
    else:
        t, u = divmod(rest, 10)
        if t:
            words.append(_TENS[t])
        if u:
            words.append((_UNITS_F if gender == "f" else _UNITS_M)[u])
    return words


def number(n: int, gender: str = "m") -> str:
    """Целое число словами: 391 -> «триста девяносто один»."""
    if n == 0:
        return "ноль"
    if n < 0:
        return "минус " + number(-n, gender)
    if n >= 10 ** 15:
        return " ".join(_UNITS_M[int(d)] for d in str(n))  # слишком длинное: читаем по цифрам
    words, scale = [], 0
    while n:
        n, part = divmod(n, 1000)
        if part:
            if scale == 0:
                chunk = _triple(part, gender)
            else:
                forms, g = _SCALES[scale - 1]
                chunk = [forms[0]] if part == 1 and scale == 1 else _triple(part, g) + [plural(part, forms)]  # «тысяча»
            words = chunk + words
        scale += 1
    return " ".join(words)


_ORD_UNITS = ["", "первый", "второй", "третий", "четвёртый", "пятый", "шестой", "седьмой", "восьмой", "девятый"]
_ORD_TEENS = ["десятый", "одиннадцатый", "двенадцатый", "тринадцатый", "четырнадцатый", "пятнадцатый", "шестнадцатый",
              "семнадцатый", "восемнадцатый", "девятнадцатый"]
_ORD_TENS = ["", "", "двадцатый", "тридцатый", "сороковой", "пятидесятый", "шестидесятый", "семидесятый",
             "восьмидесятый", "девяностый"]
_ORD_HUNDREDS = ["", "сотый", "двухсотый", "трёхсотый", "четырёхсотый", "пятисотый", "шестисотый", "семисотый",
                 "восьмисотый", "девятисотый"]
_ORD_THOUSANDS = ["", "тысячный", "двухтысячный", "трёхтысячный"]


def _ord_case(word: str, case: str) -> str:
    """Падеж порядкового числительного: nom (м. р.), nom_n (ср. р.), gen, prep, ins."""
    soft = word.endswith("ий")  # третий
    stem = word[:-2]
    if case == "nom":
        return word
    if soft:
        stem = word[:-2] + "ь"  # треть-: третье, третьего
        return {"nom_n": stem + "е", "gen": stem + "его", "prep": stem + "ем", "ins": stem + "им"}[case]
    return {"nom_n": stem + "ое", "gen": stem + "ого", "prep": stem + "ом", "ins": stem + "ым"}[case]


def ordinal(n: int, case: str = "nom") -> str:
    """Порядковое числительное: 2026 -> «две тысячи двадцать шестой», 26 (ср. р.) -> «двадцать шестое»."""
    if n <= 0 or n >= 10000:
        return number(n)
    if n % 1000 == 0:
        return _ord_case(_ORD_THOUSANDS[n // 1000], case)
    head, rest = n - n % 100, n % 100
    if rest == 0:
        last, head = _ORD_HUNDREDS[(n % 1000) // 100], n - n % 1000
    elif rest < 10:
        last = _ORD_UNITS[rest]
    elif rest < 20:
        last = _ORD_TEENS[rest - 10]
    else:
        t, u = divmod(rest, 10)
        if u:
            head += t * 10
            last = _ORD_UNITS[u]
        else:
            last = _ORD_TENS[t]
    return ((number(head) + " ") if head else "") + _ord_case(last, case)


_MONTHS = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
_YEAR_CASE = {"год": "nom", "года": "gen", "году": "prep", "годом": "ins", "г": "gen"}


_FRACTION = [None, ("десятая", "десятых", "десятых"), ("сотая", "сотых", "сотых"),
             ("тысячная", "тысячных", "тысячных")]


def decimal(text: str) -> str:
    whole, frac = re.split(r"[.,]", text, maxsplit=1)
    w = int(whole)
    if len(frac) > 3:
        return number(w) + " запятая " + " ".join(_UNITS_M[int(d)] for d in frac)
    f = int(frac)
    return (f"{number(w, 'f')} {plural(w, ('целая', 'целых', 'целых'))} "
            f"{number(f, 'f')} {plural(f, _FRACTION[len(frac)])}")


_NUM = r"\d+(?:[.,]\d+)?"


def _num_words(s: str, gender: str = "m") -> str:
    s = s.replace(" ", "")
    return decimal(s) if re.search(r"[.,]", s) else number(int(s), gender)


def _last_int(s: str) -> int:
    return int(re.split(r"[.,]", s)[0]) if not re.search(r"[.,]", s) else 2  # дроби: «процента», «градуса»


def _sign(s: str) -> str:
    return {"+": "плюс ", "-": "минус ", "−": "минус ", "–": "минус "}.get(s, "")


_LETTERS = {"a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч", "i": "ай",
            "j": "джей", "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар",
            "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл ю", "x": "икс", "y": "уай", "z": "зед"}
# Частые в разговоре слова латиницей: Silero латиницу не читает вовсе.
_WORDS = {"python": "пайтон", "arduino": "ардуино", "windows": "виндоус", "linux": "линукс", "google": "гугл",
          "youtube": "ютуб", "iphone": "айфон", "android": "андроид", "wifi": "вай-фай", "wi": "вай", "fi": "фай",
          "bluetooth": "блютус", "ok": "окей", "okay": "окей", "email": "имейл", "e": "и", "mail": "мейл",
          "telegram": "телеграм", "github": "гитхаб", "microsoft": "майкрософт", "apple": "эппл", "chatgpt": "чат джи пи ти",
          "javascript": "джаваскрипт", "java": "джава", "html": "эйч ти эм эл", "kicad": "кайкад", "raspberry": "распберри",
          "pi": "пай", "esp": "и эс пи", "stm": "эс ти эм", "atmega": "атмега", "ollama": "оллама", "bina": "бина",
          "hello": "хеллоу", "online": "онлайн", "offline": "офлайн", "steam": "стим", "discord": "дискорд",
          "type": "тайп", "micro": "микро", "mini": "мини", "pro": "про", "max": "макс", "plus": "плюс", "ultra": "ультра"}
_TRANSLIT = [("sch", "ш"), ("sh", "ш"), ("ch", "ч"), ("th", "т"), ("ph", "ф"), ("ck", "к"), ("oo", "у"), ("ee", "и"),
             ("ou", "ау"), ("qu", "кв"), ("x", "кс"), ("j", "дж"), ("w", "в"), ("y", "и"), ("a", "а"), ("b", "б"),
             ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"), ("k", "к"),
             ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"),
             ("t", "т"), ("u", "у"), ("v", "в"), ("z", "з")]


# Единицы после чисел: в разговоре про электронику их много, а Silero читает «12 В» как «двенадцать в».
_UNITS = {}
for names, forms in (
        (("В", "V"), ("вольт", "вольта", "вольт")), (("мВ", "mV"), ("милливольт", "милливольта", "милливольт")),
        (("кВ", "kV"), ("киловольт", "киловольта", "киловольт")),
        (("А", "A"), ("ампер", "ампера", "ампер")), (("мА", "mA"), ("миллиампер", "миллиампера", "миллиампер")),
        (("мкА", "uA", "µA"), ("микроампер", "микроампера", "микроампер")),
        (("Вт", "W"), ("ватт", "ватта", "ватт")), (("кВт", "kW"), ("киловатт", "киловатта", "киловатт")),
        (("мВт", "mW"), ("милливатт", "милливатта", "милливатт")),
        (("Гц", "Hz"), ("герц", "герца", "герц")), (("кГц", "kHz"), ("килогерц", "килогерца", "килогерц")),
        (("МГц", "MHz"), ("мегагерц", "мегагерца", "мегагерц")), (("ГГц", "GHz"), ("гигагерц", "гигагерца", "гигагерц")),
        (("Ом", "Ω"), ("ом", "ома", "ом")), (("кОм", "kΩ"), ("килоом", "килоома", "килоом")),
        (("МОм", "MΩ"), ("мегаом", "мегаома", "мегаом")),
        (("мкФ", "uF", "µF"), ("микрофарада", "микрофарады", "микрофарад")),
        (("нФ", "nF"), ("нанофарада", "нанофарады", "нанофарад")), (("пФ", "pF"), ("пикофарада", "пикофарады", "пикофарад")),
        (("мкГн", "uH", "µH"), ("микрогенри", "микрогенри", "микрогенри")), (("мГн", "mH"), ("миллигенри", "миллигенри", "миллигенри")),
        (("мм", "mm"), ("миллиметр", "миллиметра", "миллиметров")), (("гПа", "hPa"), ("гектопаскаль", "гектопаскаля", "гектопаскалей")), (("см", "cm"), ("сантиметр", "сантиметра", "сантиметров")),
        (("км", "km"), ("километр", "километра", "километров")), (("кг", "kg"), ("килограмм", "килограмма", "килограммов")),
        (("ГБ", "GB"), ("гигабайт", "гигабайта", "гигабайт")), (("МБ", "MB"), ("мегабайт", "мегабайта", "мегабайт")),
        (("ТБ", "TB"), ("терабайт", "терабайта", "терабайт")), (("мс", "ms"), ("миллисекунда", "миллисекунды", "миллисекунд"))):
    for n in names:
        _UNITS[n] = forms
_UNIT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s?(" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True))
                      + r")(?![А-Яа-яЁёA-Za-z])")


def _unit(m) -> str:
    num, unit = m.group(1), m.group(2)
    forms = _UNITS[unit]
    fem = forms[0].endswith("а")  # «одна микрофарада», «две миллисекунды»
    words = decimal(num) if re.search(r"[.,]", num) else number(int(num), "f" if fem else "m")
    return f"{words} {plural(_last_int(num), forms)}"


def _latin_word(w: str) -> str:
    low = w.lower()
    if low in _WORDS:
        return _WORDS[low]
    if w.isupper() and len(w) <= 5 or len(w) <= 2:  # аббревиатура: USB, LM, OPA — по буквам
        return " ".join(_LETTERS.get(ch, ch) for ch in low)
    out, i = "", 0
    while i < len(low):
        for lat, cyr in _TRANSLIT:
            if low.startswith(lat, i):
                out, i = out + cyr, i + len(lat)
                break
        else:
            out, i = out + low[i], i + 1
    return out


def _latin_token(m) -> str:
    """LM386 -> «эл эм триста восемьдесят шесть», USB-C -> «ю эс би си», Arduino -> «ардуино»."""
    token = re.sub(r"(?i)'(ll|s|re|ve|d|m|t)$|n't$", "", m.group(0))  # английские сокращения: you'll -> you
    parts = re.findall(r"[A-Za-z]+|\d+", token)
    return " ".join(_latin_word(p) if p[0].isalpha() else number(int(p)) for p in parts)


def speakable(text: str) -> str:
    """Числа и значки -> слова, чтобы Silero прочитал их вслух, а не пропустил."""
    t = text
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b",
               lambda m: f"{number(int(m.group(1)))} {'ноль ' + number(int(m.group(2))) if m.group(2).startswith('0') and m.group(2) != '00' else ('ровно' if m.group(2) == '00' else number(int(m.group(2))))}",
               t)
    t = re.sub(rf"(^|[\s(])([+\-−–]?)({_NUM})\s?°\s?[CС]?",
               lambda m: m.group(1) + _sign(m.group(2)) + _num_words(m.group(3)) + " "
               + plural(_last_int(m.group(3)), ("градус", "градуса", "градусов")), t)
    t = re.sub(r"(\d+)[.,](\d{2})\s?(руб\w*|₽)",  # 80,72 рубля -> восемьдесят рублей семьдесят две копейки
               lambda m: f"{number(int(m.group(1)))} {plural(int(m.group(1)), ('рубль', 'рубля', 'рублей'))} "
               f"{number(int(m.group(2)), 'f')} {plural(int(m.group(2)), ('копейка', 'копейки', 'копеек'))}", t)
    t = re.sub(r"(\d+)\s?₽", lambda m: f"{number(int(m.group(1)))} {plural(int(m.group(1)), ('рубль', 'рубля', 'рублей'))}", t)
    t = re.sub(rf"({_NUM})\s?%",
               lambda m: _num_words(m.group(1)) + " " + plural(_last_int(m.group(1)), ("процент", "процента", "процентов")), t)
    while True:  # 1 000 000 -> 1000000
        t2 = re.sub(r"(\d)[\u00a0 ](\d{3})\b", r"\1\2", t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"(^|[\s(])([+−])(\d)", lambda m: m.group(1) + _sign(m.group(2)) + m.group(3), t)
    t = re.sub(r"\b(\d{3,4})\s?(годом|году|года|год|г)(?![А-Яа-яЁё])",  # 2026 год -> две тысячи двадцать шестой год
               lambda m: f"{ordinal(int(m.group(1)), _YEAR_CASE[m.group(2)])} {m.group(2) if m.group(2) != 'г' else 'года'}", t)
    t = re.sub(rf"\b(\d{{1,2}})\s+({_MONTHS})",  # 26 октября -> двадцать шестое октября
               lambda m: f"{ordinal(int(m.group(1)), 'nom_n')} {m.group(2)}" if 1 <= int(m.group(1)) <= 31 else m.group(0), t)
    t = re.sub(r"\bмм\.? рт\.? ?ст\.?", "мм ртутного столба", t)  # давление: «751 мм рт. ст.»
    t = _UNIT_RE.sub(_unit, t)
    t = re.sub(r"[A-Za-z][A-Za-z0-9]*(?:[-'][A-Za-z0-9]+)*", _latin_token, t)
    t = re.sub(_NUM, lambda m: _num_words(m.group(0)), t)
    t = t.replace("№", "номер ").replace("&", " и ").replace("=", " равно ").replace("×", " умножить на ")
    return re.sub(r"\s+", " ", t).strip()
