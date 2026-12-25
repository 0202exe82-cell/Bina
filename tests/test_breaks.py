"""Советы сделать перерыв: 60 → 30 → 15 мин, потом обида; отошёл от ПК — сброс; Blender из Steam — не игра."""
import unittest
from datetime import datetime

import _stubs  # noqa: F401
import breaks as br
import feelings as fe
import initiative as ini

DAY = datetime(2026, 11, 13, 15, 0).timestamp()


class Clock:
    def __init__(self, t=DAY):
        self.t = t

    def __call__(self):
        return self.t


class Probe:
    def __init__(self):
        self.idle = 0.0
        self.fg = ("chrome.exe", "", "", False)

    def idle_seconds(self):
        return self.idle

    def foreground(self):
        return self.fg


class Flow(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(DAY - 7200)
        self.policy = ini.Policy(None, clock=self.clock)
        self.heart = fe.Feelings(None, clock=self.clock)
        self.coach = br.BreakCoach(clock=self.clock)
        self.clock.t = DAY
        self.probe = Probe()
        self.got = []
        self.w = ini.Watcher(self.policy, lambda ev: self.got.append(ev), probe=self.probe, clock=self.clock,
                             feelings=self.heart, breaks=self.coach)

    def run_for(self, minutes, step=30):
        out = []
        for _ in range(int(minutes * 60 / step)):
            self.clock.t += step
            ev = self.w.step()
            if ev and ev["kind"] == "break":
                out.append((ev["stage"], round(ev["minutes"] / 5) * 5))
        return out

    def test_escalation_then_offended(self):
        self.assertEqual(self.run_for(59), [])
        self.assertEqual(self.run_for(2), [(1, 60)])
        self.assertEqual(self.run_for(29), [])
        self.assertEqual(self.run_for(2), [(2, 90)])
        self.assertEqual(self.run_for(16), [(3, 105)])
        self.assertEqual(self.run_for(16), [(4, 120)])
        self.assertTrue(self.heart.offended)
        self.assertEqual(self.heart.reason, "break")
        self.assertIn("отдохнуть", self.heart.prompt())
        self.assertEqual(self.run_for(120), [])  # обиженная молчит

    def test_break_resets_and_absence_is_not_sitting(self):
        self.run_for(61)
        self.assertEqual(self.coach.stage, 1)
        self.probe.idle = 6 * 60  # отошёл на 6 минут
        self.run_for(1)
        self.assertEqual((self.coach.stage, self.coach.sit_start), (0, None))
        self.probe.idle = 3 * 3600  # его нет — советов нет
        self.assertEqual(self.run_for(180), [])
        self.probe.idle = 0
        self.assertEqual(self.run_for(59), [])

    def test_quiet_mode_and_chat_postpone(self):
        self.policy.quiet(120)
        self.assertEqual(self.run_for(90), [])
        self.policy.quiet(0)
        self.policy.chat_activity()
        self.assertEqual(self.run_for(2), [])  # идёт разговор — подождёт
        self.assertEqual([s for s, _ in self.run_for(3)], [1])

    def test_no_offence_for_character(self):
        self.heart.enabled = False
        self.run_for(61 + 32 + 16)
        self.assertEqual(self.run_for(16), [])
        self.assertEqual(self.coach.stage, 0)

    def test_disabled(self):
        self.coach.enabled = False
        self.assertEqual(self.run_for(200), [])
        self.assertIn("выкл", self.coach.report())

    def test_prompts(self):
        self.assertIn("уже 1 ч 0 мин без перерыва", br.describe({"stage": 1, "minutes": 60}))
        self.assertIn("Спокойно и мягко", br.instruction({"stage": 1}))
        self.assertIn("последнее предупреждение", br.instruction({"stage": 3}))
        self.assertIn("обиделась", br.instruction({"stage": 4}))
        self.assertEqual(ini.event_note({"kind": "break", "stage": 1}), "[долго сидит за компьютером без перерыва]")


class AppDetection(unittest.TestCase):
    def test_steam_blender_is_not_a_game(self):
        self.assertFalse(ini.is_quiet_app("blender.exe", r"D:\SteamLibrary\steamapps\common\Blender\blender.exe"))
        self.assertTrue(ini.is_quiet_app("game.exe", r"D:\SteamLibrary\steamapps\common\Game\game.exe"))
        self.assertEqual(ini.category("Code.exe"), "code")


if __name__ == "__main__":
    unittest.main()
