"""動きの記録（runlog.py）：合言葉を伏せる・黒い窓の文も残す・古い記録を消す・作業の始まりと終わりを残す。
本物の logs/ は使わない（一時フォルダに差し替える）。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import runlog as RL  # noqa: E402
import studio  # noqa: E402


class RunlogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out, self.err = sys.stdout, sys.stderr
        self.p = mock.patch.multiple(RL, DIR=Path(self.tmp.name), _F=None, PATH=None)
        self.p.start()

    def tearDown(self):
        if RL._F:
            RL._F.close()
        self.p.stop()
        sys.stdout, sys.stderr = self.out, self.err
        self.tmp.cleanup()

    def text(self):
        return RL.PATH.read_text(encoding="utf-8")

    def test_masks_tokens_and_tees_print(self):
        RL.start("server")
        print("管理者用：http://127.0.0.1:8797/?t=abcdefgh1234 と m_XYZxyz987654")
        t = self.text()
        self.assertIn("?t=***", t)
        self.assertIn("m_***", t)
        self.assertNotIn("abcdefgh1234", t)

    def test_keeps_newest(self):
        d = Path(self.tmp.name)
        for i in range(35):
            (d / f"2026-01-01_0000{i:02d}_server.log").write_text("x", encoding="utf-8")
        RL.start("server")
        self.assertEqual(len(list(d.glob("*.log"))), RL.KEEP)
        self.assertFalse((d / "2026-01-01_000000_server.log").exists())   # いちばん古いものから消える

    def test_job_start_and_end_are_recorded(self):
        RL.start("server")
        job = studio.start_job("rebuild", lambda j: (j.log("作っています"), {"ok": 1})[1], project=r"C:\work\デモ用1", user="テストA")
        for _ in range(50):
            if job.status in ("done", "error"):
                break
            time.sleep(0.05)
        time.sleep(0.1)
        t = self.text()
        self.assertIn("[テストA｜HTMLの作り直し｜デモ用1] ▶ 頼まれました", t)
        self.assertIn("[テストA｜HTMLの作り直し｜デモ用1] 作っています", t)
        self.assertIn("■ 終わりました", t)

    def test_write_before_start_does_nothing(self):
        RL.write("まだ始めていない")          # 落ちない
        self.assertIsNone(RL.PATH)


if __name__ == "__main__":
    unittest.main()
