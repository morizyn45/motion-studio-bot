import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from motionstudio import storyboard as SB  # noqa: E402
from motionstudio import commands as C  # noqa: E402
from motionstudio import bot  # noqa: E402

STORY = ("In 2013, a college dropout named Kat started buying Bitcoin with the $1,000 she had saved from waitressing. "
         "Her friends laughed. By 2017, that $1,000 had turned into more than $90,000. She didn't sell at the top, "
         "and watched it fall 80%. But she held. The lesson: conviction pays, but only if you can survive the drawdown.")


class NoKeyMixin:
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {"GROQ_API_KEY": ""})
        self._env.start()

    def tearDown(self):
        self._env.stop()


class TestFallbackPlanning(NoKeyMixin, unittest.TestCase):
    def test_story(self):
        sb = SB.fallback_storyboard(STORY, "story")
        self.assertEqual(sb["template"], "story")
        types = [s["type"] for s in sb["scenes"]]
        self.assertEqual(types[0], "hook")
        self.assertIn("beat", types)
        self.assertEqual(types[-1], "punchline")
        self.assertLessEqual(types.count("beat"), 6)
        self.assertGreater(sb["duration"], 3)
        self.assertLessEqual(sb["duration"], 22.5)
        self.assertEqual(sb["theme"], "terminal")  # crypto story -> terminal green by default
        self.assertEqual([s["index"] for s in sb["scenes"] if s["type"] == "beat"],
                         list(range(1, types.count("beat") + 1)))

    def test_story_single_sentence(self):
        sb = SB.fallback_storyboard("The market always rewards patience.", "story")
        self.assertEqual(sb["scenes"][0]["type"], "hook")

    def test_quote(self):
        sb = SB.fallback_storyboard("Warren Buffett | Rule No. 1: Never lose money.", "quote")
        sc = sb["scenes"][0]
        self.assertEqual(sc["type"], "quote")
        self.assertEqual(sc["speaker"], "Warren Buffett")
        self.assertEqual(sc["quote"], "Rule No. 1: Never lose money.")
        self.assertEqual(SB.parse_quote_spec('"Price is what you pay." - Warren Buffett')[0], "Warren Buffett")

    def test_chart(self):
        title, bars = SB.parse_chart_spec("Returns in 2024 | Bitcoin: 120%, S&P 500: 23%, Gold: $2.7K, Bonds: -1.3%")
        self.assertEqual(title, "Returns in 2024")
        self.assertEqual([b["label"] for b in bars], ["Bitcoin", "S&P 500", "Gold", "Bonds"])
        self.assertEqual(bars[0]["suffix"], "%")
        self.assertEqual(bars[2]["value"], 2.7)
        self.assertEqual(bars[2]["suffix"], "K")
        self.assertEqual(bars[2]["prefix"], "$")
        self.assertEqual(bars[3]["value"], -1.3)
        sb = SB.fallback_storyboard("Returns in 2024 | Bitcoin: 120%, Gold: 27%", "chart")
        self.assertEqual(sb["scenes"][0]["type"], "chart")
        self.assertEqual(sb["scenes"][0]["mode"], "bars")
        one = SB.fallback_storyboard("Net worth | Total: $4.2M", "chart")
        self.assertEqual(one["scenes"][0]["mode"], "counter")

    def test_hook(self):
        sb = SB.fallback_storyboard("He lost $40 million in one day | And came back richer than ever", "hook")
        sc = sb["scenes"][0]
        self.assertEqual(sc["type"], "bumper")
        self.assertEqual(sc["headline"], "He lost $40 million in one day")
        self.assertEqual(sc["subtext"], "And came back richer than ever")
        self.assertGreaterEqual(sc["duration"], 3.0)

    def test_detection(self):
        self.assertEqual(SB.detect_template(STORY), "story")
        self.assertEqual(SB.detect_template("Portfolio | Stocks: 12000, Crypto: 4500"), "chart")
        self.assertEqual(SB.detect_template('"Price is what you pay. Value is what you get." - Warren Buffett'), "quote")

    def test_plan_without_key_uses_fallback(self):
        for tpl in SB.TEMPLATES:
            sb = SB.plan_storyboard(STORY if tpl == "story" else "Title | A: 1, B: 2", tpl)
            self.assertEqual(sb["source"], "fallback")
            self.assertEqual(sb["template"], tpl)


