#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
08 スライド生成（スライド生成機能 仕様書 第2・4・5・7章）
────────────────────────────────────────────
完成台本 → 分割・文番号（プログラム）→ スライドJSON（AI）→ 検証・再生成（プログラム）
→ HTML（render.py）→ 〇〇_スライド\ に出力

AIにはHTMLを書かせない。AIが書くのはスライドの中身（JSON）だけ。
文番号・スライド種類の一部・data-line・data-delay・対応表はプログラムが作る。
"""

import copy
import json
from speaker_role import split_speaker
import os
import re
import datetime
import time
import tempfile
from pathlib import Path

import blocks as B
import images
import videos
import llm
import render

BASE = Path(__file__).resolve().parent
PROMPT_FILE = BASE / "prompts" / "08_slides.txt"
ICONS_FILE = BASE / "assets" / "icons.json"

MAX_REGENERATE = 2          # 検証エラー時の作り直し回数（仕様書 5.3）
SLIDE_TEMPERATURE = 0.7
DEFAULT_MAX_IMAGES = 5     # 1動画あたりの画像の上限（仕様書 4.3、仮の値）
OUT_SUFFIX = "_スライド"     # 出力先：入力の完成台本と同じ場所に 〇〇_スライド\（仕様書 7.1 暫定）

# ---- スライド種類（version 2） ------------------------------------------------
# 本文スライドはすべて content（見出し＋部品1〜3個。部品は blocks.py）。
# title / chapter / dialogue はプログラムが台本のパターンから決める。
TYPES = {
    "title":    {"label": "タイトル", "image": True},
    "chapter":  {"label": "章扉", "image": False},
    "content":  {"label": "本文（見出し＋部品）", "image": True},
    "dialogue": {"label": "[対話]スライド", "image": False},
}
FIXED_TYPES = ("title", "chapter", "dialogue")   # プログラムが決める種類（AIは変えない）
SCHEMA_VERSION = 2


class SlideError(Exception):
    """スライド生成の想定エラー（GUIで表示する）。"""


# ---- 1. 台本の読み込みと分割（プログラム） -------------------------------------

def strip_audio_tags(text):
    """MiniMax TTS UI の stripAudioTags と同じ（感情・サウンド・ポーズのタグを除去）。"""
    text = re.sub(r"\{emotion:[a-z]+\}", "", text)
    text = re.sub(r"\{/emotion\}", "", text)
    # TTS UI の SOUND_TAGS（voices.ts）と同じ一覧
    text = re.sub(r"\((?:breath|laughs|sighs|coughs|clear-throat|groans|pant|inhale|exhale|chuckle)\)",
                  "", text)
    text = re.sub(r"<#[\d.]+#>", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text


def split_sentences(text):
    """文の分割（動画用タイムライン書き出し 仕様書 7.1 ／ TTS UI の countSentences と同じ規則）。
    タグを除去し、句点「。」だけで区切る。句点で終わらない末尾の残りも1文。空白だけの文は数えない。
    」？！ は区切りにしない（TTS UI と一致させるため）。"""
    parts = strip_audio_tags(text).split("。")
    out = []
    for i, p in enumerate(parts):
        if not p.strip():
            continue
        s = p.strip()
        if i < len(parts) - 1:
            s += "。"
        out.append(s)
    return out


CHAPTER_RE = re.compile(r"^第\s*([0-9０-９]+)\s*章\s*$")
SUMMARY_RE = re.compile(r"^まとめ$")     # 最後の章扉の代わり（章番号なし）。chapterNo は 0


def chapter_label(no):
    """章扉の見出し：第N章、まとめ（chapterNo 0）。"""
    return "まとめ" if no == 0 else f"第{no}章"


def parse_script(script_text):
    """完成台本を「スライドN」単位に分け、種類の一部（title/chapter/dialogue）と文を決める。"""
    from pipeline import split_slides
    order, blocks = split_slides(script_text)
    if not order:
        raise SlideError("完成台本から「スライドN」が見つかりませんでした。")
    # 掛け合いの台本（「めたん：〜」の行）：スライドには話す人の名前を出さない（文の数は変わらない）
    try:
        import tts
        labels = tts.narration_labels(["\n".join(blocks[n].split("\n")[1:]) for n in order], tts.settings())
    except Exception:
        labels = set()
    if labels:
        for n in order:
            head, *rest = blocks[n].split("\n")
            if rest and rest[0].strip() != "[対話]":
                blocks[n] = "\n".join([head] + [tts.strip_labels(l, labels) for l in rest])
    slides = []
    for idx, n in enumerate(order):
        body_lines = [l for l in blocks[n].split("\n")[1:] if l.strip() != "[読まない]"]   # 「スライドN」と、読まない印を除く
        lines = [l.strip() for l in body_lines if l.strip()]
        body = "\n".join(body_lines).strip()
        info = {"n": n, "fixed": None, "sentences": [], "lines": lines}
        if lines and lines[0] == "[対話]":
            info["fixed"] = "dialogue"
            info["speakers"] = _speakers(lines[1:])
        elif lines and CHAPTER_RE.match(lines[0]):
            info["fixed"] = "chapter"
            info["chapterNo"] = int(CHAPTER_RE.match(lines[0]).group(1).translate(
                str.maketrans("０１２３４５６７８９", "0123456789")))
            info["chapterTitle"] = " ".join(lines[1:])
        elif lines and SUMMARY_RE.match(lines[0]) and "。" not in body:
            info["fixed"] = "chapter"
            info["chapterNo"] = 0
            info["chapterTitle"] = " ".join(lines[1:])
        elif idx == 0 and "。" not in body:
            info["fixed"] = "title"
            info["title"] = lines[0] if lines else ""
            info["subtitle"] = " ".join(lines[1:])
        else:
            info["sentences"] = split_sentences(body)
        slides.append(info)
    return slides


def _speakers(lines):
    """対話のスライドに出す話者の札。「本人（店長）」のように役が書いてあれば、役（店長）を出す。"""
    seen = []
    for l in lines:
        m = re.match(r"^([^：:]{1,16})[：:]", l)
        if not m:
            continue
        key, role = split_speaker(m.group(1))
        name = role or key
        if name not in seen:
            seen.append(name)
    return seen


# ---- 2. 構成の生成（AI） ----------------------------------------------------

def load_icons():
    return json.loads(ICONS_FILE.read_text(encoding="utf-8"))


def _nullable(t):
    return {"type": [t, "null"]}


def _obj(props):
    return {"type": "object", "properties": props,
            "required": list(props), "additionalProperties": False}


def _nullable_obj(props):
    o = _obj(props)
    o["type"] = ["object", "null"]
    return o


def json_schema():
    """スライドJSONのスキーマ（構造化出力用）。部品の欄はすべて null 可にし、
    部品の種類と欄の組み合わせはプログラムの検証で確かめる。"""
    item = _obj({
        "heading": {"type": "string"}, "body": _nullable("string"), "label": _nullable("string"),
        "icon": _nullable("string"), "tone": {"type": ["string", "null"], "enum": [*B.TONES, None]},
        "level": _nullable("integer"),
        "line": _nullable("integer"),
    })
    block = _obj({
        "kind": {"type": "string", "enum": list(B.KINDS)},
        "text": _nullable("string"), "label": _nullable("string"),
        "tone": {"type": ["string", "null"], "enum": [*B.TONES, None]},
        "line": _nullable("integer"),
        "items": {"type": ["array", "null"], "items": item},
    })
    slide = _obj({
        "n": {"type": "integer"},
        "type": {"type": "string", "enum": list(TYPES)},
        "kicker": _nullable("string"),
        "title": _nullable("string"),
        "titleLine": _nullable("integer"),
        "subtitle": _nullable("string"),
        "blocks": {"type": ["array", "null"], "items": block},
        "image": _nullable_obj({"scene": {"type": "string"},
                                "aspect": {"type": "string", "enum": ["wide", "square"]},
                                "icon": _nullable("string"),
                                "line": _nullable("integer"),
                                "motion": _nullable("string")}),
    })
    return _obj({
        "version": {"type": "integer"},
        "title": {"type": "string"},
        "cast": _nullable("string"),
        "slides": {"type": "array", "items": slide},
    })


IMAGE_TYPES = [t for t, v in TYPES.items() if v["image"]]


def video_rules(video_slides):
    if not video_slides:
        return "- image.motion：常に null"
    nums = "・".join(map(str, sorted(video_slides)))
    return (f"- スライド{nums}は動画になる（画像を1コマ目にして、8秒だけ動かす）。この画像の scene は動画の1コマ目として、"
            "動きの始まりの姿を書く。image.motion に8秒間の動きを日本語で具体的に書く。"
            "動きは、そのスライドの台本（ナレーション）で語られている内容をそのまま映像にする："
            "台本に出てくる動作・手順・姿勢（例：あごを引いて首をゆっくり右に倒し、5秒止めて戻す）があれば、"
            "その順番・向き・回数どおりに書き、台本に無い動作は足さない。動作の無い説明なら、語られている状況・気持ちが"
            "伝わる小さな動き（うなずく、メモを見直して安心した表情になる など）にする。scene もその台本の場面に合わせる。"
            "大きな動き・場面の切り替え・カメラの大きな移動は書かない。ほかのスライドの image.motion は null")


def image_rules(taste, max_images, image_slides=None, video_slides=None):
    """image_slides：画像を入れるスライド番号（人が選んだもの）。None ならAIにおまかせ（上限 max_images 枚）。"""
    if image_slides is not None and not image_slides:
        max_images = 0
    if not taste or taste == images.NO_IMAGE or max_images <= 0:
        return "# 画像\n画像は使わない。すべてのスライドの image と、全体の cast は null にする。"
    if image_slides is not None:
        nums = "・".join(map(str, sorted(image_slides)))
        which = [f"- 画像を付けるのはスライド{nums}だけ（人が選んだ）。この全部に必ず image を付け、他のスライドは image を null にする"]
    else:
        which = [f"- 画像を付けられるのは {' / '.join(IMAGE_TYPES)} のスライドだけ。1動画で最大{max_images}枚",
                 f"- 画像は上限の{max_images}枚近くまで使う。title のスライドには必ず付ける",
                 "- 職場の具体的な場面や人のやりとりが語られる content のスライドに付ける"]
    return "\n".join([
        "# 画像",
        *which,
        f"- 画像を付けた content は、部品を{B.MAX_BLOCKS_WITH_IMAGE}個までにし、flow・lifeline・seating は使わない（図が狭くなるため）",
        "- 付けないスライドは image を null",
        "- image.scene：場面の説明だけを日本語で書く（誰が・どこで・何をしているか・どんな構図か）。"
        "絵柄・画風・色・文字は書かない（プログラムが決める）",
        "- 画像ごとに場面をはっきり変える（似た写真が並ぶと単調になる）。次の3つを、ほかの画像と重ならないように選ぶ："
        "場所（自席・会議室・廊下・電話中・オンライン会議・給湯室・上司の席の前 など）／"
        "人数（1人・2人・3人以上）／"
        "構図（引きで全体・バストアップ・手元のアップ・肩越し・後ろ姿・横顔 など）。"
        "「2人が机に並んで書類を見る」構図は1動画で1枚まで",
        "- 人物が出る画像は、scene に人物ごとの表情・気持ちを必ず書く。ナレーションの内容に合わせ、"
        "基本は明るく温かい表情（例：ほっとした笑顔で／うなずきながら微笑む／にこやかに声をかける）。"
        "困りごとの場面だけ「少し困った顔で」「不安そうに」などにする。無表情・真顔にしない",
        "- 人物が出ない画像（メモ帳・スケジュール帳・パソコンの画面を手元から写す など）も使ってよい",
        "- 登場人物は cast に書いた呼び名（例：先輩・後輩）で scene に書く。その画像に出ない人は scene に書かない",
        "- image.aspect：wide（横長）か square（正方形）",
        "- image.icon：画像が使えないときの代わりのアイコン（アイコン一覧から選ぶ）",
        "- image.line：常に null（画像はスライドの表示と同時に出る）",
        "- 画像を1枚でも使うときは、全体の cast に登場人物の外見を1回だけまとめて書く。"
        "人物ごとに年代・髪型・服の種類と色を必ず具体的に書く（「シンプルな服装」のようなあいまいな書き方はしない）"
        "（例：先輩：30代女性、紺のカーディガン／後輩：20代男性、白いシャツ）。使わないときは null",
        "- 実在の人物・ブランドは描かない。障がいや年齢・性別などの属性を固定観念的に描かない",
        video_rules(video_slides),
    ])


TELOP_RULES = ("# 画面の高さ（テロップ用に下を空ける）\n"
               "画面の下をテロップ用に空けるため、本文に使える高さが狭い（見出しの下に約620px）。"
               "部品は2個まで（3個にするのは短い hero・strip を含むときだけ）、要素は3〜5個にし、body は短めにする。"
               "画像付きのスライドは部品1〜2個・カード2枚までにする。")


def build_user_prompt(parsed, video_title, taste=None, max_images=0, telop=False, image_slides=None,
                      video_slides=None, diagram_slides=None):
    here = {p["n"] for p in parsed}
    if image_slides is not None:
        image_slides = [n for n in image_slides if n in here]
    if video_slides:
        video_slides = [n for n in video_slides if n in here]
    if diagram_slides:
        diagram_slides = [n for n in diagram_slides if n in here]
    out = [f"動画タイトル：{video_title}", "", image_rules(taste, max_images, image_slides, video_slides), "",
           diagram_rules(diagram_slides), "",
           TELOP_RULES if telop else "", "",
           "# 台本（スライドごと。文番号はプログラムが振ったもの）", ""]
    for s in parsed:
        out.append(f"## スライド{s['n']}")
        if s["fixed"] == "title":
            out.append(f"種類：title（固定）／タイトル「{s['title']}」／サブタイトル「{s['subtitle']}」")
        elif s["fixed"] == "chapter":
            out.append(f"種類：chapter（固定）／{chapter_label(s['chapterNo'])}「{s['chapterTitle']}」")
        elif s["fixed"] == "dialogue":
            out.append("種類：dialogue（固定）／中身はプログラムが作る。type と n だけ書き、他は null")
        else:
            out.append(f"種類：content　文の数：{len(s['sentences'])}")
            if needs_seating_diagram(s) and (image_slides is None or s['n'] not in image_slides):
                out.append("座席配置の説明：seatingを使い、対面・並列・L字法を正確な図で示す。imageはnull。")
            for i, t in enumerate(s["sentences"], 1):
                out.append(f"文{i}：{t}")
        out.append("")
    return "\n".join(out)


def build_system_prompt(icons):
    base = PROMPT_FILE.read_text(encoding="utf-8")
    icon_list = "、".join(f"{k}（{v['label']}）" for k, v in icons.items())
    kinds = "\n".join(f"- {k}：{v['label']}" for k, v in B.KINDS.items())
    return base.replace("{{ICONS}}", icon_list).replace("{{KINDS}}", kinds)


def request_slides(conn, system, user, log):
    raw = llm.chat(conn, system, user, temperature=SLIDE_TEMPERATURE,
                   json_schema=json_schema(), log=log)
    raw = raw.strip()
    m = re.search(r"\{.*\}", raw, re.S)        # json_object に落ちた場合の前後の文字を除く
    try:
        return json.loads(m.group(0) if m else raw), raw
    except ValueError:
        return None, raw


# ---- 見せ方の判定（写真・イラスト／図解／文字）--------------------------------------
# 画像を付けるスライドを選ぶ前に、スライドごとの見せ方を AI に決めさせる（人は画面で変えられる）。
# 結果は台本の途中経過フォルダに保存し、台本が変わったら古い扱いにする。

VISUAL_PROMPT_FILE = BASE / "prompts" / "08a_visual_plan.txt"
VISUAL_MODES = ("image", "diagram", "text")
MAX_DIAGRAMS = 2


def visual_plan_path(script_path):
    script_path = Path(script_path)
    stem = re.sub(r"_完成台本$", "", script_path.stem)
    return script_path.parent / f"{stem}_途中経過" / "08_見せ方.json"


def _script_hash(script_path):
    import hashlib
    return hashlib.sha1(Path(script_path).read_bytes()).hexdigest()[:16]


def load_visual_plan(script_path):
    """保存した判定（無ければ None）。台本が変わっていれば stale=True。"""
    f = visual_plan_path(script_path)
    if not f.is_file():
        return None
    try:
        plan = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None
    plan["stale"] = plan.get("scriptHash") != _script_hash(script_path)
    return plan


def plan_visuals(script_path, conn, log=print):
    """スライドごとの見せ方を AI に決めさせて保存する。戻り値 {"slides": [{n, mode, diagram, reason}], ...}。"""
    from pipeline import read_input
    script_path = Path(script_path)
    parsed = parse_script(read_input(script_path))
    targets = [p for p in parsed if p["fixed"] in (None, "title")]
    diagrams = "\n".join(f"- {k}：{v}" for k, v in B.DIAGRAM_KINDS.items())
    system = VISUAL_PROMPT_FILE.read_text(encoding="utf-8").replace("{{DIAGRAMS}}", diagrams)
    out = [f"動画タイトル：{_video_title(parsed, script_path.stem)}", "", "# 台本", ""]
    for p in parsed:
        if p["fixed"] == "title":
            out.append(f"## スライド{p['n']}（title）「{p['title']}」{p['subtitle'] or ''}")
        elif p["fixed"] == "chapter":
            out.append(f"（{chapter_label(p['chapterNo'])}「{p['chapterTitle']}」）")
        elif p["fixed"] == "dialogue":
            out.append(f"（スライド{p['n']}は対話の場面。見せ方は決めない）")
        else:
            out.append(f"## スライド{p['n']}")
            out.append("".join(p["sentences"]))
        out.append("")
    out.append(f"# 見せ方を決めるスライド\n{'・'.join(str(p['n']) for p in targets)}")
    schema = _obj({"slides": {"type": "array", "items": _obj({
        "n": {"type": "integer"}, "mode": {"type": "string", "enum": list(VISUAL_MODES)},
        "diagram": {"type": ["string", "null"], "enum": [*B.DIAGRAM_KINDS, None]},
        "reason": {"type": "string"}})}})
    log(f"[08a] 見せ方の判定 … {len(targets)}枚／接続: {conn.describe()}")
    raw = llm.chat(conn, system, "\n".join(out), temperature=SLIDE_TEMPERATURE, json_schema=schema, log=log)
    m = re.search(r"\{.*\}", raw, re.S)
    got = {x.get("n"): x for x in json.loads(m.group(0) if m else raw).get("slides") or [] if isinstance(x, dict)}
    rows, n_diagram = [], 0
    for p in targets:
        x = got.get(p["n"]) or {"mode": "text", "reason": ""}
        mode = x.get("mode") if x.get("mode") in VISUAL_MODES else "text"
        diagram = x.get("diagram") if mode == "diagram" else None
        if p["fixed"] == "title":
            mode, diagram = "image", None
        if mode == "diagram" and (diagram not in B.DIAGRAM_KINDS or n_diagram >= MAX_DIAGRAMS):
            mode, diagram = "text", None
        n_diagram += mode == "diagram"
        rows.append({"n": p["n"], "mode": mode, "diagram": diagram, "reason": (x.get("reason") or "")[:40]})
    plan = {"scriptHash": _script_hash(script_path), "madeAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "slides": rows}
    f = visual_plan_path(script_path)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        log(f"    スライド{r['n']}：{ {'image': '画像', 'diagram': '図解', 'text': '文字'}[r['mode']]}　{r['reason']}")
    return dict(plan, stale=False)


def diagram_rules(diagram_slides):
    if not diagram_slides:
        return ""
    nums = "・".join(map(str, sorted(diagram_slides)))
    kinds = " / ".join(B.DIAGRAM_KINDS)
    return (f"# 図解\n- スライド{nums}は図解で見せる（人が選んだ）。部品の1つ目に図解の部品（{kinds}）を必ず使い、"
            "image は null にする。図解の下に strip を1つ添えてよい")


# ---- 3. 検証（仕様書 第5章、version 2） -------------------------------------------

zen_len = B.zen_len


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, n, where, why):
        self.errors.append(f"スライド{n}・{where}：{why}")

    def warn(self, n, where, why):
        self.warnings.append(f"スライド{n}・{where}：{why}")


def _elements(sl):
    """スライドの要素を表示順に (要素名, dict, {欄: 上限キー}) で列挙する（検証・描画・対応表で共用）。"""
    els = []
    if sl.get("kicker"):
        els.append(("kicker", sl, {"kicker": "kicker"}))
    if sl.get("title"):
        els.append(("title", {"title": sl["title"], "line": sl.get("titleLine")}, {"title": "title"}))
    if sl.get("subtitle"):
        els.append(("subtitle", {"subtitle": sl["subtitle"]}, {"subtitle": "subtitle"}))
    if sl.get("type") == "title" and isinstance(sl.get("image"), dict):
        els.append(("image", sl["image"], {}))
    if sl.get("type") == "content":
        els += B.elements(sl)
    return els


def _limit(key, t):
    if key == "kicker":
        return B.KICKER_LIMIT
    if key == "title":
        return B.TITLE_LIMIT if t == "content" else 26
    if key == "subtitle":
        return B.SUBTITLE_LIMIT
    if key in B.TEXT_LIMITS:
        return B.TEXT_LIMITS[key]
    return B.ITEM_LIMITS[key]


def _check_block(n, bi, b, rep, icons):
    k = b.get("kind")
    where = f"blocks[{bi + 1}]"
    if k not in B.KINDS:
        rep.err(n, where, f"部品の種類「{k}」はない（{' / '.join(B.KINDS)}）")
        return
    spec = B.KINDS[k]
    if spec.get("text"):
        if not (b.get("text") or "").strip():
            rep.err(n, where, f"{k} に text がない")
        b["items"] = None
    else:
        items = b.get("items") or []
        lo, hi = spec["items"]
        if not lo <= len(items) <= hi:
            rep.err(n, f"{where}.items", f"{len(items)}件（{k} は {lo}〜{hi}件）")
        if k == "seating" and [it.get("heading") for it in items] != ["対面", "並列", "L字法"]:
            rep.err(n, f"{where}.items", "seatingのheadingは「対面」「並列」「L字法」の3件をこの順にする")
        for ii, it in enumerate(items, 1):
            if not (it.get("heading") or "").strip():
                rep.err(n, f"{where}.items[{ii}]", "heading がない")
            if it.get("icon") and it["icon"] not in icons:
                rep.warn(n, f"{where}.items[{ii}].icon", f"「{it['icon']}」はアイコン集にないため、なしにした")
                it["icon"] = None
            if it.get("tone") not in B.TONES:
                it["tone"] = None
            if k == "lifeline":
                lv = it.get("level")
                lo_lv, hi_lv = B.LIFELINE_LEVELS
                if not isinstance(lv, int) or isinstance(lv, bool) or not lo_lv <= lv <= hi_lv:
                    rep.err(n, f"{where}.items[{ii}].level", f"{lv}（気持ちの線は {lo_lv}〜{hi_lv} の整数）")
                if zen_len(it.get("heading")) > B.LIFELINE_HEADING:
                    rep.err(n, f"{where}.items[{ii}].heading",
                            f"{zen_len(it.get('heading')):g}字（気持ちの線の出来事は上限{B.LIFELINE_HEADING}字）「{B.plain(it.get('heading'))}」")
                it["body"] = it["icon"] = it["tone"] = None     # 図には時期・出来事だけを書く
            else:
                it.pop("level", None)
        # 変化（Before→After）は、指定がなければ 前＝注意色・後＝良い色
        if k == "beforeAfter" and len(items) == 2:
            items[0]["tone"] = items[0].get("tone") or "warn"
            items[1]["tone"] = items[1].get("tone") or "good"
        b["text"] = None
        b["line"] = None
    if b.get("tone") not in B.TONES:
        b["tone"] = None


def needs_seating_diagram(parsed):
    text = "".join(parsed.get("sentences") or [])
    return bool(re.search(r"[LＬ]字法", text) and ("座" in text or "テーブルの角" in text))


def check_opening(sl, rep, strict=False):
    """見出し・画像を除いた最初の本文を検査する。既存素材は警告だけ。"""
    elements = [d for name, d, _ in B.elements(sl) if name != "image"]
    if not elements or any(d.get("line") is None or d.get("line") == 1 for d in elements):
        return
    lines = [d.get("line") for d in elements]
    if not all(isinstance(n, int) and not isinstance(n, bool) and n > 1 for n in lines):
        return  # 範囲や型の誤りは通常の検証に任せる
    report = rep.err if strict else rep.warn
    report(sl["n"], "開始", f"本文の最初の表示が文{min(lines)}。文1の問いかけ・状況・要点を本文の要素で示す（見出し・画像だけでは不可）")


def normalize(data, parsed, icons, rep, image_enabled=False, max_images=0, estimate_errors=True,
              image_slides=None, diagram_slides=None, quality_targets=None):
    """AIの出力を検証し、プログラムが決める部分を上書きする。errors があれば作り直し対象。"""
    if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
        rep.err(0, "全体", "JSONとして読めない、またはスキーマに合わない")
        return data
    got = data["slides"]
    if [s.get("n") for s in got if isinstance(s, dict)] != [p["n"] for p in parsed]:
        rep.err(0, "全体", f"スライドの件数・番号・順番が台本と一致しない"
                         f"（台本 {[p['n'] for p in parsed]} / 出力 {[s.get('n') for s in got if isinstance(s, dict)]}）")
        return data

    for sl, p in zip(got, parsed):
        n = p["n"]
        t = sl.get("type")
        if p["fixed"]:
            if t != p["fixed"]:
                rep.warn(n, "type", f"{t} → {p['fixed']}（プログラムが判定した種類に戻した）")
            sl["type"] = t = p["fixed"]
        elif t != "content":
            rep.err(n, "type", f"「{t}」はこのスライドに使えない（content にする）")
            continue

        if t == "title":
            sl["title"], sl["subtitle"] = p["title"], p["subtitle"] or None
            sl["blocks"] = None
        elif t == "chapter":
            sl["chapterNo"], sl["title"] = p["chapterNo"], p["chapterTitle"]
            sl["kicker"] = sl["blocks"] = None
        elif t == "dialogue":
            sl.update({"kicker": "DIALOGUE", "title": "実際の場面で見てみましょう",
                       "speakers": p.get("speakers", []), "blocks": None})

        # 画像（仕様書 4.3）
        img = sl.get("image")
        if img:
            if not image_enabled:
                sl["image"] = img = None
            elif not TYPES[t]["image"]:
                rep.err(n, "image", "このスライド種類には画像を置けない")
            else:
                if not (img.get("scene") or "").strip() and not img.get("file"):
                    rep.err(n, "image.scene", "場面の説明がない")
                if img.get("aspect") not in ("wide", "square", "tall"):
                    img["aspect"] = "wide"
                if img.get("icon") and img["icon"] not in icons:
                    img["icon"] = None
                img["line"] = None          # 画像は最初から出す（文番号は使わない）
        sl.setdefault("image", None)

        # 本文：部品
        if t == "content":
            if not (sl.get("title") or "").strip():
                rep.err(n, "title", "見出しがない")
            bl = sl.get("blocks") or []
            lim = B.MAX_BLOCKS_WITH_IMAGE if isinstance(sl.get("image"), dict) else B.MAX_BLOCKS
            if not 1 <= len(bl) <= lim:
                rep.err(n, "blocks", f"部品が{len(bl)}個（1〜{lim}個にする）")
            for bi, b in enumerate(bl):
                _check_block(n, bi, b, rep, icons)
                # 画像付きは部品の幅が狭くなるので、横に並ぶ流れ（flow）は窮屈になる
                if isinstance(sl.get("image"), dict) and b.get("kind") == "flow":
                    rep.err(n, f"blocks[{bi + 1}]", "画像付きのスライドでは flow を使わない（cards か beforeAfter にする）")
                if isinstance(sl.get("image"), dict) and b.get("kind") in B.DIAGRAM_KINDS:
                    rep.err(n, f"blocks[{bi + 1}]", f"画像付きのスライドでは {b['kind']} を使わない（図が狭くなるため。画像を外す）")
            if diagram_slides and n in diagram_slides and not any(b.get("kind") in B.DIAGRAM_KINDS for b in bl):
                rep.err(n, "blocks", f"図解で見せるスライドなのに、図解の部品（{' / '.join(B.DIAGRAM_KINDS)}）がない")
            strict_quality = quality_targets is not None and n in quality_targets
            check_opening(sl, rep, strict=strict_quality)
            if (strict_quality and needs_seating_diagram(p)
                    and (image_slides is None or n not in image_slides)
                    and not any(b.get("kind") == "seating" for b in bl)):
                rep.err(n, "blocks", "L字法の座席配置は生成画像に任せず、seatingの図で示す")

        # 文字数（台本の文言をそのまま入れた title/subtitle/章題は警告だけ）
        for name, d, keys in _elements(sl):
            for field, key in keys.items():
                v = d.get(field) or ""
                lim = _limit(key, t)
                size = zen_len(v)      # kicker も全角換算（英字の見出しは半角で0.5字）
                if size > lim:
                    where = name if name in (field, "kicker") else f"{name}.{field}"
                    if t in FIXED_TYPES and name in ("title", "subtitle"):
                        rep.warn(n, where, f"{size:g}字（上限{lim}字。台本の文言のため文字を小さくして表示）")
                    else:
                        rep.err(n, where, f"{size:g}字（上限{lim}字）「{B.plain(v)}」")

        # line の範囲
        count = len(p["sentences"])
        lines_used = []
        for name, d, _ in _elements(sl):
            if name in ("kicker", "subtitle"):
                continue
            ln = d.get("line")
            if ln is None:
                continue
            if t in FIXED_TYPES:
                rep.err(n, name, "タイトル・章扉・dialogue には line を付けない")
                continue
            if not isinstance(ln, int) or isinstance(ln, bool) or not 1 <= ln <= count:
                rep.err(n, f"{name}.line", f"{ln} は範囲外（1〜{count}）")
                continue
            lines_used.append(ln)
        if t == "content" and count and not lines_used:
            rep.warn(n, "line", "ナレーションのあるスライドで line が1つも付いていない")
        if t == "content" and lines_used and all(1 <= x <= count for x in lines_used):
            enforce_order(sl, n, rep)
            covered = len(set(lines_used))
            if count >= 3 and covered < (count + 1) // 2:
                rep.warn(n, "line", f"文{count}のうち要素が出るのは{covered}文だけ（画面が寂しくなりやすい）")

        # 画面に収まるか（高さの見積もり）。ブラウザで実際に測れるときは measure_layout に任せる
        if t == "content" and estimate_errors and not any(e.startswith(f"スライド{n}・") for e in rep.errors):
            total, budget = B.estimate(sl, bool(data.get("telopSafe")))
            if total > budget:
                rep.err(n, "blocks", f"内容が多すぎて画面に収まらない（見積もり{total:.0f}px／上限{budget:.0f}px）。"
                                     "部品・項目・文字を減らす")

        # 種類にない要素は消す（JSONを読みやすくするため）
        keep = {"kicker", "title", "titleLine", "subtitle", "chapterNo", "speakers", "blocks"}
        for k in list(sl):
            if k in ("n", "type", "image", "sentences", "fit", "video"):
                continue
            if k not in keep or sl[k] is None:
                sl.pop(k)

    # 人が選んだスライドだけに画像を入れる：選ばれていないスライドの画像は外し、選んだのに無ければ作り直し
    if image_enabled and image_slides is not None:
        chosen = set(image_slides)
        for s in got:
            if not isinstance(s, dict):
                continue
            if s.get("n") not in chosen and isinstance(s.get("image"), dict):
                s["image"] = None
            elif s.get("n") in chosen and not isinstance(s.get("image"), dict) and s.get("type") in IMAGE_TYPES:
                rep.err(s["n"], "image", "画像を入れるスライドに選ばれているのに image がない。image を付ける")
    # 似た場面の画像が並ばないようにする（説明文がほぼ同じなら、後ろのスライドを作り直す）
    if image_enabled:
        import difflib
        seen = []
        for s in got:
            img = s.get("image") if isinstance(s, dict) else None
            if not isinstance(img, dict) or not img.get("scene"):
                continue
            for n0, sc0 in seen:
                if difflib.SequenceMatcher(None, sc0, img["scene"]).ratio() >= 0.6:
                    rep.err(s["n"], "image", f"スライド{n0}の画像と場面がほぼ同じ。場所・人数・構図を変える")
                    break
            seen.append((s["n"], img["scene"]))
    # 画像の上限枚数を超えた分は、作り直させず後ろのスライドから外す（仕様書 5.3）
    with_img = [s for s in got if isinstance(s.get("image"), dict)]
    for s in with_img[max_images:] if image_enabled else []:
        rep.warn(s["n"], "image", f"1動画の上限{max_images}枚を超えたため外した")
        s["image"] = None
    if not any(isinstance(s.get("image"), dict) for s in got):
        data.pop("cast", None)

    # 同じ見た目（最初の部品の種類）が3枚以上続く
    firsts = [(s.get("blocks") or [{}])[0].get("kind") if s.get("type") == "content" else s.get("type")
              for s in got]
    for i in range(len(firsts) - 2):
        if firsts[i] and firsts[i] == firsts[i + 1] == firsts[i + 2] and firsts[i] in B.KINDS:
            rep.warn(got[i + 2]["n"], "blocks", f"{firsts[i]} から始まるスライドが3枚以上続いている")
    data["version"] = SCHEMA_VERSION
    return data


def browser_available():
    """レイアウトを実際に測れるブラウザ（Edge / Chrome）があるか。"""
    try:
        import check_layout
        check_layout.find_edge()
        return True
    except Exception:
        return False


def apply_style_aspects(data, theme_name, slide_layouts=None, own_shapes=None):
    """画像を画面に敷く置き方のとき、画像の形を合わせる。
    画面の端まで（ダイナミック）：本文は縦長、タイトルは横長。画面全体：どれも横長。
    own_shapes：{スライド番号: 用意した画像の形（wide／square／tall）}。そのスライドは、画像が切れないように
    枠を画像の形に合わせる（敷く置き方の枠と形が違えば「文字の横に置く」にする）。"""
    deck = render.image_layout(data, render.load_theme(theme_name))
    for sl in data["slides"]:
        img = sl.get("image") if isinstance(sl.get("image"), dict) else None
        want = (slide_layouts or {}).get(str(sl.get("n")))     # 人がスライドごとに選んだ置き方
        if img and want in render.IMAGE_LAYOUTS:
            img["layout"] = want
        lay = render.slide_layout(sl, deck)
        shape = (own_shapes or {}).get(sl.get("n"))
        if img and shape:
            fit_own_shape(sl, lay, shape, chosen=want in render.IMAGE_LAYOUTS)
        elif img and not img.get("file") and lay in ("bleed", "full", "picture"):
            img["aspect"] = "wide" if lay in ("full", "picture") or sl.get("type") == "title" else "tall"


def own_layout_for(sl_type, lay, shape):
    """用意した画像（形 shape）を、置き方 lay のスライドに切れずに入れるための (置き方, 枠の形)。"""
    title = sl_type == "title"
    if lay == "picture" and not title:   # 絵だけの場面：横長の絵は上下を少し切って横いっぱい、ほかは切らずに収める（render.picture_slide）。形はそのまま
        return lay, shape
    if lay == "picture":
        lay = "full"
    if lay in ("bleed", "full"):
        fits = shape == "wide" if (title or lay == "full") else shape == "tall"   # 敷く枠：表紙・画面全体は横長、端までは縦長
        if fits:
            return lay, shape
        lay = "side"
    return lay, ("square" if title and shape == "tall" else shape)   # 表紙の横の枠は横長・正方形だけ


def fit_own_shape(sl, lay, shape, chosen=False):
    """用意した画像のスライド：枠を画像の形に合わせる。chosen（人がこのスライドの置き方を選んだ）なら置き方は変えない。"""
    img = sl["image"]
    if chosen and lay == "picture" and sl.get("type") != "title":   # 絵だけの場面：枠の形は画像のまま（横長の絵は描くときに16:9に切る）
        img["aspect"] = shape
        return
    if chosen and lay != "side":          # 人が敷く置き方を選んだ：枠はその置き方の形（画像は切れることがある）
        img["aspect"] = "wide" if lay in ("full", "picture") or sl.get("type") == "title" else "tall"
        return
    new_lay, aspect = own_layout_for(sl.get("type"), lay, shape)
    if new_lay != lay:
        img.setdefault("ownFit", {"layout": img.get("layout"), "aspect": img.get("aspect")})
        img["layout"] = new_lay
    img["aspect"] = aspect


def undo_own_fit(img):
    """用意した画像に合わせて変えた置き方を、元（AI の画像の置き方）に戻す。"""
    fit = img.pop("ownFit", None)
    img.pop("ratio", None)
    if fit:
        for k in ("layout", "aspect"):
            if fit.get(k):
                img[k] = fit[k]
            else:
                img.pop(k, None)


def image_shape(path):
    """画像の形（wide／square／tall）。読めなければ None。"""
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as im:
            w, h = ImageOps.exif_transpose(im).size
        return _aspect_of(w, h)
    except Exception:
        return None


def measure_layout(data, rep, as_error=True, theme=None):
    """ブラウザで実際に描画し、はみ出し・重なり・24px未満の文字があるスライドを報告する。
    高さの見積もり（blocks.estimate）より正確。画像はまだ無いが、枠の大きさは同じなので測れる。"""
    import tempfile
    import check_layout
    html = render.render_html(data, theme or render.DEFAULT_THEME, load_icons())
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "measure.html"
        f.write_text(html, encoding="utf-8")
        problems = check_layout.check(f)
    by_slide = {}
    for pr in problems:
        m = re.search(r"\d+", pr["slide"])
        if m:
            by_slide.setdefault(int(m.group(0)), []).append(f"{pr['kind']}：{pr['detail']}")
    for n, items in by_slide.items():
        over = 0
        for it in items:
            m = re.search(r"(\d+)x(\d+) > (\d+)x(\d+)", it)
            if m:
                over = max(over, int(m.group(2)) - int(m.group(4)))
        if over:
            how = ("文字を少し短くするか、カードの body を短くする" if over <= 40 else
                   "項目を1つ減らすか、まとめ帯（strip）を外す" if over <= 120 else
                   "部品を1つ減らす")
            msg = f"実際に表示すると画面の下に約{over}pxはみ出す。{how}"
        else:
            msg = "実際に表示すると画面に収まらない（" + "／".join(items[:2]) + "）。部品・項目・文字を減らす"
        (rep.err if as_error else rep.warn)(n, "blocks", msg)
    return by_slide


FIT_STEPS = (0.95, 0.9, "image", "strip", 0.85)    # 少しのはみ出しは縮小で、大きいときは部品を外す


def auto_shrink(data, nums, log, theme=None):
    """最後の手段：はみ出しが残ったスライドを、プログラムが小さくする。
    本文（部品の並び）を 95%→90% に縮小 → 画像を外す → 末尾のまとめ帯（strip）を外す → 85% に縮小。
    1段ごとにブラウザで測り直し、収まったスライドはそこで止める。どれも警告に残す。
    戻り値：直しきれなかったスライド番号"""
    remaining = set(nums)
    for step in FIT_STEPS:
        changed = []
        for sl in data["slides"]:
            if sl["n"] not in remaining:
                continue
            if isinstance(step, float):
                if (sl.get("fit") or 1) > step:
                    sl["fit"] = step
                    changed.append(sl)
            elif step == "image" and isinstance(sl.get("image"), dict):
                sl["image"] = None
                log(f"    ⚠ スライド{sl['n']}：画面に収まらないため画像を外した")
                changed.append(sl)
            elif step == "strip" and len(sl.get("blocks") or []) > 1 and sl["blocks"][-1].get("kind") == "strip":
                sl["blocks"].pop()
                log(f"    ⚠ スライド{sl['n']}：画面に収まらないため最後のまとめ帯を外した")
                changed.append(sl)
        if changed:
            remaining &= set(measure_layout(data, Report(), theme=theme))
            for sl in changed:
                if isinstance(step, float) and sl["n"] not in remaining:
                    log(f"    ⚠ スライド{sl['n']}：画面に収まらないため本文を{int(step * 100)}%に縮小した")
        if not remaining:
            break
    return remaining


def prev_slide(sl):
    """作り直し依頼に添える前回のスライド（プログラムが足した項目は除く）。"""
    return {k: v for k, v in sl.items() if k not in ("sentences", "fit")}


def _block_lines(b):
    if b.get("items"):
        return [x["line"] for x in b["items"] if isinstance(x.get("line"), int)]
    return [b["line"]] if isinstance(b.get("line"), int) else []


def _monotonic(sl):
    """見出し→部品→項目の順に、文番号が小さい順に並んでいるか（null は飛ばす）。"""
    seq = [sl["titleLine"]] if isinstance(sl.get("titleLine"), int) else []
    for b in sl.get("blocks") or []:
        seq += _block_lines(b)
    return all(a <= b for a, b in zip(seq, seq[1:]))


def enforce_order(sl, n, rep):
    """要素が画面の上から順（＝ナレーションの順）に出るようにする。
    - カード・ポイント（並びに意味がないもの）は、文番号の順に並べ替える
    - 画像は右側の独立した列なので対象外（自分の文で出る）
    - 文番号のない要素は、すぐ上の要素と同じ文で出す
    - それでも上の要素より早い文を指す要素があれば、作り直させる（時間をずらすとナレーションとずれるため）"""
    for bi, b in enumerate(sl.get("blocks") or []):
        items = b.get("items") or []
        if b.get("kind") in ("cards", "points") and items and all(isinstance(x.get("line"), int) for x in items):
            ordered = sorted(items, key=lambda x: x["line"])
            if ordered != items:
                b["items"] = ordered
                rep.warn(n, f"blocks[{bi + 1}]", f"上から順に出すため、文番号の順に並べ替えた {[x['line'] for x in ordered]}")

    # 部品の並び順だけが原因なら、部品を文番号の順に並べ替えて直す（作り直させない）
    if not _monotonic(sl):
        bl = sl.get("blocks") or []
        firsts, last = [], 0
        for b in bl:
            ls = _block_lines(b)
            last = min(ls) if ls else last
            firsts.append(last)
        order = sorted(range(len(bl)), key=lambda i: firsts[i])
        trial = dict(sl, blocks=[bl[i] for i in order])
        if order != list(range(len(bl))) and _monotonic(trial):
            sl["blocks"] = trial["blocks"]
            rep.warn(n, "blocks", "上から順に出すため、部品の並びを文番号の順に入れ替えた")

    # 画像は右側の独立した列にあり、上下の順番に関わらないので、ここでは調べない
    cur = None
    for nm, d, _ in _elements(sl):
        if nm in ("kicker", "subtitle", "image"):
            continue
        ln = sl.get("titleLine") if nm == "title" else d.get("line")
        if ln is None:
            if cur is not None and nm != "title":
                d["line"] = cur            # 上の要素と同じ文で出す
            continue
        if cur is not None and ln < cur:
            rep.err(n, f"{nm}.line", f"文{ln}が、上の要素（文{cur}）より前の文を指している。"
                                     "部品・項目をナレーションの順に並べる")
        cur = max(cur or 0, ln)


# ---- 対応表（仕様書 7.1） ------------------------------------------------------

def line_table(data, parsed):
    out = [f"# data-line 対応表：{data.get('title', '')}", "",
           "プログラムが slides.json から作成。HTMLの data-line と一致する。", ""]
    for sl, p in zip(data["slides"], parsed):
        out.append(f"## スライド{p['n']}（{sl['type']}）")
        if not p["sentences"]:
            out.append("文番号なし（タイトル・章扉・対話）")
            out.append("")
            continue
        by_line = {}
        for name, d, _ in _elements(sl):
            if name in ("kicker", "subtitle", "image"):
                continue
            ln = sl.get("titleLine") if name == "title" else d.get("line")
            if ln:
                by_line.setdefault(ln, []).append(B.element_label(name, d, sl))
        for i, s in enumerate(p["sentences"], 1):
            head = s[:24] + ("…" if len(s) > 24 else "")
            out.append(f"- 文{i}「{head}」→ {'、'.join(by_line.get(i, [])) or 'なし'}")
        out.append("")
    return "\n".join(out)


# ---- 実行 ------------------------------------------------------------------

def _video_title(parsed, fallback):
    for p in parsed:
        if p["fixed"] == "title" and p.get("title"):
            return p["title"]
    return fallback


def out_dir_for(script_path):
    script_path = Path(script_path)
    stem = re.sub(r"_?完成台本$", "", script_path.stem) or script_path.stem
    return script_path.parent / f"{stem}{OUT_SUFFIX}"


def image_settings(theme_name, taste=None, max_images=None):
    """画像のテイストと上限枚数（未指定なら settings.json → テーマの既定）。"""
    st = llm.load_settings()
    taste = taste or st.get("image_taste") or "theme"
    if taste == "theme":
        taste = render.load_theme(theme_name).get("imageTaste", images.NO_IMAGE)
    if taste not in images.TASTES:
        taste = images.NO_IMAGE
    if max_images is None:
        max_images = int(st.get("max_images", DEFAULT_MAX_IMAGES))
    return taste, max_images


def _palette(theme_name):
    c = render.load_theme(theme_name)["colors"]
    return f"{c['accent']}, {c['accent2']}, {c['bg2']}, {c['ink']}"


def write_json_atomic(path, data):
    """JSON を別名に書いてから置き換える（途中で落ちても、読めない slides.json を残さない）。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def make_image(out, data, sl, image_conn, taste, palette, log, use_cache=True):
    """スライド1枚分の画像を作り、slides.json 用の情報（file/prompt/model）を書き込む。
    失敗したらアイコン表示に切り替えて警告する。"""
    img = sl["image"]
    scene = img["scene"]
    lay = img.get("layout") or data.get("imageLayout")
    if lay == "full" or (lay == "picture" and sl.get("type") == "title"):   # 画面全体に敷く：左に文字のパネルを重ねるので、主な物は右に寄せる
        scene += "（構図：主な人物や物は画面の右寄りに置き、左側は文字を重ねるので、すっきりした背景にする）"
    elif lay == "picture":           # 絵だけの場面：文字は重ねないので、画面いっぱいの1枚の絵にする
        scene += "（構図：文字は重ねない。画面いっぱいの1枚の絵として、主な人物や物を中央に大きく描く）"
    prompt = images.build_prompt(taste, scene, data.get("cast"), palette)
    dst = out / "images" / f"slide{sl['n']:02d}.jpg"
    try:
        _, cached = images.generate(image_conn, prompt, img["aspect"], dst, log=log, use_cache=use_cache)
        if img.get("source") == "own":            # 自分の画像だったスライドを AI で作った：自分の画像の印を外す
            undo_own_fit(img)                     # （残すと、AI の画像を自分の画像の形の枠で出し、「AI の画像に戻す」で今の画像を消してしまう）
            for k in ("source", "ratio", "aiFile"):
                img.pop(k, None)
        img.update({"file": f"images/{dst.name}", "prompt": prompt, "model": image_conn.model,
                    "taste": taste, "mode": "image"})
        log(f"    画像 スライド{sl['n']}（{img['aspect']}）{'… キャッシュを再利用' if cached else ''}")
    except images.ImageError as e:
        img["mode"] = "icon"
        log(f"    ⚠ スライド{sl['n']}・画像：作れなかったためアイコンにした（{e}）")


