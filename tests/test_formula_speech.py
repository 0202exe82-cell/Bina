"""Формулы вслух (formula_speech.py)."""
import unittest

import _stubs  # noqa: F401
import formula_speech as fs


class FormulaSpeechTests(unittest.TestCase):
    def test_kinematics_like_dima_reads_it(self):
        self.assertEqual(fs.speak_tex(r"x = x_0 + v_0 t - \frac{a t^2}{2}"),
                         "икс равно икс нулевое плюс вэ нулевое на тэ минус а на тэ квадрат на два")

    def test_more_physics(self):
        self.assertEqual(fs.speak_tex(r"E = mc^2"), "е равно эм на цэ квадрат")
        self.assertEqual(fs.speak_tex(r"v = \sqrt{2gh}"), "вэ равно корень из два на жэ на аш")
        self.assertEqual(fs.speak_tex(r"\Delta x = v_0 t"), "дельта икс равно вэ нулевое на тэ")
        self.assertEqual(fs.speak_tex(r"v_{max}=3,5"), "вэ макс равно три целых пять")
        self.assertIn("дробь: вэ минус вэ нулевое, делённое на тэ", fs.speak_tex(r"a = \frac{v - v_0}{t}"))

    def test_chemistry(self):
        self.assertEqual(fs.speak_tex(r"\ce{2H2 + O2 -> 2H2O}"), "два аш два плюс о два даёт два аш два о")
        self.assertEqual(fs.speak_tex(r"\ce{CaCO3 -> CaO + CO2}"),
                         "кальций цэ о три даёт кальций о плюс цэ о два")
        self.assertIn("феррум о аш трижды", fs.speak_tex(r"\ce{Fe(OH)3}"))

    def test_in_text_and_money(self):
        out = fs.speak_all(r"Энергия $E=mc^2$, а билет стоит 5$.")
        self.assertIn("е равно эм на цэ квадрат", out)
        self.assertIn("5$", out)

    def test_balanced(self):
        self.assertFalse(fs.balanced("Путь $x = x_0 +"))
        self.assertTrue(fs.balanced("Путь $x$ и 5$ ... $y$"))  # одиночный $ денег нечётен, но это редкость

    def test_numbers(self):
        self.assertEqual(fs.number("9,81"), "девять целых восемьдесят один")
        self.assertEqual(fs.number("2026"), "две тысячи двадцать шесть")
