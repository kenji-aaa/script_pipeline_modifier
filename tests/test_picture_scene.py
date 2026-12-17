# -*- coding: utf-8 -*-
"""画像の置き方「絵だけの場面」（図解の代わりに、そのスライドは絵だけを画面いっぱいに出す）。"""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import render
import slides


def _content(n, layout=None, file="images/slide02.jpg", mode="image"):
    img = {"scene": "ケーキ店の売り場", "aspect": "wide", "file": file, "mode": mode, "icon": None, "line": None}
    if layout:
        img["layout"] = layout
    return {"n": n, "type": "content", "kicker": "例", "title": "見出しの文字", "blocks": [], "sentences": ["a"],
            "image": img}


class PictureSceneTest(unittest.TestCase):
    def test_choice_is_offered(self):
        self.assertIn("picture", render.IMAGE_LAYOUTS)      # 置き方の選択（全体・スライドごと）に出る

    def test_picture_scene_rule(self):
        self.assertTrue(render.picture_scene(_content(2), "picture"))
        self.assertFalse(render.picture_scene(_content(2), "full"))
        self.assertFalse(render.picture_scene(_content(2, file=None), "picture"))        # 画像がまだ無い
        self.assertFalse(render.picture_scene(_content(2, mode="icon"), "picture"))      # アイコンになった
        title = {**_content(1), "type": "title"}
        self.assertFalse(render.picture_scene(title, "picture"))                          # 表紙は文字を残す
        vid = {**_content(2), "video": {"file": "v.mp4"}}
        self.assertFalse(render.picture_scene(vid, "picture"))

    def test_html_has_only_the_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "images").mkdir()
            Image.new("RGB", (64, 36), (200, 100, 50)).save(Path(tmp) / "images" / "slide02.jpg")
            data = {"version": 2, "title": "t", "slides": [
                {"n": 1, "type": "title", "title": "表紙", "subtitle": "", "sentences": []},
                _content(2, layout="picture"), _content(3)]}
            html = render.render_html(data, render.DEFAULT_THEME, slides.load_icons(), base_dir=tmp)
        two = html.split('data-label="スライド2"')[1].split("</section>")[0]
        self.assertIn('class="picture', two)
        self.assertIn('alt="ケーキ店の売り場"', two)
        self.assertNotIn("見出しの文字", two)                 # 文字は出さない
        three = html.split('data-label="スライド3"')[1].split("</section>")[0]
        self.assertIn("見出しの文字", three)                  # 置き方を選んでいないスライドはふつう
        self.assertIn(".picture-page .picture", html)          # 絵のスライド用の CSS が入る

    def test_ai_image_is_wide_and_centered(self):
        data = {"slides": [_content(2, layout="picture", file=None)]}
        slides.apply_style_aspects(data, render.DEFAULT_THEME)
        self.assertEqual(data["slides"][0]["image"]["aspect"], "wide")

    def test_own_image_keeps_its_shape(self):
        self.assertEqual(slides.own_layout_for("content", "picture", "tall"), ("picture", "tall"))
        self.assertEqual(slides.own_layout_for("title", "picture", "wide"), ("full", "wide"))
        sl = _content(2, layout="picture")
        slides.fit_own_shape(sl, "picture", "square", chosen=True)
        self.assertEqual(sl["image"]["aspect"], "square")

    def test_regen_makes_wide_picture(self):
        """縦長の画像のスライドを絵だけの場面にして作り直すと、横長で作る"""
        import json
        from unittest import mock
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            sj = Path(tmp) / "slides.json"
            sl = _content(2, layout="picture")
            sl["image"]["aspect"] = "tall"
            sj.write_text(json.dumps({"version": 2, "title": "t", "slides": [sl]}, ensure_ascii=False), encoding="utf-8")

            def fake_make(out, data, s, conn, taste, palette, log, use_cache=True):
                seen["aspect"] = s["image"]["aspect"]
                s["image"]["mode"] = "image"
            with mock.patch.object(slides, "make_image", fake_make), \
                 mock.patch.object(slides.llm, "Connection", mock.Mock()), \
                 mock.patch.object(slides, "image_slots", lambda p: [{"n": 2}]):
                slides.regen_image(sj, 2)
        self.assertEqual(seen["aspect"], "wide")


class PictureFillTest(unittest.TestCase):
    """絵だけの場面：横長の絵（AI の 3:2 など）は16:9に切って横いっぱい、縦長・正方形は切らずに全部見せる。"""
    def _html(self, size, own=False):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "images").mkdir()
            Image.new("RGB", size, "white").save(Path(d) / "images" / "slide02.jpg")
            sl = _content(2)
            if own:                                   # 用意した絵でスライドを作る：絵がスライドそのもの。切らない
                sl["picture"] = "images/slide02.jpg"
                return render.render_slide(sl, {}, 0, base_dir=d)
            return render.render_slide(sl, {}, 0, base_dir=d, layout="picture")

    def test_wide_picture_fills(self):
        self.assertIn('class="picture fill"', self._html((1536, 1024)))
        self.assertIn('class="picture fill"', self._html((1920, 1080)))

    def test_tall_or_square_picture_not_cut(self):
        self.assertIn('class="picture"', self._html((1024, 1536)))
        self.assertIn('class="picture"', self._html((1024, 1024)))
        self.assertIn('class="picture"', self._html((1024, 768)))       # 4:3 は切ると欠けが大きい

    def test_own_picture_slides_not_cut(self):
        self.assertIn('class="picture"', self._html((1536, 1024), own=True))

    def test_css_has_cover(self):
        self.assertIn(".picture-page .picture.fill{object-fit:cover}", render.PICTURE_CSS)


if __name__ == "__main__":
    unittest.main()