def telop_setting():
    """テロップ用に画面の下を空けるか（settings.json の telop_safe、既定はあり）。"""
    return bool(llm.load_settings().get("telop_safe", True))


def generate(script_path, conn, theme=None, log=print, image_conn=None, taste=None,
             max_images=None, review=None, telop=None, out_dir=None, image_slides=None, video_slides=None,
             base=None, targets=None, diagram_slides=None, layout=None, slide_layouts=None, credit=None,
             screen=None, still=False, own_images=None):
    """完成台本からスライド一式を作る。出力フォルダのパスを返す。
    own_images：{スライド番号: 画像のパス}。そのスライドは画像の枠を取り、AI では作らずにこの画像を入れる
    （画像なしのテイストでも、用意した画像のスライドだけ画像を入れる。費用はかからない）。
    screen：画面の形（"band"＝A スライド＋字幕の帯／"overlay"＝B 全画面に帯を重ねる。None なら記録しない）。
    still：スライドの中の動き（文字・枠が順に出てくる）をなくし、最初から全部出しておく。
    B は下に字幕の帯が重なるので、テロップ用に下を空けて作る。
    layout：画像の置き方（side／bleed／full。None・"theme" ならテーマに合わせる）。
    credit：表紙に入れるクレジット（VOICEVOX の声など。None なら入れない・作り直しでは今のまま）。
    slide_layouts：スライドごとの置き方 {"スライド番号": "full" など}（全体の置き方より優先）。

    base：できたスライドの slides.json。渡すと、それを元に targets（スライド番号）だけを AI に組み直させ、
    画像・動画は image_slides / video_slides（作り直したあとの全体の希望）に合わせて足す・外す。
    変えないスライドの画像・動画はそのまま使う（作り直さない）。画像を新しく入れるスライドは自動で targets に入る。

    image_slides：画像を入れるスライド番号のリスト（人が選ぶ）。None ならAIにおまかせ（上限 max_images 枚）。
    video_slides：動画にするスライド番号（画像を1コマ目にして Veo で8秒の動画を作る。画像のスライドにも含める）。
    diagram_slides：図解で見せるスライド番号（人が選ぶ。見せ方の判定 plan_visuals の結果から）。None なら指定なし。

    review(out_dir, data, regenerate) を渡すと、画像を作ったあとに確認画面を出す（仕様書 2章の5）。
    regenerate(sl) は、そのスライドの画像をキャッシュを使わず作り直す関数。"""
    script_path = Path(script_path)
    from pipeline import read_input
    logs = []

    def L(msg):
        logs.append(msg)
        log(msg)

    theme_name = theme or llm.load_settings().get("theme") or render.DEFAULT_THEME
    taste, max_images = image_settings(theme_name, taste, max_images)
    own_images = {int(n): Path(p) for n, p in (own_images or {}).items() if Path(p).is_file()}
    own_shapes = {n: sh for n, p in own_images.items() if (sh := image_shape(p))}
    if own_images:
        image_slides = sorted(set(int(n) for n in (image_slides or [])) | set(own_images))
        if taste == images.NO_IMAGE:          # 画像なしでも、用意した画像のスライドには入れる（AI の画像は作らない）
            taste = image_settings(theme_name, "theme")[0]
            if taste not in images.TASTES or taste == images.NO_IMAGE:
                taste = "illustration"
    video_slides = sorted({int(n) for n in video_slides}) if video_slides else []
    if image_slides is not None or video_slides:
        image_slides = sorted({int(n) for n in (image_slides or [])} | set(video_slides))
        max_images = len(image_slides)
    use_images = taste != images.NO_IMAGE and max_images > 0
    need_ai = image_slides is None or any(n not in own_images for n in image_slides)
    if use_images and image_conn is None and need_ai:
        image_conn = llm.Connection(llm.current_connection_name("image"), role="image")

    base_data = None
    if base:
        base = Path(base)
        base_data = json.loads(base.read_text(encoding="utf-8"))
        out_dir = base.parent
        want_img = set(image_slides or [])
        have_img = {x["n"] for x in base_data["slides"] if isinstance(x.get("image"), dict)
                    and x["image"].get("mode") != "icon"}
        targets = set(int(n) for n in (targets or [])) | (want_img - have_img)   # 画像を足すスライドは組み直す
        if diagram_slides is not None:          # 図解にする・やめるスライドも組み直す
            has_dg = {x["n"] for x in base_data["slides"]
                      if any(b.get("kind") in B.DIAGRAM_KINDS for b in x.get("blocks") or [])}
            targets |= set(diagram_slides) ^ has_dg
        for x in base_data["slides"]:
            if x["n"] not in want_img:
                x["image"] = None
                x.pop("video", None)
            elif x["n"] not in set(video_slides):
                x.pop("video", None)
            x.pop("sentences", None)
    import costs
    costs.set_project_if_empty(script_path)
    parsed = parse_script(read_input(script_path))
    title = _video_title(parsed, script_path.stem)
    nd = sum(1 for p in parsed if p["fixed"] == "dialogue")
    L(f"[08] スライド生成 … {len(parsed)}枚（対話 {nd}枚）／接続: {conn.describe()}")
    if image_slides is not None:
        # 画像を入れられるのは title と content だけ
        ok = {p["n"] for p in parsed if p["fixed"] in (None, "title")}
        image_slides = [n for n in image_slides if n in ok]
        video_slides = [n for n in video_slides if n in ok]
        max_images = len(image_slides)
        use_images = use_images and max_images > 0
    if use_images:
        which = (f"スライド{'・'.join(map(str, image_slides))}" if image_slides is not None
                 else f"最大{max_images}枚")
        L(f"    画像: {images.TASTES[taste]['label']}（{which}）／{image_conn.describe() if image_conn else 'AI は使いません'}")
        if own_images:
            L(f"    用意した画像：スライド{'・'.join(map(str, sorted(own_images)))}（AI では作りません）")
        if video_slides:
            vm, vr = videos.settings()
            L(f"    動画: スライド{'・'.join(map(str, video_slides))}（{videos.MODELS[vm]['label']} {vr}・"
              f"約${videos.cost(vm, vr, len(video_slides)):.2f}）")
    else:
        L("    画像: なし")

    if diagram_slides:
        diagram_slides = sorted({int(n) for n in diagram_slides})
        L(f"    図解: スライド{'・'.join(map(str, diagram_slides))}")
    telop = telop_setting() if telop is None else telop
    if screen in ("band", "overlay"):
        telop = screen == "overlay"
    L(f"    テロップ用に下を空ける：{'あり（本文の下端 Y=850px）' if telop else 'なし'}")
    if still:
        L("    スライドの中の動き：なし（文字・枠を最初から全部出す）")
    if layout in render.IMAGE_LAYOUTS:
        L(f"    画像の置き方：{render.IMAGE_LAYOUTS[layout]}")
    icons = load_icons()
    system = build_system_prompt(icons)
    user = build_user_prompt(parsed, title, taste, max_images if use_images else 0, telop,
                             image_slides if use_images else None, video_slides if use_images else None,
                             diagram_slides)

    data = rep = None
    prompt = user
    measured = browser_available()      # 実際に描画して測れるなら、見積もりではなく実測で判定する
    if measured:
        L("    レイアウト：ブラウザで実際に表示して確かめます")
    failing = None          # 作り直すスライド番号（None なら全体）
    raw = ""
    if base_data is not None:
        data = base_data
        failing = set(targets) or None
        if failing:
            subset = [p for p in parsed if p["n"] in failing]
            prompt = (build_user_prompt(subset, title, taste, max_images if use_images else 0, telop,
                                        image_slides if use_images else None,
                                        video_slides if use_images else None, diagram_slides)
                      + f"\n\n# 作り直すスライド\nslides にはスライド{'・'.join(map(str, sorted(failing)))}だけを入れる"
                        "（他のスライドはそのまま使う）。cast は前回と同じなら null でよい。\n"
                      + "画像の有無が変わったスライドは、画像に合わせて部品を組み直す。文字の内容は前回を元にする。\n"
                      + "kicker は日本語の短い言葉にする（前回が英語なら日本語に直す）。\n"
                      + f"# 前回の登場人物\n{data.get('cast') or 'なし'}\n"
                      + "# 前回の内容（これを元に組み直す）\n"
                      + json.dumps([prev_slide(x) for x in data["slides"] if x["n"] in failing],
                                   ensure_ascii=False, indent=1))
            L(f"    スライド{'・'.join(map(str, sorted(failing)))}を組み直します")
        else:
            L("    構成は変えません（画像・動画だけを変えます）")
    # はみ出しは、ほかの違反が無くなってから初めて実際に描いて測る。そのため最後の回で初めて見つかると、
    # 直す回数が残っていない。そのときは、プログラムの縮小（85%まで）で収まらなければ、はみ出したスライドだけ
    # AI にもう1回だけ減らしてもらう（文字をそれ以上小さくして収めることはしない：読みにくくなるため）
    attempts, attempt, bonus = MAX_REGENERATE + 1, 0, True
    while attempt < attempts:
        attempt += 1
        if base_data is not None and not failing and attempt == 1:
            # AI を呼ばずに、今の構成のまま確かめる
            rep = Report()
            data = normalize(data, parsed, icons, rep, use_images, max_images, estimate_errors=not measured,
                             image_slides=image_slides, diagram_slides=diagram_slides)
            if measured and not rep.errors:
                apply_style_aspects(data, theme_name, slide_layouts, own_shapes)
                measure_layout(data, rep, theme=theme_name)
            if not rep.errors:
                break
            L(f"    → 検証エラー {len(rep.errors)}件")
            for e in rep.errors:
                L(f"      ・{e}")
            nums = {int(m.group(1)) for e in rep.errors for m in [re.match(r"スライド(\d+)・", e)] if m}
            if all("画面の下に" in e or "画面に収まらない" in e for e in rep.errors):
                break                     # はみ出しだけなら、このあとの自動縮小に任せる
            failing = nums or None
            continue
        L((f"    構成を生成 {attempt}/{MAX_REGENERATE + 1} …" if attempt <= MAX_REGENERATE + 1
           else "    はみ出しの直し（追加の1回）…")
          + (f"（スライド{'・'.join(map(str, sorted(failing)))}だけ）" if failing else ""))
        new, raw = request_slides(conn, system, prompt, L)
        if isinstance(new, dict):
            new["telopSafe"] = telop
            if screen in ("band", "overlay"):
                new["screen"] = screen
            if still:
                new["still"] = True
            if layout in render.IMAGE_LAYOUTS:
                new["imageLayout"] = layout
            if credit:
                new["credit"] = credit
        rep = Report()
        if new is None or not isinstance(new.get("slides"), list):
            rep.err(0, "全体", "JSONとして読めない")
        else:
            if failing and data is not None:
                # 通ったスライドはそのまま残し、違反したスライドだけ差し替える
                repl = {s.get("n"): s for s in new["slides"] if isinstance(s, dict) and s.get("n") in failing}
                data["slides"] = [repl.get(s["n"], s) for s in data["slides"]]
                if new.get("cast") and not data.get("cast"):
                    data["cast"] = new["cast"]
            else:
                data = new
            data = normalize(data, parsed, icons, rep, use_images, max_images, estimate_errors=not measured,
                             image_slides=image_slides, diagram_slides=diagram_slides,
                             quality_targets=(targets if base_data is not None else {p['n'] for p in parsed}))
            if measured and not rep.errors:
                apply_style_aspects(data, theme_name, slide_layouts, own_shapes)
                measure_layout(data, rep, theme=theme_name)
        if not rep.errors:
            break
        L(f"    → 検証エラー {len(rep.errors)}件")
        for e in rep.errors:
            L(f"      ・{e}")
        nums = {int(m.group(1)) for e in rep.errors for m in [re.match(r"スライド(\d+)・", e)] if m}
        if data is None or 0 in nums or not nums:
            failing = None
            prompt = (user + "\n\n# 前回の出力の違反（すべて直して、JSON全体を作り直す）\n"
                      + "\n".join(f"- {e}" for e in rep.errors))
        else:
            failing = nums
            subset = [p for p in parsed if p["n"] in failing]
            prompt = (build_user_prompt(subset, title, taste, max_images if use_images else 0, telop,
                                        image_slides if use_images else None,
                                        video_slides if use_images else None, diagram_slides)
                      + f"\n\n# 作り直すスライド\nslides にはスライド{'・'.join(map(str, sorted(failing)))}だけを入れる"
                        "（他のスライドは前回の内容を使う）。cast は前回と同じなら null でよい。\n"
                      + "# 前回の違反（すべて直す）\n" + "\n".join(f"- {e}" for e in rep.errors)
                      + "\n\n# 前回の内容（ゼロから作り直さず、これを元に違反の指摘どおり直す。"
                        "はみ出しなら、文字・項目を前回より確実に減らす）\n"
                      + json.dumps([prev_slide(s) for s in data["slides"] if s["n"] in failing],
                                   ensure_ascii=False, indent=1))
        if (attempt == attempts and bonus and measured and failing
                and all("画面の下に" in e or "画面に収まらない" in e for e in rep.errors)):
            bonus = False
            trial, notes = copy.deepcopy(data), []
            if not auto_shrink(trial, failing, notes.append, theme_name):
                for x in notes:
                    L(x)
                data, rep.errors = trial, []      # 縮小で収まった（AI は呼ばない）
                break
            attempts += 1                         # 縮小でも収まらない：はみ出したスライドだけ、もう1回
    if rep.errors and measured and data is not None and             all("画面の下に" in e or "画面に収まらない" in e for e in rep.errors):
        nums = {int(m.group(1)) for e in rep.errors for m in [re.match(r"スライド(\d+)・", e)] if m}
        if not auto_shrink(data, nums, L, theme_name):
            rep.errors = []
    if rep.errors:
        out = Path(out_dir) if out_dir else out_dir_for(script_path)
        out.mkdir(parents=True, exist_ok=True)
        (out / "slides_rejected.json").write_text(raw, encoding="utf-8")
        _write_log(out, logs + ["", "検証エラーで中止:"] + rep.errors)
        raise SlideError(f"{MAX_REGENERATE + 1}回作っても検証を通りませんでした。\n"
                         + "\n".join(rep.errors[:12]))
    for w in rep.warnings:
        L(f"    ⚠ {w}")

    data["version"] = SCHEMA_VERSION
    data["title"] = title
    data["source"] = str(script_path)
    for sl, p in zip(data["slides"], parsed):
        sl["sentences"] = p["sentences"]

    apply_style_aspects(data, theme_name, slide_layouts, own_shapes)
    # 4. 画像の生成 → 5. 確認（人）
    out = Path(out_dir) if out_dir else out_dir_for(script_path)
    retarget = set(targets or []) if base_data is not None else None
    targets = [sl for sl in data["slides"] if isinstance(sl.get("image"), dict)]
    if retarget is not None:     # 変えないスライドの画像はそのまま使う
        targets = [sl for sl in targets if sl["n"] in retarget or not sl["image"].get("file")
                   or not (out / sl["image"]["file"]).exists()]
    if use_images and targets:
        if data.get("cast"):
            L(f"    登場人物: {data['cast']}")
        palette = _palette(theme_name)
        for sl in targets:
            if sl["n"] in own_images:
                use_prepared_image(out, sl, own_images[sl["n"]])
                L(f"    画像 スライド{sl['n']}：用意した画像を使います")
                continue
            if sl["n"] in video_slides:
                sl["image"]["forVideo"] = True       # 動画のファーストフレーム（確認画面に表示する）
            make_image(out, data, sl, image_conn, taste, palette, L)
        if review and any(sl["n"] not in own_images for sl in targets):
            review(out, data, lambda sl: make_image(out, data, sl, image_conn, taste, palette, L,
                                                    use_cache=False))
        n_img = sum(1 for sl in targets if sl["image"].get("mode") == "image")
        L(f"    画像 {n_img}枚／アイコン {len(targets) - n_img}枚")
        vids = [sl for sl in targets if sl["n"] in video_slides and sl["image"].get("mode") == "image"]
        if vids:
            style = images.TASTES.get(taste, {}).get("style", "")
            for sl in vids:
                make_video(out, sl, style, L, data=data)
            if review and any(isinstance(sl.get("video"), dict) for sl in vids):   # 1本もできなければ確認しない
                review(out, data, lambda sl: make_video(out, sl, style, L, use_cache=False, data=data), "video")
    if base_data is not None and use_images:
        # 画像はそのままで動画にするスライド（動画がまだ無いもの）
        style0 = images.TASTES.get(taste, {}).get("style", "")
        more = [sl for sl in data["slides"] if sl["n"] in video_slides and isinstance(sl.get("image"), dict)
                and sl["image"].get("mode") == "image"
                and not (isinstance(sl.get("video"), dict) and (out / sl["video"].get("file", "-")).exists())]
        for sl in more:
            sl["image"]["forVideo"] = True
            make_video(out, sl, style0, L, data=data)
        if review and any(isinstance(sl.get("video"), dict) for sl in more):
            review(out, data, lambda sl: make_video(out, sl, style0, L, use_cache=False, data=data), "video")
    out = _write_outputs(out, data, parsed, theme_name, logs, L)
    if any(isinstance(sl.get("video"), dict) for sl in data["slides"]):
        save_video_rects(out, data, L)
    return out


