"""
Бина: окно приложения. Запуск: py -3.12 bina.py
Требуется: pip install fastapi uvicorn pywebview
Для файлов (по желанию): pip install pypdf openpyxl
"""
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from typing import Optional

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

import paths
import rebuild
import storage

# До загрузки движка: он читает файлы данных сразу при импорте. В тестах и при импорте модуля ничего не трогаем.
STORAGE_NOTES = storage.prepare(paths.DATA) if __name__ == "__main__" else []

import autosleep  # noqa: E402
import avatar
import autostart
import engine
import initiative

BASE = paths.RES  # файлы программы (index.html)
MAX_UPLOAD = 30 * 1024 * 1024
LOG_FILE = paths.DATA / "bina.log"
INSTANCE_PORT = 47613  # занятый порт означает, что Бина уже запущена
OLLAMA_WAIT = 120  # при автозапуске ждём Ollama до двух минут
app = FastAPI()
lock = threading.Lock()  # один запрос к модели за раз
bina = None
READY = threading.Event()  # снят только при автозапуске, пока Ollama ещё не поднялась
READY.set()


class LocalOnly:
    """Пускает к серверу только окно самой Бины. Адрес 127.0.0.1 доступен и любому сайту, открытому в браузере
    на этом ПК: без проверки он мог бы слать Бине команды или, подменив DNS, читать ответы.
    Обычный ASGI-слой, чтобы ответы по-прежнему приходили по мере генерации."""
    HOSTS = ("127.0.0.1", "localhost")

    def __init__(self, inner):
        self.inner = inner

    @classmethod
    def allowed(cls, headers) -> bool:
        h = {k.decode("latin-1").lower(): v.decode("latin-1").strip().lower() for k, v in headers}
        host = h.get("host", "")
        if host.rsplit(":", 1)[0] not in cls.HOSTS:
            return False
        if "origin" in h and h["origin"] != f"http://{host}":
            return False
        return h.get("sec-fetch-site", "none") in ("none", "same-origin")

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not self.allowed(scope["headers"]):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
            await send({"type": "http.response.body", "body": "Доступ только из окна Бины".encode()})
            return
        await self.inner(scope, receive, send)


app.add_middleware(LocalOnly)


class Msg(BaseModel):
    text: str
    session: Optional[str] = None  # id открытого в окне старого чата: сообщение продолжит именно его


class Pull(BaseModel):
    model: str


class Settings(BaseModel):
    voice: str = ""
    main: str = ""
    greet: str = ""
    model_ru: str = ""
    model_coder: str = ""
    learn: Optional[bool] = None
    autostart: Optional[bool] = None
    station: Optional[str] = None
    city: Optional[str] = None
    peek_every_min: Optional[int] = None
    initiative: Optional[bool] = None
    initiative_per_day: Optional[int] = None
    sulk: Optional[bool] = None
    lonely_after_h: Optional[float] = None
    smart_search: Optional[bool] = None
    lively: Optional[bool] = None
    breaks: Optional[bool] = None
    auto_sleep: Optional[bool] = None
    break_after_min: Optional[int] = None
    num_ctx: Optional[int] = None


@app.get("/")
def index():
    return HTMLResponse((BASE / "index.html").read_text(encoding="utf-8"))


@app.get("/katex/{rel:path}")
def katex_file(rel: str):
    """KaTeX + mhchem (папка katex рядом с программой): формулы в ответах без интернета."""
    from fastapi.responses import FileResponse, Response
    root = (BASE / "katex").resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        return Response(status_code=404)
    types = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
    return FileResponse(path, media_type=types.get(path.suffix, "application/octet-stream"),
                        headers={"Cache-Control": "max-age=86400"})


# ---------- аватар на рабочем столе (avatar.py, avatar.html) ----------
AV = None


@app.get("/avatar")
def avatar_page():
    return HTMLResponse((BASE / "avatar.html").read_text(encoding="utf-8"))


