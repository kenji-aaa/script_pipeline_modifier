"""仕上げで選んだスライドの切り替えが書き出しに渡り、記録されること（12/18）"""
import json
from pathlib import Path

import finish as FN


def test_record_mix_keeps_transition(tmp_path):
    mp4 = tmp_path / "完成" / "a.mp4"
    mp4.parent.mkdir()
    mp4.write_bytes(b"x")
    FN.record_mix(mp4, None, 0, {}, transition="fade")
    assert FN.load_mix(mp4)["slideTransition"] == "fade"
    FN.record_mix(mp4, None, 0, {}, transition=None)          # 切り替え入りの動画：足していない
    assert FN.load_mix(mp4)["slideTransition"] is None
    FN.record_mix(mp4, None, 0, {})                           # 渡さなければ記録しない
    assert "slideTransition" not in FN.load_mix(mp4)


def test_studio_passes_slide_transition():
    src = Path(__file__).resolve().parent.parent.joinpath("studio.py").read_text(encoding="utf-8")
    call = src[src.index("made = FN.finish("):]
    call = call[: call.index("\n\n")]
    assert 'slide_transition=body.get("slideTransition")' in call
