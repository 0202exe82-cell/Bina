"""Локальный сервер: чужие сайты не проходят; автозапуск не держит окно, пока поднимается Ollama."""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import _stubs  # noqa: F401
import bina
import uvicorn


class LocalOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = bina.free_port()
        cls.server = uvicorn.Server(uvicorn.Config(bina.app, host="127.0.0.1", port=cls.port, log_level="error"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        while not cls.server.started:
            time.sleep(0.02)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(5)

    def ask(self, path="/api/avatar/shell", data=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                     headers={k.replace("_", "-"): v for k, v in headers.items()})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_own_window_and_avatar_pass(self):
        me = f"http://127.0.0.1:{self.port}"
        self.assertEqual(self.ask(), 200)  # оболочка аватара: без заголовков браузера
        self.assertEqual(self.ask("/", Sec_Fetch_Site="none"), 200)
        self.assertEqual(self.ask("/api/avatar/hide", b"", Origin=me, Sec_Fetch_Site="same-origin"), 200)

    def test_foreign_sites_are_rejected(self):
        self.assertEqual(self.ask(Host=f"evil.example:{self.port}"), 403)  # подмена DNS
        self.assertEqual(self.ask("/api/avatar/hide", b"", Origin="http://evil.example"), 403)
        self.assertEqual(self.ask("/api/avatar/hide", b"", Origin="null"), 403)
        self.assertEqual(self.ask("/api/avatar/hide", b"", Origin="http://127.0.0.1:1"), 403)
        self.assertEqual(self.ask("/api/start", Sec_Fetch_Site="cross-site"), 403)
        self.assertEqual(self.ask("/api/start", Sec_Fetch_Site="same-site"), 403)

    def test_answer_still_streams(self):
        gate = threading.Event()
        fake = MagicMock()

        def handle(text):
            yield {"t": "token", "v": "раз"}
            gate.wait(5)
            yield {"t": "token", "v": "два"}
        fake.handle = handle
        with patch.object(bina, "bina", fake):
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/chat", data=b'{"text": "x"}',
                                         headers={"Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                self.assertEqual(json.loads(r.readline())["v"], "раз")  # пришло до конца ответа
                gate.set()
                self.assertEqual(json.loads(r.readline())["v"], "два")


class LateOllamaTests(unittest.TestCase):
    def setUp(self):
        bina.READY.clear()
        self.addCleanup(bina.READY.set)

    def test_chat_waits_with_explanation(self):
        fake = MagicMock()
        fake.handle.return_value = [{"t": "token", "v": "ответ"}]
        with patch.object(bina, "bina", fake):
            lines = bina.chat_lines(bina.Msg(text="привет"))
            self.assertIn("ещё запускается", next(lines))
            fake.handle.assert_not_called()
            self.assertFalse(bina.lock.locked())  # остальные кнопки окна работают
            bina.READY.set()
            self.assertIn("ответ", "".join(lines))

    def test_finish_start_always_releases_window(self):
        for ok in (True, False, RuntimeError("сбой")):
            bina.READY.clear()
            watcher = MagicMock()
            wait = {"side_effect": ok} if isinstance(ok, Exception) else {"return_value": ok}
            with patch.object(bina.engine, "wait_ollama", **wait), patch.object(bina.engine, "warm_model"), \
                 patch.object(bina.engine, "resolve_models"):
                bina.finish_start(watcher)
            self.assertTrue(bina.READY.is_set())
            watcher.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
