"""掛け合いの台本を「忠実に再現」で入れたとき：ナレーションの行の頭の「めたん：」は読まずに、その話者の声で読む。
ふつうのナレーションの「例：」「ポイント：」は、これまでどおり読む。"""
import sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tts

ST = {"engine": "voicevox", "vvVoice": 13, "vvSpeed": 1.0, "speakerMap": [], "splitSentences": True, "splitGapSec": 0.0}
SKIT = ["ずんだもん：今日は優先順位の話なのだ。どうやって決めるのだ？",
        "めたん：緊急度と重要度で考えるといいわよ。\n図にすると分かりやすいの。",
        "ずんだもん：なるほどなのだ。\nめたん：では、次の例を見てみましょう。"]
PLAIN = ["例：朝のミーティングで、予定を確認します。今日の作業を3つに分けます。",
         "ポイント：急ぎの作業から始めます。例：お客様への返事です。そのあと、ほかの作業に移ります。大事なことです。"]


class LabelTests(unittest.TestCase):
    def test_skit_names_are_labels(self):
        self.assertEqual(tts.narration_labels(SKIT, ST), {"ずんだもん", "めたん"})

    def test_plain_narration_keeps_reading_names(self):
        self.assertEqual(tts.narration_labels(PLAIN, ST), set())

    def test_known_speaker_is_always_a_label(self):
        st = dict(ST, speakerMap=[{"speaker": "ナレーター", "vvVoice": 13}])
        self.assertEqual(tts.narration_labels(["ナレーター：はじめます。"], st), {"ナレーター"})

    def test_strip_labels(self):
        self.assertEqual(tts.strip_labels(SKIT[1], {"めたん"}), "緊急度と重要度で考えるといいわよ。\n図にすると分かりやすいの。")
        self.assertEqual(tts.strip_labels(PLAIN[0], set()), PLAIN[0])

    def test_narration_reads_without_name_in_speaker_voice(self):
        said = []

        def fake_synth(text, vid, speed, st, emo, log):
            said.append((text, vid))
            return b"x", len(text)

        with mock.patch.object(tts, "synth", fake_synth), mock.patch.object(tts, "duration", lambda f: 1.0), \
             mock.patch.object(tts, "_concat", lambda files, dst: None), \
             mock.patch.object(tts, "_VV_SPEAKERS", [(3, "ずんだもん（ノーマル）"), (2, "四国めたん（ノーマル）"), (13, "青山龍星（ノーマル）")]):
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                dst = Path(tmp) / "a_001.mp3"
                tts.make_narration(SKIT[1] + "\n" + SKIT[2], dst, ST, log=lambda m: None, labels={"ずんだもん", "めたん"})
                timing = __import__("json").loads(dst.with_name("a_001.narration-timing.json").read_text(encoding="utf-8"))
        self.assertEqual(said, [("緊急度と重要度で考えるといいわよ。", 2), ("図にすると分かりやすいの。", 2),
                                ("なるほどなのだ。", 3), ("では、次の例を見てみましょう。", 2)])
        # 字幕・スライドの文と数が合うように、文の区切りの文字（名前つき）はそのまま
        self.assertEqual([s["text"] for s in timing["sentences"]],
                         ["めたん：緊急度と重要度で考えるといいわよ。", "図にすると分かりやすいの。",
                          "ずんだもん：なるほどなのだ。", "めたん：では、次の例を見てみましょう。"])

    def test_no_labels_reads_as_before(self):
        said = []
        with mock.patch.object(tts, "synth", lambda t, v, s, st, e, log: (said.append(t), (b"x", 1))[1]), \
             mock.patch.object(tts, "duration", lambda f: 1.0), mock.patch.object(tts, "_concat", lambda files, dst: None):
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                tts.make_narration(PLAIN[0], Path(tmp) / "a_001.mp3", ST, log=lambda m: None, labels=set())
        self.assertEqual(said, ["例：朝のミーティングで、予定を確認します。", "今日の作業を3つに分けます。"])

    def test_voice_by_character_name(self):
        with mock.patch.object(tts, "_VV_SPEAKERS", [(2, "四国めたん（ノーマル）"), (0, "四国めたん（あまあま）"), (3, "ずんだもん（ノーマル）")]):
            self.assertEqual(tts.vv_voice_by_name("めたん"), 2)
            self.assertEqual(tts.vv_voice_by_name("ずんだもん"), 3)
            self.assertIsNone(tts.vv_voice_by_name("本人"))
            self.assertEqual(tts._voice(ST, "めたん")[0], 2)
            self.assertEqual(tts._voice(ST, "本人")[0], 13)


if __name__ == "__main__":
    unittest.main()
