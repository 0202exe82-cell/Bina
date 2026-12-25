"""Зрение Бины: фото, экран, буфер обмена и документы — через локальную vision-модель Ollama.

Что здесь есть:
  * prepare()            — любая картинка → уменьшенный JPEG (быстрее и дешевле для модели);
  * grab_screen/clipboard — откуда брать кадр;
  * ask()                — картинка + вопрос → ответ модели (Ollama, всё на этом компьютере);
  * parse_document(), write_xlsx() — текст и таблицы с фото документа, таблицы в .xlsx.

Тяжёлые библиотеки (PIL) подключаются внутри функций: без них Бина работает как раньше.
Модель вызывается через переданную функцию chat — это нужно для тестов и чтобы модуль не зависел от engine.
"""
from __future__ import annotations

import io
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

MAX_SIDE = 1280          # длинная сторона картинки перед отправкой модели
JPEG_QUALITY = 85
MAX_FILE_MB = 25         # файл больше не открываем: это почти наверняка не фото
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tif", ".tiff")



class VisionError(Exception):
    """Понятная пользователю причина, почему посмотреть не получилось."""


# ---------- кадры ----------

def _pil():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise VisionError("нужна библиотека pillow: запусти _claude\\3_update.bat или pip install pillow") from exc
    return Image, ImageOps


def prepare(src, max_side: int = MAX_SIDE) -> bytes:
    """Путь, байты или PIL-картинка → JPEG не больше max_side по длинной стороне."""
    Image, ImageOps = _pil()
    try:
        if hasattr(src, "convert"):
            img = src
        elif isinstance(src, (bytes, bytearray)):
            img = Image.open(io.BytesIO(bytes(src)))
        else:
            p = Path(str(src).strip().strip('"'))
            if not p.is_file():
                raise VisionError(f"нет такого файла: {p}")
            if p.suffix.lower() not in IMAGE_EXT:
                raise VisionError(f"это не картинка ({p.suffix or 'без расширения'}): {p.name}")
            if p.stat().st_size > MAX_FILE_MB * 2**20:
                raise VisionError(f"файл больше {MAX_FILE_MB} МБ: {p.name}")
            img = Image.open(p)
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_side:
            k = max_side / max(w, h)
            img = img.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=JPEG_QUALITY)
        return out.getvalue()
    except VisionError:
        raise
    except Exception as exc:  # битый файл, неподдерживаемый формат
        raise VisionError(f"не получилось открыть картинку: {exc}") from exc


def grab_screen() -> bytes:
    _pil()
    try:
        from PIL import ImageGrab
        return prepare(ImageGrab.grab(all_screens=False))
    except VisionError:
        raise
    except Exception as exc:
        raise VisionError(f"не получилось сделать снимок экрана: {exc}") from exc


def grab_region(bbox) -> bytes:
    """Снимок прямоугольника экрана (left, top, right, bottom), например одного окна; учитывает все мониторы."""
    _pil()
    try:
        from PIL import ImageGrab
        return prepare(ImageGrab.grab(bbox=tuple(int(v) for v in bbox), all_screens=True))
    except VisionError:
        raise
    except Exception as exc:
        raise VisionError(f"не получилось сделать снимок окна: {exc}") from exc


def grab_clipboard() -> bytes:
    _pil()
    try:
        from PIL import ImageGrab
        got = ImageGrab.grabclipboard()
    except Exception as exc:
        raise VisionError(f"не получилось прочитать буфер обмена: {exc}") from exc
    if got is None:
        raise VisionError("в буфере обмена нет картинки (скопируй изображение или сделай скриншот Win+Shift+S)")
    if isinstance(got, list):  # скопировали файл в проводнике
        for name in got:
            if str(name).lower().endswith(IMAGE_EXT):
                return prepare(name)
        raise VisionError("в буфере файл, но не картинка")
    return prepare(got)


def frame_difference(a: bytes | None, b: bytes | None) -> float:
    """Насколько два кадра различаются: средняя разница яркости на уменьшенных копиях, 0..255."""
    if not a or not b:
        return 255.0
    Image, _ = _pil()

    def tiny(x: bytes):
        return Image.open(io.BytesIO(x)).convert("L").resize((48, 36)).tobytes()

    pa, pb = tiny(a), tiny(b)
    return sum(abs(x - y) for x, y in zip(pa, pb)) / max(1, len(pa))


# ---------- вопрос к модели ----------

