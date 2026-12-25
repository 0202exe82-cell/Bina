"""Аватар: настройки, кэш библиотек с CDN, состояние для страницы, команда /аватар."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import avatar
import engine


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CdnTests(unittest.TestCase):
    def test_cache_and_whitelist(self):
        d = Path(tempfile.mkdtemp())
        calls = []

        def op(url, timeout=0):
            calls.append(url)
            if "jsdelivr" in url:
                raise OSError("нет сети")
            return FakeResp(b"export const x = 1;")
        rel = "three@0.169.0/build/three.module.js"
        self.assertEqual(avatar.cdn_file(rel, d, urlopen=op), b"export const x = 1;")
        self.assertEqual(len(calls), 2)                       # jsdelivr не ответил — взяли с unpkg
        self.assertEqual(avatar.cdn_file(rel, d, urlopen=op), b"export const x = 1;")
        self.assertEqual(len(calls), 2)                       # второй раз — из кэша
        self.assertIsNotNone(avatar.cdn_file("@pixiv/three-vrm-animation@3.1.0/lib/three-vrm-animation.module.js",
                                             d, urlopen=op))
        for bad in ("../secret.js", "evil@1.0/x.js", "three@0.169.0/../../x.js", "three@0.169.0/a.exe"):
            self.assertIsNone(avatar.cdn_file(bad, d, urlopen=op), bad)


class StateTests(unittest.TestCase):
    def test_state_events_and_foreground(self):
        d = Path(tempfile.mkdtemp())

        class Probe:
            fg = ("blender.exe", "C:/b/blender.exe", "Blender", False)

            def foreground(self):
                return self.fg
        pr = Probe()
        av = avatar.Avatar(d, probe=pr)
        av.on_say("Привет,   Алекс!")
        st = av.state(0, speaking=True, thinking=False, offended=False, sleepy=False)
        self.assertEqual(st["events"][0]["text"], "Привет, Алекс!")
        self.assertTrue(st["fg_known"])
        self.assertEqual(st["has_model"], avatar.Avatar.default_model.exists())
        self.assertEqual(av.state(st["seq"], False, False, False, False)["events"], [])
        pr.fg = (av.own_exe, "", "Бина — аватар", True)      # щёлкнули по самому аватару — не «игра»
        self.assertFalse(av.state(0, False, False, False, False)["fullscreen"])
        pr.fg = ("game.exe", "", "Game", True)
        self.assertTrue(av.state(0, False, False, False, False)["fullscreen"])

    def test_monitors_and_move(self):
        class Geo:
            mons = [{"id": "D1", "l": 0, "t": 0, "r": 3840, "b": 2160, "wl": 0, "wt": 0, "wr": 3840, "wb": 2064,
                     "primary": True, "scale": 1.5, "h": 1},
                    {"id": "D2", "l": 3840, "t": 0, "r": 4920, "b": 1920, "wl": 3840, "wt": 0, "wr": 4920, "wb": 1872,
                     "primary": False, "scale": 1.0, "h": 2}]

            def monitors(self): return list(self.mons)
            def fg_monitor(self, m): return "D2"
            def screen(self): return {"w": 3840, "h": 2160}
            def work_area(self): return {"l": 0, "t": 0, "r": 3840, "b": 2064}
            def cursor(self): return {"x": 1, "y": 1}
            def windows(self): return [{"l": 4000, "t": 500, "r": 4800, "b": 1500, "title": "Chrome", "fg": True}]
        g = Geo()
        av = avatar.Avatar(Path(tempfile.mkdtemp()), geometry=g)
        st = av.state(0, False, False, False, False)
        self.assertEqual((st["where"], st["fg_mon"], st["windows"][0]["mon"]), ("D1", "D2", "D2"))
        av.move("D2", "left")
        st = av.state(0, False, False, False, False)
        self.assertEqual((st["where"], st["entry"]["side"], st["entry"]["seq"]), ("D2", "left", 1))
        g.mons = g.mons[:1]                                   # второй монитор отключили
        self.assertEqual(av.state(0, False, False, False, False)["where"], "D1")
        av.last_fg = ("chrome.exe", True)
        self.assertEqual(av.state(0, False, False, False, False)["fg_kind"], "video")
        av.last_fg = ("stalker2.exe", True)
        self.assertEqual(av.state(0, False, False, False, False)["fg_kind"], "game")

    def test_anims_and_music(self):
        d = Path(tempfile.mkdtemp())
        av = avatar.Avatar(d)
        self.assertEqual(av.anim_names(), ["idle.vrma"])  # своей нет — встроенная из Project AIRI
        self.assertTrue(av.anim_file("idle.vrma").exists())
        av.anim_dir.mkdir(parents=True)
        (av.anim_dir / "walk.vrma").write_bytes(b"x")
        (av.anim_dir / "bad name.vrma").write_bytes(b"x")
        (av.anim_dir / "Sit_2.FBX").write_bytes(b"x")
        (av.anim_dir / "notes.txt").write_bytes(b"x")
        self.assertEqual(av.anim_names(), ["Sit_2.FBX", "idle.vrma", "walk.vrma"])
        (av.anim_dir / "idle_2.fbx").write_bytes(b"x")
        self.assertNotIn("idle.vrma", av.anim_names())  # своя idle есть — встроенная не нужна
        self.assertIsNone(av.anim_file("../bina.vrm"))
        self.assertIsNone(av.anim_file("walk"))
        self.assertTrue(av.anim_file("walk.vrma").exists())
        self.assertTrue(avatar.MUSIC.search("Linkin Park — Numb — Яндекс Музыка"))
        self.assertFalse(avatar.MUSIC.search("Blender"))

    def test_command(self):
        d = Path(tempfile.mkdtemp())
        av = avatar.Avatar(d)
        b = engine.Bina.__new__(engine.Bina)
        with patch.object(engine, "AVATAR", av):
            self.assertIn("модель", b.run_command("/аватар", ""))
            self.assertIn("размер 1.4", b.run_command("/аватар", "размер 1,4"))
            self.assertIn("выключен", b.run_command("/аватар", "выкл"))
        self.assertEqual(avatar.load_cfg(d / "avatar.json"), {"enabled": False, "size": 1.4})

    def test_electron_shell(self):
        d = Path(tempfile.mkdtemp())
        t = [1000.0]
        av = avatar.Avatar(d, clock=lambda: t[0])
        self.assertFalse(av.start_shell(5000))                # нет electron.exe — окошко
        self.assertEqual(av.state(0, False, False, False, False)["mode"], "box")
        (d / "electron").mkdir()
        (d / "electron" / "electron.exe").write_bytes(b"")
        calls = []

        class Proc:
            def terminate(self): calls.append("stop")
        self.assertTrue(av.start_shell(5000, popen=lambda args, **kw: calls.append(args) or Proc()))
        self.assertIn("--bina-port=5000", calls[0])
        self.assertEqual(calls[0][1], str(av.shell_dir))
        info = av.shell_info()
        self.assertEqual((info["visible"], info["enabled"]), (True, True))
        self.assertEqual(av.state(0, False, False, False, False)["mode"], "overlay")
        av.hide()
        self.assertFalse(av.shell_info()["visible"])
        av.show()
        self.assertTrue(av.shell_info()["visible"])
        t[0] += 30                                            # оболочка давно не спрашивала — значит, её нет
        self.assertFalse(av.shell_alive())
        av.stop_shell()
        self.assertEqual(calls[-1], "stop")

    def test_credit(self):
        import json as _j
        import struct
        d = Path(tempfile.mkdtemp())
        meta = {"extensions": {"VRMC_vrm": {"meta": {"name": "Ryoshu", "authors": ["VampireHuzzband"]}}}}
        js = _j.dumps(meta).encode()
        js += b" " * (-len(js) % 4)
        glb = b"glTF" + struct.pack("<II", 2, 20 + len(js)) + struct.pack("<I", len(js)) + b"JSON" + js
        (d / "avatar").mkdir()
        (d / "avatar" / "bina.vrm").write_bytes(glb)
        av = avatar.Avatar(d)
        self.assertTrue(av.cfg["enabled"])
        self.assertEqual(av.model_credit(), "Ryoshu — VampireHuzzband")
        self.assertEqual(avatar.vrm_credit(d / "нет.vrm"), "")

    def test_prop_files(self):
        d = Path(tempfile.mkdtemp())
        av = avatar.Avatar(d)
        self.assertIsNotNone(av.prop_file("cup.stl"))           # встроенная из сборки
        (d / "avatar" / "props").mkdir(parents=True)
        (d / "avatar" / "props" / "cup.stl").write_bytes(b"x")
        self.assertEqual(av.prop_file("cup.stl"), d / "avatar" / "props" / "cup.stl")   # своя важнее
        self.assertIsNone(av.prop_file("../bina.vrm"))
        self.assertIsNone(av.prop_file("cup.exe"))

    def test_say_hook(self):
        got = []
        with patch.object(engine, "SAY_HOOKS", [got.append]):
            engine.say("Проверка")
        self.assertEqual(got, ["Проверка"])


if __name__ == "__main__":
    unittest.main()
