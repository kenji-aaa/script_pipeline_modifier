"""⑥ 冒頭のタイトル（＋VOICEVOX のクレジット）：使った声の集め方・並びへの足し方・手で直したテロップのずらし方。"""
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

    def test_title_goes_first_and_shifts_the_rest(self):
        plan = {"fps": 30.0, "duration": 20.0,
                "clips": [{"kind": "slides", "part": 1, "src_in": 0, "src_out": 10, "at": 0.0},
                          {"kind": "dialogue", "slide": 5, "src_in": 0, "src_out": 10, "at": 10.0}]}
        with patch.object(F, "title_card", side_effect=lambda *a, **k: Path(a[2])):
            lead = F.add_title(plan, "題", ["VOICEVOX:ずんだもん"], self.d, None, "動画", log=lambda m: None)
        self.assertEqual(lead, F.TITLE_SEC)
        self.assertEqual([c["kind"] for c in plan["clips"]], ["title", "slides", "dialogue"])
        self.assertEqual([c["at"] for c in plan["clips"]], [0.0, F.TITLE_SEC, 10.0 + F.TITLE_SEC])
        self.assertEqual(plan["duration"], 20.0 + F.TITLE_SEC)
        # テロップはスライドのクリップの位置から計算するので、一緒にずれる
        self.assertEqual(F.shift_srt([(1.0, 2.0, "a")], plan), [(1.0 + F.TITLE_SEC, 2.0 + F.TITLE_SEC, "a")])

    def test_wrap_title(self):
        self.assertEqual(F.wrap_title("インバスケット講座　 ケーキ屋で学ぶ優先順位の付け方"),
                         ["インバスケット講座", "ケーキ屋で学ぶ優先順位の付け方"])
        self.assertTrue(all(F._width(x) <= F.TITLE_WRAP for x in F.wrap_title("あ" * 40)))

    def edited(self, duration):
        src = self.d / "telop.srt"
        src.write_text("", encoding="utf-8")
        srt = self.d / "x_テロップ.srt"
        F.write_srt([(1.0, 2.0, "a")], srt)
        F._note_source(srt, src, duration)
        F.mark_edited(srt)
        return srt, src

    def test_hand_edits_shift_when_title_added(self):
        srt, src = self.edited(225.073)                     # タイトルを入れる前に手で直した
        shift = F.kept_edit(srt, src, 228.073, F.TITLE_SEC)
        self.assertEqual(shift, F.TITLE_SEC)
        self.assertEqual(F.shift_kept(srt, shift, 228.073), [(4.0, 5.0, "a")])
        self.assertEqual(F.read_srt(srt), [(4.0, 5.0, "a")])           # 書き直してある
        self.assertEqual(F.kept_edit(srt, src, 228.073, F.TITLE_SEC), 0.0)   # 次からはそのまま
        self.assertTrue(F.load_edits(srt)[srt.name].get("savedAt"))         # 手で直した印は残る

    def test_hand_edits_shift_back_when_title_removed(self):
        srt, src = self.edited(228.073)                     # タイトル入りで手で直した
        self.assertEqual(F.kept_edit(srt, src, 225.073, 0.0), -F.TITLE_SEC)

    def test_other_length_is_not_kept(self):
        srt, src = self.edited(225.073)
        self.assertIs(F.kept_edit(srt, src, 240.0, F.TITLE_SEC), False)


if __name__ == "__main__":
    unittest.main()