DESCRIBE_RU = ("Опиши, что на изображении, по-русски, по делу и без вступлений. Если есть текст — прочитай важное. "
               "Не выдумывай то, чего не видно; если что-то неразборчиво, так и скажи.")

DOC_PROMPT = (
    "Ты распознаёшь документ на фотографии. Переписывай текст и цифры ТОЧНО, как напечатано или написано, "
    "ничего не исправляй и не угадывай: что нельзя разобрать, пиши как «?». Ведущие нули в числах сохраняй "
    "(00123 — это 00123). Ответь ТОЛЬКО JSON без пояснений и без markdown:\n"
    '{"title": "название или пусто", "text": "весь текст вне таблиц", '
    '"tables": [{"title": "название таблицы или пусто", "rows": [["ячейка", "ячейка"], ["ячейка", "ячейка"]]}], '
    '"unclear": ["что именно не удалось разобрать"]}\n'
    "Первая строка таблицы — заголовки, если они есть. Если таблиц нет, tables пустой."
)


def ask(image: bytes, question: str, model: str, chat, num_ctx: int = 8192, keep_alive="5m",
        system: str = "", extra: dict | None = None) -> str:
    """Картинка + вопрос → текст ответа. chat — функция вида ollama.chat."""
    if not image:
        raise VisionError("пустая картинка")
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": question, "images": [image]})
    try:
        r = chat(model=model, messages=messages, stream=False,
                 options={"num_ctx": num_ctx, "temperature": 0.2}, keep_alive=keep_alive, **(extra or {}))
    except Exception as exc:
        text = str(exc)
        low = text.lower()
        if "image" in low or "vision" in low or "multimodal" in low or "does not support" in low:
            raise VisionError(f"модель «{model}» не умеет работать с картинками; "
                              "поставь vision-модель (например qwen2.5vl) и укажи её командой /модель-зрения") from exc
        raise VisionError(f"модель не ответила: {text}") from exc
    msg = r["message"] if isinstance(r, dict) else getattr(r, "message", None)
    content = msg["content"] if isinstance(msg, dict) else getattr(msg, "content", "")
    content = re.sub(r"<think>.*?</think>", "", content or "", flags=re.S).strip()
    if not content:
        raise VisionError("модель вернула пустой ответ")
    return content


# ---------- документы ----------

def _json_block(text: str):
    """Достаёт JSON-объект из ответа модели, даже если он в ```-блоке или с пояснением вокруг."""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def _md_tables(text: str) -> list[dict]:
    """Запасной разбор: таблицы в виде | a | b |, если модель не послушалась и ответила не JSON."""
    tables, cur = [], []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            cur.append(cells)
        elif cur:
            tables.append({"title": "", "rows": cur})
            cur = []
    if cur:
        tables.append({"title": "", "rows": cur})
    return tables


def parse_document(answer: str) -> dict:
    """Ответ модели → {"title", "text", "tables": [{"title","rows"}], "unclear": [..]} (поля всегда есть)."""
    data = _json_block(answer)
    out = {"title": "", "text": "", "tables": [], "unclear": []}
    if isinstance(data, dict):
        out["title"] = str(data.get("title") or "").strip()
        out["text"] = str(data.get("text") or "").strip()
        for t in data.get("tables") or []:
            rows = t.get("rows") if isinstance(t, dict) else t
            if not isinstance(rows, list):
                continue
            clean = [[("" if c is None else str(c).strip()) for c in r] for r in rows if isinstance(r, list) and r]
            if clean:
                out["tables"].append({"title": str(t.get("title") or "").strip() if isinstance(t, dict) else "",
                                      "rows": clean})
        u = data.get("unclear") or []
        out["unclear"] = [str(x) for x in u if str(x).strip()] if isinstance(u, list) else [str(u)]
    else:
        out["text"] = answer.strip()
        out["tables"] = _md_tables(answer)
    return out


_NUM = re.compile(r"^[-+]?\d+(?:[.,]\d+)?$")


def cell_value(s: str):
    """Число — числом, всё остальное — текстом. Ведущий ноль («00123», «007») оставляем текстом: это не число,
    а показание счётчика или номер, и 123 вместо 00123 было бы порчей данных."""
    t = (s or "").strip()
    if _NUM.match(t):
        digits = t.lstrip("+-")
        if len(digits) > 1 and digits[0] == "0" and not digits.startswith(("0.", "0,")):
            return t
        try:
            return float(t.replace(",", ".")) if re.search(r"[.,]", t) else int(t)
        except ValueError:
            return t
    return t


