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

    def test_busy_writer_only_for_jobs_that_write_the_same_file(self):
        job = studio.Job("tts", self.d)                # 音声づくりは台本を書かない：台本の保存はできる
        studio.JOBS[job.id] = job
        self.assertIsNone(studio.busy_writer(self.d, studio.SCRIPT_WRITERS))
        job2 = studio.Job("script", self.d)            # 台本を作る作業：同じ台本を書くので断る
        studio.JOBS[job2.id] = job2
        self.assertIn("台本を作る", studio.busy_writer(self.d, studio.SCRIPT_WRITERS))
        job2.status = "done"                           # 終わったら、また保存できる
        self.assertIsNone(studio.busy_writer(self.d, studio.SCRIPT_WRITERS))

    def test_atomic_write_leaves_no_temp_and_replaces(self):
        from fsutil import write_text_atomic
        f = self.d / "記録.json"
        f.write_text('{"old": 1}', encoding="utf-8")
        write_text_atomic(f, '{"new": 2}')
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"new": 2})
        self.assertEqual([x.name for x in self.d.iterdir()], ["記録.json"])


if __name__ == "__main__":
    unittest.main()
