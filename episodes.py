"""Память о ходе общения и дневник Бины.

Когда разговор закончился (последняя реплика старше IDLE_MIN минут), Бина коротким запросом к модели
пересказывает его себе:
  * summary — о чём говорили, одной-двумя фразами (episodes.jsonl);
  * open — что пользователь собирался сделать или чего ждёт, с датой, если она прозвучала (plans.json):
    потом она сама спросит, как прошло;
  * diary — её собственная запись в дневнике: мысль или чувство по поводу разговора (diary.jsonl).

В системный промпт попадают несколько последних пересказов, незакрытые планы и пара записей дневника —
так у неё есть, за что зацепиться, и разговор продолжается, а не начинается заново.
Всё хранится только локально, в папке данных.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import storage

IDLE_MIN = 15           # разговор считается законченным, если столько минут не было реплик
MIN_USER_MSGS = 2       # слишком короткие разговоры не пересказываем
MAX_DIALOG_CHARS = 6000
RECENT_EPISODES = 4
RECENT_DIARY = 2
PLAN_TTL_DAYS = 30      # старые несбывшиеся планы забываются
UNDATED_AFTER_H = 20    # план без даты — спросить не раньше чем через столько часов

SYSTEM = (
    "Ты — {name}. {persona}\nТы перечитываешь свой разговор с пользователем, чтобы запомнить главное. "
    "Ответь строго в JSON без пояснений: "
    '{{"summary": "о чём говорили, 1-2 коротких предложения, от третьего лица о пользователе", '
    '"open": [{{"text": "что пользователь собирался сделать или чего ждёт", "due": "ГГГГ-ММ-ДД или пусто"}}], '
    '"diary": "твоя запись в дневнике: 1-2 предложения от первого лица — что ты подумала или почувствовала '
    'после этого разговора, честно и в своём характере, без слащавости", '
    '"self": ["новая подробность, которую ТЫ сама рассказала о себе в этом разговоре"]}}. '
    "В open — только то, о чём пользователь сам сказал, что сделает, попробует, ждёт или что у него случится "
    "(экзамен, поездка, распечатать деталь, позвонить), чтобы потом спросить, как прошло. Не выдумывай; если такого "
    "нет — пустой список. В self — только то, что действительно прозвучало в твоих репликах о тебе самой: твой "
    "вкус, привычка, воспоминание, ощущение, отношение к чему-то. Каждая — одной короткой фразой от первого лица "
    "(«Я люблю…», «Мне не по себе, когда…»). Не о пользователе, не о том, что ты умеешь как программа, без "
    "выдумывания нового; если ничего такого не говорила — пустой список. Дату ставь, только если она понятна из слов («завтра», «в пятницу», «13-го»); сегодня {today}."
)


def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def dialog_text(rows: list, assistant: str) -> str:
    lines = []
    for r in rows:
        who = "Пользователь" if r.get("role") == "user" else assistant
        lines.append(f"{who}: {_clip(r.get('text', ''), 500)}")
    text = "\n".join(lines)
    return text[-MAX_DIALOG_CHARS:]


def parse_digest(raw: str, today: datetime) -> dict | None:
    """Проверяет ответ модели. None — если ответ негодный."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    summary = _clip(data.get("summary", ""), 300)
    if len(summary) < 8:
        return None
    plans = []
    for item in data.get("open") or []:
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        text = _clip(item.get("text", ""), 140)
        if len(text) < 5:
            continue
        due = str(item.get("due") or "").strip()
        try:
            d = datetime.strptime(due, "%Y-%m-%d")
            due = d.strftime("%Y-%m-%d") if today - timedelta(days=1) <= d <= today + timedelta(days=366) else ""
        except ValueError:
            due = ""
        plans.append({"text": text, "due": due})
    diary = _clip(data.get("diary", ""), 400)
    own = [str(x) for x in (data.get("self") or []) if isinstance(x, str)][:6] \
        if isinstance(data.get("self"), list) else []
    return {"summary": summary, "open": plans[:3], "diary": diary if len(diary) >= 10 else "", "self": own}