class TestLLMJson(unittest.TestCase):
    def test_extract_json_variants(self):
        self.assertEqual(SB.extract_json('{"a": 1}'), {"a": 1})
        fenced = SB.FENCE + 'json\n{"a": 2}\n' + SB.FENCE
        self.assertEqual(SB.extract_json(fenced), {"a": 2})
        self.assertEqual(SB.extract_json('Sure! {"a": 3} done'), {"a": 3})
        self.assertIsNone(SB.extract_json("not json"))
        self.assertIsNone(SB.extract_json(""))

    def test_llm_storyboard_is_normalized(self):
        llm = {"template": "story", "title": "Janitor millionaire", "theme": "Obsidian Gold", "scenes": [
            {"type": "hook", "headline": "A janitor died with $8 million", "highlight": "$8 million", "duration": 99},
            {"type": "beat", "text": "He invested quietly for decades.", "duration": 0.1},
            {"type": "beat", "text": ""},
            {"type": "chart", "bars": [{"label": "x", "value": 1}]},
            {"type": "punchline", "text": "Time beats timing.", "duration": 3}]}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}), \
                mock.patch.object(SB, "call_groq", return_value=llm):
            sb = SB.plan_storyboard("some story text here. more.", "story", "9:16")
        self.assertEqual(sb["source"], "groq")
        self.assertEqual(sb["aspect"], "9:16")
        self.assertEqual(sb["theme"], "obsidian")
        self.assertEqual([s["type"] for s in sb["scenes"]], ["hook", "beat", "punchline"])
        self.assertLessEqual(sb["scenes"][0]["duration"], 5.0)
        self.assertGreaterEqual(sb["scenes"][1]["duration"], 2.2)

    def test_bad_llm_output_falls_back(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}), \
                mock.patch.object(SB, "call_groq", return_value={"scenes": "garbage"}):
            sb = SB.plan_storyboard(STORY, "story")
        self.assertEqual(sb["source"], "fallback")
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}), \
                mock.patch.object(SB, "call_groq", return_value=None):
            self.assertEqual(SB.plan_storyboard("A | B: 1, C: 2", "chart")["template"], "chart")

    def test_llm_chart_values(self):
        llm = {"scenes": [{"type": "chart", "title": "Returns", "bars": [
            {"label": "BTC", "value": "120", "suffix": "%"}, {"label": "Gold", "value": 27, "suffix": "percent"}]}]}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}), mock.patch.object(SB, "call_groq", return_value=llm):
            sb = SB.plan_storyboard("Returns | BTC: 120%, Gold: 27%", "chart")
        bars = sb["scenes"][0]["bars"]
        self.assertEqual(bars[0]["value"], 120.0)
        self.assertEqual(bars[1]["suffix"], "%")


class TestSelectionAndParsing(unittest.TestCase):
    def test_themes(self):
        self.assertEqual(SB.normalize_theme("Obsidian Gold"), "obsidian")
        self.assertEqual(SB.normalize_theme("gold"), "obsidian")
        self.assertEqual(SB.normalize_theme("Terminal Green"), "terminal")
        self.assertEqual(SB.normalize_theme("clean editorial"), "editorial")
        self.assertIsNone(SB.normalize_theme("neon pink"))
        for t in SB.THEMES:
            self.assertEqual(SB.fallback_storyboard(STORY, "story", theme=t)["theme"], t)

    def test_aspects(self):
        self.assertEqual(SB.ASPECTS["16:9"], (1920, 1080))
        self.assertEqual(SB.ASPECTS["9:16"], (1080, 1920))
        self.assertEqual(SB.normalize_aspect("9x16"), "9:16")
        self.assertEqual(SB.normalize_aspect("shorts"), "9:16")
        self.assertEqual(SB.normalize_aspect("X"), "16:9")
        self.assertEqual(SB.fallback_storyboard(STORY, "story", aspect="9:16")["aspect"], "9:16")
        self.assertEqual(SB.fallback_storyboard(STORY, "story", aspect="weird")["aspect"], "16:9")

    def test_commands(self):
        self.assertEqual(C.parse_command("/start"), {"kind": "start"})
        self.assertEqual(C.parse_command("/start@hakuna_motion_bot"), {"kind": "start"})
        self.assertEqual(C.parse_command("/help")["kind"], "help")
        c = C.parse_command("/story@MotionBot Hello world. Next.")
        self.assertEqual((c["kind"], c["text"]), ("story", "Hello world. Next."))
        self.assertEqual(C.parse_command("/quote A | B")["kind"], "quote")
        self.assertEqual(C.parse_command("/chart T | A: 1")["text"], "T | A: 1")
        self.assertEqual(C.parse_command("/hook H | S")["kind"], "hook")
        self.assertEqual(C.parse_command("/style terminal green")["value"], "terminal")
        self.assertIsNone(C.parse_command("/style")["value"])
        self.assertEqual(C.parse_command("/format 9:16")["value"], "9:16")
        self.assertEqual(C.parse_command("/sound off")["value"], False)
        self.assertEqual(C.parse_command("/claim abc123"), {"kind": "claim", "code": "abc123"})
        self.assertEqual(C.parse_command("Just a story")["kind"], "text")
        self.assertEqual(C.parse_command("/nope")["kind"], "unknown")

    def test_callbacks_and_keyboard(self):
        self.assertEqual(C.parse_callback("r|ab12|aspect|9x16"), {"job": "ab12", "field": "aspect", "value": "9x16"})
        self.assertEqual(C.parse_callback("m|theme:terminal"), {"menu": "theme:terminal"})
        self.assertIsNone(C.parse_callback("junk"))
        kb = C.result_keyboard("ab12", {"aspect": "16:9", "theme": "obsidian", "template": "story", "audio": True})
        datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertEqual(len(datas), 11)
        self.assertTrue(all(len(d.encode()) <= 64 for d in datas))


