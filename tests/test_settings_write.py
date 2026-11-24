"""settings.json（メンバーの合言葉・見るフォルダ・接続先）は、何か所から同時に書いても消えない。
本物の settings.json には触らない（llm.SETTINGS を一時フォルダに差し替える）。"""
import json, sys, tempfile, threading, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import llm


class SettingsWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = llm.SETTINGS
        llm.SETTINGS = Path(self.tmp.name) / "settings.json"

    def tearDown(self):
        llm.SETTINGS = self.orig
        self.tmp.cleanup()

    def test_concurrent_updates_keep_every_key(self):
        llm.SETTINGS.write_text(json.dumps({"server_users": {"a": {"token": "x"}}}), encoding="utf-8")
        def worker(i):
            for j in range(20):
                llm.update_settings(lambda d: d.__setitem__(f"k{i}_{j}", j))
        ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in ts: t.start()
        for t in ts: t.join()
        data = llm.load_settings()
        self.assertEqual(data["server_users"], {"a": {"token": "x"}})        # 合言葉は消えない
        self.assertEqual(len([k for k in data if k.startswith("k")]), 6 * 20)  # どの書き込みも失われない
        self.assertFalse(llm.SETTINGS.with_name("settings.json.tmp").exists())

    def test_unreadable_file_is_not_overwritten(self):
        llm.SETTINGS.write_text("{壊れた", encoding="utf-8")
        with self.assertRaises(llm.LLMError):
            llm.update_settings(lambda d: d.__setitem__("theme", "x"))
        self.assertEqual(llm.SETTINGS.read_text(encoding="utf-8"), "{壊れた")  # 空で上書きしない

    def test_update_returns_value_and_creates_file(self):
        self.assertEqual(llm.update_settings(lambda d: d.setdefault("theme", "pop")), "pop")
        self.assertEqual(llm.load_settings(), {"theme": "pop"})


if __name__ == "__main__":
    unittest.main()
