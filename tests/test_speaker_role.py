"""対話の話者名と場面の役：声・立ち絵は話者名（本人・支援者）で、名札・スライドの札は役（店長・店員）で。"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speaker_role import split_speaker
import tts, slides

TEXT = "[対話]\nナレーター：店長と店員のやりとりです。\n本人（店長）：どうしてですか？\n支援者(店員)：仕込みが先だからです。"


class SpeakerRoleTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_speaker("本人（店長）"), ("本人", "店長"))
        self.assertEqual(split_speaker("支援者(店員)"), ("支援者", "店員"))
        self.assertEqual(split_speaker("本人"), ("本人", None))

    def test_voice_uses_key_and_label_uses_role(self):
        self.assertEqual([sp for sp, _ in tts.dialogue_lines(TEXT)], ["ナレーター", "本人", "支援者"])
        self.assertEqual(tts.dialogue_roles(TEXT), {"本人": "店長", "支援者": "店員"})
        self.assertEqual(slides._speakers(TEXT.split("\n")[1:]), ["ナレーター", "店長", "店員"])

    def test_without_roles_nothing_changes(self):
        t = "[対話]\n本人：はい。\n支援者：ええ。"
        self.assertEqual(tts.dialogue_lines(t), [("本人", "はい。"), ("支援者", "ええ。")])
        self.assertEqual(tts.dialogue_roles(t), {})


if __name__ == "__main__":
    unittest.main()
