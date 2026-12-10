# -*- coding: utf-8 -*-
"""スライドを作る前に選んでおく自分の画像（要望書：画像を生成する前に自作の画像を指定できるように）。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import slides
import studio


def _png(p, size=(800, 400), mode="RGBA"):
    Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30)).save(p)
    return p


class PreparedImageTest(unittest.TestCase):
    def test_set_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "a_完成台本.txt"
            sp.write_text("x", encoding="utf-8")
            d = slides.prepared_dir(sp)
            self.assertEqual(d, Path(tmp) / "用意した画像" / "a_完成台本")
            d.mkdir(parents=True)
            up = _png(d / "_upload_3.png")
            f = slides.set_prepared_image(sp, 3, up)
            self.assertEqual(f.name, "slide03.jpg")
            self.assertFalse(up.exists())               # 送ってきた一時のファイルは消す
            self.assertEqual(slides.prepared_images(sp), {3: f})
            slides.set_prepared_image(sp, 3, None)
            self.assertEqual(slides.prepared_images(sp), {})

    def test_member_can_upload_there(self):
        d = Path("C:/x/動画/用意した画像/a_完成台本")
        self.assertTrue(studio.member_upload_ok(d / "_upload_3.png"))
        self.assertFalse(studio.member_upload_ok(d / "slide03.jpg"))

    def test_generate_uses_prepared_image_without_ai(self):
        """画像なしのテイストでも、用意した画像のスライドだけ画像の枠を取り、AI では作らずにその画像を入れる"""
        got, prompts = {}, []

        def request(conn, system, prompt, log):
            return {"slides": [{"n": 1, "type": "title", "image": {"scene": "s", "aspect": "wide"}},
                               {"n": 2, "type": "content", "image": None}]}, "{}"

        def write_outputs(out, data, parsed, theme, logs, L):
            got["data"] = data
            return out

        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "x_完成台本.txt"
            sp.write_text("x", encoding="utf-8")
            pic = _png(Path(tmp) / "mine.png", mode="RGB")
            parsed = [{"n": 1, "fixed": "title", "sentences": []}, {"n": 2, "fixed": None, "sentences": ["b"]}]
            conn = mock.Mock(); conn.describe.return_value = "テスト"
            with mock.patch.object(slides, "request_slides", request), \
                 mock.patch.object(slides, "normalize", lambda data, *a, **k: data), \
                 mock.patch.object(slides, "parse_script", lambda t: parsed), \
                 mock.patch("pipeline.read_input", lambda p: "x", create=True), \
                 mock.patch.object(slides, "browser_available", lambda: False), \
                 mock.patch.object(slides, "apply_style_aspects", lambda *a, **k: None), \
                 mock.patch.object(slides, "load_icons", lambda: {}), \
                 mock.patch.object(slides, "build_system_prompt", lambda icons: ""), \
                 mock.patch.object(slides, "build_user_prompt", lambda *a, **k: prompts.append(a) or ""), \
                 mock.patch.object(slides, "_write_outputs", write_outputs), \
                 mock.patch.object(slides, "make_image", mock.Mock(side_effect=AssertionError("AI で作った"))), \
                 mock.patch.object(slides.llm, "Connection", mock.Mock(side_effect=AssertionError("画像の AI につないだ"))), \
                 mock.patch.object(slides, "out_dir_for", lambda p: Path(tmp) / "out"), \
                 mock.patch("costs.set_project_if_empty", lambda p: None):
                slides.generate(sp, conn, theme="bounce-pop", log=lambda m: None, taste="none", telop=False,
                                image_slides=[], own_images={1: pic})
            img = got["data"]["slides"][0]["image"]
            self.assertEqual(img["source"], "own")
            self.assertTrue((Path(tmp) / "out" / img["file"]).exists())
            self.assertNotEqual(prompts[0][2], "none")       # 画像の枠を取るように頼む
            self.assertEqual(prompts[0][5], [1])


if __name__ == "__main__":
    unittest.main()
