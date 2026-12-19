"""担当でない人の直接の保存（台本の保存・読みの直し・字幕の保存など）を、サーバーでも断る（12/20）。
ファイルは一時フォルダにだけ書く。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import studio  # noqa: E402


class SavePartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.v = Path(self.tmp.name) / "動画"
        (self.v / "講座").mkdir(parents=True)
        (self.v / "完成").mkdir()
        studio.write_status(self.v, {"parts": {"script": {"owner": "テストA"}, "finish": {"owner": "テストA"}}, "history": []})
        self.script = self.v / "講座" / "x_完成台本.txt"
        self.script.write_text("x", encoding="utf-8")
        self.p = mock.patch.object(studio, "in_root", lambda p: True)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_video_dir_found_from_subfolder(self):
        self.assertEqual(studio.video_dir_for(self.script), self.v)
        self.assertEqual(studio.video_dir_for(self.v / "完成" / "x_テロップ.srt"), self.v)
        self.assertEqual(studio.video_dir_for(self.v), self.v)

    def test_save_part_of(self):
        self.assertEqual(studio.save_part_of("/api/scriptSave", {"path": str(self.script)}), ("script", self.v))
        self.assertEqual(studio.save_part_of("/api/telopSave", {"srt": str(self.v / "完成" / "a.srt")}), ("finish", self.v))
        self.assertEqual(studio.save_part_of("/api/ttsDict", {"scope": "local", "dir": str(self.v)}), ("tts", self.v))
        self.assertEqual(studio.save_part_of("/api/telopStyle", {"scope": "video", "dir": str(self.v)}), ("finish", self.v))
        # 全部の動画で共通の辞書・見た目は、ここでは止めない
        self.assertIsNone(studio.save_part_of("/api/ttsDict", {"dir": str(self.v)}))
        self.assertIsNone(studio.save_part_of("/api/telopStyle", {"scope": "global", "dir": str(self.v)}))
        self.assertIsNone(studio.save_part_of("/api/scriptSave", {}))

    def test_other_member_refused_owner_passes(self):
        part, d = studio.save_part_of("/api/scriptSave", {"path": str(self.script)})
        self.assertIn("台本の担当はテストAさん", studio.part_owner_block(d, None, "テストB", False, part=part))
        self.assertIsNone(studio.part_owner_block(d, None, "テストA", False, part=part))
        part, d = studio.save_part_of("/api/ttsReading", {"dir": str(self.v)})
        self.assertIsNone(studio.part_owner_block(d, None, "テストB", False, part=part))   # 音声は担当なし


class SavePartHandlerTest(SavePartTest):
    """do_POST を、通信なしでメンバーとして呼ぶ（担当でない台本の保存は 409、担当の人は保存の処理まで進む）"""
    def post(self, path, body, user, role="member"):
        import io
        import json
        h = studio.Handler.__new__(studio.Handler)
        raw = json.dumps(body).encode("utf-8")
        h.path = path + "?t=x"
        h.headers = {"Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        sent = []
        h._authed = lambda q: True
        h._role = lambda q: role
        h._user = lambda q: user
        h._ok_path = lambda q, p: True
        h._send = lambda code, obj: sent.append((code, obj))
        with mock.patch.object(studio.SE, "save", lambda path, slides: {"saved": True}):
            h.do_POST()
        return sent[0]

    def test_member_not_owner_is_refused(self):
        code, obj = self.post("/api/scriptSave", {"path": str(self.script), "slides": []}, "テストB")
        self.assertEqual(code, 409)
        self.assertTrue(obj.get("partOwner"))

    def test_owner_and_admin_go_through(self):
        self.assertEqual(self.post("/api/scriptSave", {"path": str(self.script), "slides": []}, "テストA")[0], 200)
        self.assertEqual(self.post("/api/scriptSave", {"path": str(self.script), "slides": []}, "テストB", role="admin")[0], 200)

    def test_run_without_project_refused_for_member(self):
        code, obj = self.post("/api/run", {"kind": "tts"}, "テストB")
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
