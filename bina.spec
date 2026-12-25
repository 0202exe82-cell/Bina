# -*- mode: python ; coding: utf-8 -*-
# Описание сборки Bina.exe для PyInstaller. Запускается из build_exe.py, вручную:
#   python -m PyInstaller --noconfirm --clean bina.spec
# Результат: папка build\dist\Bina с Bina.exe и служебной папкой _internal.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hiddenimports = (
    collect_submodules("uvicorn")  # uvicorn выбирает протоколы и циклы событий по имени
    + collect_submodules("ddgs")  # /поиск: движки поиска подгружаются динамически
    + ["docx"]  # /реферат: python-docx импортируется внутри функций
    + ["PIL.Image", "PIL.ImageOps", "PIL.ImageGrab", "openpyxl"]  # зрение (vision.py) импортирует их внутри функций
    # стандартные модули, которые может импортировать код внутри файла голоса Silero (torch.package)
    + ["unicodedata", "xml.etree.ElementTree", "dataclasses", "pickletools", "string", "warnings", "typing"]
)

a = Analysis(
    ["bina.py"],
    pathex=["."],
    datas=[
        ("index.html", "."),
        ("bts_permissions.json", "."),
        ("bina_tools_roots.txt", "."),
        ("profile.example.txt", "."),
        ("personalization.example.json", "."),
        ("story_bina.json", "."),
        ("avatar.html", "."),
        ("avatar_default.vrm", "."),
        ("avatar_shell/main.js", "avatar_shell"),
        ("avatar_props", "avatar_props"),
        ("katex", "katex"),
        ("avatar_anim", "avatar_anim"),  # анимация простоя по умолчанию (Project AIRI, MIT)  # формулы в ответах (KaTeX + mhchem для химии), без интернета
        ("avatar_shell/package.json", "avatar_shell"),
    ] + collect_data_files("docx"),  # шаблон пустого документа Word для /реферат
    hiddenimports=hiddenimports,
    excludes=["kokoro", "misaki", "spacy", "tkinter", "matplotlib", "IPython", "notebook", "pandas", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Bina",
    icon="bina.ico",
    console=False,  # без чёрного окна; сообщения пишутся в bina.log
    upx=False,  # UPX ломает DLL torch и раздражает антивирусы
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Bina")
