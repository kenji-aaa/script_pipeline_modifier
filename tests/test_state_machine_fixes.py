# -*- coding: utf-8 -*-
"""暗黙の状態マシンの見直しで直したところ（記録の壊れ・スライドの動画フォルダ・最後のコメント）。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import studio


class CorruptStatusTest(unittest.TestCase):
    def test_corrupt_status_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / studio.STATUS_FILE
            f.write_text("{壊れた", encoding="utf-8")
            st = studio.stage_info(tmp)
            self.assertEqual(st["stage"], "making")
            with self.assertRaises(studio.StatusCorrupt):
                studio.write_status(tmp, st)
            self.assertEqual(f.read_text(encoding="utf-8"), "{壊れた")      # 元のまま残る

    def test_missing_status_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = studio.stage_info(tmp)
            studio.write_status(tmp, st)
            self.assertTrue((Path(tmp) / studio.STATUS_FILE).is_file())

    def test_auto_take_part_does_not_break_on_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / studio.STATUS_FILE).write_text("[]", encoding="utf-8")
            with mock.patch.object(studio, "in_root", lambda d: True):
                studio.auto_take_part(tmp, "slides", "test")          # 例外を出さない
            self.assertEqual((Path(tmp) / studio.STATUS_FILE).read_text(encoding="utf-8"), "[]")


class SlidesVideoDirTest(unittest.TestCase):
    def test_project_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            v = Path(tmp) / "動画"
            sj = v / "サブ" / "a_スライド" / "slides.json"
            sj.parent.mkdir(parents=True)
            self.assertEqual(studio.slides_video_dir(sj, str(v)), v)
            self.assertEqual(studio.slides_video_dir(sj, str(Path(tmp) / "ほか")), v / "サブ")   # 外の project は使わない

    def test_nested_uses_status_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            v = Path(tmp) / "動画"
            sj = v / "サブ" / "a_スライド" / "slides.json"
            sj.parent.mkdir(parents=True)
            (v / studio.STATUS_FILE).write_text("{}", encoding="utf-8")
            with mock.patch.object(studio, "in_root", lambda d: True):
                self.assertEqual(studio.slides_video_dir(sj), v)
            sj2 = v / "b_スライド" / "slides.json"
            sj2.parent.mkdir()
            self.assertEqual(studio.slides_video_dir(sj2), v)


class SlideImageStateTest(unittest.TestCase):
    def _deck(self, tmp, img):
        out = Path(tmp)
        (out / "images").mkdir()
        sj = out / "slides.json"
        data = {"version": 2, "title": "t", "theme": "soft-pop",
                "slides": [{"n": 2, "type": "content", "title": "x", "blocks": [], "sentences": ["a"], "image": img}]}
        sj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return out, sj

    def test_ai_redo_clears_own_marks(self):
        import slides
        img = {"scene": "s", "aspect": "tall", "file": "images/slide02_own_1.jpg", "mode": "image",
               "source": "own", "ratio": 1.5, "aiFile": "images/slide02.jpg",
               "ownFit": {"layout": None, "aspect": "tall"}, "layout": "side"}
        sl = {"n": 2, "type": "content", "image": img}
        conn = mock.Mock(model="m")
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(slides.images, "generate", lambda *a, **k: (None, False)), \
             mock.patch.object(slides.images, "build_prompt", lambda *a, **k: "p"):
            slides.make_image(Path(tmp), {"slides": [sl]}, sl, conn, "illustration", None, lambda m: None)
        for k in ("source", "ratio", "aiFile", "ownFit"):
            self.assertNotIn(k, img)
        self.assertEqual(img["file"], "images/slide02.jpg")

    def test_back_to_ai_keeps_file_when_same(self):
        import slides
        with tempfile.TemporaryDirectory() as tmp:
            img = {"scene": "s", "aspect": "wide", "file": "images/slide02.jpg", "mode": "image",
                   "source": "own", "aiFile": "images/slide02.jpg"}
            out, sj = self._deck(tmp, img)
            (out / "images" / "slide02.jpg").write_bytes(b"x")
            with mock.patch.object(slides, "image_slots", lambda p: [{"n": 2}]):
                slides.set_slide_image(sj, 2, "ai")
            self.assertTrue((out / "images" / "slide02.jpg").exists())       # 今の画像を消さない
            self.assertFalse((out / "slides.json.tmp").exists())

    def test_remove_deletes_after_writing(self):
        import slides
        with tempfile.TemporaryDirectory() as tmp:
            img = {"scene": "", "aspect": "wide", "file": "images/slide02_own.jpg", "mode": "image", "source": "own"}
            out, sj = self._deck(tmp, img)
            f = out / "images" / "slide02_own.jpg"
            f.write_bytes(b"x")
            with mock.patch.object(slides, "image_slots", lambda p: [{"n": 2}]), \
                 mock.patch.object(slides, "write_json_atomic", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    slides.set_slide_image(sj, 2, "remove")
            self.assertTrue(f.exists())               # 記録を書けなかったら、画像は消さない


if __name__ == "__main__":
    unittest.main()
