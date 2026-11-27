"""サーバーモードのメンバーの好み（スライドの見た目など）：その人の分として覚え、全員共通の既定は書き換えない。
本物の settings.json は触らない（llm.SETTINGS を一時フォルダに差し替える）。STATE_MACHINES.md の 19-4。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import llm  # noqa: E402
import studio  # noqa: E402


class MemberPrefsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "settings.json"
        self.path.write_text(json.dumps({"theme": "warm", "image_taste": "photo",
                                         "server_users": {"A": {"token": "m_x", "role": "member", "active": True}}}),
                             encoding="utf-8")
        self.p = mock.patch.object(llm, "SETTINGS", self.path)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def data(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_member_choice_does_not_change_shared_default(self):
        studio.save_member_prefs("A", {"theme": "pop-blue", "imageTaste": "pop", "bgmDir": r"C:\x"})
        d = self.data()
        self.assertEqual((d["theme"], d["image_taste"]), ("warm", "photo"))          # 既定はそのまま
        self.assertEqual(d["member_prefs"]["A"], {"theme": "pop-blue", "imageTaste": "pop"})   # 場所などは覚えない

    def test_overlay_is_per_user(self):
        studio.save_member_prefs("A", {"theme": "pop-blue"})
        a = studio.with_member_prefs({"theme": "warm", "imageTaste": "photo"}, "A")
        b = studio.with_member_prefs({"theme": "warm", "imageTaste": "photo"}, "B")
        self.assertEqual((a["theme"], a["imageTaste"]), ("pop-blue", "photo"))     # 変えていない項目は既定
        self.assertEqual(b["theme"], "warm")

    def test_unknown_theme_falls_back(self):
        studio.save_member_prefs("A", {"theme": "no-such-theme"})
        self.assertEqual(studio.with_member_prefs({"theme": "x"}, "A")["theme"], "warm")

    def test_removing_member_forgets_prefs(self):
        studio.save_member_prefs("A", {"theme": "pop-blue"})
        studio.member_action({"action": "remove", "name": "A"})
        self.assertNotIn("A", self.data().get("member_prefs", {}))


if __name__ == "__main__":
    unittest.main()
