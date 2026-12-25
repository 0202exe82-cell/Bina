"""Чтение прикреплённых файлов: текст из docx, pdf и txt, таблицы csv и xlsx, поиск по таблице.
Только чистые функции: без модели, настроек и состояния разговора."""
import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile

CHUNK = 1500  # размер куска длинного документа


def norm(s: str) -> str:
    return s.lower().replace("ё", "е")


def shorten(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml")
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = ET.fromstring(xml)
    return "\n".join("".join(t.text or "" for t in p.iter(w + "t")) for p in root.iter(w + "p"))


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # pip install pypdf
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def parse_csv(data: bytes) -> dict:
    text = decode_text(data)
    delim = ";" if text[:2000].count(";") > text[:2000].count(",") else ","
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delim)]
    return {"таблица": [r for r in rows if any(r)]}


def parse_xlsx(data: bytes) -> dict:
    from openpyxl import load_workbook  # pip install openpyxl
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = {}
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            cells = ["" if c is None else str(c).strip() for c in row]
            if any(cells):
                rows.append(cells)
            if len(rows) >= 200000:
                break
        sheets[ws.title] = rows
    return sheets


def split_chunks(text: str, size: int = CHUNK) -> list:
    chunks, cur = [], ""
    for para in text.split("\n"):
        if cur and len(cur) + len(para) > size:
            chunks.append(cur)
            cur = ""
        while len(para) > size:  # очень длинный абзац режем
            chunks.append(para[:size])
            para = para[size:]
        cur += para + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks


def table_info(table: dict) -> str:
    lines = [f"Таблица «{table['name']}»:"]
    for sheet, rows in table["sheets"].items():
        if not rows:
            lines.append(f"  лист «{sheet}»: пусто")
            continue
        head = [h for h in rows[0] if h][:15]
        lines.append(f"  лист «{sheet}»: строк данных {len(rows) - 1}, столбцы: {', '.join(head)}")
    return "\n".join(lines)


def _table_rows_norm(table: dict) -> dict:
    """Нормализованный текст каждой строки; считается при первом поиске и переиспользуется."""
    cache = table.get("_norm")
    if cache is None:
        cache = {sheet: [norm(" ".join(row)) for row in rows] for sheet, rows in table["sheets"].items()}
        table["_norm"] = cache
    return cache


def table_search(table: dict, query: str, limit: int = 20) -> str:
    sheets = table["sheets"]
    col_q, val = None, query
    if ":" in query:
        head, tail = query.split(":", 1)
        if head.strip() and tail.strip():
            col_q, val = norm(head.strip()), tail.strip()
    if col_q and not any(col_q in norm(str(h)) for rows in sheets.values() if rows for h in rows[0]):
        col_q, val = None, query  # такого столбца нет: ищем по всей строке
    terms = [norm(w) for w in val.split()]
    if not terms:
        return "[что искать? /ищи значение или /ищи Столбец: значение]"
    found, total = [], 0
    for sheet, rows in sheets.items():
        if not rows:
            continue
        header = rows[0]
        ci = next((j for j, h in enumerate(header) if col_q and col_q in norm(str(h))), None)
        if col_q and ci is None:
            continue  # на этом листе нет такого столбца
        joined = _table_rows_norm(table)[sheet] if ci is None else None
        for n, row in enumerate(rows[1:], start=2):
            hay = joined[n - 1] if ci is None else norm(row[ci] if ci < len(row) else "")
            if all(t in hay for t in terms):
                total += 1
                if len(found) < limit:
                    cells = "; ".join(f"{header[j] if j < len(header) and header[j] else j + 1}={v}"
                                      for j, v in enumerate(row) if v != "")
                    found.append(f"[{sheet}, строка {n}] {shorten(cells, 300)}")
    if not found:
        return "[ничего не найдено]"
    more = f"\n…показаны первые {limit} из {total}" if total > limit else ""
    return f"Найдено строк: {total}\n" + "\n".join(found) + more


def table_context(table: dict, question: str, limit: int = 15) -> str:
    """Строки таблицы для вопроса обычными словами: маленькая таблица целиком, большая — строки, где больше
    всего слов из вопроса. Поиск без модели, модель только формулирует ответ по найденному."""
    stems = {norm(w)[:5] for w in re.findall(r"\w+", question) if len(w) >= 3}
    out, total_rows = [], sum(max(len(r) - 1, 0) for r in table["sheets"].values())
    for sheet, rows in table["sheets"].items():
        if not rows:
            continue
        header = rows[0]
        joined = _table_rows_norm(table)[sheet]
        scored = []
        for n, row in enumerate(rows[1:], start=1):
            score = sum(1 for st in stems if st in joined[n])
            if score or total_rows <= 40:
                scored.append((score, n, row))
        scored.sort(key=lambda x: (-x[0], x[1]))
        for score, n, row in scored[:limit]:
            cells = "; ".join(f"{header[j] if j < len(header) and header[j] else j + 1}={v}"
                              for j, v in enumerate(row) if v != "")
            out.append(f"[{sheet}, строка {n + 1}] {shorten(cells, 400)}")
    return "\n".join(out[:limit])
