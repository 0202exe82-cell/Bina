"""Формулы вслух: LaTeX из ответа превращается в то, как формулу читают на уроке.

  $x = x_0 + v_0 t - \\frac{a t^2}{2}$  →  «икс равно икс нулевое плюс вэ нулевое на тэ минус а на тэ квадрат на два»
  $\\ce{2H2 + O2 -> 2H2O}$              →  «два аш два плюс о два даёт два аш два о»

Правила чтения (как их читают вслух):
  * латинские буквы — русскими названиями (x — икс, v — вэ, t — тэ), греческие — по-гречески (альфа, дельта);
  * числовой индекс — порядковым словом в среднем роде: x_0 — «икс нулевое», v_1 — «вэ первое»;
  * умножение (рядом стоящие множители, \\cdot, \\times) — «на»; простая дробь — «… на …»
    (\\frac{at^2}{2} → «а на тэ квадрат на два»); громоздкая — «дробь: …, делённое на …»;
  * степени: 2 — «квадрат», 3 — «куб», иначе «в степени …»; \\sqrt — «корень из …».
Без сторонних библиотек: небольшой разбор LaTeX вручную; незнакомые команды просто пропускаются.
"""
from __future__ import annotations

import re

LATIN = {"a": "а", "b": "бэ", "c": "цэ", "d": "дэ", "e": "е", "f": "эф", "g": "жэ", "h": "аш", "i": "и",
         "j": "йот", "k": "ка", "l": "эль", "m": "эм", "n": "эн", "o": "о", "p": "пэ", "q": "ку", "r": "эр",
         "s": "эс", "t": "тэ", "u": "у", "v": "вэ", "w": "дубль-вэ", "x": "икс", "y": "игрек", "z": "зэт"}
GREEK = {"alpha": "альфа", "beta": "бета", "gamma": "гамма", "delta": "дельта", "epsilon": "эпсилон",
         "varepsilon": "эпсилон", "zeta": "дзета", "eta": "эта", "theta": "тэта", "vartheta": "тэта", "iota": "йота",
         "kappa": "каппа", "lambda": "лямбда", "mu": "мю", "nu": "ню", "xi": "кси", "pi": "пи", "rho": "ро",
         "sigma": "сигма", "tau": "тау", "upsilon": "ипсилон", "phi": "фи", "varphi": "фи", "chi": "хи",
         "psi": "пси", "omega": "омега"}
ORD_NEUT = {"0": "нулевое", "1": "первое", "2": "второе", "3": "третье", "4": "четвёртое", "5": "пятое",
            "6": "шестое", "7": "седьмое", "8": "восьмое", "9": "девятое", "10": "десятое"}
ORD_FEM = {"2": "квадрат", "3": "куб", "4": "четвёртой", "5": "пятой", "6": "шестой", "7": "седьмой",
           "8": "восьмой", "9": "девятой", "10": "десятой", "-1": "минус первой", "-2": "минус второй",
           "n": "эн", "k": "ка", "x": "икс"}
ONES = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять",
        "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать",
        "восемнадцать", "девятнадцать"]
TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
HUND = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
WORD_CMDS = {"cdot": "на", "times": "на", "div": "делить на", "pm": "плюс-минус", "mp": "минус-плюс",
             "approx": "примерно равно", "neq": "не равно", "ne": "не равно", "le": "меньше или равно",
             "leq": "меньше или равно", "ge": "больше или равно", "geq": "больше или равно", "lt": "меньше",
             "gt": "больше", "to": "стремится к", "rightarrow": "даёт", "infty": "бесконечность",
             "sin": "синус", "cos": "косинус", "tan": "тангенс", "tg": "тангенс", "cot": "котангенс",
             "ctg": "котангенс", "ln": "натуральный логарифм", "log": "логарифм", "lg": "десятичный логарифм",
             "exp": "экспонента", "lim": "предел", "sum": "сумма", "int": "интеграл", "partial": "частная",
             "degree": "градусов", "circ": "градусов", "propto": "пропорционально", "Rightarrow": "следовательно",
             "nabla": "набла", "hbar": "аш с чертой", "ldots": "и так далее", "dots": "и так далее"}