def narration_of(sl):
    """そのスライドで流れる台本（ナレーション）の文章。"""
    sents = sl.get("sentences") or []
    return "".join(x if isinstance(x, str) else str(x.get("text", "")) for x in sents).strip()


def motion_from_script(sl, data, log=print):
    """動きの指示が無いとき、台本から8秒の動きを書かせる（前後のスライドの台本も参考に）。失敗したら空。"""
    slides = data.get("slides") or []
    i = next((k for k, x in enumerate(slides) if x is sl), -1)
    around = lambda k: narration_of(slides[k]) if 0 <= k < len(slides) else ""
    user = (f"登場人物：{data.get('cast') or '（指定なし）'}\n"
            f"1コマ目の画像の場面：{(sl.get('image') or {}).get('scene', '')}\n"
            f"前のスライドの台本：{around(i - 1) or '（なし）'}\n"
            f"このスライドの台本：{narration_of(sl)}\n"
            f"次のスライドの台本：{around(i + 1) or '（なし）'}")
    system = ("研修動画のスライドを8秒の動画にする。このスライドの台本で語られている内容を、そのまま映像にする動きを"
              "日本語1〜2文で書く。台本の動作・手順・姿勢があれば、その順番・向き・回数どおりに具体的に書き、台本に無い"
              "動作は足さない。動作の無い説明なら、語られている状況・気持ちが伝わる小さな動きにする。人物と場所は1コマ目の"
              "画像のまま。大きな動き・場面の切り替え・カメラの大きな移動は書かない。動きの説明だけを返す。")
    try:
        conn = llm.Connection(llm.current_connection_name("text"))
        return llm.chat(conn, system, user, log=log).strip().strip("「」")[:400]
    except Exception as e:
        log(f"    ⚠ スライド{sl['n']}：台本から動きを書けませんでした（{e}）")
        return ""