@app.get("/avatar/cdn/{rel:path}")
def avatar_cdn(rel: str):
    from fastapi.responses import Response
    data = avatar.cdn_file(rel, AV.cache if AV else engine.BASE / "avatar_cache")
    if data is None:
        return Response(status_code=404)
    return Response(data, media_type="application/json" if rel.endswith(".json") else "text/javascript")


@app.get("/avatar/model.vrm")
def avatar_model():
    from fastapi.responses import FileResponse, Response
    if AV is None or not AV.model_path.exists():
        return Response(status_code=404)
    return FileResponse(AV.model_path, media_type="application/octet-stream")


@app.get("/avatar/anim/list")
def avatar_anims():
    return AV.anim_names() if AV is not None else []


@app.get("/avatar/anim/file/{name}")
def avatar_anim(name: str):
    from fastapi.responses import FileResponse, Response
    path = AV.anim_file(name) if AV is not None else None
    return FileResponse(path, media_type="application/octet-stream") if path else Response(status_code=404)


@app.get("/avatar/props/{name}")
def avatar_prop(name: str):
    from fastapi.responses import FileResponse, Response
    path = AV.prop_file(name) if AV is not None else None
    return FileResponse(path, media_type="application/octet-stream") if path else Response(status_code=404)


@app.get("/api/avatar/state")
def avatar_state(since: int = 0):
    if AV is None:
        return {"mode": "box", "events": [], "seq": 0}
    speaking = not engine.speech_idle(0.0)
    return AV.state(since, speaking=speaking, thinking=lock.locked() and not speaking,
                    offended=bool(engine.heart.enabled and engine.heart.offended),
                    sleepy=bool(engine.AUTO.warned_at))


@app.get("/api/avatar/shell")
def avatar_shell():
    if AV is None:
        return {"monitors": [], "visible": False, "enabled": False}
    return AV.shell_info()


@app.post("/api/avatar/hide")
def avatar_hide():
    if AV is not None:
        AV.hide()
    return {"ok": True}


class AvatarMove(BaseModel):
    to: str
    side: str = "drop"
    x: Optional[float] = None
    y: Optional[float] = None


@app.post("/api/avatar/move")
def avatar_move(m: AvatarMove):
    if AV is not None:
        AV.move(m.to, m.side, m.x, m.y)
    return {"ok": True}


@app.get("/api/start")
def start():
    READY.wait(OLLAMA_WAIT + 10)  # до замка: иначе ждали бы и остальные кнопки окна
    with lock:
        t = time.perf_counter()
        text = bina.start()
        print(f"[приветствие за {time.perf_counter() - t:.1f} с]")
        return {"text": text, "mood": engine.mood_event(), "note": rebuild.take_result(engine.WORKSHOP.root)}


@app.get("/api/setup")
def setup():
    """Первый запуск: есть ли Ollama и модели; если моделей нет — какую советуем этому компьютеру."""
    READY.wait(OLLAMA_WAIT + 10)  # иначе окно решит, что Ollama не установлена
    return engine.setup_status()


@app.post("/api/pull")
def pull(p: Pull):
    def gen():
        for ev in engine.pull_model(p.model):
            yield json.dumps(ev, ensure_ascii=False) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")


def chat_lines(msg: Msg):
    """Строки ответа для /api/chat. Если в окне открыт старый чат, сначала переключаемся на него."""
    if not READY.is_set():
        yield json.dumps({"t": "note", "v": "[Ollama ещё запускается вместе с Windows, отвечу, как только она будет готова]"},
                         ensure_ascii=False) + "\n"
        READY.wait(OLLAMA_WAIT + 10)
    with lock:
        try:
            if msg.session and engine.GUEST is not None:
                yield json.dumps({"t": "note", "v": "[в гостевом режиме старые чаты не продолжаются]"},
                                 ensure_ascii=False) + "\n"
            elif msg.session and msg.session != engine.SESSION and not bina.resume_chat(msg.session):
                yield json.dumps({"t": "note", "v": "[этот чат не найден в архиве, пишу в текущий]"},
                                 ensure_ascii=False) + "\n"
            for ev in bina.handle(msg.text):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"t": "note", "v": f"[ошибка: {e}]"}, ensure_ascii=False) + "\n"


