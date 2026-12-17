# -*- coding: utf-8 -*-
"""作業中の帯のプログレスバー：進み具合（数えられる作業）と、ふだんかかる時間（数えられない作業の目安）。"""
import studio as S


def test_progress_resets_by_phase():
    j = S.Job("tts")
    assert j.to_json()["progress"] is None
    j.progress(0, 100, "0/3枚", "音声")
    since = j.prog["since"]
    j.progress(40, 100, "1/3枚", "音声")
    assert j.prog["since"] == since and j.to_json()["progress"]["done"] == 40
    j.progress(0, 3, "0/3枚", "読みのチェック")          # 段階が変われば数え直す
    p = j.to_json()["progress"]
    assert p["phase"] == "読みのチェック" and p["total"] == 3 and p["elapsed"] >= 0
    assert j.to_json()["expect"] is None                  # 数えられる作業は目安を出さない


def test_expected_time_from_history(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "JOB_TIMES_FILE", tmp_path / "t.json")
    assert S.expected_time("slides") is None
    for sec in (100, 300, 200):
        j = S.Job("slides"); j.started = S.time.time() - sec
        S.note_job_time(j)
    assert 195 <= S.expected_time("slides") <= 205          # 真ん中の値
    j = S.Job("slides"); j.started = S.time.time() - 900; j.reviewed = True
    S.note_job_time(j)                                       # 画像の確認で人を待った作業は数えない
    j = S.Job("slides"); j.started = S.time.time() - 2
    S.note_job_time(j)                                       # 数秒の作業も数えない
    assert len(S._job_times()["slides"]) == 3
    assert S.Job("slides").to_json()["expect"] is not None