class TestOwnerLock(unittest.TestCase):
    def test_claim_code(self):
        st = {"owner_id": None}
        with mock.patch.dict(os.environ, {"CLAIM_CODE": "s3cret", "ALLOWED_CHAT_IDS": "", "ALLOWED_USER_ID": ""}):
            self.assertFalse(bot.try_claim(st, "111", "wrong"))
            self.assertFalse(bot.is_authorized(st, "111", "111"))
            self.assertTrue(bot.try_claim(st, "111", "s3cret"))

    def test_allowed_ids(self):
        st = {"owner_id": None}
        with mock.patch.dict(os.environ, {"ALLOWED_CHAT_IDS": "42, 77", "ALLOWED_USER_ID": "", "CLAIM_CODE": ""}):
            self.assertTrue(bot.is_authorized(st, "42", "42"))
            self.assertFalse(bot.is_authorized(st, "43", "43"))

    def test_first_start_owns_when_unlocked(self):
        st = {"owner_id": None}
        with mock.patch.dict(os.environ, {"ALLOWED_CHAT_IDS": "", "ALLOWED_USER_ID": "", "CLAIM_CODE": ""}):
            self.assertTrue(bot.try_claim(st, "555", ""))
            st["owner_id"] = "555"
            self.assertTrue(bot.is_authorized(st, "555", "555"))
            self.assertFalse(bot.is_authorized(st, "556", "556"))
            self.assertFalse(bot.try_claim(st, "556", ""))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestRenderE2E(NoKeyMixin, unittest.TestCase):
    def _check(self, path, w, h, min_dur=3.0):
        from motionstudio.render import probe
        info = probe(path)
        v = [s for s in info["streams"] if s["codec_type"] == "video"]
        a = [s for s in info["streams"] if s["codec_type"] == "audio"]
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["codec_name"], "h264")
        self.assertEqual((v[0]["width"], v[0]["height"]), (w, h))
        self.assertEqual(v[0]["pix_fmt"], "yuv420p")
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["codec_name"], "aac")
        self.assertGreater(float(info["format"]["duration"]), min_dur)
        self.assertGreater(int(info["format"]["size"]), 10000)
        self.assertGreater(Path(path).stat().st_size, 0)

    def test_story_16x9(self):
        from motionstudio.render import render_video
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "story.mp4"
            sb = SB.plan_storyboard(STORY, "story", "16:9", "obsidian")
            info = render_video(sb, out)
            self._check(out, 1920, 1080)
            self.assertLess(info["elapsed_s"], 120)

    def test_all_templates_9x16(self):
        from motionstudio.render import render_video
        cases = {"quote": "Warren Buffett | Rule No. 1: Never lose money. Rule No. 2: Never forget rule No. 1.",
                 "chart": "Returns in 2024 | Bitcoin: 120%, Gold: 27%, S&P 500: 23%",
                 "hook": "He lost $40 million in one day | And came back richer than ever"}
        themes = {"quote": "editorial", "chart": "terminal", "hook": "obsidian"}
        with tempfile.TemporaryDirectory() as td:
            for tpl, text in cases.items():
                out = Path(td) / (tpl + ".mp4")
                sb = SB.plan_storyboard(text, tpl, "9:16", themes[tpl])
                render_video(sb, out, audio=(tpl != "hook"))
                self._check(out, 1080, 1920)


if __name__ == "__main__":
    unittest.main()
