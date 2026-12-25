"""Живая речь для Silero: паузы и темп через SSML.

* «…» и «...» — пауза подлиннее, тире между словами — короткая, после «Хм», «Ну», «Слушай» в начале — заминка;
* темп и высота голоса — от настроения (mood_state.Mood.voice()).
Если SSML не сработал, текст читается как обычно.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

RATES = {"x-slow", "slow", "medium", "fast", "x-fast"}
PITCHES = {"x-low", "low", "medium", "high", "x-high"}
FILLER = re.compile(r"^(хм+|гм+|ну|слушай|знаешь|эх|ой|ах|ого|так|итак|ладно|кстати|м+)([,.!…]+)\s*", re.I)


def to_ssml(text: str, rate: str = "medium", pitch: str = "medium") -> str:
    rate = rate if rate in RATES else "medium"
    pitch = pitch if pitch in PITCHES else "medium"
    t = text.strip()
    filler = ""
    m = FILLER.match(t)
    if m:
        filler = escape(m.group(1)) + ('<break time="350ms"/>' if "…" in m.group(2) or "." in m.group(2)
                                       else '<break time="220ms"/>')
        t = t[m.end():]
    t = escape(t)
    t = re.sub(r"\s*(…|\.{3})\s*", '<break time="450ms"/> ', t)
    t = re.sub(r"\s+[—–]\s+", ' <break time="200ms"/> ', t)
    body = (filler + t).strip()
    if rate == "medium" and pitch == "medium":
        return f"<speak>{body}</speak>"
    return f'<speak><prosody rate="{rate}" pitch="{pitch}">{body}</prosody></speak>'


def needs_ssml(text: str, voice: dict) -> bool:
    """SSML нужен, только если есть что размечать — иначе обычный текст (быстрее и надёжнее)."""
    return bool(FILLER.match(text.strip()) or "…" in text or "..." in text or re.search(r"\s[—–]\s", text)
                or voice.get("rate", "medium") != "medium" or voice.get("pitch", "medium") != "medium")
