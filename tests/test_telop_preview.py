"""字幕調整の見本（書き出さずに素材を並べて見せる。12/18）"""
import json
import os
import time

import finish as FN


def _write(out, name, inputs):
    manifest, voice, _ = FN.preview_paths(out, name)
    voice.write_bytes(b"RIFF")
    manifest.write_text(json.dumps({"duration": 10, "segments": [], "voice": str(voice), "inputs": inputs}),
                        encoding="utf-8")
    return manifest, voice


def test_load_preview_needs_voice(tmp_path):
    manifest, voice = _write(tmp_path, "a", {})
    assert FN.load_preview(tmp_path, "a")["duration"] == 10
    voice.unlink()
    assert FN.load_preview(tmp_path, "a") is None
    assert FN.load_preview(tmp_path, "nothing") is None


def test_load_preview_reports_changed_inputs(tmp_path):
    src = tmp_path / "slides.mp4"
    src.write_bytes(b"x")
    old = time.time() - 100
    os.utime(src, (old, old))
    _write(tmp_path, "a", {"スライドの動画": str(src), "対話": str(tmp_path / "gone.mp4")})
    pv = FN.load_preview(tmp_path, "a")
    assert pv["changed"] == ["対話"]                  # 無くなった素材
    later = time.time() + 100
    os.utime(src, (later, later))
    assert set(FN.load_preview(tmp_path, "a")["changed"]) == {"スライドの動画", "対話"}


def test_preview_files_are_hidden(tmp_path):
    for f in FN.preview_paths(tmp_path, "動画"):
        assert f.name.startswith(".") and f.parent == tmp_path
