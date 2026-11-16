"""⑥ 最後のクレジット：使った声の集め方・並びへの足し方・手で直したテロップを捨てないこと。"""
import json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import finish as F
import tts as TT


class CreditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def mmxp(self, items):
        (self.d / "video_export").mkdir(exist_ok=True)
        (self.d / "a.mmxp").write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")
        return self.d / "video_export" / "timeline.json"

    def test_names_come_from_each_audio(self):
        tl = self.mmxp([{"engine": "voicevox", "generatedText": "x", "voices": ["青山龍星"]},
                        {"engine": "voicevox", "generatedText": "y", "voices": ["ずんだもん", "青山龍星"]},
                        {"engine": "minimax", "generatedText": "z"},
                        {"generatedText": None}])
        self.assertEqual(TT.used_voicevox(tl), ["青山龍星", "ずんだもん"])

    def test_no_voicevox_no_credit(self):
        tl = self.mmxp([{"engine": "minimax", "generatedText": "z"}])
        self.assertEqual(TT.used_voicevox(tl), [])

    def test_old_audio_falls_back_to_settings(self):
        tl = self.mmxp([{"engine": "voicevox", "generatedText": "x"}])
        with patch.object(TT, "settings", return_value={"vvVoice": 13, "speakerMap": [{"vvVoice": 3}]}), \
             patch.object(TT, "vv_speakers", return_value=[]), \
             patch.object(TT, "vv_name", side_effect=lambda i: {13: "青山龍星", 3: "ずんだもん"}[int(i)]):
            self.assertEqual(TT.used_voicevox(tl), ["青山龍星", "ずんだもん"])

    def test_credit_goes_last_and_keeps_other_times(self):
        plan = {"fps": 30.0, "duration": 10.0, "clips": [{"kind": "slides", "part": 1, "src_in": 0, "src_out": 10, "at": 0}]}
        with patch.object(F, "credit_card", side_effect=lambda c, dst, fps: Path(dst)):
            extra = F.add_credit(plan, ["VOICEVOX:ずんだもん"], self.d, "動画", log=lambda m: None)
        self.assertEqual(extra, F.CREDIT_SEC)
        self.assertEqual(plan["clips"][0]["at"], 0)
        self.assertEqual(plan["clips"][-1]["kind"], "credit")
        self.assertEqual(plan["clips"][-1]["at"], 10.0)
        self.assertEqual(plan["duration"], 10.0 + F.CREDIT_SEC)
        self.assertEqual(F.add_credit(plan, [], self.d, "動画"), 0.0)

    def test_hand_edits_survive_adding_credit(self):
        src = self.d / "telop.srt"
        src.write_text("", encoding="utf-8")
        srt = self.d / "x_テロップ.srt"
        srt.write_text("", encoding="utf-8")
        F._note_source(srt, src, 225.073)          # クレジットを入れる前に作って
        F.mark_edited(srt)                         # 手で直した
        self.assertTrue(F.kept_edit(srt, src, 228.073, F.CREDIT_SEC))
        self.assertFalse(F.kept_edit(srt, src, 230.0, F.CREDIT_SEC))


if __name__ == "__main__":
    unittest.main()
