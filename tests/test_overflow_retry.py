"""はみ出しが最後の回で初めて見つかったとき：縮小で収まらなければ、はみ出したスライドだけ AI にもう1回頼む。
AI もブラウザも使わず、作り直しの回数の使い方だけを確かめる。"""
import unittest
from pathlib import Path
from unittest import mock
import tempfile

import slides

OVER = "スライド2・blocks：実際に表示すると画面の下に約76pxはみ出す。項目を1つ減らすか、まとめ帯（strip）を外す"
OTHER = "スライド1・開始：本文の最初の表示が文2。文1の問いかけ・状況・要点を本文の要素で示す（見出し・画像だけでは不可）"


class Stop(Exception):
    """スライドの検証を抜けたところ（画像作りの前）で止める"""


def run(errors_by_call, shrink_left):
    """errors_by_call：AI を呼んだ回ごとの検証エラー。shrink_left：縮小しても収まらないスライド番号"""
    calls, prompts, logs = [], [], []

    def request(conn, system, prompt, log):
        calls.append(len(calls) + 1)
        prompts.append(prompt)
        return {"slides": [{"n": 1}, {"n": 2}]}, "{}"

    def normalize(data, parsed, icons, rep, *a, **k):
        for e in errors_by_call[len(calls) - 1]:
            rep.errors.append(e)
        return data

    def passed_check(data, *a, **k):
        if "version" in data:          # 検証を通ったあとにだけ付く印
            raise Stop

    with tempfile.TemporaryDirectory() as tmp:
        sp = Path(tmp) / "x_完成台本.txt"
        sp.write_text("x", encoding="utf-8")
        parsed = [{"n": 1, "fixed": None, "sentences": ["a"]}, {"n": 2, "fixed": None, "sentences": ["b"]}]
        conn = mock.Mock(); conn.describe.return_value = "テスト"
        with mock.patch.object(slides, "request_slides", request), \
             mock.patch.object(slides, "normalize", normalize), \
             mock.patch.object(slides, "parse_script", lambda t: parsed), \
             mock.patch("pipeline.read_input", lambda p: "x", create=True), \
             mock.patch.object(slides, "browser_available", lambda: True), \
             mock.patch.object(slides, "measure_layout", lambda *a, **k: []), \
             mock.patch.object(slides, "apply_style_aspects", passed_check), \
             mock.patch.object(slides, "auto_shrink", lambda data, nums, log, theme=None: set(shrink_left) & set(nums)), \
             mock.patch.object(slides, "load_icons", lambda: {}), \
             mock.patch.object(slides, "build_system_prompt", lambda icons: ""), \
             mock.patch.object(slides, "build_user_prompt", lambda *a, **k: ""), \
             mock.patch.object(slides, "_write_log", lambda *a, **k: None), \
             mock.patch.object(slides, "out_dir_for", lambda p: Path(tmp)), \
             mock.patch("costs.set_project_if_empty", lambda p: None):
            try:
                slides.generate(sp, conn, theme="bounce-pop", log=logs.append, taste="none", telop=False)
                result = "ok"
            except Stop:
                result = "passed"          # 検証を通って、画像作りへ進んだ
            except slides.SlideError:
                result = "failed"
    return result, calls, prompts, logs


class OverflowRetryTest(unittest.TestCase):
    def test_last_round_overflow_gets_one_more_try(self):
        # 1・2回目はほかの違反、3回目で初めてはみ出しが見つかり、縮小でも収まらない → 4回目（追加）で通る
        result, calls, prompts, logs = run([[OTHER], [OTHER], [OVER], []], shrink_left={2})
        self.assertEqual(result, "passed")
        self.assertEqual(len(calls), 4)
        self.assertIn("スライド2だけ", prompts[-1])
        self.assertTrue(any("はみ出しの直し（追加の1回）" in x for x in logs))

    def test_shrink_fixes_it_without_ai(self):
        # 縮小で収まるなら、AI は呼ばない
        result, calls, _, _ = run([[OTHER], [OTHER], [OVER]], shrink_left=set())
        self.assertEqual(result, "passed")
        self.assertEqual(len(calls), 3)

    def test_only_one_extra_try(self):
        # 追加の1回でも直らなければ、そこで止める（何回も頼まない）
        result, calls, _, _ = run([[OTHER], [OTHER], [OVER], [OVER]], shrink_left={2})
        self.assertEqual(result, "failed")
        self.assertEqual(len(calls), 4)

    def test_other_errors_get_no_extra_try(self):
        # はみ出し以外の違反が残ったときは、今までどおり3回で止める
        result, calls, _, _ = run([[OTHER], [OTHER], [OTHER]], shrink_left=set())
        self.assertEqual(result, "failed")
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