class Episodes:
    def __init__(self, folder: Path | None, clock=time.time):
        self.folder = Path(folder) if folder else None
        self.clock = clock
        self.lock = threading.Lock()
        self.state = {"done": {}}  # сессия → время последней пересказанной реплики
        self.plans: list = []
        self._load()

    # ---------- файлы ----------
    def _p(self, name: str) -> Path | None:
        return self.folder / name if self.folder else None

    def _load(self):
        if not self.folder:
            return
        try:
            self.state = json.loads(self._p("episodes_state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {"done": {}}
        self.state.setdefault("done", {})
        try:
            self.plans = json.loads(self._p("plans.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.plans = []

    def _save(self):
        if not self.folder:
            return
        try:
            storage.save_text(self._p("episodes_state.json"), json.dumps(self.state, ensure_ascii=False))
            storage.save_text(self._p("plans.json"), json.dumps(self.plans, ensure_ascii=False, indent=1))
        except OSError:
            pass

    def _append(self, name: str, rec: dict):
        if not self.folder:
            return
        try:
            with open(self._p(name), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _read(self, name: str) -> list:
        if not self.folder:
            return []
        out = []
        try:
            with open(self._p(name), encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def episodes(self) -> list:
        return self._read("episodes.jsonl")

    def diary(self) -> list:
        return self._read("diary.jsonl")

    # ---------- пересказ законченных разговоров ----------
    def pending(self, rows: list, current_session: str = "") -> list:
        """[(сессия, реплики)] — законченные и ещё не пересказанные разговоры."""
        now = self.clock()
        by: dict = {}
        for r in rows:
            by.setdefault(r.get("session", ""), []).append(r)
        out = []
        for sid, rs in by.items():
            done = self.state["done"].get(sid, "")
            new = [r for r in rs if str(r.get("ts", "")) > done]
            if sum(r.get("role") == "user" for r in new) < MIN_USER_MSGS:
                continue
            try:
                last = datetime.fromisoformat(str(new[-1]["ts"])).timestamp()
            except (KeyError, ValueError):
                continue
            if now - last < IDLE_MIN * 60:
                continue  # разговор ещё идёт
            out.append((sid, new))
        return out

    def digest(self, sid: str, rows: list, ask_json, name: str = "Бина", persona: str = "") -> dict | None:
        """Пересказывает один разговор. ask_json(system, prompt) -> str."""
        today = datetime.fromtimestamp(self.clock())
        system = SYSTEM.format(name=name, persona=_clip(persona, 700), today=today.strftime("%Y-%m-%d (%A)"))
        try:
            raw = ask_json(system, dialog_text(rows, name))
        except Exception:
            return None
        res = parse_digest(raw, today.replace(hour=0, minute=0, second=0, microsecond=0))
        with self.lock:
            self.state["done"][sid] = str(rows[-1].get("ts", ""))
            # отметки не выбрасываем: без них старые разговоры пересказывались бы заново, и так по кругу
            if res:
                day = str(rows[0].get("ts", ""))[:10]
                self._append("episodes.jsonl", {"date": day, "session": sid, "summary": res["summary"]})
                if res["diary"]:
                    self._append("diary.jsonl", {"date": today.strftime("%Y-%m-%d %H:%M"), "text": res["diary"]})
                for p in res["open"]:
                    if not any(p["text"].lower() == q["text"].lower() for q in self.plans):
                        self.plans.append({"id": int(self.clock() * 1000) % 10**9 + len(self.plans),
                                           "text": p["text"], "due": p["due"], "created": self.clock(),
                                           "asked": False})
            self._save()
        return res

    # ---------- планы ----------
    def _fresh_plans(self) -> list:
        now = self.clock()
        return [p for p in self.plans if not p.get("asked") and now - p.get("created", now) < PLAN_TTL_DAYS * 86400]

    def due_plan(self) -> dict | None:
        """План, о котором пора спросить «как прошло»."""
        now = self.clock()
        today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        for p in self._fresh_plans():
            if p.get("due"):
                if p["due"] <= today and now - p["created"] > 3600:
                    return p
            elif now - p["created"] >= UNDATED_AFTER_H * 3600:
                return p
        return None

    def mark_asked(self, plan_id) -> None:
        with self.lock:
            for p in self.plans:
                if p.get("id") == plan_id:
                    p["asked"] = True
            now = self.clock()
            self.plans = [p for p in self.plans if now - p.get("created", now) < PLAN_TTL_DAYS * 86400]
            self._save()

    def remove_plan(self, number: int) -> dict | None:
        fresh = self._fresh_plans()
        if 1 <= number <= len(fresh):
            with self.lock:
                p = fresh[number - 1]
                self.plans = [q for q in self.plans if q is not p and q.get("id") != p.get("id")]
                self._save()
                if self.folder:
                    storage.forget(self._p("plans.json"))
            return p
        return None

    # ---------- для промпта и команд ----------
    def prompt(self, current_session: str = "") -> str:
        parts = []
        eps = [e for e in self.episodes() if e.get("session") != current_session][-RECENT_EPISODES:]
        if eps:
            parts.append(("Ваши недавние разговоры (чтобы помнить ход общения; не пересказывай их без повода):\n")
                         + "\n".join(f"— {e['date'][8:10]}.{e['date'][5:7]}: {e['summary']}" for e in eps))
        plans = self._fresh_plans()[:3]
        if plans:
            parts.append(("Что пользователь собирался сделать (при случае можешь спросить, как прошло):\n")
                         + "\n".join(f"— {p['text']}" + (f" ({p['due'][8:10]}.{p['due'][5:7]})" if p.get("due") else "")
                                     for p in plans))
        notes = self.diary()[-RECENT_DIARY:]
        if notes:
            parts.append(("Твои записи в дневнике (твои мысли; можешь изредка на них сослаться, но не цитируй дословно):\n")
                         + "\n".join(f"— {n['text']}" for n in notes))
        return "\n\n".join(parts)

    def diary_listing(self, n: int = 7) -> str:
        notes = self.diary()[-n:]
        if not notes:
            return "[в дневнике пока пусто: запись появляется после законченного разговора]"
        return "[мой дневник:\n" + "\n".join(f"{x['date']}: {x['text']}" for x in notes) + "]"

    def plans_listing(self) -> str:
        plans = self._fresh_plans()
        if not plans:
            return "[нет планов, о которых я собираюсь спросить]"
        lines = [f"{i}. {p['text']}" + (f" (к {p['due']})" if p.get("due") else "") for i, p in enumerate(plans, 1)]
        return "[запомнила, что ты собирался:\n" + "\n".join(lines) + "\nзабыть: /планы удалить номер]"
