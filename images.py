#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
画像の生成（スライド生成機能 仕様書 3.2・6.5）
────────────────────────────────────────────
- 画像生成の指示は「テイストの画風＋登場人物(cast)＋場面(scene)＋共通の制約」をプログラムが組み立てる
- 同じ指示・モデル・比率の画像はキャッシュから再利用する
- 縮小・JPEG化は Windows 標準の PowerShell（System.Drawing）で行う（Pillow 不要）
"""

import base64
import hashlib
import re
import json
import os
import subprocess
import tempfile
from pathlib import Path

import llm

BASE = Path(__file__).resolve().parent
CACHE_DIR = BASE / "cache" / "images"
MAX_WIDTH = 1600          # 生成後に最大幅1600pxへ縮小（仕様書 3.2）
JPEG_QUALITY = 82
THUMB_WIDTH = 320         # 確認画面のサムネイル

# 画像のテイスト（仕様書 6.5）。tastes.json に保存し、GUI の「テイストを編集」で追加・編集できる。
# 画風の指示（style）は英語でも日本語でもよい。ファイルが無いときは下の既定を使う。
# usePalette：テーマの色に合わせた色調にするか（実写は自然な色を優先して合わせない）。省略時は合わせる。
TASTES_FILE = BASE / "tastes.json"
DEFAULT_TASTES = {
    "illustration": {
        "label": "イラスト風",
        "style": ("Soft, friendly flat illustration with gentle lines and pale, warm colors. "
                  "Simple shapes, clean background, calm and reassuring mood."),
    },
    "photo": {
        "label": "実写",
        "style": ("Photorealistic photograph, as if taken with a full-frame camera and a 35mm lens. "
                  "Real people with natural skin texture and natural expressions in a calm Japanese office. "
                  "Soft natural daylight, shallow depth of field, muted true-to-life colors, candid documentary style. "
                  "Not an illustration, not a drawing, not 3D render, not anime."),
        "usePalette": False,
    },
    "flat": {
        "label": "フラット",
        "style": ("Minimal flat vector illustration, simple geometric shapes, very few colors, "
                  "diagram-like and uncluttered, no gradients, no texture."),
    },
}
NO_IMAGE = "none"
TASTES = {}   # reload_tastes() で tastes.json から読み込む（id → {label, style}）


def reload_tastes():
    """tastes.json を読み直して TASTES を更新する（壊れていれば既定に戻す）。"""
    data = None
    if TASTES_FILE.exists():
        try:
            data = json.loads(TASTES_FILE.read_text(encoding="utf-8"))
            data = {k: v for k, v in data.items()
                    if isinstance(v, dict) and v.get("label") and v.get("style") and k != NO_IMAGE}
        except (ValueError, OSError):
            data = None
    TASTES.clear()
    TASTES.update(data or DEFAULT_TASTES)
    return TASTES


def save_tastes(tastes):
    TASTES_FILE.write_text(json.dumps(tastes, ensure_ascii=False, indent=2), encoding="utf-8")
    reload_tastes()


reload_tastes()

COMMON_RULES = (
    "Setting: a Japanese workplace. "
    "People show clear, warm, natural facial expressions that fit the scene "
    "(friendly smiles, nodding, relieved, encouraging, or a slightly troubled look when the scene calls for it); "
    "never blank, stiff or expressionless faces. "
    "No text, letters, numbers, logos, signs or symbols anywhere in the image. "
    "Do not depict real people, celebrities or brands. "
    "Do not portray disability, age, gender or any attribute in a stereotypical way. "
    "{color_rule} "
    "Leave some quiet space around the subjects; no frames or borders."
)
PALETTE_RULE = "Calm, subdued color palette that harmonizes with: {palette}."
NATURAL_COLOR_RULE = "Natural, true-to-life colors; do not tint the image toward any theme color."

ASPECTS = {"wide": "16:9", "square": "1:1", "tall": "2:3"}


class ImageError(Exception):
    pass


def uses_palette(taste):
    return TASTES.get(taste, {}).get("usePalette", True) is not False


def cast_for_scene(cast, scene):
    """登場人物の一覧（「職員：…／同僚：…」）から、場面に名前が出てくる人だけを残す。
    全員を毎回渡すと、どの画像にも全員が描かれて似た写真ばかりになるため。"""
    if not cast:
        return []
    people = [x.strip() for x in re.split(r"[／/\n]", cast) if x.strip()]
    hit = []
    for x in people:
        name = re.split(r"[：:]", x, 1)[0].strip()
        if name and name in (scene or ""):
            hit.append(x)
    return hit


def build_prompt(taste, scene, cast, palette):
    """場面の説明（日本語可）を、テイストと共通の制約で包んだ画像生成の指示にする。
    テイストが usePalette=False（実写など）のときは、テーマの色に合わせず自然な色にする。
    登場人物は、場面に名前が出てくる人だけを渡す（出てこない人は描かせない）。"""
    parts = [TASTES[taste]["style"]]
    who = cast_for_scene(cast, scene)
    if who:
        parts.append(f"Characters in this scene (keep their appearance consistent): {'; '.join(who)}. "
                     "Draw only the people the scene mentions; do not add other characters.")
    parts.append(f"Scene: {scene}")
    # colorRule：テイストごとの色の指示（ポップなど、落ち着いた色調にしたくないとき）。{palette} にテーマの色が入る
    rule = TASTES[taste].get("colorRule")
    color = (rule.format(palette=palette) if rule else PALETTE_RULE.format(palette=palette)) if uses_palette(taste) else NATURAL_COLOR_RULE
    parts.append(COMMON_RULES.format(color_rule=color))
    return "\n".join(parts)


def cache_key(prompt, model, aspect):
    return hashlib.sha256(f"{model}\n{aspect}\n{prompt}".encode("utf-8")).hexdigest()[:24]


# ---- PowerShell（System.Drawing）で縮小・変換 -------------------------------------

_PS = r"""
Add-Type -AssemblyName System.Drawing
$src = [System.Drawing.Image]::FromFile($args[0])
$w = [int]$args[2]
if ($src.Width -le $w) { $w = $src.Width }
$h = [int][Math]::Round($src.Height * $w / $src.Width)
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
$g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g.DrawImage($src, 0, 0, $w, $h)
$fmt = $args[3]
if ($fmt -eq 'png') {
  $bmp.Save($args[1], [System.Drawing.Imaging.ImageFormat]::Png)
} else {
  $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
  $p = New-Object System.Drawing.Imaging.EncoderParameters 1
  $p.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), ([long]$args[4])
  $bmp.Save($args[1], $enc, $p)
}
$g.Dispose(); $bmp.Dispose(); $src.Dispose()
"""


def _convert(src, dst, width, fmt="jpeg", quality=JPEG_QUALITY):
    with tempfile.TemporaryDirectory() as d:
        ps1 = Path(d) / "conv.ps1"
        ps1.write_text(_PS, encoding="utf-8-sig")
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
             str(src), str(dst), str(width), fmt, str(quality)],
            capture_output=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not Path(dst).exists():
        raise ImageError("画像の変換に失敗しました: " + r.stderr.decode("cp932", "ignore")[:300])


def save_image(raw, dst):
    """生成された画像（PNG/JPEG）を、最大幅1600pxのJPEGにして dst に保存する。"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / ("src.png" if raw[:4] == b"\x89PNG" else "src.jpg")
        src.write_bytes(raw)
        tmp = dst.with_name("." + dst.stem + ".part" + dst.suffix)
        _convert(src, tmp, MAX_WIDTH, "jpeg")
        os.replace(tmp, dst)           # 変換しきってから置き換える（書きかけの画像をキャッシュに残さない）
    return dst


def make_thumb(src, dst, width=THUMB_WIDTH):
    """確認画面用のPNGサムネイル（tkinter は JPEG を表示できないため）。"""
    _convert(src, dst, width, "png")
    return dst


def data_uri(path):
    return "data:image/jpeg;base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii")


# ---- 生成（キャッシュ付き） -------------------------------------------------------

def generate(conn, prompt, aspect, dst, log=print, use_cache=True):
    """画像を1枚作って dst（.jpg）に保存する。同じ指示はキャッシュから再利用。
    戻り値：(パス, キャッシュを使ったか)"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    key = cache_key(prompt, conn.model, aspect)
    cached = CACHE_DIR / f"{key}.jpg"
    if use_cache and cached.exists():
        Path(dst).write_bytes(cached.read_bytes())
        return Path(dst), True
    try:
        raw = llm.generate_image(conn, prompt, aspect, log=log)
    except llm.LLMError as e:
        raise ImageError(str(e))
    save_image(raw, cached)
    (CACHE_DIR / f"{key}.json").write_text(
        json.dumps({"model": conn.model, "aspect": aspect, "prompt": prompt}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    Path(dst).write_bytes(cached.read_bytes())
    return Path(dst), False
