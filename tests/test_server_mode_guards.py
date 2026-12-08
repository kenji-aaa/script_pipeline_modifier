"""サーバーモード（複数のメンバーが同時に使う）の守り：古い画面の判定・辞書の突き合わせ・場所と名前の確かめ・作業の持ち主。
ファイル・設定は書かない（純粋な関数と、Handler のメソッドを部品だけで呼ぶ）。STATE_MACHINES.md の 19。"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import studio  # noqa: E402


class StaleCheckTest(unittest.TestCase):
    def test_no_seen_passes(self):
        studio.stale_check({}, {"stage": "editing", "editor": "B"})          # 古い画面・道具は今までどおり

    def test_same_view_passes(self):
        studio.stale_check({"seen": {"stage": "making", "editor": "", "versions": 0}},
                           {"stage": "making", "editor": "", "versions": 0})

    def test_changed_editor_is_refused(self):
        with self.assertRaises(studio.StaleView) as c:
            studio.stale_check({"seen": {"stage": "making", "editor": ""}}, {"stage": "editing", "editor": "B"})
        self.assertIn("担当", str(c.exception))
        self.assertIsInstance(c.exception, ValueError)                       # 受け口は今までどおり 409 で返す

    def test_versions_compared_as_text(self):
        studio.stale_check({"seen": {"versions": "1"}}, {"versions": 1})


class MergeEntriesTest(unittest.TestCase):
    key = staticmethod(lambda x: x["from"])

    def test_keeps_other_peoples_additions(self):
        base = [{"from": "a", "to": "あ"}]
        current = [{"from": "a", "to": "あ"}, {"from": "b", "to": "び"}]     # ほかの人が b を足した
        mine = [{"from": "a", "to": "あ"}, {"from": "c", "to": "し"}]       # 自分は c を足した
        out = studio.merge_entries(current, base, mine, self.key)
        self.assertEqual({x["from"] for x in out}, {"a", "b", "c"})

    def test_my_delete_and_edit_win(self):
        base = [{"from": "a", "to": "あ"}, {"from": "b", "to": "び"}]
        current = [{"from": "a", "to": "あ"}, {"from": "b", "to": "び"}, {"from": "d", "to": "で"}]
        mine = [{"from": "b", "to": "ビー"}]                                 # a を消し、b を直した
        out = {x["from"]: x["to"] for x in studio.merge_entries(current, base, mine, self.key)}
        self.assertEqual(out, {"b": "ビー", "d": "で"})

    def test_untouched_row_keeps_other_peoples_edit(self):
        base = [{"from": "a", "to": "あ"}]
        current = [{"from": "a", "to": "エー"}]                              # ほかの人が a を直した
        out = studio.merge_entries(current, base, [{"from": "a", "to": "あ"}], self.key)
        self.assertEqual(out, [{"from": "a", "to": "エー"}])

    def test_without_base_replaces(self):
        out = studio.merge_entries([{"from": "x", "to": "x"}], None, [{"from": "a", "to": "あ"}], self.key)
        self.assertEqual(out, [{"from": "a", "to": "あ"}])


def handler(role="member", remote=True, user="A", root=r"C:\work"):
    """Handler のメソッドだけを使う（通信はしない）"""
    h = studio.Handler.__new__(studio.Handler)
    h._role = lambda q: role
    h._remote = lambda: remote
    h._user = lambda q: user
    rp = Path(root).resolve()
    h._ok_path = lambda q, p: rp == Path(p).resolve() or rp in Path(p).resolve().parents
    return h


class PathAndNameTest(unittest.TestCase):
    def test_bad_paths_finds_nested_and_relative(self):
        h = handler()
        body = {"kind": "finish", "dir": r"C:\work\v1", "timeline": r"C:\other\t.json",
                "dialogues": {"3": r"..\..\x.mp4"}, "comment": "A/B を直した", "bgm": {"tracks": {"0": "曲.mp3"}}}
        bad = h._bad_paths({}, body)
        self.assertIn(r"C:\other\t.json", bad)
        self.assertIn(r"..\..\x.mp4", bad)                                  # パスのキーは相対パスも確かめる
        self.assertNotIn("A/B を直した", bad)                                # ふつうの文は確かめない
        self.assertNotIn("曲.mp3", bad)                                     # BGM は曲の名前（パスではない）

    def test_absolute_path_under_any_key(self):
        self.assertEqual(handler()._bad_paths({}, {"whatever": r"D:\secret.txt"}), [r"D:\secret.txt"])

    def test_good_body_passes(self):
        body = {"dir": r"C:\work\v1", "script": r"C:\work\v1\a_完成台本.txt", "only": [1, 2]}
        self.assertEqual(handler()._bad_paths({}, body), [])

    def test_bad_name(self):
        for bad in ["..", r"a\b", "a/b", "C:x"]:
            self.assertTrue(studio._BAD_NAME.search(bad), bad)
        self.assertFalse(studio._BAD_NAME.search("仕事の優先順位"))

    def test_local_admin_only_on_server_pc(self):
        self.assertTrue(handler(role="admin", remote=False)._local_admin({}))
        self.assertFalse(handler(role="admin", remote=True)._local_admin({}))   # トンネル越しの管理者は違う
        self.assertFalse(handler(role="member", remote=False)._local_admin({}))


class JobOwnerTest(unittest.TestCase):
    def test_owner_and_admin(self):
        job = types.SimpleNamespace(user="A")
        self.assertTrue(handler(user="A")._owns({}, job))
        self.assertFalse(handler(user="B")._owns({}, job))
        self.assertTrue(handler(user="B", role="admin")._owns({}, job))
        self.assertFalse(handler(user="B", role="admin")._owns({}, job, admin_ok=False))   # 声の中継は本人だけ

    def test_active_jobs_ignores_path_spelling(self):
        j = types.SimpleNamespace(status="running", project="C:/Work/Video1/")
        with mock.patch.dict(studio.JOBS, {"x": j}, clear=True):
            self.assertEqual(studio.active_jobs(r"c:\work\video1"), [j])


class ScriptSaveSameTest(unittest.TestCase):
    def test_unchanged_save_does_not_write(self):
        """画面で何も変えずに保存しても書かない（Windows の改行・BOM の違いで「違う」と見なさない）。
        書くと更新時刻が新しくなり、スライド・音声が「台本が変わった」と見なされる"""
        import tempfile
        import script_edit as SE
        text = "スライド1\n[タイトル]\nナレーター：はじめます。\n\nスライド2\nきょうは順番を考えます。\n"
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x_完成台本.txt"
            p.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
            d = SE.load(p)
            r = SE.save(p, [{"n": x["n"], "text": x["text"]} for x in d["slides"]])
            self.assertFalse(r["saved"])
            self.assertFalse((Path(t) / SE.HISTORY_DIR).exists())


class MemberNameTest(unittest.TestCase):
    def test_owner_name_is_reserved(self):
        with mock.patch.object(studio.llm, "update_settings", side_effect=AssertionError("書かない")):
            with self.assertRaises(ValueError):
                studio.member_action({"action": "add", "name": studio.OWNER_NAME})


if __name__ == "__main__":
    unittest.main()


class ChangedByTest(unittest.TestCase):
    """段階の記録を最後に書いた人（画面が自分の変更を「ほかの人が変えました」と取り違えないため）"""
    def test_by_and_history(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            studio.write_status(d, {"history": [{"by": "テストA"}]})
            self.assertEqual(studio.stage_info(d).get("changedBy"), "テストA")
            st = studio.stage_info(d)
            studio.write_status(d, st, by="テストB")            # 担当を自動で付けたとき（やりとりは足さない）
            self.assertEqual(studio.stage_info(d).get("changedBy"), "テストB")

    def test_auto_take_part_marks_me(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(studio, "in_root", lambda p: True):
            studio.write_status(d, {"history": [{"by": "テストA"}]})
            studio.auto_take_part(d, "script", "管理者")
            st = studio.stage_info(d)
            self.assertEqual(st["parts"]["script"]["owner"], "管理者")
            self.assertEqual(st.get("changedBy"), "管理者")


class PartOwnerBlockTest(unittest.TestCase):
    """ほかの人が担当の工程では、作業を断る（担当の人・管理者・担当なしは作業できる）"""
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        studio.write_status(self.tmp.name, {"parts": {"tts": {"owner": "テストA"}}, "history": []})

    def tearDown(self):
        self.tmp.cleanup()

    def test_other_member_is_refused(self):
        msg = studio.part_owner_block(self.tmp.name, "tts", "テストB", False)
        self.assertIn("音声の担当はテストAさん", msg)
        self.assertIsNotNone(studio.part_owner_block(self.tmp.name, "readCheck", "テストB", False))

    def test_owner_admin_and_free_parts_pass(self):
        self.assertIsNone(studio.part_owner_block(self.tmp.name, "tts", "テストA", False))     # 担当の人
        self.assertIsNone(studio.part_owner_block(self.tmp.name, "tts", "テストB", True))      # 管理者
        self.assertIsNone(studio.part_owner_block(self.tmp.name, "script", "テストB", False))  # 担当なし
        self.assertIsNone(studio.part_owner_block(self.tmp.name, "tasteTest", "テストB", False))  # 工程の無い作業


class PartOwnerBlockByPartTest(unittest.TestCase):
    """工程を直接指定して確かめる（画像の差し替え＝slides、書き出した動画の取り込み＝h2v・skit）"""
    def test_part_argument(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            studio.write_status(d, {"parts": {"h2v": {"owner": "テストA"}, "slides": {"owner": "テストA"}}, "history": []})
            self.assertIn("スライドの動画の担当はテストAさん", studio.part_owner_block(d, None, "テストB", False, part="h2v"))
            self.assertIn("スライドの担当", studio.part_owner_block(d, None, "テストB", False, part="slides"))
            self.assertIsNone(studio.part_owner_block(d, None, "テストB", False, part="skit"))      # 担当なし
            self.assertIsNone(studio.part_owner_block(d, None, "テストA", False, part="h2v"))      # 担当の人


class MemberUploadPlaceTest(unittest.TestCase):
    """ファイルの管理は管理者だけ：メンバーが送れるのは、作業でできるものの置き場だけ"""
    def test_places(self):
        ok = studio.member_upload_ok
        self.assertTrue(ok(r"C:\work\デモ用1\動画素材\スライド_x.mp4"))
        self.assertTrue(ok(r"C:\work\デモ用1\納品\v2\完成.mp4"))
        self.assertTrue(ok(r"C:\work\デモ用1\デモ_スライド\images\_upload_3.png"))
        self.assertFalse(ok(r"C:\work\デモ用1\原稿.docx"))                       # 動画フォルダに直接（原稿・台本）
        self.assertFalse(ok(r"C:\work\デモ用1\デモ_完成台本.txt"))
        self.assertFalse(ok(r"C:\work\デモ用1\デモ_スライド\images\slide03.jpg"))   # 差し替え以外の画像の上書き
        self.assertFalse(ok(r"C:\work\デモ用1\納品\見本.mp4"))
