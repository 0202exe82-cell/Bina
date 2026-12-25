"""Проверка поиска по базе знаний на ваших вопросах, без модели.

Запуск из папки Бины:  py -3.12 tools\\kb_check.py вопросы.txt
Если пользуетесь Bina.exe, укажите папку с данными:  py -3.12 tools\\kb_check.py вопросы.txt BinaApp

В файле — по строке на вопрос, после черты — часть имени файла, где лежит ответ:
    какой срок поставки датчиков? | договор_поставки
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import knowledge  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    kb = knowledge.Knowledge(Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else ROOT)
    if not kb.folders:
        raise SystemExit("В базе знаний нет папок. Сначала в Бине: /база добавить <папка>")
    total = good = 0
    for line in Path(sys.argv[1]).read_text(encoding="utf-8-sig").splitlines():
        question, _, want = (x.strip() for x in line.partition("|"))
        if not question or not want:
            continue
        total += 1
        files = [h["file"] for h in kb.search(question)]
        ok = any(want.lower() in f.lower() for f in files)
        good += ok
        print(("ок   " if ok else "МИМО ") + question + ("" if ok else f"\n       нашлось: {', '.join(files) or 'ничего'}"))
    print(f"\nНужный файл найден: {good} из {total}")


if __name__ == "__main__":
    main()