def make_video(out, sl, style, log, use_cache=True, data=None):
    """画像を1コマ目にして8秒の動画を作り、slides.json 用の情報（video）を書き込む。失敗したら画像のまま。
    動きは台本（そのスライドのナレーション）に合わせる：指示が無ければ台本から書かせ、Veo にも台本を渡す。"""
    img = sl["image"]
    if not img.get("motion") and data is not None and narration_of(sl):
        img["motion"] = motion_from_script(sl, data, log)
        if img["motion"]:
            log(f"    スライド{sl['n']}の動き（台本から）：{img['motion']}")
    prompt = videos.build_prompt(img.get("scene", ""), img.get("motion") or "", style, narration_of(sl))
    dst = out / "videos" / f"slide{sl['n']:02d}.mp4"
    try:
        _, cached = videos.generate(out / img["file"], prompt, img.get("aspect", "wide"), dst, log=log,
                                    use_cache=use_cache)
        m, r = videos.settings()
        sl["video"] = {"file": f"videos/{dst.name}", "prompt": prompt, "model": m, "resolution": r,
                       "seconds": videos.SECONDS, "motion": img.get("motion")}
        log(f"    動画 スライド{sl['n']}{'… キャッシュを再利用' if cached else ''}")
    except videos.VideoError as e:
        sl.pop("video", None)
        log(f"    ⚠ スライド{sl['n']}・動画：作れなかったため画像のままにした（{e}）")


