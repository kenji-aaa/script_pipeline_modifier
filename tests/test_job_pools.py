"""作業の列（AI の作業／動画の書き出し）と、画像の確認中は枠を空けること。"""
import sys, threading, time, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio


def wait_for(cond, sec=5):
    end = time.time() + sec
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.pools = patch.dict(studio.POOLS, {"ai": threading.Semaphore(1), "media": threading.Semaphore(1)})
        self.pools.start()
        self.items = patch.object(studio, "review_items", return_value=[])
        self.items.start()

    def tearDown(self):
        self.items.stop()
        self.pools.stop()

    def test_kinds_go_to_their_pool(self):
        self.assertEqual(studio.pool_of("finish"), "media")
        self.assertEqual(studio.pool_of("telopBurn"), "media")
        self.assertEqual(studio.pool_of("slides"), "ai")

    def test_media_not_blocked_by_ai(self):
        gate = threading.Event()
        a = studio.start_job("script", lambda j: gate.wait(5), "pA")
        m = studio.start_job("finish", lambda j: "ok", "pB")
        self.assertTrue(wait_for(lambda: m.status == "done"))
        self.assertEqual(a.status, "running")
        gate.set()
        self.assertTrue(wait_for(lambda: a.status == "done"))

    def test_review_frees_the_slot(self):
        def with_review(job):
            studio.make_review(job)(None, {"slides": []}, None)
            return "reviewed"
        a = studio.start_job("slides", with_review, "pC")
        self.assertTrue(wait_for(lambda: a.status == "review"))
        gate = threading.Event()
        b = studio.start_job("script", lambda j: gate.wait(5), "pD")
        self.assertTrue(wait_for(lambda: b.status == "running"))     # a が確認中なので、b が先に動ける
        self.assertEqual(b.to_json()["position"], 0)
        a.review_done.set()
        self.assertTrue(wait_for(lambda: a.status == "queued"))      # 確認が終わった a は、枠が空くのを待つ
        self.assertEqual(a.to_json()["pool"], "AI の作業")
        gate.set()
        self.assertTrue(wait_for(lambda: a.status == "done" and b.status == "done"))
        self.assertTrue(studio.POOLS["ai"].acquire(blocking=False))  # 枠が返っている（数が狂っていない）


if __name__ == "__main__":
    unittest.main()
