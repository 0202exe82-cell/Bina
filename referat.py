"""Генератор рефератов и докладов для Бины.

Работает разовыми запросами к модели, поэтому текст реферата не попадает ни в историю разговора,
ни в контекст Бины: она получает обратно только путь к файлу и короткий итог.
Пишется в фоне (Job), Бина в это время отвечает как обычно — только чуть медленнее.

Из Бины:   /реферат тема  (реферат + доклад), /доклад тема, «напиши реферат на тему …»
Отдельно:  py -3.12 referat.py "История Таврического университета в лицах" --жанр оба
Данные для титульного листа — в referat_profile.json рядом с данными Бины (/реферат профиль).
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import paths
import storage

NUM_CTX = 8192      # при запуске из Бины берётся её значение — иначе Ollama перезагрузит модель
KEEP_ALIVE = "10m"
ASK: Optional[Callable] = None   # Бина подставляет сюда свой разовый запрос к модели (engine.ask_once)

# Профиль по умолчанию; свои значения — в referat_profile.json (команда /реферат профиль поле значение).
PROFILE_DEFAULT = {
    "фио": "",
    "класс": "",
    "школа": "",
    "город": "",
    "год": time.strftime("%Y"),
    "руководитель": "",
    "должность_руководителя": "",
    "предмет": "",
    "шапка": [],          # строки сверху титула (конференция, оргкомитет) — для конкурсных работ
    "секция": "",
    "главы": 5,           # сколько глав просить у модели
    "абзацев_в_пункте": 2,
    "папка": "",          # куда класть готовые файлы; пусто — «Рефераты» на рабочем столе
}
PROFILE_FIELDS = tuple(k for k in PROFILE_DEFAULT if k != "шапка")


def profile_file() -> Path:
    return paths.DATA / "referat_profile.json"


def out_dir(profile: dict) -> Path:
    if profile.get("папка"):
        return Path(profile["папка"]).expanduser()
    desk = Path.home() / "Desktop"
    return (desk if desk.is_dir() else paths.DATA) / "Рефераты"


class Cancelled(Exception):
    pass


# ─────────────────────────────── модель ───────────────────────────────

THINK_TAGS = re.compile(r"<think>.*?</think>", re.S)


def model_name() -> str:
    """Для запуска без Бины: та же модель, что в её настройках."""
    try:
        s = json.loads((paths.DATA / "settings.json").read_text(encoding="utf-8"))
        return s.get("model_ru") or "qwen2.5:7b-instruct"
    except (OSError, ValueError):
        return "qwen2.5:7b-instruct"


def ask(system: str, prompt: str, fmt: str = "", temperature: float = 0.4) -> str:
    """Разовый запрос: без истории, каждый раз чистый контекст."""
    if ASK is not None:
        return ASK(system, prompt, fmt=fmt, temperature=temperature)
    import ollama
    kw = {"format": fmt} if fmt else {}
    r = ollama.chat(model=model_name(),
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    options={"num_ctx": NUM_CTX, "temperature": temperature}, keep_alive=KEEP_ALIVE, **kw)
    return THINK_TAGS.sub("", r["message"]["content"]).strip()


SYS = ("Ты пишешь школьные учебные работы на русском языке. Пиши научным стилем, "
       "без обращений к читателю, без списков и без markdown-разметки — только связные абзацы. "
       "Не выдумывай конкретные даты, цифры, имена и цитаты, если не уверен: пиши общими формулировками.")


def _clean(text: str) -> str:
    """Убираем то, что модель всё же добавляет: markdown, заголовки, звёздочки."""
    text = re.sub(r"^\s*#+\s*", "", text, flags=re.M)
    text = text.replace("**", "").replace("__", "")
    return text.strip()


# ─────────────────────────────── план ───────────────────────────────

def _json(raw: str) -> dict:
    try:
        v = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw or "", re.S)
        v = json.loads(m.group(0)) if m else {}
    return v if isinstance(v, dict) else {}


def make_plan(topic: str, chapters: int = 5, progress=print) -> dict:
    """Запрос 1: тема → структура работы. Дальше план — единственное, что видит модель целиком."""
    progress("Составляю план")
    raw = ask(
        SYS + " Отвечай строго одним объектом JSON без пояснений.",
        f'Тема учебной работы: «{topic}».\n'
        f'Составь план реферата из {chapters} глав. Верни JSON такого вида:\n'
        '{"цель": "одно предложение", "задачи": ["...", "..."], '
        '"объект": "одно предложение", "предмет": "одно предложение", '
        '"ключевые_слова": ["...", "..."], '
        '"главы": [{"название": "...", "пункты": ["...", "..."]}]}\n'
        'В каждой главе 2–4 пункта. Названия глав без слова «Глава» и без номера.',
        fmt="json")
    plan = _json(raw)
    chs = [c for c in plan.get("главы") or [] if isinstance(c, dict) and c.get("название")]
    if not chs:
        raise RuntimeError("модель не вернула главы — попробуй переформулировать тему")
    plan["главы"] = chs
    progress(f"План готов: {chapters_word(len(chs))}")
    return plan


# ─────────────────────────────── текст ───────────────────────────────

def chapters_word(n: int) -> str:
    k = n % 100
    word = "глав" if 11 <= k <= 14 else {1: "глава", 2: "главы", 3: "главы", 4: "главы"}.get(n % 10, "глав")
    return f"{n} {word}"


def plan_brief(plan: dict) -> str:
    """Короткая выжимка плана — её и только её модель видит при написании каждой главы."""
    rows = [f"{i}. {ch.get('название', '')}" for i, ch in enumerate(plan["главы"], 1)]
    return "Структура работы:\n" + "\n".join(rows)


def write_item(topic: str, plan: dict, chapter: str, item: str, paras: int) -> str:
    """Запрос на один пункт главы. Предыдущие пункты и главы в контекст не передаются."""
    return _clean(ask(SYS,
                      f'Тема работы: «{topic}».\n{plan_brief(plan)}\n\n'
                      f'Сейчас пишешь главу «{chapter}», пункт «{item}».\n'
                      f'Напиши {paras} абзаца связного текста строго по этому пункту. '
                      f'Не повторяй название пункта и не пиши заголовков. '
                      f'Не затрагивай содержание других глав.'))


def write_chapter(topic: str, plan: dict, ch: dict, paras: int, progress=print) -> list:
    """Глава → список (подзаголовок, текст). Каждый пункт — отдельный запрос."""
    out = []
    items = [i for i in ch.get("пункты") or [] if isinstance(i, str) and i.strip()] or [ch.get("название", "")]
    for item in items:
        progress(f"  пункт: {item}")
        out.append((item, write_item(topic, plan, ch.get("название", ""), item, paras)))
    return out


def write_intro(topic: str, plan: dict) -> str:
    задачи = "\n".join(f"- {z}" for z in plan.get("задачи", []) if isinstance(z, str))
    body = _clean(ask(SYS,
                      f'Тема работы: «{topic}».\n{plan_brief(plan)}\n\n'
                      'Напиши введение: 2 абзаца об актуальности темы. '
                      'Цель, задачи, объект и предмет не пиши — они будут добавлены отдельно.'))
    parts = [body, f'Цель работы: {plan.get("цель", "")}']
    if задачи:
        parts.append("Достижение поставленной цели обусловило необходимость решения таких задач:\n" + задачи)
    if plan.get("объект"):
        parts.append(f'Объектом исследования является {str(plan["объект"]).rstrip(".").lower()}.')
    if plan.get("предмет"):
        parts.append(f'Предметом исследования является {str(plan["предмет"]).rstrip(".").lower()}.')
    return "\n".join(parts)


def write_conclusion(topic: str, plan: dict) -> str:
    return _clean(ask(SYS,
                      f'Тема работы: «{topic}».\n{plan_brief(plan)}\n\n'
                      f'Цель работы была такая: {plan.get("цель", "")}\n'
                      'Напиши заключение: 3 абзаца с выводами по работе в целом, '
                      'без новых фактов и без цифр.'))


def write_theses(topic: str, plan: dict) -> str:
    return _clean(ask(SYS,
                      f'Тема работы: «{topic}».\n{plan_brief(plan)}\n\n'
                      'Напиши тезисы работы: один абзац 5–7 предложений — о чём работа и какие выводы.'))


# ─────────────────────────────── доклад ───────────────────────────────

def make_doklad(topic: str, plan: dict, profile: dict, chapters: list, progress=print) -> str:
    """Текст выступления на 3–5 минут с пометками «СЛАЙД N».

    Модель видит не весь реферат, а только план и первый абзац каждой главы.
    """
    progress("Пишу доклад")
    digest = []
    for i, (ch, body) in enumerate(zip(plan["главы"], chapters), 1):
        first = body[0][1].split("\n")[0] if body else ""
        digest.append(f'{i}. {ch.get("название", "")}: {first[:400]}')
    body = _clean(ask(SYS + " Это текст для чтения вслух, поэтому пиши простыми фразами.",
                      f'Тема: «{topic}».\nКраткое содержание работы по главам:\n' + "\n".join(digest) +
                      '\n\nНапиши текст выступления на конференции на 3–4 минуты по этой работе. '
                      'Перед каждой новой смысловой частью поставь отдельной пометкой «СЛАЙД N» '
                      '(нумерация со СЛАЙДА 2, первый слайд титульный). '
                      'Не пиши приветствие и не пиши слова благодарности в конце — они добавляются отдельно.'))
    фио = profile.get("фио", "").split()
    имя = " ".join(фио[:2])
    head = "Добрый день" + (f", меня зовут {имя}." if имя else ".")
    if profile.get("класс") and profile.get("школа"):
        head += f' Я ученик {profile["класс"]} класса {profile["школа"]}.'
    head += (f" Вашему вниманию предлагается доклад на тему: {topic}.\n"
             "На СЛАЙДЕ 2 представлены цель, объект, предмет и задачи исследования.")
    return f"{head}\n{body}\n\nСпасибо за внимание, доклад окончен."


# ─────────────────────────────── оформление (python-docx) ───────────────────────────────

def docx_available() -> bool:
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


def _setup(doc) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(14)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    pf = st.paragraph_format
    pf.line_spacing = 1.5
    pf.space_after = Pt(0)
    pf.first_line_indent = Cm(1.25)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    for s in doc.sections:
        s.left_margin, s.right_margin = Cm(3), Cm(1.5)
        s.top_margin, s.bottom_margin = Cm(2), Cm(2)


def _p(doc, text="", *, center=False, bold=False, indent=True, caps=False, size=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    p = doc.add_paragraph()
    r = p.add_run(text.upper() if caps else text)
    r.bold = bold
    if size:
        r.font.size = Pt(size)
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if center or not indent:
        p.paragraph_format.first_line_indent = Cm(0)
    return p


def _page_numbers(doc) -> None:
    """Номера страниц по центру внизу."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    p = doc.sections[0].footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    p._p.append(fld)


