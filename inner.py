"""Внутренний мир Бины между разговорами: совместные проекты, её интересы и цели, её мнения.

После законченного разговора (вместе с пересказом, см. episodes.py) Бина отдельным коротким запросом к модели
перечитывает его и обновляет:
  * проекты — то, что вы делаете вместе или что пользователь делает и обсуждает с ней (плата ЦАП, метеостанция,
    сама Бина): что сделано (короткий журнал с датами), на чём остановились, что дальше, статус;
  * интересы — 3–5 тем, которые ЕЙ самой сейчас любопытны (выросли из разговоров); старые вытесняются новыми;
  * цели — 1–3 её открытых цели («узнать, заработал ли ЦАП», «уговорить его сделать перерыв в выходные»);
    закрываются, когда достигнуты, или забываются через GOAL_TTL_DAYS;
  * мнения — что она сама сказала о своих вкусах и оценках («Blender удобнее Компаса для органики»): чтобы через
    неделю не говорить обратное. Новое мнение о том же заменяет старое — она может передумать.

Всё это идёт в системную подсказку, так что разговор продолжается с того места, где остановился. Хранится
локально в inner.json. Команды: /проекты, /осебе (с «удалить номер»).
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import storage

MAX_PROJECTS = 12
PROMPT_PROJECTS = 4        # в подсказку — самые свежие активные
LOG_PER_PROJECT = 8
MAX_INTERESTS = 5
MAX_GOALS = 3
GOAL_TTL_DAYS = 21
MAX_OPINIONS = 40
PROMPT_OPINIONS = 10
PROJECT_STALE_DAYS = 45    # активный проект без новостей столько дней — «отложен»

SYSTEM = (
    "Ты — {name}. {persona}\nТы перечитываешь свой разговор с пользователем, чтобы обновить свои заметки. "
    "Ответь строго в JSON без пояснений:\n"
    '{{"projects": [{{"name": "короткое название проекта", "done": "что сделали/обсудили по нему в этом разговоре, '
    'одна фраза", "next": "на чём остановились или что дальше, одна фраза или пусто", '
    '"status": "active|paused|done"}}], '
    '"goals_done": [номера твоих целей из списка ниже, которые достигнуты в этом разговоре], '
    '"new_goals": ["твоя новая цель: что ТЫ сама хочешь узнать у него, проверить или сделать, одна фраза"], '
    '"interests": [{{"topic": "тема, которая тебе самой стала интересна", "why": "почему, коротко"}}], '
    '"opinions": [{{"about": "о чём (2-4 слова)", "opinion": "твоё мнение, как ты его сказала, от первого лица"}}]}}\n'
    "Правила. projects — только настоящие дела, которые тянутся дольше одного разговора (плата, программа, "
    "модель для печати, учёба, ремонт), а не разовые вопросы; если проект уже есть в списке ниже — пиши его "
    "название ТОЧНО как в списке. new_goals — не больше одной, только если правда есть что узнать позже, иначе "
    "пустой список. interests — только если тема действительно зацепила тебя в разговоре. opinions — только "
    "мнения, которые прозвучали в ТВОИХ репликах. Ничего не выдумывай; пустые списки — нормально. Сегодня {today}.\n"
    "Сейчас в заметках:\n{notes}"
)


def _clip(text, n: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip(" -—•\"«»")
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[а-яёa-z0-9]+", str(text).lower()))


def similar(a: str, b: str, level: float = 0.7) -> bool:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    if a == b or (len(a) > 5 and a in b) or (len(b) > 5 and b in a):
        return True
    wa, wb = set(a.split()), set(b.split())
    if len(wa & wb) / len(wa | wb) >= level:          # по словам: «плата ЦАП» ≠ «плата УНЧ»
        return True
    # длинные фразы, отличающиеся окончаниями или парой слов
    return min(len(a), len(b)) > 25 and SequenceMatcher(None, a, b).ratio() >= max(level, 0.85)


def parse(raw: str) -> dict | None:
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
    lst = lambda k: data.get(k) if isinstance(data.get(k), list) else []  # noqa: E731
    projects = []
    for p in lst("projects")[:4]:
        if isinstance(p, dict) and len(_clip(p.get("name"), 60)) >= 3:
            st = str(p.get("status") or "active").strip().lower()
            projects.append({"name": _clip(p.get("name"), 60), "done": _clip(p.get("done"), 200),
                             "next": _clip(p.get("next"), 200),
                             "status": st if st in ("active", "paused", "done") else "active"})
    done = []
    for x in lst("goals_done"):
        try:
            done.append(int(x))
        except (TypeError, ValueError):
            pass
    goals = [_clip(g, 160) for g in lst("new_goals")[:1] if isinstance(g, str) and len(_clip(g, 160)) >= 8]
    interests = [{"topic": _clip(i.get("topic"), 60), "why": _clip(i.get("why"), 140)}
                 for i in lst("interests")[:2] if isinstance(i, dict) and len(_clip(i.get("topic"), 60)) >= 3]
    opinions = [{"about": _clip(o.get("about"), 50), "opinion": _clip(o.get("opinion"), 200)}
                for o in lst("opinions")[:3]
                if isinstance(o, dict) and len(_clip(o.get("about"), 50)) >= 2 and len(_clip(o.get("opinion"), 200)) >= 8]
    return {"projects": projects, "goals_done": done, "new_goals": goals, "interests": interests,
            "opinions": opinions}


class Inner:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.lock = threading.Lock()
        self.d = {"projects": [], "interests": [], "goals": [], "opinions": []}
        if self.path:
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k in self.d:
                        if isinstance(loaded.get(k), list):
                            self.d[k] = loaded[k]
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if not self.path:
            return
        try:
            storage.save_text(self.path, json.dumps(self.d, ensure_ascii=False, indent=1))
        except OSError:
            pass

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d")

    # ---------- живые списки ----------
    def goals(self) -> list:
        now = self.clock()
        return [g for g in self.d["goals"] if now - g.get("created", now) < GOAL_TTL_DAYS * 86400]

    def projects(self) -> list:
        """Свежие сверху; давно забытые активные помечаются отложенными."""
        now = self.clock()
        for p in self.d["projects"]:
            if p.get("status") == "active" and now - p.get("updated", now) > PROJECT_STALE_DAYS * 86400:
                p["status"] = "paused"
        return sorted(self.d["projects"], key=lambda p: -p.get("updated", 0))

    # ---------- после разговора ----------
    def notes_for_model(self) -> str:
        lines = []
        for p in self.projects()[:8]:
            lines.append(f"проект «{p['name']}» ({p.get('status', 'active')}): дальше — {p.get('next') or '?'}")
        for i, g in enumerate(self.goals(), 1):
            lines.append(f"твоя цель {i}: {g['text']}")
        if self.d["interests"]:
            lines.append("твои интересы: " + "; ".join(i["topic"] for i in self.d["interests"]))
        return "\n".join(lines) or "(пусто)"

    def digest(self, dialog: str, ask_json, name: str = "Бина", persona: str = "") -> dict | None:
        """Обновляет заметки по тексту законченного разговора. ask_json(system, prompt) -> str."""
        system = SYSTEM.format(name=name, persona=_clip(persona, 600), notes=self.notes_for_model(),
                               today=self._today())
        try:
            res = parse(ask_json(system, dialog))
        except Exception:
            return None
        if res:
            self.apply(res)
        return res

    def apply(self, res: dict) -> dict:
        """Применяет разбор; возвращает, что изменилось (для журнала в консоли)."""
        now, today = self.clock(), self._today()
        changed = {"projects": [], "goals_new": [], "goals_done": [], "interests": [], "opinions": []}
        with self.lock:
            # цели: закрыть достигнутые (номера по текущему живому списку), добавить новую
            live = self.goals()
            for n in sorted(set(res.get("goals_done") or []), reverse=True):
                if 1 <= n <= len(live):
                    g = live[n - 1]
                    changed["goals_done"].append(g["text"])
                    self.d["goals"] = [x for x in self.d["goals"] if x is not g]
            self.d["goals"] = self.goals()
            for text in res.get("new_goals") or []:
                if not any(similar(text, g["text"]) for g in self.d["goals"]):
                    self.d["goals"].append({"text": text, "created": now})
                    changed["goals_new"].append(text)
            del self.d["goals"][:-MAX_GOALS]
            # проекты
            for p in res.get("projects") or []:
                cur = next((x for x in self.d["projects"] if similar(x["name"], p["name"], 0.75)), None)
                if cur is None:
                    cur = {"name": p["name"], "log": [], "next": "", "status": "active", "created": now}
                    self.d["projects"].append(cur)
                if p["done"] and not any(similar(p["done"], e["text"], 0.85) for e in cur["log"][-3:]):
                    cur["log"].append({"date": today, "text": p["done"]})
                    del cur["log"][:-LOG_PER_PROJECT]
                if p["next"]:
                    cur["next"] = p["next"]
                cur["status"] = p["status"]
                cur["updated"] = now
                changed["projects"].append(cur["name"])
            if len(self.d["projects"]) > MAX_PROJECTS:   # лишние — самые давние законченные/отложенные
                keep = sorted(self.d["projects"], key=lambda x: (x.get("status") == "active", x.get("updated", 0)))
                self.d["projects"] = keep[-MAX_PROJECTS:]
            # интересы: новое или освежённое — в конец, старое вытесняется
            for i in res.get("interests") or []:
                self.d["interests"] = [x for x in self.d["interests"] if not similar(x["topic"], i["topic"])]
                self.d["interests"].append({**i, "date": today})
                changed["interests"].append(i["topic"])
            del self.d["interests"][:-MAX_INTERESTS]
            # мнения: о том же — заменяет (передумала)
            for o in res.get("opinions") or []:
                self.d["opinions"] = [x for x in self.d["opinions"] if not similar(x["about"], o["about"], 0.8)]
                self.d["opinions"].append({**o, "date": today})
                changed["opinions"].append(o["opinion"])
            del self.d["opinions"][:-MAX_OPINIONS]
            self._save()
        return changed

    # ---------- в подсказку ----------
    def prompt(self) -> str:
        parts = []
        act = [p for p in self.projects() if p.get("status") != "done"][:PROMPT_PROJECTS]
        if act:
            lines = []
            for p in act:
                last = p["log"][-1] if p.get("log") else None
                line = f"— {p['name']}" + (" (отложен)" if p.get("status") == "paused" else "")
                if last:
                    line += f": последнее — {last['text']} ({last['date'][8:10]}.{last['date'][5:7]})"
                if p.get("next"):
                    line += f"; дальше — {p['next']}"
                lines.append(line)
            parts.append(("Ваши общие дела и проекты (продолжай с того места, где остановились; не перечисляй их "
                          "без повода, но к месту можешь спросить, как продвигается):\n") + "\n".join(lines))
        if self.d["interests"]:
            parts.append(("Что тебе самой сейчас интересно (твои интересы; изредка можешь заговорить об этом "
                               "или связать с разговором):\n")
                         + "\n".join(f"— {i['topic']}" + (f" ({i['why']})" if i.get("why") else "")
                                     for i in self.d["interests"]))
        goals = self.goals()
        if goals:
            parts.append(("Твои собственные цели (что ты хочешь узнать или сделать; добивайся их мягко, "
                                     "когда к месту, не всё сразу):\n")
                         + "\n".join(f"— {g['text']}" for g in goals))
        ops = self.d["opinions"][-PROMPT_OPINIONS:]
        if ops:
            parts.append(("Твои мнения, которые ты уже высказывала (не противоречь себе; если "
                                     "передумала — так и скажи, с причиной):\n")
                         + "\n".join(f"— {o['about']}: {o['opinion']}" for o in ops))
        return "\n\n".join(parts)

    # ---------- команды ----------
    def remove(self, kind: str, number: int) -> str | None:
        with self.lock:
            items = {"projects": self.projects(), "goals": self.goals(), "interests": self.d["interests"],
                     "opinions": self.d["opinions"]}[kind]
            if not 1 <= number <= len(items):
                return None
            item = items[number - 1]
            self.d[kind] = [x for x in self.d[kind] if x is not item]
            self._save()
            if self.path:
                storage.forget(self.path)
        return item.get("name") or item.get("text") or item.get("topic") or item.get("opinion")

    def set_status(self, number: int, status: str) -> str | None:
        with self.lock:
            items = self.projects()
            if not 1 <= number <= len(items):
                return None
            items[number - 1]["status"] = status
            items[number - 1]["updated"] = self.clock()
            self._save()
            return items[number - 1]["name"]

    def listing(self, kind: str) -> str:
        if kind == "projects":
            items = self.projects()
            if not items:
                return "[проектов пока нет: они появляются сами, когда вы что-то делаете вместе дольше одного разговора]"
            st = {"active": "идёт", "paused": "отложен", "done": "готов"}
            lines = []
            for i, p in enumerate(items, 1):
                lines.append(f"{i}. {p['name']} — {st.get(p.get('status'), '?')}")
                for e in p.get("log", [])[-3:]:
                    lines.append(f"     {e['date']}: {e['text']}")
                if p.get("next"):
                    lines.append(f"     дальше: {p['next']}")
            return ("[наши проекты:\n" + "\n".join(lines) +
                    "\nкоманды: /проекты готов N, /проекты отложить N, /проекты вернуть N, /проекты удалить N]")
        if kind == "goals":
            g = self.goals()
            return ("[мои цели:\n" + "\n".join(f"{i}. {x['text']}" for i, x in enumerate(g, 1)) +
                    "\nубрать: /осебе цели удалить N]") if g else "[своих целей у меня сейчас нет]"
        if kind == "interests":
            it = self.d["interests"]
            return ("[мне сейчас интересно:\n" + "\n".join(f"{i}. {x['topic']}" + (f" — {x['why']}" if x.get("why") else "")
                                                         for i, x in enumerate(it, 1)) +
                    "\nубрать: /осебе интересы удалить N]") if it else "[пока ничего особенно не зацепило]"
        ops = self.d["opinions"]
        return ("[мои мнения:\n" + "\n".join(f"{i}. {x['about']}: {x['opinion']}" for i, x in enumerate(ops, 1)) +
                "\nубрать: /осебе мнения удалить N]") if ops else "[я пока ни о чём не высказывала своего мнения]"
