"""Отношение к пользователю: 13 ступеней от ненависти до любви (bond.py)."""
import unittest

import _stubs  # noqa: F401
import bond as bd


class Clock:
    def __init__(self, t=1_796_800_000.0):
        self.t = t

    def __call__(self):
        return self.t


class AttitudeTests(unittest.TestCase):
    def setUp(self):
        self.c = Clock()
        self.b = bd.Bond(None, None, clock=self.c)

    def test_starts_as_pals_and_has_13_stages(self):
        self.assertEqual(len(bd.STAGES), 13)
        self.assertEqual(self.b.stage()[1], "приятели")

    def test_rudeness_can_lead_to_hate_and_it_cools(self):
        for _ in range(17):
            self.b.rude()
        self.assertEqual(self.b.stage()[1], "ненависть")
        self.assertIn("ненавидишь", self.b.prompt())
        self.c.t += 30 * 86400  # месяц без новых обид — злость остыла
        self.assertGreaterEqual(self.b.attitude, -40)

    def test_apology_helps_more_when_angry(self):
        for _ in range(8):
            self.b.rude()
        before = self.b.attitude
        self.b.apologized()
        self.assertEqual(self.b.attitude - before, 6)

    def test_love_needs_trust_and_time(self):
        for day in range(60):
            self.c.t += 86400
            for _ in range(3):
                self.b.message()
            self.b.shared()
            self.b.answered_initiative()
            self.b.care()
        self.assertGreaterEqual(self.b.attitude, 92)
        self.assertEqual(self.b.stage()[1], "любовь")
        self.assertIn("никогда не тянешь его от них", self.b.prompt())

    def test_daily_cap_and_trust_cap(self):
        for _ in range(20):
            self.b.shared()
            self.b.care()
            self.b.warmth(1)
        self.assertLessEqual(self.b.attitude, 35 + bd.ATT_DAILY_UP)
        self.b.s["att"], self.b.s["trust"] = 54.0, 20.0
        self.c.t += 86400
        self.b.shared()
        self.assertEqual(self.b.attitude, 56)  # не выше доверия (оно само выросло до 21) + 35

    def test_stage_change_is_noticed(self):
        self.b.s.update({"att": 54.0, "trust": 60.0, "stage": "друзья"})
        self.b.shared()
        self.assertEqual(self.b.stage()[1], "близкие друзья")
        self.assertIn("было «друзья»", self.b.prompt())
        self.c.t += 3 * 86400
        self.assertNotIn("было «друзья»", self.b.prompt())
