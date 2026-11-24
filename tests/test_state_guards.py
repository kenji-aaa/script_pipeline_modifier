"""状態の食い違いを防ぐ決まり（2026-11-24）：作業中は納品しない・隠しファイルや書きかけは「できた」に数えない。"""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio


class StateGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        for k in [k for k, j in studio.JOBS.items() if j.project == str(self.d)]:
            studio.JOBS.pop(k, None)
        self.tmp.cleanup()

    def test_submit_refused_while_job_runs(self):
        (self.d / studio.STATUS_FILE).write_text(json.dumps({"stage": "editing", "editor": "管理者"}), encoding="utf-8")
        job = studio.Job("telopBurn", self.d)          # 書き出しの途中
        studio.JOBS[job.id] = job
        with self.assertRaises(ValueError):
            studio.stage_action(self.d, {"action": "submit", "version": 1}, "管理者", "admin")
        self.assertEqual(studio.stage_info(self.d)["stage"], "editing")

    def test_progress_ignores_hidden_and_partial_files(self):
        fin = self.d / studio.FINISH_DIR
        fin.mkdir()
        (fin / ".テロップの見た目.json").write_text("{}", encoding="utf-8")
        (fin / "講座.part.mp4").write_bytes(b"x")
        steps = dict(studio.video_progress(self.d)["steps"])
        self.assertFalse(steps["仕上げ"])
        (fin / "講座_テロップ入り.mp4").write_bytes(b"x")
        self.assertTrue(dict(studio.video_progress(self.d)["steps"])["仕上げ"])


if __name__ == "__main__":
    unittest.main()