def _toc(doc) -> None:
    """Поле «Содержание»: Word подставит страницы при обновлении (F9 / «Обновить поле»)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Cm(0)
    r = p.add_run()
    beg = OxmlElement("w:fldChar")
    beg.set(qn("w:fldCharType"), "begin")
    ins = OxmlElement("w:instrText")
    ins.set(qn("xml:space"), "preserve")
    ins.text = r'TOC \o "1-2" \h \z \u'
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    txt = OxmlElement("w:t")
    txt.text = "Обновите поле: правой кнопкой по содержанию → «Обновить поле»"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (beg, ins, sep, txt, end):
        r._r.append(el)


def _title_page(doc, topic: str, profile: dict) -> None:
    for line in profile.get("шапка") or []:
        _p(doc, line, center=True)
    if profile.get("шапка"):
        _p(doc)
    if profile.get("секция"):
        _p(doc, f'Секция: «{profile["секция"]}»', center=True)
    if profile.get("предмет"):
        _p(doc, "По предмету", center=True)
        _p(doc, f'«{profile["предмет"]}»', center=True)
    for _ in range(4):
        _p(doc)
    _p(doc, "Тема исследования:", center=True)
    _p(doc, f'«{topic}»', center=True, bold=True, caps=True)
    for _ in range(3):
        _p(doc)
    if profile.get("фио"):
        _p(doc, profile["фио"], center=True)
    who = ", ".join(x for x in (profile.get("класс"), profile.get("школа")) if x)
    if who:
        _p(doc, who, center=True)
    if profile.get("руководитель"):
        _p(doc)
        _p(doc, "Научный руководитель:", center=True)
        _p(doc, profile["руководитель"], center=True)
        if profile.get("должность_руководителя"):
            _p(doc, profile["должность_руководителя"], center=True)
    for _ in range(4):
        _p(doc)
    place = ", ".join(x for x in (profile.get("город"), str(profile.get("год") or "")) if x)
    if place:
        _p(doc, place, center=True)


def _heading(doc, text: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt, RGBColor
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    p = doc.add_heading(level=1)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(text.upper())
    r.font.name = "Times New Roman"
    r.font.size = Pt(14)
    r.bold = True
    r.font.color.rgb = RGBColor(0, 0, 0)  # add_heading красит в синий — возвращаем чёрный


def _body(doc, text: str) -> None:
    for para in (t.strip() for t in text.split("\n")):
        if para:
            _p(doc, para)


def _free_path(folder: Path, name: str) -> Path:
    """Не перезаписываем прошлый вариант: «… (2).docx», «… (3).docx»."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.docx"
    k = 2
    while path.exists():
        path = folder / f"{name} ({k}).docx"
        k += 1
    return path


