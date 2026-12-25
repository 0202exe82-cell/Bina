"""Озвучка русских чисел и подсказка с датой."""
import unittest
from datetime import datetime

import _stubs  # noqa: F401
import engine
import speech_ru as s


class SpeechTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(s.number(391), "триста девяносто один")
        self.assertEqual(s.number(2001, "f"), "две тысячи одна")
        self.assertEqual(s.number(1000000), "один миллион")
        self.assertEqual(s.number(-15), "минус пятнадцать")
        self.assertEqual(s.number(0), "ноль")
        self.assertEqual(s.plural(21, ("час", "часа", "часов")), "час")
        self.assertEqual(s.plural(12, ("час", "часа", "часов")), "часов")

    def test_speakable(self):
        self.assertEqual(s.speakable("17 × 23 = 391"), "семнадцать умножить на двадцать три равно триста девяносто один")
        self.assertEqual(s.speakable("Сегодня +7°C"), "Сегодня плюс семь градусов")
        self.assertEqual(s.speakable("Скидка 25%"), "Скидка двадцать пять процентов")
        self.assertEqual(s.speakable("в 9:00"), "в девять ровно")
        self.assertEqual(s.speakable("в 14:05"), "в четырнадцать ноль пять")
        self.assertEqual(s.speakable("пи 3,14"), "пи три целых четырнадцать сотых")
        self.assertEqual(s.speakable("1 000 000 рублей"), "один миллион рублей")
        self.assertEqual(s.speakable("курс 80,72 рубля"), "курс восемьдесят рублей семьдесят две копейки")
        self.assertEqual(s.speakable("цена 1500 ₽"), "цена тысяча пятьсот рублей")
        self.assertFalse(any(ch.isdigit() for ch in s.speakable("Версия 2.0, шаг 3 из 10, 50%, -5°")))

    def test_latin_and_units(self):
        self.assertEqual(s.speakable("LM386"), "эл эм триста восемьдесят шесть")
        self.assertEqual(s.speakable("Нужно 12 В и 2 А"), "Нужно двенадцать вольт и два ампера")
        self.assertEqual(s.speakable("10 мкФ"), "десять микрофарад")
        self.assertEqual(s.speakable("Arduino и USB"), "ардуино и ю эс би")
        self.assertFalse(any("a" <= ch.lower() <= "z" for ch in s.speakable("ESP32, Wi-Fi, Python, 5V")))

    def test_ordinals(self):
        self.assertEqual(s.speakable("Сейчас 2026 год"), "Сейчас две тысячи двадцать шестой год")
        self.assertEqual(s.speakable("в 1999 г."), "в тысяча девятьсот девяносто девятого года.")
        self.assertEqual(s.speakable("В 2000 году"), "В двухтысячном году")
        self.assertEqual(s.speakable("3 марта"), "третье марта")
        self.assertEqual(s.speakable("26 октября"), "двадцать шестое октября")

    def test_now_hint(self):
        dt = datetime(2026, 10, 26, 14, 5)
        self.assertEqual(engine.now_hint(dt), "[Сейчас: понедельник, 26 октября 2026 года, 14:05.]")


if __name__ == "__main__":
    unittest.main()


class GenderTests(unittest.TestCase):
    def test_gender_fix_for_glad(self):
        engine.PERSONAL["persona_ru"] = ""
        self.assertEqual(engine.fix_gender("Пожалуйста, рад был помочь!"), "Пожалуйста, рада была помочь!")
