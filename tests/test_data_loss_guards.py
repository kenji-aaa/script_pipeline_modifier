# -*- coding: utf-8 -*-
"""消えてしまうデータの手当て：手で直したテロップの控え・スライドの間を文で覚える・読みのチェックの付け違い。"""
import json
import time
from pathlib import Path

import finish as FN
import studio as S
import tts as TT


def _project(d, name, texts):
    """TTS のプロジェクトの記録（.mmxp）だけを作る：スライド番号 → 文"""
    p = Path(d) / name
    p.mkdir(parents=True, exist_ok=True)
    items = [{"title": f"スライド{n}", "text": t} for n, t in texts]
    (p / f"{name}.mmxp").write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")


def test_gaps_follow_the_sentence(tmp_path):
    _project(tmp_path, "音声", [(1, "はじめに"), (2, "対話の場面"), (3, "まとめです")])
    TT.save_gaps(tmp_path, "音声", {"3": {"lead": 1.5}})
    assert TT.load_gaps(tmp_path, "音声") == {"3": {"lead": 1.5}}
    _project(tmp_path, "音声", [(1, "はじめに"), (2, "まとめです")])          # 対話を外して番号が詰まった
    assert TT.load_gaps(tmp_path, "音声") == {"2": {"lead": 1.5}}
    _project(tmp_path, "音声", [(1, "はじめに"), (2, "ちがう文")])             # 文が無くなった：別のスライドに付けない
    assert TT.load_gaps(tmp_path, "音声") == {}


def test_old_gaps_without_mark_still_work(tmp_path):
    d = tmp_path / "音声"; d.mkdir()
    (d / TT.GAP_FILE).write_text(json.dumps({"2": {"tail": 0.8}}), encoding="utf-8")
    assert TT.load_gaps(tmp_path, "音声") == {"2": {"tail": 0.8}}


def test_edited_telop_is_backed_up(tmp_path):
    srt = tmp_path / "動画_テロップ.srt"
    FN.write_srt([(0.0, 1.0, "手で直した字幕")], srt)
    assert FN.backup_edited_telop(srt) is None                               # 手で直していなければ控えない
    edits = {srt.name: {"savedAt": time.time()}}
    (tmp_path / FN.EDITS_FILE).write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    bak = FN.backup_edited_telop(srt)
    assert bak and bak.exists() and "手で直した字幕" in bak.read_text(encoding="utf-8")
    assert not bak.name.endswith("_テロップ.srt")                           # 完成のテロップとして拾われない


def test_read_check_mark():
    a = {"n": 4, "say": "今日は　予約のお客様の話です"}
    assert S._say_mark(a) == S._say_mark(dict(a))
    assert S._say_mark(a) != S._say_mark({"n": 4, "say": "別の文"})