def summary_text(doc: dict, limit_rows: int = 12) -> str:
    """Что распознано — коротко, чтобы человек проверил глазами до сохранения."""
    lines = []
    if doc["title"]:
        lines.append(doc["title"])
    if doc["text"]:
        t = doc["text"]
        lines.append(t if len(t) <= 600 else t[:600] + "…")
    for i, tb in enumerate(doc["tables"], 1):
        lines.append(f"Таблица {i}" + (f" «{tb['title']}»" if tb["title"] else "") +
                     f": {len(tb['rows'])} строк, {max(len(r) for r in tb['rows'])} столбцов")
        for r in tb["rows"][:limit_rows]:
            lines.append("  " + " | ".join(r))
        if len(tb["rows"]) > limit_rows:
            lines.append(f"  … ещё {len(tb['rows']) - limit_rows}")
    if doc["unclear"]:
        lines.append("Не разобрала: " + "; ".join(doc["unclear"]))
    return "\n".join(lines) if lines else "ничего не распознано"


def build_xlsx(doc: dict) -> bytes:
    """Таблицы и текст документа → книга .xlsx (байты). Нужна openpyxl."""
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise VisionError("для таблиц нужна библиотека openpyxl (pip install openpyxl)") from exc
    wb = Workbook()
    wb.remove(wb.active)
    used = set()

    def sheet(name: str):
        base = re.sub(r"[\[\]\\/*?:]", " ", name).strip()[:28] or "Лист"
        n, i = base, 2
        while n.lower() in used:
            n, i = f"{base[:25]} {i}", i + 1
        used.add(n.lower())
        return wb.create_sheet(n)

    for i, tb in enumerate(doc["tables"], 1):
        ws = sheet(tb["title"] or f"Таблица {i}")
        for r in tb["rows"]:
            ws.append([cell_value(c) for c in r])
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    c.data_type = "s"   # текст с «=» в начале не должен стать формулой
                    c.number_format = "@"
    if doc["text"] or not doc["tables"]:
        ws = sheet("Текст")
        for line in (doc["text"] or "").splitlines() or [""]:
            ws.append([line])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def safe_name(s: str, default: str = "документ") -> str:
    s = re.sub(r"[^\w .-]", " ", s or "", flags=re.U)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s[:60] or default)


# ---------- датчик движения на ESP ----------

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # домашняя сеть мимо VPN-прокси


# ---------- наблюдение ----------

# ---------- разбор команд ----------

SOURCES = {"экран": "screen", "screen": "screen", "буфер": "clipboard", "clipboard": "clipboard"}
_PATH_IMG = re.compile(r"^(.+?\.(?:jpe?g|png|bmp|webp|gif|tiff?))(?:\s+(.*))?$", re.I | re.S)


def split_source(arg: str):
    """«экран что открыто?», «"C:\\фото\\a b.jpg" что это?», «D:\\x.png» → (источник, вопрос).
    Источник: "screen" | "clipboard" | путь к файлу. Пустой аргумент — буфер обмена
    (сделал скриншот Win+Shift+S, написал /фото)."""
    a = (arg or "").strip()
    if not a:
        return "clipboard", ""
    if a[0] in "\"'«":
        q = {"\"": "\"", "'": "'", "«": "»"}[a[0]]
        end = a.find(q, 1)
        if end > 0:
            return a[1:end].strip(), a[end + 1:].strip()
    first, _, rest = a.partition(" ")
    if first.lower() in SOURCES:
        return SOURCES[first.lower()], rest.strip()
    m = _PATH_IMG.match(a)
    if m:
        return m.group(1).strip(), (m.group(2) or "").strip()
    return "clipboard", a  # без источника: всё сказанное — вопрос к картинке из буфера


_ASK_SCREEN = re.compile(r"\b(посмотри|глянь|взгляни|смотри)\b.{0,25}\bэкран|\bчто\b.{0,15}\bна (моём |моем |этом )?экране", re.I)
_ASK_CLIP = re.compile(r"\bчто\b.{0,15}\b(на (этой |этом )?(картинке|фото|фотографии|скриншоте)|в буфере)", re.I)


def parse_request(text: str):
    """Короткая просьба обычными словами → (источник, вопрос) или None. Только для коротких фраз без «/»."""
    t = (text or "").strip()
    if not t or t.startswith("/") or len(t.split()) > 9:
        return None
    if _ASK_SCREEN.search(t):
        return "screen", ""
    if _ASK_CLIP.search(t):
        return "clipboard", ""
    return None
