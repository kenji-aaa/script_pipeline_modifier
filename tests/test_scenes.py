# -*- coding: utf-8 -*-
"""字幕調整の画面の「いまスライド何枚目か」：完成の動画の時間軸での、スライドごとの時刻。"""
import json
from pathlib import Path

import finish as FN


def _tl(tmp, segments):
    tl = {"totalSec": 30, "slides": [
        {"slide": 1, "kind": "narration", "start": 0, "end": 10},
        {"slide": 2, "kind": "dialogue"},
        {"slide": 3, "kind": "narration", "start": 10, "end": 30}], "segments": segments}
    p = tmp / "timeline.json"
    p.write_text(json.dumps(tl), encoding="utf-8")
    return p


def test_scenes_shift_after_dialogue(tmp_path):
    p = _tl(tmp_path, [])
    plan = {"clips": [
        {"kind": "title", "src_in": 0, "src_out": 4, "at": 0},
        {"kind": "slides", "src_in": 0, "src_out": 10, "at": 4},
        {"kind": "dialogue", "slide": 2, "src_in": 0, "src_out": 8, "at": 14},
        {"kind": "slides", "src_in": 10, "src_out": 30, "at": 22}]}
    assert FN.scenes_from_plan(plan, p) == [[1, 4, 14, "narration"], [2, 14, 22, "dialogue"], [3, 22, 42, "narration"]]


def test_scenes_recorded_with_mix(tmp_path):
    fd = tmp_path / "完成"
    fd.mkdir()
    mp4 = fd / "a.mp4"
    mp4.write_bytes(b"x")
    FN.record_mix(mp4, None, 0, {}, scenes=[[1, 0, 5, "narration"]])
    assert FN.scenes_of(mp4) == [[1, 0, 5, "narration"]]


def test_old_export_without_dialogue_uses_timeline(tmp_path):
    fd = tmp_path / "完成"
    fd.mkdir()
    p = _tl(tmp_path, [{"kind": "slides", "start": 0, "end": 30}])
    mp4 = fd / "a.mp4"
    mp4.write_bytes(b"x")
    FN.record_mix(mp4, None, 0, {"音声（timeline）": str(p)})
    assert [s[0] for s in FN.scenes_of(mp4)] == [1, 3]
    # 対話のある動画は、記録が無いと時刻がずれるので出さない
    _tl(tmp_path, [{"kind": "slides"}, {"kind": "dialogue", "slides": [2]}])
    assert FN.scenes_of(mp4) is None
