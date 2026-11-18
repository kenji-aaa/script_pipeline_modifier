#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本文スライドの部品（ブロック）の定義（スライドJSON version 2）
────────────────────────────────────────────
本文スライドは「見出し＋部品1〜3個」で組み立てる。部品の種類・件数・文字数・高さの見積もりを
ここに集め、検証（slides.py）と描画（render.py）で共用する。

部品の種類
  hero        中心メッセージ（大きな一文）            text
  quote       セリフ・具体例の引用（大きく見せる）      text, label（例：相談／つい言いがち）
  strip       まとめ帯（一言の結論）                  text, tone
  action      次の一歩（小さな実践行動）              text
  cards       並列の要点カード 2〜4                   items[heading, body, icon, label, tone]
  beforeAfter 変化（Before→After）2                  items[label, heading, body, tone]（矢印でつなぐ）
  compare     左右の比較（NG/OK など）2               items[label, heading, body, tone]（VS でつなぐ）
  flow        流れ・手順・因果 3〜4                   items[label, heading, body, icon]（矢印でつなぐ。画像付きのスライドでは使わない）
  points      まとめのポイント 1〜3                   items[heading, body]（番号つき）
  stat        数字を大きく見せる 1〜3                 items[label, heading(数字や短い語), body]（例：計画 15時 → 結果 16時）
  lifeline    気持ちの線（ライフラインチャート）3〜6   items[label(時期), heading(出来事), level(-2〜2)]（図で描く。画像付きのスライドでは使わない）
