"""Собирает лицензии установленных библиотек Python в один файл: python tools/licenses.py путь.txt

Нужен для архива с готовой программой. Запускать тем Python, в котором собиралась Bina.exe (.build-venv).
"""
import re
import sys
from importlib import metadata
from pathlib import Path

LICENSE_FILE = re.compile(r"(licen[cs]e|copying|notice|authors)", re.I)
TEXT_SUFFIXES = {"", ".txt", ".md", ".rst", ".apache", ".bsd", ".mit"}
SKIP = {"pip", "setuptools", "wheel"}  # в программу не входят


def describe(dist) -> str:
    meta = dist.metadata
    kinds = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    short = (meta.get("License") or "").strip().split("\n")[0][:100]
    kind = meta.get("License-Expression") or ", ".join(kinds) or short or "см. страницу проекта"
    urls = [u.split(",", 1)[-1].strip() for u in meta.get_all("Project-URL") or []]
    out = [f"{meta['Name']} {dist.version}", f"Лицензия: {kind}", f"Страница: {meta.get('Home-page') or (urls or ['—'])[0]}"]
    for f in dist.files or []:
        if "dist-info" in str(f) and LICENSE_FILE.search(str(f)) and f.suffix.lower() in TEXT_SUFFIXES:
            path = Path(dist.locate_file(f))
            if path.is_file():
                out += ["", f"--- {f.name} ---", path.read_text(encoding="utf-8", errors="replace").strip()]
    return "\n".join(out)


def main() -> None:
    dists = {d.metadata["Name"].lower(): d for d in metadata.distributions() if d.metadata["Name"]}
    parts = [describe(d) for name, d in sorted(dists.items()) if name not in SKIP]
    if not parts:
        raise SystemExit("Библиотеки не найдены: запустите скрипт из окружения, где собиралась программа.")
    Path(sys.argv[1]).write_text(("\n\n" + "=" * 70 + "\n\n").join(parts) + "\n", encoding="utf-8")
    print(f"Библиотек в списке: {len(parts)}")


if __name__ == "__main__":
    main()
