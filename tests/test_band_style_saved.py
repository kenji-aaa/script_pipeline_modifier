"""字幕の帯がある画面で「全部の動画で共通」に保存した見た目が、書き出しでも使われること（12/18）"""
import json
import sys
import types

import finish as FN


def _fake_llm(monkeypatch, store):
    m = types.ModuleType("llm")
    m.load_settings = lambda: dict(store)
    def update(fn):
        fn(store)
    m.update_settings = update
    monkeypatch.setitem(sys.modules, "llm", m)


def _band_dir(tmp_path):
    fd = tmp_path / "完成"
    fd.mkdir()
    (fd / FN.SCREEN_FILE).write_text(json.dumps({"screen": next(iter(FN.SCREENS)), "band": [880, 200],
                                                  "ink": "#262626"}), encoding="utf-8")
    assert FN.screen_of(fd)
    return fd


def test_band_global_style_is_used(tmp_path, monkeypatch):
    store = {}
    _fake_llm(monkeypatch, store)
    fd = _band_dir(tmp_path)
    assert FN.effective_style(fd)["color"] == "#262626"          # 保存前：帯のはじめの見た目
    FN.save_telop_style({**FN.effective_style(fd), "color": "#C00000"}, band=True)
    assert FN.effective_style(fd)["color"] == "#C00000"          # 保存した色で書き出す
    assert "telop_style" not in store                             # 帯の無い画面の見た目は変えない


def test_plain_screen_uses_plain_global(tmp_path, monkeypatch):
    store = {}
    _fake_llm(monkeypatch, store)
    fd = tmp_path / "完成"
    fd.mkdir()
    FN.save_telop_style({"color": "#00FF00"})
    assert FN.effective_style(fd)["color"] == "#00FF00"
