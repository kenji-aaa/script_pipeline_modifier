#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
API の費用の記録
────────────────
API を呼ぶたびに、使った量（トークン数・枚数・秒数）から費用を計算して「費用の記録.jsonl」に1行ずつ残す。
キャッシュを使ったとき（お金がかからないとき）は記録しない。
スタジオの作業（Job）ごとに合計を出し、動画フォルダごと・月ごとに集計できる。

料金は 2026-10 時点の公開価格（OpenAI は集計サイトの一致した値、Google は公式の料金ページ）。
料金表にないモデルは、使った量だけ記録して金額は 0（「料金不明」）にする。
"""

import datetime
import os
import json
import threading
from collections import defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent
LEDGER = Path(os.environ.get("COSTS_LEDGER") or BASE / "費用の記録.jsonl")   # 開発用に別のファイルにもできる

# テキスト：100万トークンあたり（入力, 出力）USD。思考のトークンは出力として数える
TEXT_PRICES = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.1-sol": (2.00, 10.00),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-5-mini": (0.25, 2.00),
    "gemini-flash-latest": (0.30, 2.50),        # Gemini は無料枠の範囲なら実際は 0
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
}
# 画像（トークン課金）：100万トークンあたり（文字の入力, 画像の出力）USD
# （2026-12 の公式の料金表。gpt-image-2.5・2.6 は Sunburst・Flare とも同じ値段）
IMAGE_TOKEN_PRICES = {
    "gpt-image-2.6-flare": (5.00, 30.00), "gpt-image-2.6-sunburst": (5.00, 30.00),
    "gpt-image-2.5-flare": (5.00, 30.00), "gpt-image-2.5-sunburst": (5.00, 30.00),
    "gpt-image-2": (5.00, 30.00),
    "gpt-image-1-mini": (2.00, 8.00),
    "gpt-image-1": (5.00, 40.00),
}
# 画像（使用量が返ってこないときの1枚あたりの目安・中画質）
IMAGE_FLAT = {
    ("gpt-image-1-mini", "1024x1024"): 0.011, ("gpt-image-1-mini", "1536x1024"): 0.015,
    ("gpt-image-1-mini", "1024x1536"): 0.015,
}
# 1枚の目安（横長・中画質。画面の「約○円」に使う）。2.6 Flare は 2026-12-09 の実測（1536x1024 中画質で $0.034）。
# ほかは公式の1枚の表がまだ無いので、同じ値段の gpt-image-2 の表（中画質 1536x1024 で $0.041）を目安にする。
# 実際の費用は、返ってきた使用量で記録する
IMAGE_ESTIMATE = {
    "gpt-image-2.6-flare": 0.035, "gpt-image-2.6-sunburst": 0.041, "gpt-image-2.5-flare": 0.041,
    "gpt-image-2.5-sunburst": 0.041, "gpt-image-2": 0.041,
    "gemini-nano-banana-2.1": 0.034, "gemini-3.1-flash-image": 0.067, "gemini-3.1-flash-lite-image": 0.034,
    "gemini-3-pro-image": 0.134,
}


def image_estimate(model):
    """画像1枚の目安（USD）。知らないモデルは高めの目安にする（安く見せない）"""
    return IMAGE_ESTIMATE.get(model, 0.05)
GEMINI_IMAGE_OUT_PER_M = 30.0                   # Gemini の画像モデルの画像出力（100万トークンあたり）
WHISPER_PER_MIN = 0.006

KIND_JA = {"text": "テキスト", "image": "画像", "video": "動画", "whisper": "テロップ", "tts": "音声"}

_local = threading.local()
_lock = threading.Lock()


# ---- 作業ごとの集計（スタジオの Job が始めと終わりに呼ぶ） ----

def begin(project=None, label="", job_id="", user=""):
    _local.ctx = {"project": str(project or ""), "label": label, "job": job_id, "user": user or "",
                  "total": defaultdict(float)}


def end():
    """この作業の費用 {種類: USD}。"""
    ctx = getattr(_local, "ctx", None)
    _local.ctx = None
    return dict(ctx["total"]) if ctx else {}


def set_project_if_empty(path):
    """スタジオ以外（コマンド・旧GUI）から呼ばれたときも、台本のフォルダを動画フォルダとして記録する。"""
    ctx = getattr(_local, "ctx", None)
    if ctx is None:
        begin(Path(path).parent, "")
    elif not ctx["project"]:
        ctx["project"] = str(Path(path).parent)


def record(kind, model, usd, detail=None):
    ctx = getattr(_local, "ctx", None) or {"project": "", "label": "", "total": defaultdict(float)}
    usd = round(float(usd or 0), 6)
    ctx["total"][kind] += usd
    row = {"ts": datetime.datetime.now().isoformat(timespec="seconds"), "project": ctx["project"],
           "job": ctx["label"], "jobId": ctx.get("job", ""), "user": ctx.get("user", ""), "kind": kind,
           "model": model, "usd": usd,
           "detail": detail or {}}
    with _lock:
        with LEDGER.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return usd


# ---- 種類ごとの計算 ----

def text(model, prompt_tokens, output_tokens):
    p = TEXT_PRICES.get(model)
    pt, ot = int(prompt_tokens or 0), int(output_tokens or 0)
    usd = (pt * p[0] + ot * p[1]) / 1e6 if p else 0.0
    return record("text", model, usd, {"in": pt, "out": ot, **({} if p else {"note": "料金不明"})})


def image(model, size=None, usage=None):
    u = usage or {}
    tp = IMAGE_TOKEN_PRICES.get(model)
    if tp and u.get("output_tokens") is not None:
        usd = (int(u.get("input_tokens") or 0) * tp[0] + int(u["output_tokens"]) * tp[1]) / 1e6
    elif model.startswith("gemini") and u.get("candidatesTokenCount") is not None:
        usd = int(u["candidatesTokenCount"]) * GEMINI_IMAGE_OUT_PER_M / 1e6
    else:
        usd = IMAGE_FLAT.get((model, size), 0.0)
    return record("image", model, usd, {"size": size, **{k: v for k, v in u.items() if isinstance(v, int)}})


def video(model, seconds, resolution, usd):
    return record("video", model, usd, {"seconds": seconds, "resolution": resolution})


def whisper(minutes):
    return record("whisper", "whisper-1", minutes * WHISPER_PER_MIN, {"minutes": round(minutes, 2)})


# ---- 集計 ----

def _rows():
    if not LEDGER.exists():
        return []
    out = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def summary(project=None):
    """{month: 今月の合計, all: 全部の合計, project: {total, byKind, byJob(最近), rows(最近)}, byProject(今月)}"""
    rows = _rows()
    month = datetime.date.today().strftime("%Y-%m")
    this_month = [r for r in rows if r["ts"].startswith(month)]
    api = lambda rs: round(sum(r["usd"] for r in rs if r["kind"] != "tts"), 4)      # MiniMax（音声）は別に数える
    mm = lambda rs: round(sum(r["usd"] for r in rs if r["kind"] == "tts"), 4)
    res = {"month": api(this_month), "all": api(rows), "monthTts": mm(this_month), "allTts": mm(rows),
           "monthLabel": month}
    byp = defaultdict(float)
    for r in this_month:
        if r["kind"] != "tts":
            byp[r.get("project") or "（スタジオ外）"] += r["usd"]
    res["byProject"] = sorted(([k, round(v, 4)] for k, v in byp.items()), key=lambda x: -x[1])
    if project is not None:
        # 動画フォルダの見分け方は、一覧（studio.overview）と同じ：大文字・小文字やパスの書き方の違いを同じと見る
        norm = lambda x: str(Path(x).resolve()).lower()
        want = norm(project)
        mine = [r for r in rows if r.get("project") and norm(r["project"]) == want]
        kinds = defaultdict(float)
        jobs = {}
        for r in mine:
            kinds[r["kind"]] += r["usd"]
            key = r.get("jobId") or (r["ts"][:16], r.get("job") or "")
            j = jobs.setdefault(key, {"ts": r["ts"][:16], "job": r.get("job") or "", "usd": 0.0, "calls": 0})
            j["usd"] += r["usd"]
            j["calls"] += 1
        res["project"] = {"total": round(sum(v for k, v in kinds.items() if k != "tts"), 4),
                          "tts": round(kinds.get("tts", 0.0), 4),
                          "byKind": {KIND_JA.get(k, k): round(v, 4) for k, v in kinds.items()},
                          "jobs": [dict(j, usd=round(j["usd"], 4)) for j in sorted(jobs.values(), key=lambda x: x["ts"],
                                                                                    reverse=True)][:30]}
    return res


def describe(total):
    """作業の費用を1行で（ログ用）。"""
    if not total:
        return "この作業の費用：$0（API を呼んでいません）"
    s = sum(total.values())
    parts = "・".join(f"{KIND_JA.get(k, k)} ${v:.3f}" for k, v in total.items() if v > 0)
    return f"💰 この作業の費用：約${s:.3f}（約{s * 150:.0f}円）" + (f"（{parts}）" if parts else "")