SYMBOLS = {"+": "плюс", "-": "минус", "−": "минус", "=": "равно", "<": "меньше", ">": "больше", "/": "на",
           "*": "на", "·": "на", "×": "на", "±": "плюс-минус", "≈": "примерно равно", "≤": "меньше или равно",
           "≥": "больше или равно", "→": "даёт", "%": "процентов", "'": "штрих", "!": "факториал"}
SKIP_CMDS = {"left", "right", "displaystyle", "quad", "qquad", ",", ";", ":", "!", " ", "big", "Big", "bigg",
             "limits", "mathrm", "mathbf", "mathit", "boldsymbol", "operatorname"}
SUB_WORDS = {"max": "макс", "min": "мин", "avg": "среднее", "cp": "среднее", "ср": "среднее", "ok": "о ка",
             "tr": "трения", "x": "икс"}
PREFIX = {"дельта", "вектор", "корень из", "синус", "косинус", "тангенс", "котангенс", "логарифм",
          "натуральный логарифм", "десятичный логарифм", "предел", "сумма", "интеграл"}
OPS = {"плюс", "минус", "равно", "на", "делить на", "плюс-минус", "минус-плюс", "примерно равно", "не равно",
       "меньше", "больше", "меньше или равно", "больше или равно", "даёт", "стремится к", "следовательно",
       "пропорционально"}