"""

import math
import re

KINDS = {
    "hero":        {"label": "中心メッセージ（大きな一文）", "text": True},
    "quote":       {"label": "セリフ・具体例の引用", "text": True},
    "strip":       {"label": "まとめ帯（一言の結論）", "text": True},
    "action":      {"label": "次の一歩（小さな実践行動）", "text": True},
    "cards":       {"label": "並列の要点カード", "items": (2, 4)},
    "beforeAfter": {"label": "変化（Before→After）", "items": (2, 2)},
    "compare":     {"label": "左右の比較（NG/OK など）", "items": (2, 2)},
    "flow":        {"label": "流れ・手順・因果", "items": (3, 4)},
    "points":      {"label": "まとめのポイント", "items": (1, 3)},
    "stat":        {"label": "数字を大きく見せる（15時→16時、80%、3つ など）", "items": (1, 3)},
    "lifeline":    {"label": "気持ちの線（ライフラインチャート：時期ごとの気持ちの上がり下がりを線で描く図）", "items": (3, 6)},
    "seating":     {"label": "座席配置（対面・並列・L字法を上から見た図）", "items": (3, 3)},
}
# 図解の部品（画像生成では文字を描けないので、図はプログラムが描く）。見せ方の判定（slides.plan_visuals）にも使う
DIAGRAM_KINDS = {
    "seating": "座席の位置関係：対面・並列・L字法を、机と座る位置の正確な図で比較する",
    "lifeline": "気持ちの線：時期ごとの気持ちや状態の上がり下がりを線で描く（ライフラインチャート、モチベーショングラフなど）",
}
TONES = ("neutral", "good", "warn")
MAX_BLOCKS = 3
MAX_BLOCKS_WITH_IMAGE = 2

# 文字数の上限（全角換算。**強調** の記号は数えない）
TEXT_LIMITS = {"hero": 40, "quote": 36, "strip": 44, "action": 44}
ITEM_LIMITS = {"heading": 16, "body": 40, "label": 10}
LIFELINE_HEADING = 12     # 気持ちの線の出来事（点の横幅が狭いので短く）
LIFELINE_LEVELS = (-2, 2)
LIFELINE_H = 500          # 気持ちの線の図の高さ（render.py の CSS と合わせる）
TITLE_LIMIT = 30          # 本文スライドの見出し（言いたいことを一文で）
SUBTITLE_LIMIT = 40
KICKER_LIMIT = 15         # 全角換算（日本語は12字までと AI に頼む。前の英字の見出し 半角30字 もこの中に収まる）

# ---- 画面の寸法（render.py の CSS と合わせる） ------------------------------------
PAGE_W, PAGE_H = 1920, 1080
FRAME_LEFT, FRAME_RIGHT, FRAME_TOP, FRAME_BOTTOM = 150, 120, 72, 96
TELOP_BOTTOM = 230        # テロップ用に下を空けるとき：本文の下端を Y=850px までにする
CONTENT_W = PAGE_W - FRAME_LEFT - FRAME_RIGHT          # 1650
BLOCK_GAP = 28
IMAGE_W = {"wide": 600, "square": 480, "tall": 690}   # tall はダイナミックの左右分割（写真が画面の端まで）
IMAGE_GAP = 44


def plain(s):
    """**強調** の記号を除いた文字列。"""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", s or "")


def zen_len(s):
    """全角換算の文字数（半角は0.5字、強調の記号は数えない）。"""
    return sum(0.5 if ord(c) < 0x80 or 0xFF61 <= ord(c) <= 0xFF9F else 1 for c in plain(s))


def _lines(text, width_px, font_px):
    """幅 width_px に font_px の文字を並べたときの行数の見積もり。"""
    if not text:
        return 0
    per_line = max(1, int(width_px / font_px))
    return max(1, math.ceil(zen_len(text) / per_line))


def content_width(image_aspect=None):
    if image_aspect:
        return CONTENT_W - IMAGE_W[image_aspect] - IMAGE_GAP
    return CONTENT_W


def cols_for(kind, n, width):
    """カード類の列数（狭いときは2列に折り返す）。"""
    if kind == "cards":
        if width < 1300:
            return min(n, 2)
        return n if n <= 3 else 2
    return n


def block_height(b, width):
    """部品1つの高さの見積もり（px）。CSS の最小サイズ（部品3つのとき）に合わせた控えめな値。"""
    k = b.get("kind")
    items = b.get("items") or []
    t = b.get("text") or ""
    if k == "hero":
        return _lines(t, width, 56) * 78 + 8
    if k == "quote":
        return 2 * 28 + (48 if b.get("label") else 0) + _lines(t, width - 80, 42) * 60
    if k == "strip":
        return 2 * 22 + _lines(t, width - 64, 29) * 44
    if k == "action":
        return 2 * 26 + max(60, _lines(t, width - 300, 32) * 46)
    if k in ("cards", "points"):
        n = max(1, len(items))
        cols = cols_for(k, n, width)
        rows = math.ceil(n / cols)
        cw = (width - (cols - 1) * 28) / cols
        hs = []
        for it in items:
            h = 2 * 30
            if k == "points":
                h += 56 + 14
            if it.get("icon"):
                h += 60 + 16
            if it.get("label"):
                h += 44 + 10
            h += _lines(it.get("heading"), cw - 64, 36) * 49
            h += 10 + _lines(it.get("body"), cw - 64, 28) * 44
            hs.append(h)
        row_h = max(hs) if hs else 200
        return rows * row_h + (rows - 1) * 28
    if k in ("beforeAfter", "compare"):
        cw = (width - 110 - 2 * 24) / 2
        hs = []
        for it in items:
            h = 2 * 34 + (50 if it.get("label") else 0)
            h += _lines(it.get("heading"), cw - 68, 38) * 50
            h += 10 + _lines(it.get("body"), cw - 68, 28) * 44
            hs.append(h)
        return max(hs) if hs else 260
    if k == "stat":
        n = max(1, len(items))
        cw = (width - (n - 1) * 24) / n
        hs = []
        for it in items:
            h = 2 * 28 + (40 if it.get("label") else 0) + 96
            h += 8 + _lines(it.get("body"), cw - 56, 26) * 40
            hs.append(h)
        return max(hs) if hs else 220
    if k == "flow":
        n = max(1, len(items))
        cw = (width - (n - 1) * 64) / n
        hs = []
        for it in items:
            h = 2 * 28 + (40 if it.get("label") else 0) + (60 + 14 if it.get("icon") else 0)
            h += _lines(it.get("heading"), cw - 56, 32) * 44
            h += 8 + _lines(it.get("body"), cw - 56, 26) * 40
            hs.append(h)
        return max(hs) if hs else 260
    if k == "lifeline":
        return LIFELINE_H
    if k == "seating":
        cw = (width - 56) / 3 - 48
        return 48 + 270 + 24 + max((_lines(it.get("heading"), cw, 36) * 49
                                    + _lines(it.get("body"), cw, 28) * 40
                                    for it in items), default=89)
    return 200


def body_budget(has_kicker, title, telop=False):
    """見出しの下に部品を置ける高さ（px）。telop=True ならテロップ用に下を空けた分だけ狭い。"""
    title_lines = _lines(title, CONTENT_W, 54)
    bottom = TELOP_BOTTOM if telop else FRAME_BOTTOM
    return (PAGE_H - FRAME_TOP - bottom - (42 if has_kicker else 0)
            - title_lines * 70 - 36)


def estimate(slide, telop=False):
    """(部品の高さの合計, 置ける高さ)"""
    img = slide.get("image") if isinstance(slide.get("image"), dict) else None
    width = content_width(img.get("aspect") if img else None)
    bl = slide.get("blocks") or []
    total = sum(block_height(b, width) for b in bl) + BLOCK_GAP * max(0, len(bl) - 1)
    if img:
        total = max(total, {"wide": 338, "square": 480, "tall": 0}.get(img.get("aspect", "wide"), 338))
    return total, body_budget(bool(slide.get("kicker")), slide.get("title"), telop)


def elements(slide):
    """本文スライドの要素を表示順に列挙する：(要素名, dict, {欄: 上限キー})。
    文番号（line）を持つ単位。画像は最初の部品の後ろに入れる（画面の右上に出るため）。"""
    out = []
    img = slide.get("image") if isinstance(slide.get("image"), dict) else None
    for bi, b in enumerate(slide.get("blocks") or []):
        k = b.get("kind")
        if KINDS.get(k, {}).get("text"):
            out.append((f"blocks[{bi + 1}]", b, {"text": k}))
        else:
            for ii, it in enumerate(b.get("items") or []):
                out.append((f"blocks[{bi + 1}].items[{ii + 1}]", it,
                            {"heading": "heading", "body": "body", "label": "label"}))
        if bi == 0 and img:
            out.append(("image", img, {}))
    return out


def element_label(name, d, slide):
    """対応表の表示名（例：カード2「…」）。"""
    if name == "image":
        return "画像"
    if name == "title":
        return f"見出し「{plain(d.get('title'))[:16]}」"
    m = re.match(r"blocks\[(\d+)\](?:\.items\[(\d+)\])?", name)
    if not m:
        return name
    b = (slide.get("blocks") or [])[int(m.group(1)) - 1]
    names = {"hero": "中心メッセージ", "quote": "引用", "strip": "まとめ帯", "action": "次の一歩",
             "cards": "カード", "beforeAfter": "変化", "compare": "比較", "flow": "流れ", "points": "ポイント",
             "stat": "数字", "lifeline": "気持ちの線", "seating": "座席配置"}
    lab = names.get(b.get("kind"), b.get("kind"))
    if m.group(2):
        lab += m.group(2)
        head = d.get("heading") or d.get("label") or ""
    else:
        head = d.get("text") or ""
    head = plain(head)
    return f"{lab}「{head[:16]}」" if head else lab
