import json
import finish as F


def test_baked_note_roundtrip(tmp_path):
    v = tmp_path / "スライド_a.mp4"
    v.write_bytes(b"x")
    assert F.baked_transition(v) == "baked"            # 印が無い前の動画は、入っているとみなす
    F.save_baked_transition(v, "none")
    assert F.baked_transition(v) == "none"
    F.save_baked_transition(v, "something")
    assert F.baked_transition(v) == "baked"


def test_transition_cuts(tmp_path):
    tl = tmp_path / "timeline.json"
    tl.write_text(json.dumps({"slides": [{"start": 0}, {"start": 3.5}, {"start": 7}]}), encoding="utf-8")
    assert F.transition_cuts(tl) == [3.5, 7.0]


def test_chain_keeps_length_and_skips_edges():
    lines, out = F.slides_chain("[0:v]", 0, 9, [0.0, 3.0, 6.0, 9.0], {"type": "push", "sec": 1.0}, "null", "v0")
    g = ";".join(lines)
    assert g.count("xfade=transition=slideleft") == 2 and "tpad=start_duration=1.0000" in g
    assert "offset=2.0000" in g and "offset=5.0000" in g        # 前のスライドの最後の1秒に重ねる
    assert out == "v0"


def test_chain_none_or_short():
    lines, _ = F.slides_chain("[0:v]", 0, 9, [3.0], {"type": "none", "sec": 1.0}, "null", "v1")
    assert len(lines) == 1 and "xfade" not in lines[0]
    lines, _ = F.slides_chain("[0:v]", 0, 3.1, [3.0], {"type": "fade", "sec": 1.0}, "null", "v2")
    assert "xfade" not in ";".join(lines)                       # 区切りが端すぎる


def test_no_name_clash_with_telop_cuts(tmp_path):
    # テロップの slide_cuts（(区切り, 全体の秒数) を返す）を上書きしていないこと
    tl = tmp_path / "timeline.json"
    tl.write_text(json.dumps({"totalSec": 9, "slides": [{"start": 0, "end": 3}, {"start": 3, "end": 9}]}), encoding="utf-8")
    cuts, total = F.slide_cuts(tl)
    assert total == 9
