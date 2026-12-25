"""Домашняя метеостанция: опрос, журнал, прогноз по давлению, какие вопросы она перехватывает."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import weather_station as ws

READING = {"device": "bina-meteo", "t_out": 3.14, "h_out": 81, "t_in": 22.4, "h_in": None,
           "p_hpa": 1001.3, "light": 5, "uptime": 10}


class FakeStation:
    """Настоящий HTTP-сервер на 127.0.0.1, как прошивка ESP32."""

    def __init__(self, payload):
        self.payload = payload
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/weather":
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps(outer.payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.addr = f"127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class UnitTests(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(ws.normalize_url("192.168.1.50"), "http://192.168.1.50/weather")
        self.assertEqual(ws.normalize_url("bina-meteo.local/"), "http://bina-meteo.local/weather")
        self.assertEqual(ws.normalize_url("HTTP://x:8080/data"), "http://x:8080/data")
        self.assertEqual(ws.normalize_url(" "), "")

    def test_clean_drops_missing_and_absurd(self):
        d = ws.clean({"t_out": "3.14", "h_out": 81, "h_in": None, "p_hpa": 50, "light": float("nan"), "x": 1})
        self.assertEqual(d, {"t_out": 3.1, "h_out": 81.0})
        with self.assertRaises(ws.StationError):
            ws.clean([1, 2])

    def test_pressure_trend_and_forecast(self):
        now = 1_000_000
        rows = [{"ts": now - 3 * 3600, "p_hpa": 1005.0}, {"ts": now - 3600, "p_hpa": 1003.0}]
        self.assertEqual(ws.pressure_change(rows, now, 1001.0), -4.0)
        self.assertIn("быстро падает", ws.forecast(-4.0))
        self.assertIn("стабильное", ws.forecast(0.4))
        self.assertIn("растёт", ws.forecast(1.5))
        self.assertIsNone(ws.pressure_change([{"ts": now - 3600, "p_hpa": 1003.0}], now, 1001.0))  # мало истории
        self.assertEqual(ws.forecast(None), "")

    def test_describe(self):
        now = time.time()
        rows = [{"ts": now - 3 * 3600, "p_hpa": 1004.0, "t_out": 1.0}, {"ts": now - 7200, "t_out": 5.0},
                {"ts": now - 3600, "t_out": 2.0}]
        text = ws.describe(ws.clean(READING), rows, now)
        self.assertIn("на улице: +3.1 °C, влажность 81 %", text)
        self.assertIn("в комнате: +22.4 °C", text)
        self.assertIn("751 мм рт. ст.", text)
        self.assertIn("за 3 часа: -2.7 гПа", text)
        self.assertIn("погода, скорее всего, ухудшится", text)
        self.assertIn("от +1.0 °C до +5.0 °C", text)
        self.assertIn("темно", text)
        self.assertIn("не интернет", text)

    def test_summary(self):
        s = ws.summary(ws.clean(READING), [], time.time())
        self.assertEqual(s, "На улице 3 °C, влажность 81 %, в комнате 22 °C, давление 751 мм рт. ст..".replace("..", "."))

    def test_dew_point_fog_note(self):
        text = ws.describe({"t_out": 2.0, "h_out": 97}, [], time.time())
        self.assertIn("туман", text)

    def test_local_weather_questions(self):
        yes = ["Какая погода?", "какая погода на улице", "Сколько градусов за окном?", "Будет ли дождь?",
               "что надеть сегодня", "какое сейчас давление", "какая влажность в комнате", "How is the weather outside?",
               "какая погода будет на выходные"]
        no = ["Какая погода в Москве?", "погода в питере", "погода на Урале", "weather in London",
              "какая температура процессора", "давление в шинах", "Почему небо голубое?"]
        for q in yes:
            self.assertTrue(ws.is_local_weather(q), q)
        for q in no:
            self.assertFalse(ws.is_local_weather(q), q)


class StationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = FakeStation(dict(READING))

    def tearDown(self):
        self.fake.close()

    def test_fetch_and_log(self):
        st = ws.Station(self.tmp / "m.jsonl")
        st.url = ws.normalize_url(self.fake.addr)
        self.assertTrue(st.poll_once(now=1000))
        self.assertTrue(st.poll_once(now=1300))
        rows = ws.load_log(self.tmp / "m.jsonl")
        self.assertEqual([r["ts"] for r in rows], [1000, 1300])
        self.assertEqual(rows[0]["p_hpa"], 1001.3)
        self.assertNotIn("h_in", rows[0])

    def test_prune(self):
        p = self.tmp / "m.jsonl"
        now = 100 * 86400
        for ts in (now - 40 * 86400, now - 86400):
            ws.append_log(p, {"t_out": 1.0}, ts)
        ws.prune_log(p, keep_days=30, now=now)
        self.assertEqual(len(ws.load_log(p)), 1)

    def test_falls_back_to_recent_log_when_offline(self):
        p = self.tmp / "m.jsonl"
        st = ws.Station(p)
        st.url = "http://127.0.0.1:9/weather"  # никто не слушает
        self.assertEqual(st.read(), (None, 0))
        ws.append_log(p, {"t_out": -2.0}, time.time() - 60)
        data, ts = st.read()
        self.assertEqual(data, {"t_out": -2.0})
        self.assertTrue(st.error)

    def test_unreachable_is_station_error(self):
        with self.assertRaises(ws.StationError):
            ws.fetch("http://127.0.0.1:9/weather", timeout=0.5)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.STATION_ADDR, engine.LEARN, engine.HISTORY_FILE,
                      engine.SETTINGS_FILE, engine.station)
        self.tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.SETTINGS_FILE = self.tmp / "h.jsonl", self.tmp / "s.json"
        engine.station = ws.Station(self.tmp / "m.jsonl")
        engine.LEARN = False
        self.fake = FakeStation(dict(READING))

    def tearDown(self):
        engine.station.stop()
        self.fake.close()
        (engine.STATION_ADDR, engine.LEARN, engine.HISTORY_FILE,
         engine.SETTINGS_FILE, engine.station) = self.saved

    def run_q(self, q):
        sent, spoken = [], []
        chat = lambda **kw: (sent.append(kw["messages"][-1]["content"]), iter([{"message": {"content": "Ок."}}]))[1]
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda t, **k: spoken.append(t)), \
             patch.object(engine, "web_search", lambda q: ("[1] Погода: +5", "Источники: [1]")):
            events = list(engine.Bina().handle(q))
        return sent, [e["v"] for e in events if e["t"] == "note"], spoken

    def test_local_weather_from_station_not_internet(self):
        engine.set_station(self.fake.addr)
        sent, notes, _ = self.run_q("Какая сейчас погода на улице?")
        self.assertNotIn("🌐 Ищу в интернете: Какая погода в Москве?…", notes)
        self.assertIn("домашней метеостанции", sent[0])
        self.assertIn("+3.1 °C", sent[0])
        self.assertNotIn("/поиск", sent[0])  # подсказка «свежих данных нет» не добавляется
        engine.load_settings()
        self.assertEqual(engine.STATION_ADDR, self.fake.addr)

    def test_other_city_still_searches(self):
        engine.set_station(self.fake.addr)
        sent, notes, _ = self.run_q("Какая погода в Москве?")
        self.assertIn("🌐 Ищу в интернете: Какая погода в Москве?…", notes)
        self.assertIn("Погода: +5", sent[0])

    def test_station_offline_falls_back(self):
        engine.set_station("127.0.0.1:9")
        sent, notes, _ = self.run_q("Какая погода?")
        self.assertTrue(any("не отвечает" in n for n in notes))
        self.assertIn("Погода: +5", sent[0])  # вопрос о погоде: ищет сама

    def test_meteo_command(self):
        _, notes, spoken = self.run_q("/метео")
        self.assertIn("не подключена", notes[0])
        _, notes, spoken = self.run_q("/метео " + self.fake.addr)
        self.assertTrue(notes[0].startswith("На улице 3 °C"), notes)
        self.assertEqual(spoken[0], notes[0])
        _, notes, _ = self.run_q("/метео выкл")
        self.assertEqual(engine.STATION_ADDR, "")


if __name__ == "__main__":
    unittest.main()