@app.post("/api/stop")
def stop_task():
    """«Стоп» во время работы по шагам. Без общего замка: его держит сама задача."""
    return {"ok": engine.AGENT.stop()}


@app.post("/api/chat")
def chat(msg: Msg):
    return StreamingResponse(chat_lines(msg), media_type="application/x-ndjson")


# ---------- Бина заговаривает сама: события уходят в окно через долгий опрос /api/push ----------
push_cv = threading.Condition()
push_log: list = []   # [(номер, событие)], хранятся последние 500
push_seq = 0


def push(ev: dict) -> None:
    global push_seq
    with push_cv:
        push_seq += 1
        push_log.append((push_seq, ev))
        del push_log[:-500]
        push_cv.notify_all()


def notify(events: list) -> None:
    """Бина пишет в окно сама, вне ответа на сообщение (например, реферат дописан)."""
    if any(e.get("t") == "token" for e in events):
        push({"t": "begin"})   # «begin» создаёт пузырь ответа — только если будет текст
    for e in events:
        push(e)
    push({"t": "end"})


def run_initiative(ev: dict) -> bool:
    """Вызывается наблюдателем. False — Бина сейчас отвечает на сообщение, повод пропускается."""
    if bina is None or not lock.acquire(blocking=False):
        return False
    try:
        print(f"[сама заговариваю: {ev}]")
        push({"t": "begin"})
        for e in bina.initiate(ev):
            push(e)
        push({"t": "end"})
    except Exception as e:
        push({"t": "note", "v": f"[ошибка: {e}]"})
        push({"t": "end"})
    finally:
        lock.release()
    return True


def autosleep_loop() -> None:
    """Умный сон (autosleep.py): раз в 15 с смотрит, есть ли кто за ПК и занят ли он."""
    if sys.platform != "win32":
        return
    try:
        sig, probe = autosleep.Signals(), initiative.WinProbe()
    except Exception as e:
        print(f"[умный сон недоступен: {e}]")
        return
    sig.cpu_percent()
    while True:
        time.sleep(15)
        try:
            idle = probe.idle_seconds()
            busy = autosleep.busy_reason(sig.cpu_percent(), sig.keep_awake(), lock.locked() or engine.referat_busy())
            ev = engine.AUTO.step(idle, busy)
            if ev == "warn":
                text = autosleep.WARNING
                engine.say(text)
                push({"t": "begin"})
                push({"t": "token", "v": text})
                push({"t": "end"})
            elif ev == "sleep":
                print(f"[умный сон: никого нет {idle / 60:.0f} мин — усыпляю ПК]")
                out = engine.power.sleep_now()
                if out != "ok":
                    print(f"[умный сон: {out}]")
            elif ev == "cancel":
                print(f"[умный сон: не усыпляю — {engine.AUTO.last_reason}]")
        except Exception as e:
            print(f"[умный сон: {e}]")


def maintenance() -> None:
    """Раз в пару минут из наблюдателя: пересказ законченных разговоров (дневник, планы) и погода для настроения.
    Только когда Бина не отвечает: не замедлять разговор."""
    engine.update_weather_mood()
    storage.backup(engine.BASE)  # первая проверка нового дня делает копию, остальные ничего не пишут
    try:
        engine.KB.refresh()  # база знаний и руководства: перечитать изменившиеся файлы
    except Exception as e:
        print(f"[база знаний: {e}]")
    if lock.acquire(blocking=False):
        try:
            n = engine.digest_pending()
            if n:
                print(f"[пересказала законченных разговоров: {n}]")
            engine.life_tick(bina.last_talk)  # пока тебя нет — она «чем-то занята»
        finally:
            lock.release()


