"""帯の字幕：ナレーションの行にはナレーターの声の名前を出す（12/18）"""
import json
import finish as FN


def _plan_tl(tmp_path):
    tl = {"slides": [{"slide": 1, "start": 0.0, "end": 10.0}, {"slide": 2, "start": 10.0, "end": 20.0},
                     {"slide": 3, "start": 20.0, "end": 30.0}]}
    p = tmp_path / "timeline.json"
    p.write_text(json.dumps(tl), encoding="utf-8")
    plan = {"clips": [{"kind": "slides", "src_in": 0.0, "src_out": 30.0, "at": 0.0}]}
    return plan, p


def test_only_talk_slides_keep_speakers(tmp_path):
    plan, tl = _plan_tl(tmp_path)
    entries = [(1, 2, "a"), (11, 12, "b"), (13, 14, "c"), (15, 16, "d"), (21, 22, "e")]
    # スライド2が掛け合い。スライド3の行は前の人（めたん）のままになっているが、ナレーションにする
    who = [None, "めたん", "ずんだもん", "ずんだもん", "ずんだもん"]
    assert FN.narrator_lines(entries, who, plan, tl) == [True, False, False, False, True]


def test_all_narration(tmp_path):
    plan, tl = _plan_tl(tmp_path)
    entries = [(1, 2, "a"), (21, 22, "e")]
    assert FN.narrator_lines(entries, [None, None], plan, tl) == [True, True]
