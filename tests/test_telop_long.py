"""テロップを長めに出す（12/8 のチームの声）：「、」ごとの短いテロップを文ごとにまとめ、文と文の間も消さない。
話す人が変わるところ・スライドの変わり目では分ける。"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import finish as F

# align_srt の形：文の中の区切りは「前の終わり＝次の出だし」、文と文の間は0.7秒ほど、スライドの変わり目は2秒以上
SRT = [(0.0, 1.0, "こんにちは"), (1.7, 3.0, "四国めたんとずんだもんです"),
       (3.7, 5.0, "今回は優先順位について"), (5.0, 6.0, "一緒に学んでいきます"),
       (9.0, 10.0, "第1章"),
       (12.0, 13.0, "ずんだもん：今日はケーキ屋さんなのだ"), (13.6, 15.0, "めたん：そうね"), (15.6, 17.0, "まずは仕事を見てみましょう")]


class TelopLongTests(unittest.TestCase):
    def test_groups_by_sentence_and_speaker(self):
        out = F.lengthen_telop(SRT)
        self.assertEqual([t for _, _, t in out], [
            "こんにちは　四国めたんとずんだもんです",
            "今回は優先順位について　一緒に学んでいきます",
            "第1章",
            "ずんだもん：今日はケーキ屋さんなのだ",
            "めたん：そうね　まずは仕事を見てみましょう"])

    def test_stays_until_next(self):
        out = F.lengthen_telop(SRT)
        self.assertEqual(out[0][1], 3.7)                    # 文と文の間も消さずに、次が出るまで
        self.assertAlmostEqual(out[1][1], 6.0 + F.TELOP_HOLD)   # スライドの変わり目（間が長い）は少しだけ
        self.assertAlmostEqual(out[-1][1], 17.0 + F.TELOP_HOLD)

    def test_long_sentence_is_split_evenly(self):
        pieces = [(i * 1.0, i * 1.0 + 1.0, "あ" * 12) for i in range(6)]    # 1文で 12×6＋5 = 77文字
        out = F.lengthen_telop(pieces)
        self.assertEqual(len(out), 2)
        self.assertTrue(all(len(t) <= F.TELOP_GROUP_CHARS for _, _, t in out))


if __name__ == "__main__":
    unittest.main()
