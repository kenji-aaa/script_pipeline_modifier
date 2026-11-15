"""「完成」は印（.studio_done.json）だけで決まる。段階の記録（.studio_status.json）は印に合わせて読み・書く。"""
import json, os, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio


class DoneStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def status(self, **kw):
        (self.d / studio.STATUS_FILE).write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")

    def act(self, action, role="admin", **kw):
        return studio.stage_action(self.d, {"action": action, **kw}, "管理者", role)

    def test_mark_wins_over_record(self):
        self.status(stage="review", editor="A")
        (self.d / studio.DONE_FILE).write_text('{"by":"x","at":"t"}', encoding="utf-8")
        self.assertEqual(studio.stage_info(self.d)["stage"], "done")
        self.assertEqual(studio.owners_of(self.d), [])

    def test_record_done_without_mark_is_not_done(self):
        self.status(stage="done", editor="A")
        self.assertEqual(studio.stage_info(self.d)["stage"], "editing")
        self.status(stage="done", editor="")
        self.assertEqual(studio.stage_info(self.d)["stage"], "making")

    def test_approve_and_reopen_move_both(self):
        self.status(stage="review", editor="A", versions=[{"v": 1}])
        self.act("approve")
        self.assertTrue((self.d / studio.DONE_FILE).is_file())
        self.assertEqual(json.loads((self.d / studio.STATUS_FILE).read_text(encoding="utf-8"))["stage"], "done")
        self.act("reopen")
        self.assertFalse((self.d / studio.DONE_FILE).exists())
        st = json.loads((self.d / studio.STATUS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(st["stage"], "editing")
        self.assertEqual([h["action"] for h in st["history"]], ["approve", "reopen"])

    def test_lock_records_stage_and_history(self):
        self.status(stage="editing", editor="A")
        self.act("lock")
        st = json.loads((self.d / studio.STATUS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(st["stage"], "done")
        self.assertEqual(st["history"][-1]["action"], "lock")
        self.assertTrue((self.d / studio.DONE_FILE).is_file())
        with self.assertRaises(ValueError):
            self.act("lock", role="member")

    def test_no_tmp_left(self):
        self.status(stage="editing", editor="A")
        self.act("lock")
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), sorted([studio.DONE_FILE, studio.STATUS_FILE]))


if __name__ == "__main__":
    unittest.main()