def build_referat(topic: str, profile: dict, plan: dict, theses: str, intro: str,
                  chapters: list, conclusion: str, sources: list) -> Path:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    doc = Document()
    _setup(doc)
    _page_numbers(doc)
    _title_page(doc, topic, profile)

    _heading(doc, "Тезисы")
    _body(doc, theses)
    if plan.get("ключевые_слова"):
        _p(doc, "Ключевые слова: " + ", ".join(str(k) for k in plan["ключевые_слова"]) + ".")

    _heading(doc, "Содержание")
    _toc(doc)

    _heading(doc, "Введение")
    _body(doc, intro)

    for i, (ch, body) in enumerate(zip(plan["главы"], chapters), 1):
        _heading(doc, f'Глава {i}. {ch.get("название", "")}')
        for item, text in body:
            _p(doc, item, bold=True, indent=False)
            _body(doc, text)

    _heading(doc, "Заключение")
    _body(doc, conclusion)

    _heading(doc, "Список использованных источников")
    for i, s in enumerate(sources, 1):
        p = _p(doc, f"{i}. {s}", indent=False)
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT

    path = _free_path(out_dir(profile), f"РЕФЕРАТ {safe(topic)}")
    doc.save(path)
    return path


def build_doklad(topic: str, profile: dict, text: str) -> Path:
    from docx import Document
    doc = Document()
    _setup(doc)
    _p(doc, "Доклад", center=True, bold=True)
    _p(doc)
    _body(doc, text)
    path = _free_path(out_dir(profile), f"ДОКЛАД {safe(topic)}")
    doc.save(path)
    return path


