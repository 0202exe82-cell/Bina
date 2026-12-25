"""Обновление Бины после загрузки новых файлов. Запуск: двойной щелчок по 3_update.bat (Бину перед этим закрыть).

  1. тесты (если не прошли — дальше ничего не делается, прежняя программа остаётся);
  2. проверка, что Бина видит программу на переднем плане, и совет по модели для этого ПК;
  3. сборка Bina.exe;
  4. обновление вашей BinaApp;
  5. один раз: замер, сбрасывают ли служебные запросы (самообучение, «нужен ли поиск») кэш модели в Ollama,
     и помогает ли второй слот кэша. Результат — cache_probe.txt. Ничего в настройках Ollama не меняет;
  Из самой Бины (/обновить) запускается с параметром --self: только тесты, сборка и установка, без вопросов.
  6. уборка: показывает ненужные файлы (старые стенды и журналы, промежуточные файлы сборки) и удаляет их
     только после вашего «д». Только уборка, без сборки — 4_cleanup.bat.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOG = HERE / "update.log"
PROBE_OUT = HERE / "cache_probe.txt"
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
lines = []


def log(t=""):
    print(t, flush=True)
    lines.append(str(t))
    LOG.write_text("\n".join(lines), encoding="utf-8")


def step(name, fn) -> bool:
    """Выполняет шаг и сообщает, удался ли он: после неудачных тестов или сборки программу менять нельзя."""
    log(f"\n=== {name} ===")
    t = time.time()
    try:
        fn()
        log(f"[ок, {time.time() - t:.0f} с]")
        return True
    except SystemExit as e:
        log(f"[остановлено: {e}]")
    except Exception:
        log("[ошибка]\n" + traceback.format_exc())
    return False


# ---------- 1–4: тесты и сборка ----------

def tests():
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = (r.stdout + r.stderr).strip().splitlines()
    fails = [l for l in out if l.startswith(("FAIL:", "ERROR:"))]
    log("\n".join(fails[:30] + out[-3:]))
    missing = [n for n in ("PIL", "docx") if importlib.util.find_spec(n) is None]
    if missing:
        log(f"в этом Python нет {', '.join(missing)}: проверки фото и рефератов пропущены (в сборку они войдут)")
    if r.returncode:
        raise SystemExit("тесты не прошли")


def probe():
    import initiative
    p = initiative.WinProbe()
    for _ in range(3):
        log(f"на переднем плане: {p.foreground()}, без мыши и клавиатуры: {p.idle_seconds():.0f} с")
        time.sleep(1)
    import hardware
    log(f"память {hardware.ram_gb():.1f} ГБ, видеокарта {hardware.vram_gb():.1f} ГБ → {hardware.recommend()}")


def build():
    import build_exe
    build_exe.ensure_venv()
    if not (build_exe.VENV / "Lib" / "site-packages" / "PyInstaller").exists():
        build_exe.install()
    else:
        build_exe.install_missing()   # новые библиотеки (python-docx для рефератов)
    build_exe.build()


def own_app(keep_old=False):
    import build_exe
    try:
        build_exe.install_app(keep_old=keep_old)
        log("BinaApp\\Bina.exe обновлён")
    except PermissionError as e:
        raise SystemExit(f"BinaApp не обновлён: Бина запущена ({e}). Закройте её и запустите 3_update.bat ещё раз")


# ---------- 5: замер кэша модели ----------

OLLAMA = "http://127.0.0.1:11434"
PRIVATE_PORT = 11439
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # мимо VPN-прокси

SYS_MAIN = "Ты — Бина. " + " ".join(
    f"Правило {i}: отвечай по-русски, коротко и по делу, в два-четыре предложения, без списков и эмодзи; "
    "не выдумывай фактов, а если не знаешь — так и скажи." for i in range(1, 13))
SYS_SIDE = "Ты выделяешь факты о пользователе. " + " ".join(
    f"Пример {i}: реплика «я люблю паять по вечерам» → факт «любит паять». Ответь одним словом." for i in range(1, 9))
HISTORY = [("user", "Привет! Я сегодня весь день возился с метеостанцией на ESP32, датчик давления наконец заработал."),
           ("assistant", "Отлично. BMP180 обычно капризничает из-за питания, так что это маленькая победа."),
           ("user", "Да, я перепутал SDA и SCL. Теперь думаю, какой корпус распечатать, чтобы датчик не грелся."),
           ("assistant", "Нужен корпус с жалюзи, чтобы воздух проходил, а солнце не попадало. PETG подойдёт."),
           ("user", "А как думаешь, имеет смысл ставить второй датчик температуры на улицу?")]


def api(host, path, body=None, timeout=600):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(host + path, data=data, headers={"Content-Type": "application/json"})
    with _opener.open(req, timeout=timeout) as r:
        return json.loads(r.read())


def chat(host, model, messages, think_off=True):
    """Один запрос. Возвращает (текст, секунд до первого слова, токенов запроса прочитано, секунд на чтение)."""
    body = {"model": model, "messages": messages, "stream": True, "keep_alive": "5m",
            "options": {"num_ctx": 8192, "temperature": 0, "num_predict": 12}}
    if think_off:
        body["think"] = False
    req = urllib.request.Request(host + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0, first, text, last = time.perf_counter(), None, "", {}
    try:
        with _opener.open(req, timeout=900) as r:
            for raw in r:
                if not raw.strip():
                    continue
                last = json.loads(raw)
                piece = (last.get("message") or {}).get("content", "")
                if piece and first is None:
                    first = time.perf_counter() - t0
                text += piece
    except urllib.error.HTTPError as e:
        if think_off and e.code == 400:  # модель не поддерживает параметр think
            return chat(host, model, messages, think_off=False)
        raise
    if first is None:
        first = time.perf_counter() - t0
    return text or "Да.", first, last.get("prompt_eval_count", 0), last.get("prompt_eval_duration", 0) / 1e9


def scenario(host, model, label):
    main = [{"role": "system", "content": SYS_MAIN}] + [{"role": r, "content": c} for r, c in HISTORY]
    side = [{"role": "system", "content": SYS_SIDE}, {"role": "user", "content": "Реплика: «я завтра еду на дачу»"}]
    a1, t1, n1, d1 = chat(host, model, main)
    log(f"  {label}: первый запрос (с загрузкой модели) — первое слово через {t1:.1f} с, прочитано {n1} ток.")
    main += [{"role": "assistant", "content": a1}, {"role": "user", "content": "А какой датчик лучше взять?"}]
    a2, t2, n2, d2 = chat(host, model, main)
    log(f"  {label}: следующая реплика (кэш тёплый) — {t2:.1f} с, чтение {d2:.1f} с ({n2} ток.)")
    chat(host, model, side)
    main += [{"role": "assistant", "content": a2}, {"role": "user", "content": "Понял. А провод какой длины можно?"}]
    a3, t3, n3, d3 = chat(host, model, main)
    log(f"  {label}: реплика после служебного запроса — {t3:.1f} с, чтение {d3:.1f} с ({n3} ток.)")
    lost = (t3 - t2) > max(0.3, 1.5 * t2)  # заметно дольше, чем с тёплым кэшем
    log(f"  {label}: кэш после служебного запроса {'СБРОШЕН' if lost else 'сохранился'} "
        f"(+{max(0.0, t3 - t2):.1f} с к ответу)")
    return {"label": label, "warm": round(t2, 2), "after_side": round(t3, 2), "lost": lost}


def ollama_exe():
    exe = shutil.which("ollama")
    if exe:
        return exe
    cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(cand) if cand.exists() else None


def private_server(extra_env):
    """Запускает отдельный временный сервер Ollama на другом порту (модели берёт те же, с диска)."""
    env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env.update({"OLLAMA_HOST": f"127.0.0.1:{PRIVATE_PORT}", **extra_env})
    out = open(HERE / "ollama_probe.log", "a", encoding="utf-8")
    proc = subprocess.Popen([ollama_exe(), "serve"], env=env, stdout=out, stderr=out,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    host = f"http://127.0.0.1:{PRIVATE_PORT}"
    for _ in range(60):
        try:
            api(host, "/api/version", timeout=2)
            return proc, host
        except OSError:
            time.sleep(0.5)
    stop_server(proc)
    raise RuntimeError("временный сервер Ollama не запустился")


def stop_server(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()


def cache_probe():
    if PROBE_OUT.exists():
        log("замер уже делался (cache_probe.txt); чтобы повторить, удалите этот файл")
        return
    try:
        models = [m["name"] for m in api(OLLAMA, "/api/tags", timeout=5).get("models", [])]
        version = api(OLLAMA, "/api/version", timeout=5).get("version", "?")
    except OSError as e:
        log(f"Ollama не отвечает ({e}) — замер пропущен")
        return
    model = ""
    try:
        model = json.loads((ROOT / "BinaApp" / "settings.json").read_text(encoding="utf-8")).get("model_ru", "")
    except (OSError, ValueError):
        pass
    if model not in models:
        model = next((m for m in models if "embed" not in m), "")
    if not model:
        log("в Ollama нет моделей — замер пропущен")
        return
    log(f"Ollama {version}, модель {model}. Замер занимает несколько минут: модель читает запросы на процессоре…")
    results = [scenario(OLLAMA, model, "как сейчас")]
    if ollama_exe():
        try:
            api(OLLAMA, "/api/generate", {"model": model, "keep_alive": 0}, timeout=60)  # освободить память
        except OSError:
            pass
        for label, env in (("два слота", {"OLLAMA_NUM_PARALLEL": "2"}),
                           ("два слота + раздельный кэш", {"OLLAMA_NUM_PARALLEL": "2", "OLLAMA_MULTIUSER_CACHE": "1"})):
            proc = None
            try:
                proc, host = private_server(env)
                results.append(scenario(host, model, label))
            except Exception as e:
                log(f"  {label}: не получилось ({e})")
            finally:
                if proc:
                    stop_server(proc)
    PROBE_OUT.write_text(json.dumps({"ollama": version, "model": model, "results": results}, ensure_ascii=False,
                                    indent=1), encoding="utf-8")


# ---------- 6: уборка ----------

JUNK_FILES = ["0_run.bat", "1_gui.bat", "run.bat", "2_cpu_test.bat", "probe.py", "cpu_bench.py", "task.json",
              "task_cmp.json", "out.json", "done.flag", "gui.log", "console.log", "build.log", "test_sklad.xlsx",
              "cpu_bench_out.txt", "cpu_bench_out_cpu.txt", "cpu_bench_out_thinking.txt", "ollama_probe.log"]
JUNK_DIRS = ["data", "data_ru1", "data_ru2"]


def size_of(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for base, _, files in os.walk(p):
        for f in files:
            try:
                total += (Path(base) / f).stat().st_size
            except OSError:
                pass
    return total


def junk() -> list:
    """[(путь, что это)] — только стенды и журналы испытаний и то, что пересоздаётся при сборке."""
    items = [(HERE / n, "старый стенд или журнал испытаний") for n in JUNK_FILES]
    items += [(HERE / n, "разговоры из испытаний (не ваши)") for n in JUNK_DIRS]
    items.append((ROOT / "build", "промежуточные файлы сборки (создаются заново при каждой сборке)"))
    items += [(ROOT / "__pycache__", "кэш Python"), (ROOT / "tests" / "__pycache__", "кэш Python")]
    return [(p, why) for p, why in items if p.exists()]


def ollama_models_note():
    try:
        models = api(OLLAMA, "/api/tags", timeout=5).get("models", [])
    except OSError:
        return
    used = set()
    try:
        st = json.loads((ROOT / "BinaApp" / "settings.json").read_text(encoding="utf-8"))
        used = {st.get(k) for k in ("model_ru", "model_coder")}
    except (OSError, ValueError):
        pass
    log("\nМодели Ollama на диске (их я не трогаю):")
    for m in sorted(models, key=lambda m: -m.get("size", 0)):
        mark = "используется Биной" if m["name"] in used else "Биной не используется"
        log(f"  {m.get('size', 0) / 2**30:5.1f} ГБ  {m['name']} — {mark}")
    log("Ненужную модель можно удалить командой:  ollama rm имя_модели")


def cleanup():
    items = junk()
    if not items:
        log("лишнего не найдено")
        ollama_models_note()
        return
    total = 0
    log("Можно удалить (ваши данные, BinaApp и .build-venv не затрагиваются):")
    for p, why in items:
        sz = size_of(p)
        total += sz
        log(f"  {sz / 2**20:8.1f} МБ  {p.relative_to(ROOT)} — {why}")
    log(f"Всего {total / 2**20:.0f} МБ. Удаление без корзины, вернуть будет нельзя.")
    ollama_models_note()
    if not (sys.stdin and sys.stdin.isatty()):
        log("окно без ввода — ничего не удаляю")
        return
    try:
        answer = input("\nУдалить перечисленное? [д/Н] ").strip().lower()
    except EOFError:  # запуск без окна: ввода нет, значит «нет»
        answer = ""
    if answer not in ("д", "да", "y", "yes", "l", "lf"):  # l, lf — «д», «да» в английской раскладке
        log("оставила как есть")
        return
    freed = 0
    for p, _ in items:
        sz = size_of(p)
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            freed += sz
        except OSError as e:
            log(f"  не удалось удалить {p.name}: {e}")
    log(f"удалено {freed / 2**20:.0f} МБ")


# ---------- обновление по просьбе самой Бины ----------

RESULT = HERE / "update_result.json"
CLOSE_WAIT, START_WAIT = 60, 120  # сколько ждать, пока Бина закроется и пока новая версия поздоровается


def running(pid: int) -> bool:
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: ещё работает
    finally:
        k.CloseHandle(h)


def report(text: str) -> None:
    RESULT.write_text(json.dumps({"text": text}, ensure_ascii=False), encoding="utf-8")


def start_app(exe: Path, first: bool = False):
    env = {**os.environ, **({"BINA_AFTER_UPDATE": "1"} if first else {})}
    return subprocess.Popen([str(exe)], cwd=exe.parent, env=env)


def self_update(pid: int, exe: Path) -> int:
    """Бина закрывается, собирается заново и запускается. При любой неудаче запускается прежняя версия."""
    import build_exe
    log("Бина обновляется. Это окно закроется само, когда она запустится.")
    end = time.time() + CLOSE_WAIT
    while running(pid):
        if time.time() > end:
            log("Бина не закрылась, обновление отменено")
            report("[пересборка не началась: я не смогла закрыться. Прежняя версия работает]")
            return 1
        time.sleep(0.5)
    failed = ""
    if not step("Тесты", tests):
        failed = "тесты не прошли"
    elif not step("Сборка Bina.exe", build):
        failed = "сборка не получилась"
    elif not step("Обновление BinaApp", lambda: own_app(keep_old=True)):
        failed = "не получилось заменить файлы программы"
    if failed:
        report(f"[пересобраться не вышло: {failed}. Работает прежняя версия, правки остались в исходниках. "
               "Подробности — _claude\\update.log, отменить правку — /откат]")
        start_app(exe)
        return 1
    report("[пересборка прошла успешно: тесты пройдены, работает новая версия]")
    app = start_app(exe, first=True)
    end = time.time() + START_WAIT
    while RESULT.exists() and app.poll() is None and time.time() < end:
        time.sleep(0.5)  # поздоровавшись, Бина забирает файл с итогом: значит, новая версия работает
    if RESULT.exists() and app.poll() is not None:
        log("новая версия закрылась при запуске, возвращаю прежнюю")
        if step("Возврат прежней версии", restore):
            report("[новая версия не запустилась, поэтому я вернула прежнюю. Правки остались в исходниках: "
                   "отменить — /откат. Что случилось — в bina.log]")
            start_app(exe)
        return 1
    build_exe.drop_old()
    log("\nГОТОВО")
    return 0


def restore():
    import build_exe
    if not build_exe.restore_old():
        raise SystemExit("прежней версии рядом нет")


def main() -> int:
    (HERE / "update.done").unlink(missing_ok=True)
    if not step("Тесты", tests):
        log("\nОСТАНОВЛЕНО: сборки не было, ваша Бина осталась прежней. Подробности выше и в update.log")
        return 1
    step("Что видит Бина на экране", probe)
    if not (step("Сборка Bina.exe", build) and step("Обновление вашей BinaApp", own_app)):
        log("\nОСТАНОВЛЕНО: ваша Бина осталась прежней. Подробности выше и в update.log")
        return 1
    step("Замер кэша модели (один раз)", cache_probe)
    log("\nГОТОВО — сборка закончена")
    (HERE / "update.done").write_text("1", encoding="utf-8")
    step("Уборка", cleanup)
    return 0


if __name__ == "__main__":
    if "cleanup" in sys.argv[1:]:  # 4_cleanup.bat: только уборка, без сборки
        LOG = HERE / "cleanup.log"
        step("Уборка", cleanup)
    elif "--self" in sys.argv[1:]:
        i = sys.argv.index("--self")
        sys.exit(self_update(int(sys.argv[i + 1]), Path(sys.argv[i + 2])))
    else:
        sys.exit(main())