def add_videos(slides_json, nums, log=print, review=None, motions=None, rewrite=False):
    """できたスライドの画像を1コマ目に、指定したスライドの動画を作って足す（台本・画像は作り直さない）。
    motions：{スライド番号: 動きの説明}（無ければ slides.json の image.motion、それも無ければ場面だけで動かす）。"""
    slides_json = Path(slides_json)
    out = slides_json.parent
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    taste = next((sl["image"].get("taste") for sl in data["slides"] if isinstance(sl.get("image"), dict)
                  and sl["image"].get("taste")), None)
    style = images.TASTES.get(taste, {}).get("style", "") if taste else ""
    vm, vr = videos.settings()
    targets = []
    for sl in data["slides"]:
        img = sl.get("image") if isinstance(sl.get("image"), dict) else None
        if sl["n"] not in nums:
            continue
        if sl.get("type") != "content" or not img or img.get("mode") == "icon" or not (out / img.get("file", "-")).exists():
            log(f"    ⚠ スライド{sl['n']}：画像のある本文スライドではないため、動画にできません")
            continue
        if motions and motions.get(sl["n"]):
            img["motion"] = motions[sl["n"]]
        elif rewrite:                     # 動きの欄が空：前の動きは使わず、台本から書き直す
            img["motion"] = None
        targets.append(sl)
    if not targets:
        raise SlideError("動画にできるスライドがありません（画像のある本文スライドを選んでください）。")
    log(f"[08] 動画を足す：スライド{'・'.join(str(sl['n']) for sl in targets)}"
        f"（{videos.MODELS[vm]['label']} {vr}・約${videos.cost(vm, vr, len(targets)):.2f}）")
    for sl in targets:
        redo = isinstance(sl.get("video"), dict)      # 作り直し：同じ指示でも前の動画（キャッシュ）は使わない
        make_video(out, sl, style, log, use_cache=not redo, data=data)
    if review and any(isinstance(sl.get("video"), dict) for sl in targets):
        review(out, data, lambda sl: make_video(out, sl, style, log, use_cache=False, data=data), "video")
    write_json_atomic(slides_json, data)
    made = [sl["n"] for sl in targets if isinstance(sl.get("video"), dict)]
    log(f"    動画 {len(made)}本：{'・'.join(map(str, made)) or 'なし'}")
    return rebuild_html(slides_json, log=log)       # 動画の枠に印を付け直し、枠の位置を測る