def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\n\r\t]', "", name)[:80].strip(" .") or "без названия"


# ─────────────────────────────── профиль ───────────────────────────────

def load_profile(**over) -> dict:
    p = dict(PROFILE_DEFAULT)
    f = profile_file()
    if f.exists():
        try:
            p.update(json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            pass
    p.update({k: v for k, v in over.items() if v})
    return p


def set_profile(field: str, value: str) -> str:
    field = field.strip().lower().replace(" ", "_")
    if field not in PROFILE_FIELDS:
        return "[такого поля нет. Поля: " + ", ".join(PROFILE_FIELDS) + "]"
    p = load_profile()
    if field in ("главы", "абзацев_в_пункте"):
        if not value.strip().isdigit() or not 1 <= int(value) <= (10 if field == "главы" else 5):
            return "[нужно число: глав от 1 до 10, абзацев в пункте от 1 до 5]"
        p[field] = int(value)
    else:
        p[field] = value.strip()
    f = profile_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    storage.save_text(f, json.dumps(p, ensure_ascii=False, indent=2))
    return f"[{field}: {p[field] if p[field] != '' else '(пусто)'}]"


def profile_text() -> str:
    p = load_profile()
    rows = [f"{k}: {p[k] if p[k] not in ('', None) else '—'}" for k in PROFILE_FIELDS]
    if p.get("шапка"):
        rows.append("шапка: " + " / ".join(p["шапка"]))
    rows.append(f"файлы кладу в: {out_dir(p)}")
    return ("Титульный лист реферата:\n" + "\n".join(rows) +
            "\n\nПоменять: /реферат профиль руководитель Иванова Анна Петровна · шапку титула — в "
            f"{profile_file()}")


# ─────────────────────────────── сборка ───────────────────────────────

def generate(topic: str, жанр: str = "оба", progress=print, **over) -> dict:
    """Главная точка входа. Возвращает {"реферат": путь, "доклад": путь, "итог": строка, ...}."""
    profile = load_profile(**over)
    plan = make_plan(topic, int(profile["главы"]), progress)

    chapters = []
    for i, ch in enumerate(plan["главы"], 1):
        progress(f'Глава {i} из {len(plan["главы"])}: {ch.get("название", "")}')
        chapters.append(write_chapter(topic, plan, ch, int(profile["абзацев_в_пункте"]), progress))

    res: dict = {"главы": len(plan["главы"])}
    if жанр in ("реферат", "оба"):
        progress("Пишу введение, тезисы и заключение")
        theses = write_theses(topic, plan)
        intro = write_intro(topic, plan)
        concl = write_conclusion(topic, plan)
        res["реферат"] = build_referat(topic, profile, plan, theses, intro, chapters, concl,
                                       ["Источники подобрать самостоятельно: "
                                        "модель не проверяет существование книг и ссылок."])
    if жанр in ("доклад", "оба"):
        speech = make_doklad(topic, plan, profile, chapters, progress)
        res["доклад"] = build_doklad(topic, profile, speech)

    words = sum(len(t.split()) for body in chapters for _, t in body)
    res["слов"] = words
    tips = []
    if "реферат" in res:
        tips.append("содержание в Word обнови (правой кнопкой → «Обновить поле»), список источников заполни сам")
    tips.append("факты, даты и имена проверь — модель могла ошибиться")
    res["итог"] = f'{chapters_word(len(plan["главы"]))}, примерно {words} слов. Что сделать: ' + "; ".join(tips) + "."
    return res


class Job:
    """Реферат в фоне. Бина в это время разговаривает; /реферат стоп — остановить между запросами."""

    def __init__(self, topic: str, жанр: str, notify: Callable[[str], None], done: Callable[[dict], None]):
        self.topic, self.жанр = topic, жанр
        self.notify, self.done = notify, done
        self.stage = "начинаю"
        self.started = time.time()
        self.stop = threading.Event()
        self.result: Optional[dict] = None
        self.error = ""
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Job":
        self.thread.start()
        return self

    @property
    def running(self) -> bool:
        return self.thread.is_alive()

    def _progress(self, msg: str) -> None:
        if self.stop.is_set():
            raise Cancelled()
        self.stage = msg.strip()
        if not msg.startswith("  "):   # пункты глав в окно не шлём — только главы и этапы
            self.notify(msg)

    def _run(self) -> None:
        try:
            self.result = generate(self.topic, self.жанр, self._progress)
        except Cancelled:
            self.error = "остановлено"
        except Exception as e:  # noqa: BLE001 — сообщим в окно
            self.error = str(e) or e.__class__.__name__
        self.done({"topic": self.topic, "result": self.result, "error": self.error,
                   "minutes": (time.time() - self.started) / 60})

    def status(self) -> str:
        mins = (time.time() - self.started) / 60
        return f"пишу «{self.topic}»: {self.stage} (идёт {mins:.0f} мин)"


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print('Использование: py -3.12 referat.py "тема работы" [--жанр реферат|доклад|оба]')
        sys.exit(1)
    жанр = "оба"
    if "--жанр" in args:
        i = args.index("--жанр")
        жанр = args[i + 1]
        args = args[:i] + args[i + 2:]
    out = generate(" ".join(args), жанр)
    for k in ("реферат", "доклад"):
        if k in out:
            print(f"{k}: {out[k]}")
    print(out["итог"])
