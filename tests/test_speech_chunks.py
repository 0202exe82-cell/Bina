"""Озвучка по ходу ответа: следующие предложения уходят в голос, как только Бина замолчала."""
import unittest
from unittest.mock import patch

import _stubs  # noqa: F401
import engine


def fake_chat(tokens):
    def chat(**kw):
        for t in tokens:
            yield {"message": {"content": t}}
    return chat


class ChunkTests(unittest.TestCase):
    def run_stream(self, idle):
        said = []
        toks = ["Первое предложение. ", "Второе предложение, ", "чуть длиннее. ", "Третье. ", "Четвёртое."]
        with patch.object(engine.ollama, "chat", fake_chat(toks)), \
                patch.object(engine, "say", lambda t, **k: said.append(t)), \
                patch.object(engine, "speech_idle", lambda *a: idle):
            list(engine.stream_reply("m", [{"role": "user", "content": "x"}]))
        return said

    def test_idle_speaks_each_sentence_at_once(self):
        said = self.run_stream(idle=True)
        self.assertEqual([s.strip() for s in said],
                         ["Первое предложение.", "Второе предложение, чуть длиннее.", "Третье.", "Четвёртое."])

    def test_busy_merges_rest(self):
        said = self.run_stream(idle=False)
        self.assertEqual(len(said), 2)  # первое сразу, остальное — одним куском в конце
        self.assertIn("Второе", said[1])
        self.assertIn("Четвёртое", said[1])

    def test_speech_idle_tracks_queue_and_playback(self):
        old = engine._speech_inflight, engine._speak_until
        try:
            engine._speech_inflight, engine._speak_until = 0, 0.0
            self.assertTrue(engine.speech_idle())
            engine._speech_inflight = 1
            self.assertFalse(engine.speech_idle())
            engine._speech_inflight = 0
            engine._speak_until = engine.time.time() + 5
            self.assertFalse(engine.speech_idle())
            engine._speak_until = engine.time.time() + 1
            self.assertTrue(engine.speech_idle())  # меньше SPEECH_LEAD — пора готовить следующую фразу
        finally:
            engine._speech_inflight, engine._speak_until = old


if __name__ == "__main__":
    unittest.main()
