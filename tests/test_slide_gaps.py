# -*- coding: utf-8 -*-
"""スライドごとの間（スライドと声を合わせて見る画面で直す）。"""
import tts as TT

ST = {"videoLeadSec": 1.0, "videoTailSec": 2.0, "videoSilentSlideSec": 5.0}


def test_save_and_load_gaps(tmp_path):
    (tmp_path / "名前").mkdir()
    got = TT.save_gaps(tmp_path, "名前", {"4": {"lead": 1.53, "tail": "x"}, "x": {"lead": 1}, "5": {"sec": 99}, "6": {}})
    assert got == {"4": {"lead": 1.53}, "5": {"sec": 10.0}}
    assert TT.load_gaps(tmp_path, "名前") == got
    assert TT.slide_gap(got, 4, ST) == (1.53, 2.0, 5.0)
    assert TT.slide_gap(got, 5, ST) == (1.0, 2.0, 10.0)
    assert TT.slide_gap(got, 1, ST) == (1.0, 2.0, 5.0)
    # 空にしたら消える（全部、設定の間に戻す）
    assert TT.save_gaps(tmp_path, "名前", {}) == {}
    assert not (tmp_path / "名前" / TT.GAP_FILE).exists()
    assert TT.load_gaps(tmp_path, "名前") == {}


def test_negative_is_zero(tmp_path):
    assert TT.save_gaps(tmp_path, "a", {"1": {"tail": -3}}) == {"1": {"tail": 0.0}}