def save_video_rects(out, data, log):
    """動画をはめ込む枠の位置を、実際に表示して測り slides.json に書く（仕上げで使う）。"""
    import check_layout
    try:
        rects = check_layout.video_rects(out / "training_animated.html")
    except Exception as e:
        log(f"    ⚠ 動画の枠の位置を測れませんでした（{e}）。仕上げの前に、3 スライド作成の「作り直す ▾」から「HTML だけ作り直す」をしてください")
        return
    raw = json.loads((out / "slides.json").read_text(encoding="utf-8"))   # 枠の位置だけを書き足す
    for sl in raw["slides"]:
        if isinstance(sl.get("video"), dict) and sl["n"] in rects:
            sl["video"]["rect"] = rects[sl["n"]]
    write_json_atomic(out / "slides.json", raw)
    log(f"    動画の枠：{', '.join(f'スライド{n} {r[2]}x{r[3]}' for n, r in sorted(rects.items()))}")


def _write_outputs(out, data, parsed, theme_name, logs, L):
    out.mkdir(parents=True, exist_ok=True)
    data["theme"] = theme_name          # 作り直し（rebuild_html）で同じテーマを使うため
    html = render.render_html(data, theme_name, load_icons(), base_dir=out)
    (out / "training_animated.html").write_text(html, encoding="utf-8")
    write_json_atomic(out / "slides.json", data)
    (out / "data-line対応表.md").write_text(line_table(data, parsed), encoding="utf-8")
    L(f"    テーマ: {theme_name}")
    L(f"✅ スライド: {out / 'training_animated.html'}")
    _write_log(out, logs)
    return out


def _write_log(out, lines):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(out / "log.txt", "a", encoding="utf-8") as f:
        f.write(f"==== {stamp} ====\n" + "\n".join(lines) + "\n\n")


