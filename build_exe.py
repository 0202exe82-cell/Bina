"""Сборка Bina.exe. Обычно запускается двойным щелчком по build_exe.bat.

Что делает:
  1. создаёт отдельное окружение .build-venv (системный Python не трогается);
  2. ставит зависимости: torch для процессора и requirements-build.txt;
  3. собирает программу PyInstaller'ом по bina.spec;
  4. кладёт результат в папку BinaApp: Bina.exe и _internal. Ваши данные в BinaApp при пересборке не трогаются;
  5. при первой сборке переносит туда историю, память и настройки из папки с исходниками (копией);
  6. создаёт ярлык «Бина» на рабочем столе и, если автозапуск был включён, переключает его на Bina.exe.

Параметры:  --no-shortcut  не создавать ярлык;  --skip-install  не ставить зависимости заново.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".build-venv"
WORK = ROOT / "build"
DIST = WORK / "dist" / "Bina"
APP = ROOT / "BinaApp"
OPTIONAL_PARTS = {"PIL": "фото и взгляд на экран", "docx": "рефераты в Word"}
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
USER_DATA = ("history.jsonl", "memory.txt", "profile.txt", "topic.json", "suggested_topics.json",
             "settings.json", "personalization.json", "hidden_sessions.json", "open_commands.json", "meteo.jsonl", "reminders.json", "initiative.json", "feelings.json",
             "episodes.jsonl", "diary.jsonl", "plans.json", "episodes_state.json", "mood.json", "bond.json", "story.json", "story.saved.json", "self_story.json", "growth.json", "knowledge.json", "knowledge.db", "avatar.json", "inner.json", "referat_profile.json",
             "emotions.json", "life.json", "titles.json", "rituals.json", "jokes.json", "agent.jsonl")
PROGRAM_PARTS = ("Bina.exe", "_internal")  # только это заменяется при пересборке


def step(text: str) -> None:
    print(f"\n=== {text} ===", flush=True)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args) -> None:
    subprocess.run([str(a) for a in args], check=True, cwd=ROOT)


def ensure_venv() -> None:
    if not venv_python().exists():
        step("Создаю окружение для сборки (.build-venv)")
        venv.EnvBuilder(with_pip=True, clear=True).create(VENV)


def install() -> None:
    py = venv_python()
    step("Ставлю зависимости (первый раз несколько минут: torch около 200 МБ)")
    run(py, "-m", "pip", "install", "--upgrade", "pip")
    run(py, "-m", "pip", "install", "torch", "--index-url", TORCH_INDEX)
    run(py, "-m", "pip", "install", "-r", ROOT / "requirements-build.txt")


def install_missing() -> None:
    """Новые зависимости из requirements-build.txt (например, python-docx для рефератов). Уже стоящие pip пропускает."""
    step("Проверяю зависимости")
    try:
        run(venv_python(), "-m", "pip", "install", "-q", "-r", ROOT / "requirements-build.txt")
    except subprocess.CalledProcessError:
        print("Не удалось поставить зависимости (нет интернета?) — собираю с тем, что есть.")


def build() -> None:
    step("Собираю Bina.exe (5–15 минут)")
    run(venv_python(), "-m", "PyInstaller", "--noconfirm", "--clean",
        "--workpath", WORK / "work", "--distpath", WORK / "dist", ROOT / "bina.spec")
    if not (DIST / "Bina.exe").exists():
        raise SystemExit("PyInstaller не создал Bina.exe — смотрите сообщения выше.")
    for text in missing_parts():
        print(f"ВНИМАНИЕ: в сборку не попало: {text}")


def missing_parts(dist: Path = DIST) -> list:
    """Библиотеки, без которых часть функций молча отключится: PyInstaller о них только пишет в журнал."""
    return [f"{name} ({what})" for name, what in OPTIONAL_PARTS.items() if not (dist / "_internal" / name).exists()]


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def install_app(dist: Path = DIST, app: Path = APP, keep_old: bool = False) -> None:
    """keep_old — оставить прежнюю версию рядом (.old), чтобы её можно было вернуть: restore_old().
    Заменяет в app только программу (Bina.exe и _internal); данные пользователя остаются на месте."""
    step(f"Обновляю программу в {app}")
    app.mkdir(exist_ok=True)
    if (app / "Bina.exe").exists():
        with open(app / "Bina.exe", "r+b"):  # запущенную программу Windows менять не даст: узнаём сразу, ничего не тронув
            pass
    keep_story(app)
    moved = []
    try:
        for name in reversed(PROGRAM_PARTS):  # прежняя версия отходит в сторону и удаляется, только когда встала новая
            target, old = app / name, app / (name + ".old")
            if target.exists():
                _remove(old)
                target.rename(old)
                moved.append((target, old))
        for item in dist.iterdir():
            dest = app / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
            elif not dest.exists() or item.name in PROGRAM_PARTS:
                shutil.copy2(item, dest)
    except BaseException:
        for target, old in moved:
            _remove(target)
            old.rename(target)
        raise
    for _, old in [] if keep_old else moved:
        try:
            _remove(old)
        except OSError as exc:
            print(f"Прежняя версия осталась в {old} ({exc}), её можно удалить вручную.")
    for doc in ("README.md", "README.en.md"):
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, app / doc)


def restore_old(app: Path = APP) -> bool:
    """Возвращает прежнюю версию, оставленную install_app(keep_old=True)."""
    if not all((app / (name + ".old")).exists() for name in PROGRAM_PARTS):
        return False
    for name in PROGRAM_PARTS:
        _remove(app / name)
        (app / (name + ".old")).rename(app / name)
    return True


def drop_old(app: Path = APP) -> None:
    for name in PROGRAM_PARTS:
        try:
            _remove(app / (name + ".old"))
        except OSError as exc:
            print(f"Прежняя версия осталась в {app / (name + '.old')} ({exc}), её можно удалить вручную.")


def keep_story(app: Path) -> bool:
    """Раньше личная предыстория была встроена в программу. Теперь встроена нейтральная (с пометкой base), поэтому
    прежнюю перед обновлением сохраняем в данные: иначе Бина забыла бы, кто она."""
    old, own = app / "_internal" / "story_bina.json", app / "story.json"
    if own.exists() or not old.exists():
        return False
    try:
        data = json.loads(old.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(data, dict) and data.get("base"):
        return False
    shutil.copy2(old, own)
    print("Прежняя предыстория Бины сохранена в story.json.")
    return True


def migrate_data(src: Path = ROOT, app: Path = APP) -> list:
    """Копирует историю, память и настройки из папки с исходниками, если в app их ещё нет. Ничего не перезаписывает."""
    copied = []
    for name in USER_DATA:
        if (src / name).exists() and not (app / name).exists():
            shutil.copy2(src / name, app / name)
            copied.append(name)
    return copied


def make_shortcut(exe: Path) -> None:
    if os.name != "nt":
        return
    step("Создаю ярлык «Бина» на рабочем столе")
    script = ("$d=[Environment]::GetFolderPath('Desktop');"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d ($env:BINA_NAME+'.lnk')));"
              "$s.TargetPath=$env:BINA_EXE;$s.WorkingDirectory=$env:BINA_DIR;$s.IconLocation=$env:BINA_EXE+',0';"
              "$s.Description='Бина — локальный голосовой помощник';$s.Save()")
    env = {**os.environ, "BINA_EXE": str(exe), "BINA_DIR": str(exe.parent), "BINA_NAME": "Бина"}
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                       check=True, env=env)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Ярлык создать не удалось ({exc}). Запускайте {exe} напрямую.")


def switch_autostart(exe: Path) -> str:
    """Если автозапуск включён на bina.py, переводит его на Bina.exe, чтобы при входе запускалась сборка."""
    if os.name != "nt":
        return ""
    sys.path.insert(0, str(ROOT))
    import autostart
    try:
        cur = autostart.current()
        if cur is None or str(exe).lower() in cur.lower():
            return ""
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, autostart.VALUE, 0, winreg.REG_SZ, f'"{exe}" {autostart.FLAG}')
        return "Автозапуск переключён на Bina.exe."
    except (OSError, autostart.AutostartError) as exc:
        return f"Автозапуск не переключён ({exc}): включите его заново в настройках Bina.exe."


def main() -> None:
    if os.name != "nt":
        raise SystemExit("Bina.exe собирается только в Windows (PyInstaller собирает под ту систему, где запущен).")
    if not (3, 10) <= sys.version_info[:2] <= (3, 13):
        print(f"Внимание: Python {sys.version.split()[0]}. Проверено на 3.12; на других версиях "
              "часть библиотек может не установиться.")
    args = set(sys.argv[1:])
    ensure_venv()
    if "--skip-install" not in args:
        install()
    build()
    try:
        install_app()
    except PermissionError as exc:
        raise SystemExit(f"Не удалось заменить файлы в {APP} ({exc}). Закройте Бину (и pythonw.exe в Диспетчере задач) "
                         "и запустите сборку снова с параметром --skip-install.")
    copied = migrate_data()
    exe = APP / "Bina.exe"
    if "--no-shortcut" not in args:
        make_shortcut(exe)
    note = switch_autostart(exe)
    step("Готово")
    print(f"Программа: {exe}")
    if copied:
        print("Перенесены (копией) ваши данные: " + ", ".join(copied))
    if note:
        print(note)
    print("Ollama по-прежнему ставится отдельно и должна быть запущена. Папку build можно удалить.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"\nШаг завершился с ошибкой (код {exc.returncode}). Сообщение выше подскажет причину; "
                         "чаще всего это отсутствие интернета или неподдерживаемая версия Python.")