@app.get("/api/push")
def get_push(after: int = -1, wait: float = 25):
    """События, которые Бина начала сама. after=-1 — только текущий номер (окно только открылось)."""
    with push_cv:
        if after < 0:
            return {"seq": push_seq, "events": []}
        push_cv.wait_for(lambda: push_seq > after, timeout=max(0.0, min(wait, 30)))
        return {"seq": push_seq, "events": [e for n, e in push_log if n > after]}


@app.get("/api/sessions")
def sessions():
    if engine.GUEST is not None:  # гостю архив хозяина не показываем
        return {"items": [], "guest": True}
    return {"items": engine.list_sessions()}


@app.get("/api/session/{sid}")
def session(sid: str):
    if engine.GUEST is not None:
        return {"items": []}
    return {"items": engine.session_messages(sid)}


class DeleteChat(BaseModel):
    keep_memory: bool = True
    export: bool = False


@app.post("/api/session/{sid}/delete")
def delete_chat(sid: str, d: DeleteChat):
    if engine.GUEST is not None:
        return {"ok": False, "error": "в гостевом режиме чаты не удаляются"}
    with lock:
        was_current = sid == engine.SESSION
        res = engine.delete_session(sid, d.keep_memory, d.export)
        if was_current:
            bina.new_chat()  # удалили открытый чат — начинаем новый
    return {**res, "current": was_current}


@app.post("/api/new")
def new_chat():
    with lock:
        bina.new_chat()
    return {"ok": True}


async def read_limited(request, limit: int = MAX_UPLOAD):
    """Читает тело запроса по частям и прекращает чтение, как только превышен лимит. None, если файл слишком большой."""
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > limit:
        return None  # размер известен заранее: тело даже не читаем
    parts, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None
        parts.append(chunk)
    return b"".join(parts)


@app.post("/api/file")
async def upload(request: Request, name: str):
    data = await read_limited(request)
    if data is None:
        return {"note": "[файл больше 30 МБ, не загружаю]", "chip": None}

    def work():
        with lock:
            return bina.attach_file(name, data)

    note, chip = await run_in_threadpool(work)
    return {"note": note, "chip": chip}


@app.post("/api/close")
def close_file():
    with lock:
        note = bina.run_command("/закрыть", "")
    return {"note": note}


@app.get("/api/settings")
def get_settings():
    return engine.get_settings()


@app.get("/api/meteo")
def meteo(addr: str = ""):
    """Проверка адреса метеостанции из настроек (без сохранения)."""
    url = engine.weather_station.normalize_url(addr or engine.STATION_ADDR)
    if not url:
        return {"ok": False, "text": "[адрес метеостанции не указан]"}
    try:
        data = engine.weather_station.fetch(url)
    except engine.weather_station.StationError as exc:
        return {"ok": False, "text": f"[станция {url} не отвечает: {exc}]"}
    return {"ok": True, "text": f"[станция {url} на связи] " + engine.weather_station.summary(data, [], 0)}


@app.post("/api/settings")
def set_settings(s: Settings):
    with lock:  # не меняем модель посреди генерации ответа
        old_model = engine.active_model(bina.coder)
        engine.set_settings(voice=s.voice, main=s.main, greet=s.greet, model_ru=s.model_ru, model_coder=s.model_coder,
                            learn=s.learn, station_addr=s.station, initiative_on=s.initiative,
                            per_day=s.initiative_per_day, sulk=s.sulk, lonely_after_h=s.lonely_after_h,
                            smart=s.smart_search, lively=s.lively, breaks_on=s.breaks,
                            break_after_min=s.break_after_min, auto_sleep=s.auto_sleep, num_ctx=s.num_ctx,
                            city=s.city, peek_min=s.peek_every_min)
        new_model = engine.active_model(bina.coder)
    if new_model != old_model:
        engine.warm_model(new_model)  # новая модель грузится заранее, пока пользователь закрывает настройки
    error = ""
    if s.autostart is not None and autostart.is_supported() and s.autostart != autostart.is_enabled():
        try:
            autostart.set_enabled(s.autostart)
        except autostart.AutostartError as exc:
            error = f"[автозапуск: {exc}]"
    return {**engine.get_settings(), "error": error}