def rebuild_html(slides_json, theme=None, log=print, telop=None, layout=None, credit=None, screen=None, still=None):
    """slides.json を手で直したあと、AIを呼ばずにHTMLだけ作り直す（仕様書 7.1）。
    画像は images フォルダの既存ファイルをそのまま使う（作り直さない）。"""
    slides_json = Path(slides_json)
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    # テーマ：指定があればそれに、なければ slides.json の記録（無ければ設定）に従う
    theme = theme or data.get("theme") or llm.load_settings().get("theme") or render.DEFAULT_THEME
    # slides.json の記録（テーマ・テロップの空き・クレジット・画像の置き方）は、HTML ができてから1回だけ書く。
    # 先に書くと、作り直しに失敗したとき「記録は新しい・HTML は古い」になり、スライドが変わったと誤って知らせる
    meta = {}                      # {キー: 値}（値が None なら消す）
    if data.get("theme") != theme:
        meta["theme"] = theme
    if int(data.get("version", 1)) < SCHEMA_VERSION:
        raise SlideError("古い形式（version 1）の slides.json です。完成台本からスライドを作り直してください。")
    parsed = []
    for sl in data["slides"]:
        p = {"n": sl["n"], "sentences": sl.get("sentences", []),
             "fixed": sl["type"] if sl["type"] in FIXED_TYPES else None}
        if sl["type"] == "title":
            p.update(title=sl.get("title", ""), subtitle=sl.get("subtitle") or "")
        elif sl["type"] == "chapter":
            p.update(chapterNo=sl.get("chapterNo", 1), chapterTitle=sl.get("title", ""))
        elif sl["type"] == "dialogue":
            p.update(speakers=sl.get("speakers", []))
        parsed.append(p)
    rep = Report()
    n_img = sum(1 for sl in data["slides"] if isinstance(sl.get("image"), dict))
    # 画面の形：指定があれば記録を変える（B は下を空ける・A は空けない）
    if screen in ("band", "overlay"):
        if data.get("screen") != screen:
            meta["screen"] = screen
        data["screen"] = screen
        telop = screen == "overlay"
    # スライドの中の動き：指定があれば記録を変える（None なら今のまま）
    if still is not None and bool(data.get("still")) != bool(still):
        meta["still"] = True if still else None
    if still is not None:
        if still:
            data["still"] = True
        else:
            data.pop("still", None)
    # テロップ用の空き：指定があればそれに、なければ slides.json の記録（無ければ設定）に従う
    if telop is None:
        telop = bool(data.get("telopSafe", telop_setting()))
    if bool(data.get("telopSafe")) != telop or "telopSafe" not in data:
        meta["telopSafe"] = telop
    data["telopSafe"] = telop
    # 表紙のクレジット：指定があれば記録を変える（"" なら消す。None なら今のまま）
    if credit is not None and (data.get("credit") or "") != credit:
        meta["credit"] = credit or None
    if credit is not None:
        if credit:
            data["credit"] = credit
        else:
            data.pop("credit", None)
    # 画像の置き方：指定があれば記録を変える（"theme" はテーマに合わせる＝記録を消す）。画像はそのまま使う
    if layout is not None:
        want = layout if layout in render.IMAGE_LAYOUTS else None
        if data.get("imageLayout") != want:
            meta["imageLayout"] = want
        if want:
            data["imageLayout"] = want
        else:
            data.pop("imageLayout", None)
    measured = browser_available()
    data = normalize(data, parsed, load_icons(), rep, image_enabled=True, max_images=n_img,
                     estimate_errors=False)
    logs = [f"[08] slides.json から HTML を作り直し: {slides_json}"]
    log(logs[0])
    if rep.errors:
        raise SlideError("slides.json に誤りがあります。直してから作り直してください。\n"
                         + "\n".join(rep.errors[:12]))
    if measured:
        measure_layout(data, rep, as_error=False,
                       theme=theme)   # 手で直した内容のはみ出し（警告だけ）
    for w in rep.warnings:
        logs.append(f"    ⚠ {w}")
        log(f"    ⚠ {w}")
    for sl, p in zip(data["slides"], parsed):
        sl["sentences"] = p["sentences"]
    out = slides_json.parent
    theme_name = theme
    data["theme"] = theme
    (out / "training_animated.html").write_text(
        render.render_html(data, theme_name, load_icons(), base_dir=out), encoding="utf-8")
    (out / "data-line対応表.md").write_text(line_table(data, parsed), encoding="utf-8")
    if meta:                       # HTML ができたので、記録を合わせる（別名に書いてから置き換える）
        raw_json = json.loads(slides_json.read_text(encoding="utf-8"))
        for k, v in meta.items():
            if v is None:
                raw_json.pop(k, None)
            else:
                raw_json[k] = v
        tmp = slides_json.with_name("." + slides_json.name + ".tmp")
        tmp.write_text(json.dumps(raw_json, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, slides_json)
    log(f"✅ スライド: {out / 'training_animated.html'}")
    if any(isinstance(sl.get("video"), dict) for sl in data["slides"]):
        raw = json.loads(slides_json.read_text(encoding="utf-8"))
        for sl, r in zip(data["slides"], raw["slides"]):     # 動画の情報は元の slides.json のものを使う
            if isinstance(r.get("video"), dict):
                sl["video"] = r["video"]
        save_video_rects(out, data, log)
    _write_log(out, logs)
    return out


PREVIEW_HTML = ".画像差し替えのプレビュー.html"     # 画像の差し替えの画面で見せる下書き（閉じたら消す）


def preview_html(slides_json):
    """今の slides.json のままの HTML を、下書きのファイルに作る（slides.json・本番の HTML は変えない。AI なし）。
    戻り値：(下書きのパス, スライド番号の並び)"""
    slides_json = Path(slides_json)
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    theme = data.get("theme") or llm.load_settings().get("theme") or render.DEFAULT_THEME
    parsed = []
    for sl in data["slides"]:
        p = {"n": sl["n"], "sentences": sl.get("sentences", []), "fixed": sl["type"] if sl["type"] in FIXED_TYPES else None}
        if sl["type"] == "title":
            p.update(title=sl.get("title", ""), subtitle=sl.get("subtitle") or "")
        elif sl["type"] == "chapter":
            p.update(chapterNo=sl.get("chapterNo", 1), chapterTitle=sl.get("title", ""))
        elif sl["type"] == "dialogue":
            p.update(speakers=sl.get("speakers", []))
        parsed.append(p)
    data["telopSafe"] = bool(data.get("telopSafe", telop_setting()))
    rep = Report()
    data = normalize(data, parsed, load_icons(), rep, image_enabled=True,
                     max_images=sum(1 for sl in data["slides"] if isinstance(sl.get("image"), dict)), estimate_errors=False)
    if rep.errors:
        raise SlideError("プレビューを作れませんでした：\n" + "\n".join(rep.errors[:6]))
    for sl, p in zip(data["slides"], parsed):
        sl["sentences"] = p["sentences"]
    data["theme"] = theme
    out = slides_json.parent / PREVIEW_HTML
    out.write_text(render.render_html(data, theme, load_icons(), base_dir=slides_json.parent), encoding="utf-8")
    return out, [sl["n"] for sl in data["slides"]]


# ---- 画像の差し替え（自分で用意した画像・別の AI で作った画像を入れる。AI は呼ばない） ----

OWN_IMAGE_MAX = 2048          # 長い辺をこの大きさまでに縮める（スライドの HTML に埋め込むので重くしない）
PREPARED_DIR = "用意した画像"   # スライドを作る前に、スライドごとに選んでおく自分の画像（動画フォルダ\用意した画像\台本の名前\）


def _save_jpeg(src, dst):
    """自分の画像（png・jpg・webp）を、スライド用の JPEG にする（透明は白に・向きを直す・大きすぎれば縮める）。(幅, 高さ)"""
    from PIL import Image, ImageOps
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail((OWN_IMAGE_MAX, OWN_IMAGE_MAX))
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            im.save(dst, "JPEG", quality=90)
            return im.size
    except (OSError, ValueError) as e:
        raise SlideError(f"画像を読めませんでした（png・jpg の画像を選んでください）：{e}")


def prepared_dir(script_path):
    return Path(script_path).parent / PREPARED_DIR / Path(script_path).stem


def prepared_images(script_path):
    """スライドを作る前に選んでおいた自分の画像：{スライド番号: パス}"""
    d = prepared_dir(script_path)
    out = {}
    for f in d.glob("slide*.jpg") if d.is_dir() else []:
        m = re.fullmatch(r"slide(\d+)\.jpg", f.name)
        if m:
            out[int(m.group(1))] = f
    return out


def set_prepared_image(script_path, n, src=None):
    """スライド n に使う自分の画像を決める（src が無ければ取り消す）。送ってきた一時のファイルは消す。"""
    n = int(n)
    dst = prepared_dir(script_path) / f"slide{n:02d}.jpg"
    if not src:
        dst.unlink(missing_ok=True)
        return None
    if not Path(src).is_file():
        raise SlideError("画像のファイルが見つかりません。")
    try:
        _save_jpeg(src, dst)
    finally:
        if Path(src).parent == dst.parent and Path(src).name.startswith("_upload_"):
            Path(src).unlink(missing_ok=True)
    return dst


def use_prepared_image(out, sl, src):
    """スライドを作るとき：AI に頼まず、用意した画像をこのスライドの画像にする（あとで AI の画像にも替えられる）。"""
    img = sl["image"]
    dst = Path(out) / "images" / f"slide{int(sl['n']):02d}_own_{time.strftime('%m%d%H%M%S')}.jpg"
    w, h = _save_jpeg(src, dst)
    img.update({"file": f"images/{dst.name}", "mode": "image", "source": "own", "ratio": round(w / max(h, 1), 3)})
    for k in ("aiFile", "forVideo"):
        img.pop(k, None)


def _slide_heading(sl):
    t = sl.get("title") or ""
    return t if sl.get("type") != "title" else f"タイトル：{t}"


def image_slots(slides_json):
    """画像を置けるスライド（タイトル・本文）と、今の画像。"""
    slides_json = Path(slides_json)
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    out = []
    for sl in data["slides"]:
        if not TYPES.get(sl.get("type"), {}).get("image"):
            continue
        img = sl.get("image") if isinstance(sl.get("image"), dict) else None
        f = slides_json.parent / img["file"] if img and img.get("file") else None
        ai = slides_json.parent / img["aiFile"] if img and img.get("aiFile") else None
        blocks = len(sl.get("blocks") or [])
        can_add = sl.get("type") == "title" or blocks <= B.MAX_BLOCKS_WITH_IMAGE
        out.append({"n": sl["n"], "type": sl["type"], "heading": _slide_heading(sl),
                    "file": str(f) if f and f.exists() else None, "mode": (img or {}).get("mode") if img else None,
                    "aspect": (img or {}).get("aspect"), "own": bool(img and img.get("source") == "own"),
                    "aiFile": str(ai) if ai and ai.exists() else None,
                    "hasVideo": isinstance(sl.get("video"), dict),
                    "layout": (img or {}).get("layout") or "",
                    "scene": (img or {}).get("scene") or "",
                    "canAdd": bool(img) or can_add,
                    "why": "" if (img or can_add) else f"部品が{blocks}つあり、画像を入れると収まらないため（{B.MAX_BLOCKS_WITH_IMAGE}つまで）"})
    return out


def _aspect_of(w, h):
    r = w / max(h, 1)
    return "wide" if r >= 1.2 else "tall" if r <= 0.85 else "square"


def regen_image(slides_json, n, scene=None, log=print):
    """スライド n の画像だけを AI で作り直す（構成・文章はそのまま。場面の説明を書き換えてもよい）。
    自分で入れた画像のスライドは、AI の画像に替わる。戻り値：そのスライドの今の状態（image_slots の1行）"""
    slides_json = Path(slides_json)
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    sl = next((s for s in data["slides"] if str(s["n"]) == str(n)), None)
    img = sl.get("image") if sl and isinstance(sl.get("image"), dict) else None
    if img is None:
        raise SlideError(f"スライド{n}には画像がありません（画像を入れてから作り直してください）。")
    if scene is not None and scene.strip():
        img["scene"] = scene.strip()
    if not (img.get("scene") or "").strip():
        raise SlideError("場面の説明を書いてください（どんな絵にするか。例：ケーキ店の厨房で、店員が予定表を見ている）。")
    theme = data.get("theme") or llm.load_settings().get("theme") or render.DEFAULT_THEME
    taste = img.get("taste") or image_settings(theme)[0]
    if taste not in images.TASTES:
        taste = image_settings(theme, "theme")[0]
    if taste not in images.TASTES:
        taste = "illustration"
    import costs
    costs.set_project_if_empty(slides_json.parent)
    conn = llm.Connection(llm.current_connection_name("image"), role="image")
    out = slides_json.parent
    old_own = out / img["file"] if img.get("source") == "own" and img.get("file") else None
    if old_own:
        undo_own_fit(img)                  # AI の画像は、もとの置き方の形で作る
    deck = render.image_layout(data, render.load_theme(theme))
    if sl.get("type") == "content" and render.slide_layout(sl, deck) == "picture":
        img["aspect"] = "wide"             # 絵だけの場面：画面いっぱいの横長で作る（前の画像が縦長でも）
    log(f"[画像] スライド{n}の画像を作り直します（{images.TASTES[taste]['label']}）：{img['scene']}")
    make_image(out, data, sl, conn, taste, _palette(theme), log, use_cache=False)
    if img.get("mode") != "image":
        raise SlideError("画像を作れませんでした。少し待ってから、もう一度押してください。")
    img.pop("source", None)
    img.pop("aiFile", None)
    sl.pop("video", None)
    write_json_atomic(slides_json, data)               # 先に記録を書いてから、使わなくなった自分の画像を消す
    if old_own and old_own.exists() and old_own != out / img["file"]:
        old_own.unlink()
    return next(s for s in image_slots(slides_json) if str(s["n"]) == str(n))


def set_slide_image(slides_json, n, action, src=None):
    """スライド n の画像を変える。action：
    own   … src の画像（png/jpg）を入れる（JPEG にして images に保存。前の AI の画像は aiFile に覚えておく）
    ai    … AI で作った画像に戻す／icon … アイコンにする／image … アイコンから画像に戻す
    remove … 画像を外す（自分で入れた画像だけのスライド）。戻り値：そのスライドの今の状態（image_slots の1行）"""
    from PIL import Image, ImageOps
    slides_json = Path(slides_json)
    data = json.loads(slides_json.read_text(encoding="utf-8"))
    sl = next((s for s in data["slides"] if str(s["n"]) == str(n)), None)
    if sl is None or not TYPES.get(sl.get("type"), {}).get("image"):
        raise SlideError(f"スライド{n}には画像を置けません。")
    img = sl.get("image") if isinstance(sl.get("image"), dict) else None
    out = slides_json.parent
    trash = []                                     # 使わなくなった画像（記録を書き終えてから消す）
    if action == "own":
        if not src or not Path(src).is_file():
            raise SlideError("画像のファイルが見つかりません。")
        if img is None:
            blocks = len(sl.get("blocks") or [])
            if sl.get("type") == "content" and blocks > B.MAX_BLOCKS_WITH_IMAGE:
                raise SlideError(f"スライド{n}は部品が{blocks}つあり、画像を入れると収まりません（{B.MAX_BLOCKS_WITH_IMAGE}つまで）。")
        dst = out / "images" / f"slide{int(n):02d}_own_{time.strftime('%m%d%H%M%S')}.jpg"
        w, h = _save_jpeg(src, dst)
        if img is None:
            img = sl["image"] = {"scene": "", "aspect": "wide" if sl.get("type") == "title" else _aspect_of(w, h),
                                 "icon": None, "line": None, "motion": None}
        elif img.get("source") != "own" and img.get("file"):
            img["aiFile"] = img["file"]                    # AI の画像に戻せるように
        old = out / img["file"] if img.get("source") == "own" and img.get("file") else None
        img.update({"file": f"images/{dst.name}", "mode": "image", "source": "own", "ratio": round(w / max(h, 1), 3)})
        if sl.get("type") in ("title", "content"):      # 敷く枠と形が違えば、文字の横に画像の形の枠で置く
            deck = render.image_layout(data, render.load_theme(data.get("theme") or render.DEFAULT_THEME))
            lay = render.slide_layout(sl, deck)
            if lay in ("bleed", "full") or (lay == "picture" and sl.get("type") == "title"):
                fit_own_shape(sl, lay, _aspect_of(w, h))
        if old and old != dst:
            trash.append(old)
        sl.pop("video", None)                              # 動画のスライド：最初の画像が変わるので、動画は外す
        if Path(src).parent == out / "images" and Path(src).name.startswith("_upload_"):
            Path(src).unlink(missing_ok=True)              # 画面から送ってきた一時のファイル
    elif img is None:
        raise SlideError(f"スライド{n}には画像がありません。")
    elif action == "ai":
        if not img.get("aiFile") or not (out / img["aiFile"]).exists():
            raise SlideError("AI で作った画像が残っていません。")
        old = out / img["file"] if img.get("source") == "own" and img.get("file") else None
        if old and old == out / img["aiFile"]:      # 今の画像が AI の画像と同じファイル：消すと画像が無くなる
            old = None
        img.update({"file": img.pop("aiFile"), "mode": "image"})
        img.pop("source", None)
        undo_own_fit(img)
        if old:
            trash.append(old)
    elif action == "icon":
        img["mode"] = "icon"
        sl.pop("video", None)
    elif action.startswith("layout:"):              # このスライドだけ画像の置き方を変える（空なら全体の設定に合わせる）
        v = action[7:]
        if v in render.IMAGE_LAYOUTS:
            img["layout"] = v
        else:
            img.pop("layout", None)
    elif action == "image":
        if not img.get("file") or not (out / img["file"]).exists():
            raise SlideError("戻せる画像がありません（画像を選んでください）。")
        img["mode"] = "image"
    elif action == "remove":
        if img.get("source") != "own" or img.get("aiFile") or (img.get("scene") or "").strip():
            raise SlideError("AI で作った画像は外せません（アイコンにするか、ほかの画像を選んでください）。")
        f = out / img["file"] if img.get("file") else None
        sl["image"] = None
        if f:
            trash.append(f)
    else:
        raise SlideError(f"わからない操作です：{action}")
    write_json_atomic(slides_json, data)               # 先に記録を書いてから、使わなくなった画像を消す
    for f in trash:
        if f.exists():
            f.unlink()
    return next(x for x in image_slots(slides_json) if str(x["n"]) == str(n))


def source_script(slides_json, data=None):
    """スライドの元の完成台本。記録は作ったときの場所なので、動画フォルダの名前を変えた・動かした・写したときは、
    同じ動画フォルダ（スライドのフォルダの1つ上）にある同じ名前の台本を使う。"""
    sj = Path(slides_json)
    if data is None:
        data = json.loads(sj.read_text(encoding="utf-8"))
    src = data.get("source")
    if not src:
        return None
    local = sj.parent.parent / Path(src).name
    if local.exists():
        return str(local)
    return src if Path(src).exists() else None


def script_changes(slides_json):
    """スライドを作ったあとに台本が変わったか。{changed: [番号], content: [本文で変わった番号], structural: 枚数・種類が変わった}
    本文は記録してある文（sentences）、タイトル・章扉・対話は台本から作った欄と、今の台本を比べる。"""
    data = json.loads(Path(slides_json).read_text(encoding="utf-8"))
    src = source_script(slides_json, data)
    if not src:
        return {"changed": [], "content": [], "structural": False, "noSource": True}
    from pipeline import read_input
    parsed = {p["n"]: p for p in parse_script(read_input(src))}
    slides = {sl["n"]: sl for sl in data.get("slides", [])}
    kind = lambda p: p["fixed"] or "content"
    if list(parsed) != list(slides) or any(kind(parsed[n]) != slides[n].get("type") for n in parsed):
        return {"changed": sorted(set(parsed) ^ set(slides)), "content": [], "structural": True}
    if data.get("pictures"):      # 用意した絵のスライド：文字は絵の中なので、台本の文が変わっても作り直さなくてよい
        return {"changed": [], "content": [], "structural": False}
    changed, content = [], []
    for n, p in parsed.items():
        sl = slides[n]
        k = kind(p)
        if k == "content":
            diff = list(sl.get("sentences") or []) != list(p["sentences"])
        elif k == "title":
            diff = (sl.get("title") or "", sl.get("subtitle") or "") != (p.get("title") or "", p.get("subtitle") or "")
        elif k == "chapter":
            diff = (sl.get("title") or "") != (p.get("chapterTitle") or "") or sl.get("chapterNo") != p.get("chapterNo")
        else:
            diff = list(sl.get("speakers") or []) != list(p.get("speakers") or [])   # 対話は話者の顔ぶれだけ表示する
        if diff:
            changed.append(n)
            if k == "content":
                content.append(n)
    return {"changed": changed, "content": content, "structural": False}


# ---- 用意した画像でスライドを作る（AI を使わない） -------------------------------------------
# 部門では「AI で作った絵をパワポで加工して png/jpg に書き出す」ので、その絵をそのままスライドにする。
# 画像のフォルダ（名前の番号順）か、絵だけのパワポ（スライドの順）を読む。台本の「スライドN」と1枚ずつ合わせる。
PICTURE_EXTS = (".png", ".jpg", ".jpeg")
PICTURE_WIDTH = 1920


def _natural_key(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def picture_sources(folder):
    """動画フォルダの中で、スライドの絵として使えそうなもの（画像の入ったフォルダ・パワポ）。
    [{path, kind: "folder"|"pptx", count, name}]（スライドの出力フォルダ・作業フォルダは除く）"""
    folder = Path(folder)
    out = []
    skip = ("_途中経過", OUT_SUFFIX, "動画素材", "完成", "納品", "video_export", "audio")
    cands = [folder] + [p for p in sorted(folder.iterdir(), key=lambda p: _natural_key(p.name))
                        if p.is_dir() and not p.name.startswith((".", "~")) and not p.name.endswith(skip)
                        and p.name not in skip]
    for d in cands:
        n = sum(1 for f in d.iterdir() if f.is_file() and f.suffix.lower() in PICTURE_EXTS)
        if n >= 2:
            out.append({"path": str(d), "kind": "folder", "count": n,
                        "name": ("（このフォルダ）" if d == folder else d.name)})
        for f in sorted(d.glob("*.pptx"), key=lambda p: _natural_key(p.name)):
            if f.name.startswith("~$"):
                continue
            try:
                out.append({"path": str(f), "kind": "pptx", "count": len(_pptx_pictures(f, list_only=True)),
                            "name": (f.name if d == folder else f"{d.name}\{f.name}")})
            except Exception:
                pass
    return out


def _pptx_pictures(pptx, list_only=False):
    """絵だけのパワポから、スライドごとの絵（いちばん広くて、いちばん上に重なっている絵）を順に返す。
    [(スライドの番号, メディアの名前, bytes or None)]。絵の無いスライドは メディアの名前 が None。"""
    import zipfile
    with zipfile.ZipFile(pptx) as z:
        pres = z.read("ppt/presentation.xml").decode("utf-8")
        prels = z.read("ppt/_rels/presentation.xml.rels").decode("utf-8")
        target = dict(re.findall(r'Id="([^"]+)"[^>]*?Target="([^"]+)"', prels))
        target.update({a: b for b, a in re.findall(r'Target="([^"]+)"[^>]*?Id="([^"]+)"', prels)})
        order = [target[r] for r in re.findall(r'<p:sldId [^>]*?r:id="([^"]+)"', pres)]
        out = []
        for i, t in enumerate(order, 1):
            name = "ppt/" + t.lstrip("/").replace("ppt/", "", 1) if not t.startswith("ppt/") else t
            xml = z.read(name).decode("utf-8")
            rels_name = name.replace("slides/", "slides/_rels/") + ".rels"
            rels = z.read(rels_name).decode("utf-8") if rels_name in z.namelist() else ""
            rmap = {}
            for rel in re.findall(r"<Relationship [^>]*/>", rels):
                rid = re.search(r'Id="([^"]+)"', rel)
                tg = re.search(r'Target="([^"]+)"', rel)
                if rid and tg:
                    rmap[rid.group(1)] = tg.group(1)
            best, area = None, -1
            for pic in re.findall(r"<p:pic>.*?</p:pic>", xml, re.S):
                emb = re.search(r'r:embed="([^"]+)"', pic)
                ext = re.search(r'<a:ext cx="(\d+)" cy="(\d+)"', pic)
                if not emb or emb.group(1) not in rmap:
                    continue
                a = int(ext.group(1)) * int(ext.group(2)) if ext else 0
                if a >= area:                    # 同じ広さなら後のもの（上に重なっている絵）
                    best, area = rmap[emb.group(1)], a
            if best is None:
                out.append((i, None, None))
                continue
            media = "ppt/" + best.replace("../", "")
            out.append((i, media, None if list_only else z.read(media)))
        return out


def _picture_files(src):
    """[(元の名前, bytes)] を順に返す。src は画像のフォルダかパワポ。"""
    src = Path(src)
    if src.is_dir():
        files = sorted((f for f in src.iterdir() if f.is_file() and f.suffix.lower() in PICTURE_EXTS),
                       key=lambda f: _natural_key(f.name))
        return [(f.name, f.read_bytes()) for f in files]
    if src.suffix.lower() == ".pptx":
        pics = _pptx_pictures(src)
        missing = [i for i, m, _ in pics if m is None]
        if missing:
            raise SlideError("パワポの次のスライドに、絵が入っていません：" + "・".join(map(str, missing))
                             + "\n絵だけのパワポ（1枚に1つの絵）を使ってください。")
        return [(f"スライド{i}（{Path(m).name}）", b) for i, m, b in pics]
    raise SlideError(f"画像のフォルダかパワポ（.pptx）を選んでください：{src}")


def from_pictures(script_path, src, log=print, out_dir=None, theme=None, screen=None, credit=None):
    """用意した絵（画像のフォルダ／絵だけのパワポ）と完成台本から、スライド一式を作る（AI は使わない・費用なし）。
    絵の枚数と台本の「スライドN」の数が同じでないと止める。出力フォルダを返す。"""
    from pipeline import read_input
    import images
    script_path = Path(script_path)
    logs = []

    def L(msg):
        logs.append(msg)
        log(msg)

    parsed = parse_script(read_input(script_path))
    pics = _picture_files(src)
    L(f"[用意した絵でスライドを作る] 台本 {len(parsed)}枚／絵 {len(pics)}枚（{Path(src).name}）")
    if len(pics) != len(parsed):
        raise SlideError(f"絵の枚数（{len(pics)}枚）と、台本のスライドの数（{len(parsed)}枚）が合いません。\n"
                         "台本の「スライドN」の数と、絵の数をそろえてください（絵は名前の番号順に使います）。")
    out = Path(out_dir) if out_dir else out_dir_for(script_path)
    (out / "images").mkdir(parents=True, exist_ok=True)
    theme_name = theme or llm.load_settings().get("theme") or render.DEFAULT_THEME
    slides = []
    for (name, raw), p in zip(pics, parsed):
        dst = out / "images" / f"picture_{p['n']:03d}.jpg"
        with tempfile.TemporaryDirectory() as d:
            tmp_src = Path(d) / ("src.png" if raw[:4] == b"\x89PNG" else "src.jpg")
            tmp_src.write_bytes(raw)
            images._convert(tmp_src, dst, PICTURE_WIDTH, "jpeg", 90)
        kind = p["fixed"] or "content"
        sl = {"n": p["n"], "type": kind, "picture": f"images/{dst.name}", "pictureFrom": name,
              "sentences": p["sentences"]}
        if kind == "title":
            sl.update(title=p.get("title") or "", subtitle=p.get("subtitle") or "")
        elif kind == "chapter":
            sl.update(title=p.get("chapterTitle") or "", chapterNo=p.get("chapterNo"))
        elif kind == "dialogue":
            sl["speakers"] = p.get("speakers") or []
        slides.append(sl)
        L(f"    スライド{p['n']} ← {name}")
    data = {"version": SCHEMA_VERSION, "title": _video_title(parsed, script_path.stem), "source": str(script_path),
            "pictures": True, "still": True, "slides": slides}
    if screen:
        data["screen"] = screen
        data["telopSafe"] = screen == "overlay"
    if credit:
        data["credit"] = credit
    _write_outputs(out, data, parsed, theme_name, logs, L)
    return out