def number(s: str) -> str:
    """Число словами: целые до 999 999, дробная часть цифрами-словами («три целых четырнадцать»)."""
    s = s.replace(",", ".")
    if "." in s:
        a, b = s.split(".", 1)
        return f"{number(a or '0')} целых {number(b.lstrip('0') or '0') if len(b) <= 3 else ' '.join(number(c) for c in b)}"
    if not s.isdigit():
        return s
    n = int(s)
    if n < 20:
        return ONES[n]
    if n < 100:
        return (TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")).strip()
    if n < 1000:
        return (HUND[n // 100] + (" " + number(str(n % 100)) if n % 100 else "")).strip()
    if n < 1_000_000:
        th, rest = divmod(n, 1000)
        w = number(str(th))
        w = re.sub(r"один$", "одна", re.sub(r"два$", "две", w))
        tail = th % 100
        unit = ("тысяч" if 11 <= tail <= 14 else "тысяча" if th % 10 == 1 else
                "тысячи" if 2 <= th % 10 <= 4 else "тысяч")
        return f"{w} {unit}" + (" " + number(str(rest)) if rest else "")
    return " ".join(ONES[int(c)] for c in s)


# ---------- разбор ----------

TOKEN = re.compile(r"\\[a-zA-Z]+|\\.|\d+(?:[.,]\d+)?|[a-zA-Z]|[{}^_()\[\]]|\S")


class _P:
    def __init__(self, src: str):
        self.src = src
        ms = list(TOKEN.finditer(src))
        self.t = [m.group() for m in ms]
        self.spans = [m.span() for m in ms]
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def group(self) -> list:
        """Аргумент команды: {…} или один токен. Возвращает список «атомов» (каждый — список слов)."""
        if self.peek() == "{":
            self.take()
            return self.seq("}")
        a = self.atom()
        return [a] if a else []

    def raw_group(self) -> str:
        """Исходный текст аргумента как есть, с пробелами (для \\ce и \\text)."""
        if self.peek() != "{":
            return self.take() or ""
        start = self.spans[self.i][1]
        self.take()
        depth = 1
        while self.peek() is not None:
            j = self.i
            tok = self.take()
            depth += tok == "{"
            depth -= tok == "}"
            if depth == 0:
                return self.src[start:self.spans[j][0]]
        return self.src[start:]

    def seq(self, end: str | None = None) -> list:
        items = []
        while self.peek() is not None and self.peek() != end:
            a = self.atom()
            if a is not None:
                items.append(a)
        if end and self.peek() == end:
            self.take()
        return items

    def atom(self):
        tok = self.take()
        if tok is None:
            return None
        words: list
        if tok == "{":
            words = join(self.seq("}"))
        elif tok in ("}", "(", ")", "[", "]"):
            return None
        elif tok.startswith("\\"):
            name = tok[1:]
            if name in SKIP_CMDS:
                return None
            if name in ("frac", "dfrac", "tfrac"):
                num, den = self.group(), self.group()
                if len(num) <= 2 and len(den) <= 2:
                    words = join(num) + ["на"] + join(den)
                else:
                    words = ["дробь:"] + join(num) + [", делённое на"] + join(den) + [","]
            elif name == "sqrt":
                deg = None
                if self.peek() == "[":
                    self.take()
                    deg = self.seq("]")
                words = (["корень", "степени"] + join(deg) + ["из"] if deg else ["корень из"]) + join(self.group())
            elif name in ("text", "mathrm", "textrm", "operatorname"):
                words = [self.raw_group()]
            elif name == "vec":
                words = ["вектор"] + join(self.group())
            elif name in GREEK:
                words = [GREEK[name]]
            elif name.lower() in GREEK:
                words = [GREEK[name.lower()]]
            elif name in WORD_CMDS:
                words = [WORD_CMDS[name]]
            elif name == "ce":
                words = chem(self.raw_group())
            else:
                return None
        elif tok.isdigit() or re.fullmatch(r"\d+[.,]\d+", tok):
            words = [number(tok)]
        elif re.fullmatch(r"[a-zA-Z]", tok):
            words = [LATIN[tok.lower()]]
        elif tok in SYMBOLS:
            words = [SYMBOLS[tok]]
        elif tok in ("^", "_"):
            return None
        else:
            words = [tok] if re.match(r"[а-яёА-ЯЁ]", tok) else []
        # индексы и степени, которые стоят после атома
        while self.peek() in ("_", "^"):
            kind = self.take()
            if kind == "_":
                if self.peek() == "{" and re.match(r"\{[a-zA-Z]{2,}\}", self.src[self.spans[self.i][0]:]):
                    word = self.raw_group()
                    words.append(SUB_WORDS.get(word.lower(), " ".join(LATIN.get(c.lower(), c) for c in word)))
                    continue
                sub = self.group()
                flat = " ".join(join(sub))
                raw = "".join(w for a in sub for w in a)
                words += [ORD_NEUT.get(_digits(sub), flat)] if raw else []
            else:
                sup = self.group()
                key = _digits(sup)
                if key in ("2", "3"):
                    words.append(ORD_FEM[key])
                elif key in ORD_FEM:
                    words += ["в", ORD_FEM[key]]
                else:
                    words += ["в степени"] + join(sup)
        return words


def _digits(atoms: list) -> str:
    """Исходный текст простого индекса/степени («0», «2», «-1», «n») для таблиц."""
    words = [w for a in atoms for w in a]
    rev = {v: k for k, v in LATIN.items()}
    nums = {w: str(i) for i, w in enumerate(ONES)}
    out = []
    for w in words:
        if w in nums:
            out.append(nums[w])
        elif w == "минус":
            out.append("-")
        elif w in rev:
            out.append(rev[w])
        else:
            return " ".join(words)
    return "".join(out)


def join(atoms: list | None) -> list:
    """Атомы подряд: между двумя множителями без знака ставим «на» (v_0 t → «вэ нулевое на тэ»)."""
    out: list = []
    prev_operand = False
    for a in atoms or []:
        if not a:
            continue
        is_op = " ".join(a) in OPS or a[0] in OPS
        if prev_operand and not is_op and not a[0].startswith(("в степени", "дробь", ",")):
            if out and out[-1] not in OPS:
                out.append("на")
        out += a
        prev_operand = not is_op and a[-1] not in OPS and a[-1] not in PREFIX
    return out


def speak_tex(src: str) -> str:
    words = join(_P(src).seq())
    text = " ".join(w for w in words if w).replace(" ,", ",")
    text = re.sub(r"\bна на\b", "на", text)
    text = re.sub(r",\s*,", ",", text)
    return re.sub(r"\s+", " ", text).strip(" ,")


# ---------- химия (\ce{…}) ----------

ELEMENTS = {"H": "аш", "O": "о", "C": "цэ", "N": "эн", "S": "эс", "P": "пэ", "K": "калий", "I": "йод",
            "F": "фтор", "B": "бор", "Fe": "феррум", "Ca": "кальций", "Na": "натрий", "Cl": "хлор", "Cu": "купрум",
            "Ag": "аргентум", "Mg": "магний", "Al": "алюминий", "Zn": "цинк", "Ba": "барий", "Si": "силициум",
            "Mn": "марганец", "Pb": "плюмбум", "Hg": "гидраргирум", "Au": "аурум", "Sn": "станнум", "Br": "бром",
            "Li": "литий", "Cr": "хром", "Ni": "никель", "Co": "кобальт", "He": "гелий", "Ne": "неон",
            "Ar": "аргон", "Sr": "стронций", "Ti": "титан", "W": "вольфрам", "U": "уран", "Pt": "платина",
            "Be": "бериллий", "Se": "селен", "As": "арсеникум", "Sb": "стибиум", "Bi": "висмут", "Cs": "цезий",
            "Rb": "рубидий", "Ra": "радий", "Rn": "радон", "Kr": "криптон", "Xe": "ксенон", "Ge": "германий",
            "Ga": "галлий", "V": "ванадий", "Mo": "молибден", "Cd": "кадмий", "Os": "осмий", "Ir": "иридий"}
TIMES = {2: "дважды", 3: "трижды", 4: "четырежды"}
CHEM_TOKEN = re.compile(r"\^\{?([0-9]*[+-])\}?|([A-Z][a-z]?)(\d*)|\((.*?)\)(\d*)|([+-])$|(\d+)")


def _chem_formula(part: str) -> list:
    out = []
    m = re.match(r"^(\d+)(?=[A-Z(])", part)  # коэффициент перед формулой: 2H2O
    if m:
        out.append(number(m.group(1)))
        part = part[m.end():]
    for charge, el, cnt, inner, gcnt, tail_charge, digits in CHEM_TOKEN.findall(part):
        if charge or tail_charge:
            c = charge or tail_charge
            n, sign = c[:-1], c[-1]
            out += ([number(n)] if n else []) + ["плюс" if sign == "+" else "минус"]
        elif el:
            out.append(ELEMENTS.get(el, " ".join(LATIN.get(ch.lower(), ch) for ch in el)))
            if cnt:
                out.append(number(cnt))
        elif inner:
            out += _chem_formula(inner)
            if gcnt:
                out.append(TIMES.get(int(gcnt), number(gcnt) + " раз"))
        elif digits:
            out.append(number(digits))
    return out


def chem(src: str) -> list:
    """\\ce{…}: «2H2 + O2 -> 2H2O» → «два аш два плюс о два даёт два аш два о»."""
    out = []
    for part in re.split(r"\s+", src.strip()):
        if not part:
            continue
        if part == "+":
            out.append("плюс")
        elif part in ("->", "→", "="):
            out.append("даёт")
        elif part in ("<=>", "<->", "⇄"):
            out.append("обратимо даёт")
        elif part in ("^", "v"):
            out.append("газ" if part == "^" else "осадок")
        else:
            out += _chem_formula(part)
    return out


# ---------- в тексте ответа ----------

MATH = re.compile(r"\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?=[^\s$\d])((?:\\\$|[^$\n])+?)\$(?!\d)")


def speak_all(text: str) -> str:
    """Заменяет формулы в тексте на их чтение вслух."""
    def sub(m):
        src = next(g for g in m.groups() if g is not None)
        try:
            spoken = speak_tex(src)
        except Exception:
            spoken = ""
        return f" {spoken} " if spoken else " (формула на экране) "
    return MATH.sub(sub, text or "")


def balanced(text: str) -> bool:
    """Нет незакрытой формулы: озвучку нельзя резать посреди $…$."""
    t = re.sub(r"(?<=\d)\$(?=[\s.,!?;:)]|$)", "", text.replace("\\$", ""))  # «5$» — деньги, не формула
    return t.count("$") % 2 == 0 and t.count("\\(") <= t.count("\\)") and t.count("\\[") <= t.count("\\]")