class Personal(BaseModel):
    name: str = ""
    user_name: str = ""
    about: str = ""
    persona_ru: str = ""


@app.get("/api/personal")
def get_personal():
    return engine.get_personal()


@app.post("/api/personal")
def set_personal(p: Personal):
    engine.set_personal({"name": p.name, "user_name": p.user_name, "about": p.about,
                         "persona_ru": p.persona_ru})
    return engine.get_personal()


class Story(BaseModel):
    life: str = ""
    secret: str = ""


@app.get("/api/story")
def get_story():
    return engine.get_story()


@app.post("/api/story")
def set_story(s: Story):
    return engine.set_story(s.life, s.secret)


@app.post("/api/test")
def test_sound(which: str = "main"):
    engine.test_sound(which)
    return {"ok": True}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def setup_log(force: bool) -> None:
    """Без консоли (pythonw, автозапуск) сообщения пишутся в bina.log; без этого первая же печать в None уронила бы загрузку."""
    if not force and sys.stdout is not None:
        return
    try:
        mode = "w" if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000 else "a"
        f = open(LOG_FILE, mode, encoding="utf-8", buffering=1)
    except OSError:
        f = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = f
    print(f"\n--- запуск {time.strftime('%Y-%m-%d %H:%M:%S')} ---")


def single_instance():
    """Держит занятым служебный порт, пока Бина работает. None, если она уже запущена."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def start_watcher(watcher) -> None:
    if watcher.start():
        print("[наблюдатель запущен: напоминания и разговоры по своей инициативе]")


def finish_start(watcher) -> None:
    """Автозапуск: окно уже открыто, а Ollama ещё поднимается. Ждём её в фоне и доделываем то, для чего она нужна."""
    try:
        t = time.perf_counter()
        if engine.wait_ollama(OLLAMA_WAIT):
            print(f"[Ollama ответила через {time.perf_counter() - t:.0f} с после открытия]")
        else:
            print("[Ollama не ответила за две минуты; продолжаю без неё, ответы появятся, когда она запустится]")
        with lock:
            engine.resolve_models()
        engine.warm_model()
    except Exception as e:
        print(f"[ожидание Ollama: {e}]")
    finally:
        READY.set()
    start_watcher(watcher)


MAIN_WIN = None


def quit_app(delay: float = 1.5) -> None:
    """Закрыть Бину самой. Пауза — чтобы окно успело показать последнее сообщение."""
    def run():
        time.sleep(delay)
        try:
            if MAIN_WIN is not None:
                MAIN_WIN.destroy()
                time.sleep(8)  # обычно main() к этому времени уже завершил программу
        except Exception as e:
            print(f"[закрываю окно: {e}]")
        if AV is not None:
            AV.stop_shell()
        os._exit(0)
    threading.Thread(target=run, name="quit", daemon=True).start()


def main():
    global bina, MAIN_WIN
    t0 = time.perf_counter()
    auto = autostart.FLAG in sys.argv[1:]
    setup_log(force=auto)
    for stream in (sys.stdout, sys.stderr):  # вывод в файл — построчно, иначе при выходе через os._exit он теряется
        try:
            stream.reconfigure(line_buffering=True)
        except Exception:
            pass
    guard = single_instance()
    if guard is None:
        print("Бина уже запущена: её окно открыто или свёрнуто на панели задач.")
        sys.exit(0 if auto else 1)
    for text in STORAGE_NOTES:
        print(text)
    late = auto and not engine.wait_ollama(0)  # вход в Windows: Ollama стартует одновременно с нами
    if late:
        READY.clear()
    engine.init_audio()
    bina = engine.Bina()
    watcher = initiative.Watcher(engine.policy, run_initiative, talked_today=engine.talked_today,
                                 reminders=engine.reminder_store, feelings=engine.heart,
                                 since_chat=engine.seconds_since_chat,
                                 followup=lambda: engine.memory_ep.due_plan() if engine.LIVELY else None,
                                 maintenance=maintenance, breaks=engine.coach)
    engine.WATCHER = watcher
    global AV
    try:
        win = sys.platform == "win32"
        AV = avatar.Avatar(engine.BASE, probe=initiative.WinProbe() if win else None,
                           geometry=avatar.Geometry() if win else None)
        engine.AVATAR = AV
        engine.SAY_HOOKS.append(AV.on_say)
    except Exception as e:
        print(f"[аватар недоступен: {e}]")
    engine.NOTIFY = notify
    engine.QUIT = quit_app
    if late:
        threading.Thread(target=finish_start, args=(watcher,), name="wait-ollama", daemon=True).start()
    else:
        start_watcher(watcher)
    threading.Thread(target=autosleep_loop, name="autosleep", daemon=True).start()
    print(f"[запуск: голос и настройки готовы за {time.perf_counter() - t0:.1f} с]")

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}/"
    print(f"[запуск: сервер готов за {time.perf_counter() - t0:.1f} с, открываю окно]")

    try:
        import webview
        try:  # text_select: без него pywebview запрещает выделять и копировать текст в окне
            main_win = webview.create_window("Бина", url, width=1100, height=780, min_size=(520, 560), text_select=True)
        except TypeError:  # очень старый pywebview без text_select
            main_win = webview.create_window("Бина", url, width=1100, height=780, min_size=(520, 560))
        MAIN_WIN = main_win
        avatar_wins = []
        if AV is not None:
            AV.port = port
        if AV is not None and AV.cfg.get("enabled") and not AV.start_shell(port):
            # нет Electron — окошко pywebview в углу (прозрачным pywebview на Windows не бывает)
            x, y, w, h = AV.box_rect()
            opts = dict(x=x, y=y, width=w, height=h, frameless=True, on_top=True, easy_drag=False, resizable=False)
            try:
                win = webview.create_window(f"{avatar.TITLE} 1", url + "avatar", focus=False, **opts)
            except TypeError:  # старый pywebview без focus
                win = webview.create_window(f"{avatar.TITLE} 1", url + "avatar", **opts)
            avatar_wins.append(("", win))

        def close_avatars():
            if AV is not None:
                AV.stop_shell()
            for _, win in avatar_wins:
                try:
                    win.destroy()
                except Exception:
                    pass
        if AV is not None:
            try:  # закрыли главное окно — уходит и аватар, иначе программа не завершится
                main_win.events.closed += close_avatars
            except Exception:
                pass

        def after_start():
            if avatar_wins:
                time.sleep(2)
                try:
                    AV.after_shown(avatar_wins)
                except Exception as e:
                    print(f"[аватар: {e}]")
        webview.start(after_start)
    except Exception as e:
        print(f"[окно не открылось ({e}), открываю в браузере; для выхода закройте этот терминал]")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    engine.shutdown_audio()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    os._exit(0)


def fatal(exc: BaseException) -> None:
    """Сбой при запуске: подробности в журнал, а в Bina.exe (без консоли) ещё и окно с сообщением."""
    import traceback
    print("[сбой запуска]\n" + "".join(traceback.format_exception(exc)))
    if os.environ.get(rebuild.AFTER_UPDATE):
        return  # первый запуск после пересборки: скрипт сам вернёт прежнюю версию
    if paths.FROZEN and sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, f"Бина не смогла запуститься:\n{exc}\n\nПодробности в файле:\n{LOG_FILE}", "Бина", 0x10)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:
        fatal(exc)
        sys.exit(1)
