# -*- coding: utf-8 -*-
"""読み替え辞書：この動画だけの辞書（TTS のプロジェクトのフォルダ）と、共通の辞書の歯止め。"""
import json
from pathlib import Path

import pytest

import studio as S
import tts as TT


@pytest.fixture
def common(tmp_path, monkeypatch):
    f = tmp_path / "共通.json"
    f.write_text(json.dumps([{"from": "報連相", "to": "ほうれんそう"}, {"from": "部下", "to": "ぶか"}], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(TT, "DICT_FILE", f)
    return f


def test_local_overrides_and_merges(common, tmp_path):
    proj = tmp_path / "動画"; proj.mkdir()
    assert TT.load_dict(proj, "音声") == TT.load_common_dict()          # まだこの動画の辞書が無い
    TT.save_local_dict(proj, "音声", [{"from": "部下", "to": "ぶーか"}, {"from": "方", "to": "かた"}])
    d = {x["from"]: x["to"] for x in TT.load_dict(proj, "音声")}
    assert d == {"報連相": "ほうれんそう", "部下": "ぶーか", "方": "かた"}   # 同じ表記はこの動画の読みが勝つ
    assert (proj / "音声" / TT.LOCAL_DICT_FILE).exists()
    assert TT.load_dict() == TT.load_common_dict()                       # ほかの動画（共通）には効かない
    assert TT.load_dict_in(proj / "音声") == TT.load_dict(proj, "音声")
    TT.save_local_dict(proj, "音声", [])                                  # 空にしたらファイルを消す
    assert not (proj / "音声" / TT.LOCAL_DICT_FILE).exists()


def test_common_rejects_one_char(common):
    with pytest.raises(TT.TTSError):
        TT.save_dict([{"from": "方", "to": "かた"}])
    assert [x["from"] for x in TT.load_common_dict()] == ["報連相", "部下"]   # 書き換えていない
    TT.save_dict([{"from": "報連相", "to": "ほうれんそう"}, {"from": "1on1", "to": "わんおんわん"}])
    assert len(TT.load_common_dict()) == 2


def test_dict_impact_finds_inner_words(tmp_path, monkeypatch):
    for i, t in enumerate(["方法を考える。両方とも大事。", "味方を増やす方法。", "関係ない文。"]):
        d = tmp_path / f"v{i}"; d.mkdir()
        (d / f"x{i}_完成台本.txt").write_text(t, encoding="utf-8")
    monkeypatch.setattr(S, "get_root", lambda: tmp_path)
    imp = S.dict_impact(["方"])[0]
    assert imp["videos"] == 2
    assert {"方法", "両方", "味方"} <= set(imp["others"])
    assert S.dict_impact([]) == []
