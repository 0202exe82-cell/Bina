"""Мир вокруг: город, погода, луна, воздух, магнитные бури, новости — без настоящей сети."""
import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import world

GEO = {"results": [{"name": "Казань", "country": "Россия", "admin1": "Татарстан", "latitude": 55.79,
                    "longitude": 49.12, "timezone": "Europe/Moscow"}]}
FC = {"current": {"temperature_2m": -7.4, "apparent_temperature": -12.6, "relative_humidity_2m": 80,
                  "weather_code": 73, "wind_speed_10m": 5.2, "wind_gusts_10m": 14.0, "precipitation": 0.3,
                  "cloud_cover": 100, "is_day": 1},
      "daily": {"weather_code": [73, 0], "temperature_2m_max": [-5.2, -10.1], "temperature_2m_min": [-9.8, -18.3],
                "precipitation_sum": [3.1, 0], "precipitation_probability_max": [90, 5],
                "sunrise": ["2026-12-08T08:00", "2026-12-09T08:01"], "sunset": ["2026-12-08T15:52", "2026-12-09T15:52"],
                "daylight_duration": [28320.0, 28260.0], "wind_gusts_10m_max": [15, 6]}}
AIR = {"current": {"european_aqi": 27, "pm2_5": 8.1}}
KP = [{"time_tag": "2026-12-08T09:00:00", "kp": 2.0, "observed": "observed", "noaa_scale": None},
      {"time_tag": "2026-12-08T21:00:00", "kp": 5.33, "observed": "predicted", "noaa_scale": "G1"},
      {"time_tag": "2026-12-12T00:00:00", "kp": 8.0, "observed": "predicted", "noaa_scale": "G4"}]


def getter(calls):
    def get(url, params=None, timeout=0):
        calls.append(url)
        if url == world.GEO_URL:
            return GEO if params["name"].lower() == "казань" else {"results": []}
        return copy.deepcopy({world.FORECAST_URL: FC, world.AIR_URL: AIR, world.KP_URL: KP}[url])
    return get


class WorldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bina_world_"))
        self.calls = []
        self.clock = [1_796_750_000.0]
        self.w = world.World(self.tmp / "world.json", getter=getter(self.calls),
                             news_fn=lambda city: [{"title": "В Казани открыли каток", "source": "x", "url": "u"}],
                             clock=lambda: self.clock[0])
        self.w.start = lambda: True  # без фонового потока в тестах

    def test_refresh_and_summary(self):
        self.w.configure("Казань")
        snap = self.w.refresh()
        text = world.summary(snap)
        for part in ("Казань, Россия", "Сейчас: -7°C", "снег", "порывы до 14 м/с", "Завтра: от -18 до -10°C",
                     "вероятность осадков 90%", "Восход 08:00, закат 15:52", "день длится 7 ч 52 мин", "Луна:",
                     "Воздух: нормальный", "Местные новости за сутки: В Казани открыли каток"):
            self.assertIn(part, text, part)
        self.assertTrue((self.tmp / "world.json").exists())

    def test_kp_window(self):
        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(world.kp_max(lambda url, params=None, timeout=0: KP, now), 5.33)
        self.assertIn("магнитная буря", world.kp_word(5.33))

    def test_unknown_city(self):
        self.w.configure("Нигдеград")
        self.assertEqual(self.w.refresh(), {})
        self.assertIn("не найден", self.w.error)
        self.assertIn("не удалось", self.w.report())

    def test_prompt_is_frozen_for_two_hours(self):
        self.w.configure("Казань")
        self.w.refresh()
        first = self.w.prompt()
        self.assertIn("ты сама этого не видишь", first)
        self.w.snap["forecast"]["current"]["temperature_2m"] = 3.0
        self.clock[0] += 3600
        self.assertEqual(self.w.prompt(), first)  # системный промпт не меняется каждую минуту (кэш Ollama)
        self.clock[0] += 3 * 3600
        self.assertIn("+3°C", self.w.prompt())

    def test_news_not_refetched_every_time(self):
        n = []
        self.w.news_fn = lambda city: n.append(city) or []
        self.w.configure("Казань")
        self.w.refresh()
        self.clock[0] += 1800
        self.w.refresh()
        self.assertEqual(len(n), 1)

    def test_moon(self):
        idx, illum = world.moon_phase(datetime(2000, 1, 21, 4, 40, tzinfo=timezone.utc))  # полнолуние
        self.assertEqual(world.MOON_RU[idx], "полнолуние")
        self.assertGreater(illum, 0.98)


class EngineWorldTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.CITY, engine.WORLD)
        w = world.World(None, getter=getter([]), news_fn=lambda c: [])
        w.start = lambda: True
        w.configure("Казань")
        w.refresh()
        engine.WORLD, engine.CITY = w, "Казань"

    def tearDown(self):
        engine.CITY, engine.WORLD = self.saved

    def test_system_prompt_has_city(self):
        self.assertIn("Казань", engine.Bina().system_prompt())

    def test_weather_question_uses_city_data_not_search(self):
        sent = []
        b = engine.Bina()
        with patch.object(engine, "STATION_ADDR", ""), patch.object(engine, "SMART_SEARCH", True), \
             patch.object(engine, "web_search", side_effect=AssertionError("поиск не нужен")), \
             patch.object(engine, "stream_reply", lambda m, msgs: sent.append(msgs) or iter(["Снег идёт."])), \
             patch.object(engine, "say", lambda *a, **k: None), patch.object(engine, "log", lambda *a, **k: None):
            list(b.handle("какая погода на улице?"))
        self.assertIn("Погода и обстановка в городе", sent[0][-1]["content"])

    def test_city_command(self):
        with patch.object(engine, "save_settings", lambda: None), patch.object(engine, "world_apply", lambda: None):
            out = engine.Bina().run_command("/город", "")
        self.assertIn("Казань", out)
