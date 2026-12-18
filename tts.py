#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音声づくり（MiniMax TTS）
────────────────────────
MiniMax TTS UI（minimax-tts-ui の worktree「video-timeline-export」版）と同じ形のファイルを作る。
TTS UI でもそのまま開ける（.mmxp も書く）。

  <動画フォルダ>/<名前>/
      <名前>.mmxp                         TTS UI のプロジェクト（設定・スライドごとの状態）
      audio/<名前>_NNN.mp3                スライドごとの音声（32kHz モノラル）
      audio/<名前>_NNN.narration-timing.json   文ごとの時刻（文を1つずつ作って長さを測る）
      audio/<名前>_NNN.timing.json        対話の行ごとの時刻（SkitScope が読む）
      video_export/timeline.json, <タイトル>_ナレーション.mp3/.wav, durations.json, narration.txt   動画用

API：POST https://api.minimax.io/v1/t2a_v2（Bearer キー）。音声は hex で返る。
文ごとのタイミングは、文を1つずつ別に作り、ffprobe で長さを測って足し合わせる（TTS UI と同じ）。
"""

import binascii
import datetime
import json
from speaker_role import split_speaker, roles_of
from fsutil import write_text_atomic
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from pathlib import Path

import costs
import llm
import pipeline as P

BASE = Path(__file__).resolve().parent
API_URL = "https://api.minimax.io/v1/t2a_v2"
DEFAULT_KEY_FILE = BASE / "minimax_key.txt"
PRICE_PER_M_CHARS = {"speech-2.8-hd": 100.0, "speech-2.8-turbo": 60.0, "speech-2.6-hd": 100.0,
                     "speech-2.6-turbo": 60.0, "speech-02-hd": 100.0, "speech-02-turbo": 60.0}

MODELS = [("speech-2.8-hd", "Speech 2.8 HD（最新・推奨）"), ("speech-2.8-turbo", "Speech 2.8 Turbo（最新・高速）")]
VOICES = [
    ("Japanese_InnocentBoy", "無邪気な少年"),
    ("moss_audio_24875c4a-7be4-11f0-9359-4e72c55db738", "思慮深い語り手（男性）"),
    ("Japanese_GentleButler", "優しい執事"),
    ("Japanese_refined_storyteller_vv1", "洗練された語り手"),
    ("Japanese_efficient_reporter_vv1", "有能な男性記者"),
    ("Japanese_SportyStudent", "スポーツ好きな男"),
    ("moss_audio_10297aea-7c27-11f0-8de5-96e35d26fb85", "気さくな男"),
    ("Japanese_GenerousIzakayaOwner", "気前の良い居酒屋のオーナー"),
    ("Japanese_enegertic_host_vv1", "女性司会者"),
    ("Japanese_Whisper_Belle", "ウィスパーボイス（女性）"),
    ("moss_audio_c1a6a3ac-7be6-11f0-8e8e-36b92fbb4f95", "穏やかな女性"),
    ("Japanese_DependableWoman", "頼りになる女性"),
    ("Japanese_GracefulMaiden", "優雅な乙女"),
]
EMOTIONS = ["", "happy", "sad", "angry", "fearful", "disgusted", "surprised", "calm"]
EMOTION_JA = {"happy": "嬉しい", "sad": "悲しい", "angry": "怒り", "fearful": "恐怖", "disgusted": "嫌悪",
              "surprised": "驚き", "calm": "穏やか"}
SOUNDS = [("breath", "呼吸"), ("laughs", "笑い"), ("sighs", "ため息"), ("coughs", "咳"), ("clear-throat", "咳払い"),
          ("groans", "うめき"), ("pant", "息切れ"), ("inhale", "吸気"), ("exhale", "呼気"), ("chuckle", "くすくす笑い")]

# 既定の設定（KJ のこれまでの TTS UI のプロジェクトと同じ）
DEFAULT_SETTINGS = {
    "model": "speech-2.8-hd", "voiceMode": "preset", "voicePresetId": "Japanese_refined_storyteller_vv1",
    "voiceIdCustom": "", "speed": 0.9, "vol": 1.0, "pitch": 0.0, "format": "mp3", "emotion": "",
    "speakerMap": [
        {"speaker": "ナレーター", "voiceMode": "preset", "voiceId": "Japanese_refined_storyteller_vv1", "speed": 0.9,
         "vvVoice": 13, "vvSpeed": 1.1},
        {"speaker": "本人", "voiceMode": "preset", "voiceId": "Japanese_InnocentBoy", "speed": 1.0, "vvVoice": 12, "vvSpeed": 1.1},
        {"speaker": "支援者", "voiceMode": "preset", "voiceId": "Japanese_DependableWoman", "speed": 1.0, "vvVoice": 14, "vvSpeed": 1.1},
    ],
    # 音声エンジン："minimax"（有料・キー）か "voicevox"（無料・このパソコンの VOICEVOX）
    "engine": "minimax",
    "vvUrl": "http://127.0.0.1:50021", "vvVoice": 13, "vvSpeed": 1.1, "vvPitch": 0.0, "vvIntonation": 1.0, "vvVolume": 1.0,
    "dialogueGapSec": 0.4, "splitSentences": True, "splitGapSec": 0.7,
    "autoReadCheck": True,
    "videoLeadSec": 1.0, "videoTailSec": 2.0, "videoSilentSlideSec": 5.0, "videoFps": 30.0,
    # 「[読まない]」の章扉（忠実・拡張モードで足した章のスライド）も読み上げるか（全部の動画で共通）
    "readQuietSlides": False,
    # 「」『』の扱い（要望書）：True＝そのまま声に渡す／False＝かっこを外して読む（かっこの前後で間が空く・言い方が
    # 変わるのを防ぐ）。画面・テロップの文字はそのまま。全部の動画で共通
    "readQuotes": True,
}

QUOTE_RE = re.compile(r"[「」『』]")


def drop_quotes(t):
    """読み上げる音から、かぎかっこ（「」『』）だけを外す（中の言葉は読む）。"""
    return QUOTE_RE.sub("", t)

TITLE_PAUSE = "<#0.5#>"
TAG_RE = re.compile(r"\{/?emotion(?::[a-z]+)?\}|<#[\d.]+#>|\((?:breath|laughs|sighs|coughs|clear-throat|groans|pant|inhale|exhale|chuckle)\)")
EMO_RE = re.compile(r"\{emotion:([a-z]+)\}(.*?)\{/emotion\}", re.S)


class TTSError(Exception):
    pass


class BalanceError(TTSError):
    pass


# ---- 設定 ----

def settings():
    st = llm.load_settings().get("tts") or {}
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    out.update({k: v for k, v in st.items() if k in DEFAULT_SETTINGS})
    _fill_vv_speakers(out)
    return out


VV_POOL = [12, 14, 2, 11, 8, 16, 3, 9, 10, 20, 21, 13]   # 話者に VOICEVOX の声が決まっていないときに順に割り当てる


def _fill_vv_speakers(st):
    """VOICEVOX の声が決まっていない話者に、ほかの話者と重ならない声を割り当てる（全員同じ声にならないように）。
    ナレーターはナレーションと同じ声。"""
    used = {int(st["vvVoice"])} | {int(sp["vvVoice"]) for sp in st.get("speakerMap") or [] if sp.get("vvVoice") not in (None, "")}
    for sp in st.get("speakerMap") or []:
        if sp.get("vvVoice") not in (None, ""):
            continue
        if sp.get("speaker") == "ナレーター":
            sp["vvVoice"] = int(st["vvVoice"])
            continue
        pref = next((d["vvVoice"] for d in DEFAULT_SETTINGS["speakerMap"] if d["speaker"] == sp.get("speaker")), None)
        sp["vvVoice"] = pref if pref is not None and pref not in used else next((v for v in VV_POOL if v not in used), VV_POOL[0])
        used.add(sp["vvVoice"])
        sp.setdefault("vvSpeed", st["vvSpeed"])


_SPK_KEYS = {"speaker": str, "voiceMode": str, "voiceId": str, "speed": float, "vvVoice": int, "vvSpeed": float,
             "telopColor": str}
_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def _typed(v, kind):
    """画面から届いた値を、決まった型にそろえる（合わなければ None）。
    音声の設定は全員で共通で、メンバーも保存できる。文字の欄に HTML を入れて、ほかの人の画面で動かされないように、
    数の欄は数だけ・はい/いいえの欄は true/false だけを残す"""
    try:
        if kind is bool:
            return v if isinstance(v, bool) else None
        if kind is int:
            return None if isinstance(v, bool) or v in (None, "") else int(v)
        if kind is float:
            if isinstance(v, bool) or v in (None, ""):
                return None
            f = float(v)
            return f if f == f and abs(f) < 1e6 else None        # NaN・極端な値は入れない
        if kind is str:
            return v[:300] if isinstance(v, str) else None
    except (TypeError, ValueError):
        return None
    return None


def clean_settings(new):
    """保存する前に、項目と型を DEFAULT_SETTINGS に合わせる（知らない項目・型の合わない値は捨てる）。"""
    out = {}
    for k, v in (new or {}).items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "speakerMap":
            if not isinstance(v, list):
                continue
            rows = []
            for sp in v[:50]:
                if not isinstance(sp, dict):
                    continue
                row = {}
                for kk, kind in _SPK_KEYS.items():
                    if kk in sp:
                        x = _typed(sp[kk], kind)
                        if x is not None:
                            row[kk] = x
                if row.get("telopColor") and not _HEX_COLOR.fullmatch(row["telopColor"]):
                    row.pop("telopColor")
                if str(row.get("speaker", "")).strip():
                    rows.append(row)
            out[k] = rows
            continue
        d = DEFAULT_SETTINGS[k]
        kind = bool if isinstance(d, bool) else int if isinstance(d, int) else float if isinstance(d, float) else str
        if kind is int and isinstance(v, float) and v.is_integer():
            v = int(v)
        x = _typed(v, kind)
        if x is None:
            continue
        if k == "engine" and x not in ("minimax", "voicevox"):
            continue
        out[k] = x
    return out


def save_settings(new):
    new = clean_settings(new)

    def upd(data):
        cur = settings()
        cur.update(new)
        data["tts"] = cur
        return cur
    return llm.update_settings(upd)


def key_file():
    p = str(llm.load_settings().get("tts_key_file") or "").strip()
    return Path(p) if p else DEFAULT_KEY_FILE


def key_source():
    """キーの在りか（画面の表示用）。"""
    if os.environ.get("MINIMAX_API_KEY", "").strip():
        return ".env.local（または環境変数）の MINIMAX_API_KEY"
    return f"ファイル：{key_file()}" if key_file().exists() else "なし"


def api_key():
    """.env.local（または環境変数）の MINIMAX_API_KEY → 無ければキーのファイル。"""
    env = os.environ.get("MINIMAX_API_KEY", "").strip()
    if env:
        return env
    f = key_file()
    if not f.exists():
        raise TTSError(f"MiniMax の API キーが見つかりません（.env.local の MINIMAX_API_KEY にも、ファイル {f} にもありません）。\n"
                       "スタジオのフォルダの .env.local に「MINIMAX_API_KEY=キー」と1行書いてください。")
    for line in f.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            return line.strip()
    raise TTSError(f"MiniMax の API キーのファイルが空です：{f}")


def settings_from_mmxp(path):
    """TTS UI のプロジェクト（.mmxp）の設定を読み込む（同じ声で作るため）。"""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    st = d.get("settings") or {}
    return {k: v for k, v in st.items() if k in DEFAULT_SETTINGS}


# ---- 台本 → スライド ----

def round6(x):
    """TTS UI（Rust の round）と同じ四捨五入（小数第6位）。"""
    return math.floor(x * 1e6 + 0.5) / 1e6


def strip_tags(t):
    return TAG_RE.sub("", t)


NO_READ = "[読まない]"       # この行のあるスライドは、音声を作らない（画面に出すだけ。無音で数秒）


def items_from_script(script_path):
    """完成台本をスライドごとの読み上げ文にする（タイトル・章扉もそのまま読む）。[{n, text, kind}]"""
    text = P.read_input(script_path)
    order, blocks = P.split_slides(text)
    read_quiet = bool(settings().get("readQuietSlides"))     # 読まない章扉も読む設定なら、ふつうの章扉と同じに読む
    out = []
    for n in order:
        lines = [l.strip() for l in blocks[n].split("\n")[1:] if l.strip()]
        quiet = NO_READ in lines and not read_quiet   # 読まないスライド（忠実・拡張モードで足した章扉など）：画面に出すだけ
        lines = [l for l in lines if not re.match(r"^（.*）$", l) and l != NO_READ]
        if quiet:
            out.append({"n": n, "text": "\n".join(lines), "kind": "silent"})
            continue
        if len(lines) > 1 and "。" not in "".join(lines) and lines[0] != "[対話]" and "<#" not in "".join(lines):
            # タイトル・章扉（「。」の無い複数行）：行の間に0.5秒の間を入れて読む（KJ が TTS UI で入れていた形）
            body = (TITLE_PAUSE + "\n").join(lines)
        else:
            body = "\n".join(lines)
        kind = "dialogue" if lines and lines[0] == "[対話]" else ("silent" if not strip_tags(body).strip() else "narration")
        out.append({"n": n, "text": body, "kind": kind})
    return out


def sentences(text):
    """「。」の後ろで区切る（「。」は文に残す）。最後の「。」のない部分も1文。"""
    parts = re.split(r"(?<=。)", text)          # 改行は残す（タイトル・章扉の2行の間で間を取らせる）
    return [p for p in (x.strip() for x in parts) if p and strip_tags(p).strip()]


def count_sentences(text):
    return len([p for p in strip_tags(text).replace("\n", "").split("。") if p.strip()])


def _emotion_chunks(text, default_emotion):
    """{emotion:x}…{/emotion} で区切る。[(感情, 文字列)]"""
    out, pos = [], 0
    for m in EMO_RE.finditer(text):
        if m.start() > pos:
            out.append((default_emotion, text[pos:m.start()]))
        out.append((m.group(1), m.group(2)))
        pos = m.end()
    if pos < len(text):
        out.append((default_emotion, text[pos:]))
    return [(e, t) for e, t in out if t.strip()]


# ---- 読み方の直し（音声を作るときの文章だけを変える。台本・スライドの文字は変えない） ----

DICT_FILE = BASE / "読み替え辞書.json"
GAP_FILE = "スライドの間.json"               # スライドごとの頭・終わりの無音（タイムラインのプレビューで直す）
READING_FILE = "読み上げの修正.json"         # TTS のプロジェクトのフォルダに置く（スライドごとの読み上げ用の文章）


LOCAL_DICT_FILE = "読み替え辞書（この動画）.json"   # TTS のプロジェクトのフォルダに置く（この動画だけの読み方）


def _read_entries(f):
    if f.exists():
        try:
            return [x for x in json.loads(f.read_text(encoding="utf-8")) if x.get("from") and x.get("to")]
        except (ValueError, AttributeError):
            return []
    return []


def load_common_dict():
    """全部の動画で共通の読み替え辞書 [{"from": 表記, "to": 読み}]"""
    return _read_entries(DICT_FILE)


def load_local_dict_in(d):
    """この動画だけの読み替え辞書（d は TTS のプロジェクトのフォルダ）"""
    return _read_entries(Path(d) / LOCAL_DICT_FILE)


def load_local_dict(project_dir, name):
    return load_local_dict_in(project_paths(project_dir, name)[0])


def merge_dicts(common, local):
    """共通の辞書に、この動画の辞書を重ねる（同じ表記は、この動画の読みが勝つ）"""
    out = {x["from"]: x for x in common}
    out.update({x["from"]: x for x in local})
    return list(out.values())


def load_dict(project_dir=None, name=None):
    """音声を作るときに当てる辞書：共通＋（project_dir があれば）この動画だけの辞書"""
    common = load_common_dict()
    return merge_dicts(common, load_local_dict(project_dir, name)) if project_dir and name else common


def load_dict_in(d):
    """TTS のプロジェクトのフォルダ d で当てる辞書（共通＋この動画）"""
    return merge_dicts(load_common_dict(), load_local_dict_in(d))


def _clean_entries(entries):
    clean, seen = [], set()
    for x in entries or []:
        a, b = str(x.get("from", "")).strip(), str(x.get("to", "")).strip()
        if not a or not b or a in seen:
            continue
        if "。" in a + b:
            raise TTSError(f"読み替え辞書に「。」は使えません（文の数が変わり、文に合わせた登場がずれるため）：{a} → {b}")
        seen.add(a)
        clean.append({"from": a, "to": b})
    return clean


def save_dict(entries):
    """共通の辞書を保存。1文字の表記は、ほかの言葉の中にも当たる（「方」→ 方法・両方・味方）ので入れない"""
    clean = _clean_entries(entries)
    short = [x["from"] for x in clean if len(x["from"]) < 2]
    if short:
        raise TTSError(f"1文字の言葉（{'・'.join(short)}）は、ほかの言葉の中にも当たるので、共通の辞書には入れられません。"
                       "「この動画だけ」の辞書に入れてください")
    DICT_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


def save_local_dict(project_dir, name, entries):
    """この動画だけの辞書を保存（空なら消す）"""
    clean = _clean_entries(entries)
    d = project_paths(project_dir, name)[0]
    f = d / LOCAL_DICT_FILE
    if clean:
        d.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    elif f.exists():
        f.unlink()
    return clean


def apply_dict(text, entries=None):
    """長い表記から順に置き換える（<#0.5#> などの印の中は置き換えない）。"""
    entries = sorted(entries if entries is not None else load_dict(), key=lambda x: -len(x["from"]))
    if not entries:
        return text
    parts = re.split(r"(<#[\d.]+#>|\{/?emotion(?::[a-z]+)?\})", text)
    for i in range(0, len(parts), 2):
        for e in entries:
            parts[i] = parts[i].replace(e["from"], e["to"])
    return "".join(parts)


PAUSE_FILE = BASE / "間の辞書.json"


def load_pauses():
    """[{"word": 言葉, "where": "after"|"before", "sec": 秒}]"""
    if PAUSE_FILE.exists():
        try:
            return [x for x in json.loads(PAUSE_FILE.read_text(encoding="utf-8")) if x.get("word")]
        except ValueError:
            return []
    return []


def save_pauses(entries):
    clean, seen = [], set()
    for x in entries or []:
        w = str(x.get("word", "")).strip()
        where = "before" if x.get("where") == "before" else "after"
        try:
            sec = round(float(x.get("sec") or 0), 2)
        except ValueError:
            sec = 0
        if not w or sec <= 0 or (w, where) in seen:
            continue
        if "。" in w:
            raise TTSError("「。」の間は、設定の「文と文の間」で決めます（間の辞書には入れられません）。")
        if sec > 5:
            raise TTSError(f"間は5秒までにしてください：{w}")
        seen.add((w, where))
        clean.append({"word": w, "where": where, "sec": sec})
    PAUSE_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


def apply_pauses(text, rules=None):
    """登録した言葉の前・後に間（<#秒#>）を入れる。すでに間の印がある所には入れない。印の中は触らない。"""
    rules = sorted(rules if rules is not None else load_pauses(), key=lambda x: -len(x["word"]))
    if not rules:
        return text
    parts = re.split(r"(<#[\d.]+#>|\{/?emotion(?::[a-z]+)?\})", text)
    for i in range(0, len(parts), 2):
        seg = parts[i]
        for r in rules:
            tag = f"<#{r['sec']:g}#>"
            w = re.escape(r["word"])
            if r["where"] == "after":
                # すぐ後に「、」があれば、間はその後ろに入れる（「まず、」→「まず、<#0.3#>」）
                seg = re.sub(w + r"(、)?", lambda m: m.group(0) + tag, seg)
            else:
                seg = re.sub(w, lambda m: tag + m.group(0), seg)
        parts[i] = seg
    out = "".join(parts)
    # 間の印が続いたら、長いほう1つにまとめる
    def longest(m):
        secs = [float(x) for x in re.findall(r"<#([\d.]+)#>", m.group(0))]
        return f"<#{max(secs):g}#>"
    out = re.sub(r"<#[\d.]+#>(?:\s*<#[\d.]+#>)+", longest, out)
    return out


GAP_MAX = 10.0


def _slide_marks(project_dir, name):
    """{スライド番号(str): その音声の文の印}（TTS のプロジェクトの記録から）。スライドの間を番号でなく文で覚えるため"""
    import hashlib
    out = {}
    for it in (load_project(project_dir, name) or {}).get("items") or []:
        m = re.fullmatch(r"スライド(\d+)", str(it.get("title") or ""))
        if m and it.get("text"):
            out[m.group(1)] = hashlib.sha1(strip_tags(it["text"]).encode("utf-8")).hexdigest()[:12]
    return out


def load_gaps(project_dir, name):
    """{スライド番号(str): {"lead": 頭の無音, "tail": 終わりの無音, "sec": 読まないスライドの長さ}}（変えたものだけ）。
    保存したときの文の印（mark）と今の番号の文が違えば、同じ文のスライドへ付け替える（対話を外して番号が詰まったとき）。
    同じ文がどこにも無ければ、その間は使わない（別のスライドに付けない）"""
    d, _, _ = project_paths(project_dir, name)
    try:
        g = json.loads((d / GAP_FILE).read_text(encoding="utf-8"))
        g = g if isinstance(g, dict) else {}
    except (OSError, ValueError):
        return {}
    marks = None
    out = {}
    for n, v in g.items():
        if not isinstance(v, dict):
            continue
        rec = {k: v[k] for k in ("lead", "tail", "sec") if k in v}
        mark = v.get("mark")
        if mark:
            marks = _slide_marks(project_dir, name) if marks is None else marks
            if marks.get(str(n)) != mark:
                moved = [k for k, x in marks.items() if x == mark]
                if len(moved) != 1:
                    continue                          # 文が無くなった・同じ文が2つある：どこに付けるか分からない
                n = moved[0]
        out[str(n)] = rec
    return out


def save_gaps(project_dir, name, gaps):
    """スライドごとの間を保存する。秒は 0〜10。空ならファイルを消す（全部、設定の間に戻す）。"""
    out = {}
    for n, v in (gaps or {}).items():
        if not str(n).isdigit() or not isinstance(v, dict):
            continue
        rec = {}
        for k in ("lead", "tail", "sec"):
            try:
                x = float(v[k])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(x):
                rec[k] = round(min(GAP_MAX, max(0.0, x)), 2)
        if rec:
            out[str(int(n))] = rec
    marks = _slide_marks(project_dir, name)
    for n, rec in out.items():
        if marks.get(n):
            rec["mark"] = marks[n]                    # 文の印：番号がずれても同じスライドに付け直せるように
    d, _, _ = project_paths(project_dir, name)
    f = d / GAP_FILE
    if not out:
        f.unlink(missing_ok=True)
        return {}
    d.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return {n: {k: v for k, v in rec.items() if k != "mark"} for n, rec in out.items()}


def slide_gap(gaps, n, st):
    """スライド n の (頭の無音, 終わりの無音, 読まないスライドの長さ)。変えていなければ設定の値。"""
    g = gaps.get(str(n)) or {}
    return (float(g.get("lead", st["videoLeadSec"])), float(g.get("tail", st["videoTailSec"])),
            float(g.get("sec", st["videoSilentSlideSec"])))


def timeline_preview(project_dir, name, script_path, st=None):
    """スライドと音声のプレビュー用：スライドごとの声の長さ・文の出だし（声の頭から）・今の間。"""
    st = st or settings()
    _, _, audio = project_paths(project_dir, name)
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    items = []
    for k, it in enumerate(items_from_script(script_path), 1):
        rec = {"n": it["n"], "index": k, "kind": it["kind"], "text": strip_tags(it["text"])[:200]}
        f = audio / f"{name}_{k:03d}.mp3"
        if it["kind"] == "narration" and f.exists():
            rec["audio"], rec["mtime"] = str(f), f.stat().st_mtime
            try:
                rec["voiceSec"] = round(duration(f), 3)
            except TTSError:
                rec["voiceSec"] = None
            say = tts_text(it, readings, entries)[0]
            tf = f.with_name(f.stem + ".narration-timing.json")
            try:
                t = json.loads(tf.read_text(encoding="utf-8"))
                if t.get("text") == say and len(t.get("sentences", [])) == count_sentences(say):
                    rec["lines"] = [{"n": s["n"], "at": round(float(s["start"]), 3)} for s in t["sentences"]]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        items.append(rec)
    return {"items": items, "gaps": load_gaps(project_dir, name),
            "defaults": {"lead": float(st["videoLeadSec"]), "tail": float(st["videoTailSec"]),
                         "silent": float(st["videoSilentSlideSec"])}}


def load_readings(project_dir, name):
    """{スライド番号(str): {"base": 直したときの台本の文章, "reading": 読み上げ用の文章}}"""
    d, _, _ = project_paths(project_dir, name)
    f = d / READING_FILE
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def check_tags(text):
    """感情の印が正しく閉じているか（入れ子は不可）。問題があれば説明、無ければ None。"""
    depth = 0
    for m in re.finditer(r"\{emotion:([a-z]+)\}|\{/emotion\}", text):
        if m.group(0).startswith("{/"):
            depth -= 1
            if depth < 0:
                return "{/emotion} の前に {emotion:…} がありません"
        else:
            if m.group(1) not in EMOTION_JA:
                return f"使えない感情です：{m.group(1)}"
            depth += 1
            if depth > 1:
                return "感情の印の中に、別の感情の印は入れられません"
    return "感情の印（{emotion:…}）が閉じていません" if depth else None


def save_reading(project_dir, name, n, base, reading):
    """スライド1枚の読み上げ用の文章を保存（reading が空なら取り消す）。"""
    d, _, _ = project_paths(project_dir, name)
    d.mkdir(parents=True, exist_ok=True)
    data = load_readings(project_dir, name)
    if reading and reading.strip() and reading.strip() != base:
        bad = check_tags(reading)
        if bad:
            raise TTSError("読み上げ用の文章の印に誤りがあります：" + bad)
        if count_sentences(reading) != count_sentences(base):
            raise TTSError("読み上げ用の文章の「。」の数が台本と違います（文の数が変わると、文に合わせた登場がずれます）。")
        data[str(n)] = {"base": base, "reading": reading.strip()}
    else:
        data.pop(str(n), None)
    write_text_atomic(d / READING_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    return data


def tts_text(item, readings, entries=None, pauses=None):
    """音声を作るときの文章と、その出どころ。(文章, "reading"|"dict"|"", 古い修正があるか)
    スライドごとの読み上げ用の文章があればそれ（人が直したものなので、間の辞書は足さない）。
    無ければ台本に、読み替え辞書 → 間の辞書 を当てる。対話は「話者：」の部分に間を入れない。"""
    quotes = settings().get("readQuotes", True)
    r = readings.get(str(item["n"]))
    if r and r.get("base") == item["text"]:
        return (r["reading"] if quotes else drop_quotes(r["reading"])), "reading", False
    t = apply_dict(item["text"], entries)
    if item.get("kind") == "dialogue":
        lines = t.split("\n")
        t = "\n".join([lines[0]] + [(l.split("：", 1)[0] + "：" + apply_pauses(l.split("：", 1)[1], pauses))
                                     if "：" in l else l for l in lines[1:]])
    else:
        t = apply_pauses(t, pauses)
    how = "dict" if t != item["text"] else ""
    return (t if quotes else drop_quotes(t)), how, bool(r)


# ---- MiniMax API ----

def engine(st):
    return "voicevox" if (st or {}).get("engine") == "voicevox" else "minimax"


def engine_label(st):
    return "VOICEVOX" if engine(st) == "voicevox" else "MiniMax"


def _voice(st, speaker=None):
    if engine(st) == "voicevox":
        if speaker:
            for sp in st.get("speakerMap") or []:
                if sp.get("speaker") == speaker and sp.get("vvVoice") not in (None, ""):
                    return int(sp["vvVoice"]), float(sp.get("vvSpeed") or st["vvSpeed"])
            byname = vv_voice_by_name(speaker)     # 声を決めていない話者が VOICEVOX のキャラクター名なら、その声で
            if byname is not None:
                return byname, float(st["vvSpeed"])
        return int(st["vvVoice"]), float(st["vvSpeed"])
    if speaker:
        for sp in st.get("speakerMap") or []:
            if sp.get("speaker") == speaker and sp.get("voiceId"):
                return sp["voiceId"], float(sp.get("speed") or st["speed"])
    vid = st["voiceIdCustom"] if st.get("voiceMode") == "custom" else st.get("voicePresetId")
    if not vid:
        raise TTSError("声が選ばれていません（音声の設定で声を選んでください）。")
    return vid, float(st["speed"])


def synth(text, voice_id, speed, st, emotion=None, log=print):
    """1回の音声合成。戻り値：(mp3 のバイト列, 請求の文字数)"""
    if engine(st) == "voicevox":
        return vv_synth(text, voice_id, speed, st, log)
    voice_setting = {"voice_id": voice_id, "speed": speed, "vol": float(st["vol"]), "pitch": int(st["pitch"])}
    if emotion:
        voice_setting["emotion"] = emotion
    body = {"model": st["model"], "text": text, "stream": False, "language_boost": "Japanese",
            "output_format": "hex", "voice_setting": voice_setting,
            "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3", "channel": 1}}
    data = json.dumps(body).encode("utf-8")
    for attempt in range(4):
        req = urllib.request.Request(API_URL, data=data, method="POST",
                                     headers={"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")
            if e.code in (401, 403):
                raise TTSError("MiniMax の API キーが使えません（キーのファイルを確認してください）。")
            if (e.code == 429 or e.code >= 500) and attempt < 3:
                log(f"    [MiniMax {e.code}] {5 * (attempt + 1)}秒待って再試行")
                time.sleep(5 * (attempt + 1))
                continue
            raise TTSError(f"MiniMax の呼び出しに失敗しました（{e.code}）。\n{msg[:400]}")
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(3)
                continue
            raise TTSError(f"MiniMax に接続できません：{e.reason}")
        base = payload.get("base_resp") or {}
        code = base.get("status_code", 0)
        if code == 1008:
            raise BalanceError("MiniMax の残高が足りません。チャージしてから続きを作ってください。")
        if code in (1002, 1039) and attempt < 3:          # 混雑・回数の上限
            log(f"    [MiniMax {code}] {5 * (attempt + 1)}秒待って再試行")
            time.sleep(5 * (attempt + 1))
            continue
        if code != 0:
            raise TTSError(f"MiniMax の音声合成に失敗しました（{code}）：{base.get('status_msg', '')}")
        audio = (payload.get("data") or {}).get("audio")
        if not audio:
            raise TTSError("MiniMax から音声が返ってきませんでした。")
        chars = int((payload.get("extra_info") or {}).get("usage_characters") or len(text))
        costs.record("tts", st["model"], chars * PRICE_PER_M_CHARS.get(st["model"], 100.0) / 1e6, {"chars": chars})
        return binascii.unhexlify(audio), chars
    raise TTSError("MiniMax が混み合っていて、音声を作れませんでした。")


# ---- VOICEVOX（このパソコンの VOICEVOX のエンジン。無料・キー不要） ----
# エンジンが動いていなければ、入っている VOICEVOX のエンジン（vv-engine\run.exe）を裏で起動する。
# 間のタグ <#秒#> は、そこで区切って無音をはさむ。感情・声の効果のタグは使えないので読まない。

VV_SR = 24000
_VV_PROC = None
_VV_SPEAKERS = None
_VV_LOCK = threading.Lock()
PAUSE_SPLIT_RE = re.compile(r"<#([\d.]+)#>")


# ---- 子のPCの VOICEVOX（中継）----
# 子のPCから「このPCの VOICEVOX で作る」を選んだとき：作り方（文の区切り・間・つなぎ・記録）は親のPCのまま、
# VOICEVOX を呼ぶところ（_vv_one）だけを、その子のPCのブラウザーに頼む。
# ブラウザーは /api/vvRelay を待ち受けて、自分の VOICEVOX で作った wav を返す。
_RELAY = threading.local()       # 今のスレッド（作業）が使う中継。無ければ親のPCの VOICEVOX


class VVRelay:
    TAKE_WAIT = 60       # 頼んでから、ブラウザーが受け取るまでの待ち時間（秒）
    RESULT_WAIT = 180    # 受け取ってから、声が返ってくるまでの待ち時間（秒）

    def __init__(self, speakers=None):
        self.cv = threading.Condition()
        self.pending = None          # {"rid", "text", "speaker", "patch"}
        self.taken = False
        self.results = {}            # rid -> (wav のバイト列 or None, エラーの文)
        self.closed = False
        self.speakers = speakers or None
        self.seq = 0

    def call(self, text, sid, patch):
        with self.cv:
            self.seq += 1
            rid = str(self.seq)
            self.pending, self.taken = {"rid": rid, "text": text, "speaker": int(sid), "patch": patch}, False
            self.cv.notify_all()
            end = time.time() + self.TAKE_WAIT
            while not self.taken and not self.closed:
                left = end - time.time()
                if left <= 0:
                    self.pending = None
                    raise TTSError("このPCの VOICEVOX とのやりとりが止まりました（スタジオの画面を閉じた・別の画面に移ったなど）。"
                                   "画面を開いたまま、もう一度「音声を作る」を押してください。")
                self.cv.wait(left)
            end = time.time() + self.RESULT_WAIT
            while rid not in self.results and not self.closed:
                left = end - time.time()
                if left <= 0:
                    self.pending, self.taken = None, False      # 遅れて届いた声は受け取らない
                    raise TTSError("このPCの VOICEVOX から声が返ってきませんでした。VOICEVOX が動いているか確かめてください。")
                self.cv.wait(left)
            if rid not in self.results:
                raise TTSError("音声づくりを止めました。")
            wav, err = self.results.pop(rid)
        if err:
            raise TTSError(f"このPCの VOICEVOX で音声を作れませんでした：{err}")
        return wav

    def take(self, timeout=20):
        """ブラウザーが次の依頼を受け取る（無ければ timeout 秒まで待つ）。"""
        with self.cv:
            end = time.time() + timeout
            while (self.pending is None or self.taken) and not self.closed:
                left = end - time.time()
                if left <= 0:
                    return None
                self.cv.wait(left)
            if self.closed:
                return None
            self.taken = True
            self.cv.notify_all()
            return dict(self.pending)

    def put(self, rid, wav=None, error=None):
        with self.cv:
            if not self.pending or self.pending["rid"] != str(rid):
                return False
            self.results[str(rid)] = (wav, error)
            self.pending = None
            self.cv.notify_all()
            return True

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()


def use_relay(relay):
    _RELAY.r = relay


def _relay():
    return getattr(_RELAY, "r", None)


def vv_url(st=None):
    return str((st or settings()).get("vvUrl") or DEFAULT_SETTINGS["vvUrl"]).rstrip("/")


def _vv_req(st, path, data=None, raw=False, timeout=120):
    req = urllib.request.Request(vv_url(st) + path, data=data, method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b if raw else json.loads(b.decode("utf-8"))


def vv_engine_exe():
    """入っている VOICEVOX のエンジン（見つからなければ None）。"""
    cands = []
    for env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env)
        if root:
            cands += [Path(root) / "Programs" / "VOICEVOX" / "vv-engine" / "run.exe",
                      Path(root) / "VOICEVOX" / "vv-engine" / "run.exe"]
    return next((p for p in cands if p.exists()), None)


def vv_alive(st=None):
    try:
        _vv_req(st or settings(), "/version", timeout=2)
        return True
    except Exception:
        return False


def vv_ensure(st=None, log=print):
    """VOICEVOX のエンジンが使えるようにする（動いていなければ起動して待つ）。"""
    st = st or settings()
    if vv_alive(st):
        return
    with _VV_LOCK:                                # 同時に頼まれても、起動は1回だけ
        _vv_start(st, log)


def _vv_start(st, log):
    global _VV_PROC
    if vv_alive(st):
        return
    exe = vv_engine_exe()
    local = re.match(r"https?://(127\.0\.0\.1|localhost)(:\d+)?$", vv_url(st))
    if not exe or not local:
        raise TTSError("VOICEVOX に接続できません。VOICEVOX を入れて起動してから、もう一度やってください。\n"
                       "（入れていない場合は https://voicevox.hiroshiba.jp/ から無料で入れられます）")
    if _VV_PROC is None or _VV_PROC.poll() is not None:
        port = (local.group(2) or ":50021")[1:]
        log("    VOICEVOX のエンジンを起動しています …（初回は少し時間がかかります）")
        _VV_PROC = subprocess.Popen([str(exe), "--host", "127.0.0.1", "--port", port], cwd=str(exe.parent),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        import atexit
        atexit.register(vv_stop)
    for _ in range(90):
        if vv_alive(st):
            return
        if _VV_PROC.poll() is not None:
            break
        time.sleep(1)
    raise TTSError("VOICEVOX のエンジンが起動しませんでした。VOICEVOX を一度起動してから、もう一度やってください。")


def vv_stop():
    """スタジオが起動した VOICEVOX のエンジンだけ止める（人が開いた VOICEVOX は止めない）。"""
    global _VV_PROC
    if _VV_PROC is not None and _VV_PROC.poll() is None:
        _VV_PROC.terminate()
    _VV_PROC = None


def vv_speakers(st=None, log=print):
    """[(スタイルの ID, "キャラクター（スタイル）")]"""
    global _VV_SPEAKERS
    st = st or settings()
    rl = _relay()
    if rl:                                   # 子のPCの VOICEVOX：声の一覧はブラウザーから受け取ったもの（このPCの一覧には混ぜない）
        return [(int(i), str(l)) for i, l in (rl.speakers or [])]
    if _VV_SPEAKERS is None:
        vv_ensure(st, log)
        _VV_SPEAKERS = [(s["id"], f"{c['name']}（{s['name']}）") for c in _vv_req(st, "/speakers")
                        for s in c["styles"] if s.get("type", "talk") == "talk"]
    return _VV_SPEAKERS


def vv_name(style_id):
    """クレジット表記用のキャラクター名（一覧をまだ読んでいなければ ID のまま）。"""
    rl = _relay()
    for i, label in (rl.speakers if rl and rl.speakers else None) or _VV_SPEAKERS or []:
        if i == int(style_id):
            return label.split("（")[0]
    return f"ID {style_id}"


def vv_voice_by_name(speaker):
    """話者名が VOICEVOX のキャラクター名（「めたん」→四国めたん など）なら、その声のスタイル ID
    （ノーマルがあればノーマル、無ければ最初のスタイル）。一覧をまだ読んでいない・見つからなければ None。"""
    name = (speaker or "").strip()
    if not name:
        return None
    rl = _relay()
    voices = (rl.speakers if rl and rl.speakers else None) or _VV_SPEAKERS or []
    hits = [(int(i), str(l)) for i, l in voices if name == str(l).split("（")[0] or name in str(l).split("（")[0]]
    if not hits:
        return None
    exact = [h for h in hits if h[1].split("（")[0] == name] or hits
    normal = [h for h in exact if "（ノーマル）" in h[1]]
    return (normal or exact)[0][0]


def _note_speaker_voice(st, speaker, sid):
    """話す人に使った VOICEVOX のキャラクターを覚える（字幕の帯に、台本の名前ではなく声の名前を出すため）。"""
    who = getattr(_USED, "who", None)
    if who is None or not speaker or engine(st) != "voicevox":
        return
    name = vv_name(sid)
    if not name.startswith("ID "):
        who[speaker] = name


def speaker_voice_names(timeline_path, log=print):
    """話す人（台本の名前）→ 声のキャラクター名。音声ごとの記録から集め、記録の無い話す人は今の設定の声で補う。
    VOICEVOX でなければ・名前が引けなければ、その人は入れない（台本の名前のまま）。"""
    out = {}
    for mmxp in sorted(Path(timeline_path).parent.parent.glob("*.mmxp")):
        try:
            items = json.loads(mmxp.read_text(encoding="utf-8")).get("items") or []
        except (OSError, ValueError):
            continue
        for it in items:
            for k, v in (it.get("speakerVoices") or {}).items():
                out.setdefault(k, v)
    st = settings()
    if engine(st) == "voicevox":
        rest = [sp for sp in st.get("speakerMap") or [] if sp.get("speaker") and sp["speaker"] not in out
                and sp.get("vvVoice") not in (None, "")]
        if rest:
            try:
                vv_speakers(st, log)           # 名前を引くため（エンジンが動かなければ引けないまま）
            except Exception:
                pass
            for sp in rest:
                n = vv_name(sp["vvVoice"])
                if not n.startswith("ID "):
                    out[sp["speaker"]] = n
    return out


def narrator_voice_name(timeline_path, log=print):
    """ナレーションの声のキャラクター名（帯の字幕の名前に使う。12/18）。音声ごとの記録のうち、声が1人だけの音声で
    いちばん多く使った声。記録が無ければ今の設定のナレーションの声。VOICEVOX でなければ・引けなければ None。"""
    from collections import Counter
    count = Counter()
    for mmxp in sorted(Path(timeline_path).parent.parent.glob("*.mmxp")):
        try:
            items = json.loads(mmxp.read_text(encoding="utf-8")).get("items") or []
        except (OSError, ValueError):
            continue
        for it in items:
            v = it.get("voices") or []
            if made_engine(it) == "voicevox" and len(v) == 1 and not it.get("speakerVoices"):
                count[v[0]] += 1
    if count:
        return count.most_common(1)[0][0]
    st = settings()
    if engine(st) != "voicevox" or st.get("vvVoice") in (None, ""):
        return None
    try:
        vv_speakers(st, log)
    except Exception:
        pass
    n = vv_name(st["vvVoice"])
    return None if n.startswith("ID ") else n


def used_voicevox(timeline_path, log=print):
    """その動画の音声に使った VOICEVOX のキャラクター（クレジット用。使っていなければ []）。
    音声ごとの記録（voices）から集める。記録の無い古い音声は、今の設定の声で補う。"""
    names, unknown = [], False
    for mmxp in sorted(Path(timeline_path).parent.parent.glob("*.mmxp")):
        try:
            items = json.loads(mmxp.read_text(encoding="utf-8")).get("items") or []
        except (OSError, ValueError):
            continue
        for it in items:
            if made_engine(it) != "voicevox" or it.get("generatedText") is None:
                continue
            if it.get("voices"):
                names += it["voices"]
            else:
                unknown = True
    if unknown:
        st = settings()
        try:
            vv_speakers(st, log)               # 名前を引くため（エンジンが動かなければ ID のまま）
        except Exception:
            pass
        names += [vv_name(i) for i in [st.get("vvVoice")] + [sp.get("vvVoice") for sp in st.get("speakerMap") or []]
                  if i not in (None, "")]
    return list(dict.fromkeys(names))


def vv_credits(st=None):
    """動画に入れるクレジット（使う声のキャラクター全部）。例：VOICEVOX:青山龍星、VOICEVOX:ずんだもん"""
    st = st or settings()
    ids = [st.get("vvVoice")] + [sp.get("vvVoice") for sp in st.get("speakerMap") or []]
    names = []
    for i in ids:
        if i not in (None, "") and vv_name(i) not in names:
            names.append(vv_name(i))
    return "、".join(f"VOICEVOX:{n}" for n in names)


def _vv_one(text, sid, speed, st):
    patch = _vv_patch(speed, st)
    rl = _relay()
    if rl:
        return rl.call(text, sid, patch)
    q = _vv_req(st, f"/audio_query?text={urllib.parse.quote(text)}&speaker={sid}", data=b"")
    q.update(patch)
    return _vv_req(st, f"/synthesis?speaker={sid}", data=json.dumps(q).encode("utf-8"), raw=True)


def _vv_patch(speed, st):
    """audio_query の結果に上書きする値（速さ・高さなど）。"""
    return {"speedScale": speed, "pitchScale": float(st.get("vvPitch") or 0), "intonationScale": float(st.get("vvIntonation") or 1),
              "volumeScale": float(st.get("vvVolume") or 1), "outputSamplingRate": VV_SR, "outputStereo": False,
              "prePhonemeLength": 0.05, "postPhonemeLength": 0.05}


_USED = threading.local()       # 今のスレッドで作っている音声に使った VOICEVOX のキャラクター（クレジット用）


def vv_synth(text, sid, speed, st, log=print):
    """VOICEVOX で1回の音声合成。戻り値：(mp3 のバイト列, 文字数)。間のタグで区切って無音をはさむ。"""
    if not _relay():
        vv_ensure(st, log)
    if getattr(_USED, "names", None) is not None:
        _USED.names.append(vv_name(sid))
    pieces = PAUSE_SPLIT_RE.split(text)          # [文, 秒, 文, 秒, 文 …]
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for i, p in enumerate(pieces):
            if i % 2:                            # 間
                f = Path(tmp) / f"s{i:03d}.wav"
                subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={VV_SR}:cl=mono",
                                "-t", f"{float(p):.3f}", "-c:a", "pcm_s16le", str(f)], check=True)
                files.append(f)
                continue
            say = strip_tags(p).strip()
            if not say.strip("。、！？!?.,… 　"):
                continue
            for attempt in range(3):
                try:
                    wav = _vv_one(say, sid, speed, st)
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 422 or attempt == 2:
                        raise TTSError(f"VOICEVOX で音声を作れませんでした（{e.code}）：{say[:40]}")
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    if attempt == 2:
                        raise TTSError("VOICEVOX との接続が切れました。VOICEVOX が動いているか確かめてください。")
                    if not _relay():
                        vv_ensure(st, log)
            f = Path(tmp) / f"v{i:03d}.wav"
            f.write_bytes(wav)
            files.append(f)
        if not files:
            raise TTSError(f"読み上げる文字がありません：{text[:40]}")
        out = Path(tmp) / "out.mp3"
        lst = Path(tmp) / "list.txt"
        lst.write_text("".join(f"file '{str(f).replace(chr(92), '/')}'\n" for f in files), encoding="utf-8")
        r = subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "32000", "-ac", "1", str(out)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise TTSError("VOICEVOX の音声を mp3 にできませんでした。\n" + r.stderr[-300:])
        return out.read_bytes(), len(strip_tags(text))


# ---- ffmpeg ----

def _ff(name):
    exe = shutil.which(name)
    if not exe:
        raise TTSError(f"{name} が見つかりません。ffmpeg をインストールしてください。")
    return exe


def duration(path):
    r = subprocess.run([_ff("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise TTSError(f"音声の長さを測れませんでした：{Path(path).name}")


def _silence_mp3(sec, dst):
    subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=32000:cl=mono",
                    "-t", f"{sec:.3f}", "-q:a", "9", str(dst)], check=True)


def _concat(files, dst):
    part = Path(dst).with_name("." + Path(dst).stem + ".part.mp3")
    with tempfile.TemporaryDirectory() as tmp:
        lst = Path(tmp) / "list.txt"
        lst.write_text("".join(f"file '{str(Path(f)).replace(chr(92), '/')}'\n" for f in files), encoding="utf-8")
        r = subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-c:a", "libmp3lame", "-ar", "32000", "-ac", "1", str(part)], capture_output=True, text=True)
        if r.returncode != 0:
            part.unlink(missing_ok=True)
            raise TTSError("音声をつなげませんでした。\n" + r.stderr[-300:])
        os.replace(part, dst)          # つなぎ終わってから置き換える（書きかけの mp3 を「できた」と見なさない）


# ---- 1スライド分 ----

# ---- ナレーションの中の「話者名：セリフ」（掛け合いの台本を「忠実に再現」で入れたとき） ----
# 対話のスライド（[対話]）にせず、ナレーションのまま「ずんだもん：…」「めたん：…」と書いてある台本。
# 名前は話者の指定として読まずに、その話者の声（声と間の設定の「対話の話者」）で読む。
_LABEL_RE = re.compile(r"^\s*([^\s：:。、，,「」『』<>{}\[\]0-9０-９]{1,16}?)\s*[：:]\s*")
_LABEL_MIN_SHARE = 0.5      # 名前の付いた行が、本文の行の半分以上（ふつうのナレーションの「例：」「ポイント：」と見分ける）


def narration_labels(texts, st=None):
    """ナレーションの文章（スライドごと）から、話者名として読まない名前の集まり。
    声の設定にある話者名はいつでも。それ以外は、2人以上の名前がそれぞれ2回以上出て、
    名前の付いた行が本文の行の半分以上あるとき（掛け合いの台本）だけ。"""
    known = {sp.get("speaker") for sp in ((st or {}).get("speakerMap") or []) if sp.get("speaker")}
    count, lines, labeled = {}, 0, 0
    for t in texts:
        for l in (t or "").split("\n"):
            if not strip_tags(l).strip():
                continue
            lines += 1
            m = _LABEL_RE.match(l)
            if m:
                key = split_speaker(m.group(1))[0]
                count[key] = count.get(key, 0) + 1
                labeled += 1
    found = {k for k in count if k in known}
    many = [k for k, c in count.items() if c >= 2]
    if len(many) >= 2 and lines and labeled / lines >= _LABEL_MIN_SHARE:
        found |= set(many)
    return found


def _label_of(line, labels):
    """行の頭の話者名：(話者名, 名前のあとの文章)。話者名でなければ (None, 行のまま)。"""
    m = _LABEL_RE.match(line) if labels else None
    if m and split_speaker(m.group(1))[0] in labels:
        return split_speaker(m.group(1))[0], line[m.end():]
    return None, line


def strip_labels(text, labels):
    """文章から、行の頭の話者名を外す（読みのチェックで、音声と比べる文章）。"""
    return "\n".join(_label_of(l, labels)[1] for l in (text or "").split("\n")) if labels else text


def _has_voice(st, speaker):
    """その話者の声が決まっているか（声の設定にある・VOICEVOX のキャラクター名と同じ）。"""
    if any(x.get("speaker") == speaker for x in st.get("speakerMap") or []):
        return True
    return engine(st) == "voicevox" and vv_voice_by_name(speaker) is not None


def make_narration(text, dst, st, log=print, labels=None):
    """ナレーションのスライド。文ごとに作って長さを測り、間（splitGapSec）をはさんでつなぐ。
    narration-timing.json を書く。戻り値：使った文字数
    labels：行の頭にあっても読まない話者名（narration_labels）。その行は話者の声で読む"""
    emotion = st.get("emotion") or None
    parts = []          # [(文字列, 感情, 文番号, 話者, 読み上げる文字列)]
    n = 0

    def add(s, emo, spk=None, say=None):
        nonlocal n
        plain = strip_tags(say if say is not None else s).strip()
        if not plain or not plain.strip("。 　"):
            return
        n += 1 if not parts or strip_tags(parts[-1][0]).strip().endswith("。") else 0
        parts.append((s, emo, max(n, 1), spk, s if say is None else say))

    split = st.get("splitSentences", True)
    if labels and any(_label_of(l, labels)[0] for l in text.split("\n")):
        spk = None                         # 名前の無い行は、すぐ上の行の話者のまま
        for line in text.split("\n"):
            who, body = _label_of(line, labels)
            if who:
                spk = who
            head = line[:len(line) - len(body)]          # 「めたん：」の部分（文の区切り・字幕の文には残す）
            first = True
            for emo, chunk in _emotion_chunks(body, emotion):
                for s in (sentences(chunk) if split else [chunk.strip()]):
                    add((head.strip() + s) if first and head else s, emo, spk, s)
                    first = False
    else:
        for emo, chunk in _emotion_chunks(text, emotion):
            for s in (sentences(chunk) if split else [chunk.strip()]):
                add(s, emo)
    if not parts:
        return 0
    vid, speed = _voice(st)
    gap = float(st.get("splitGapSec", 0.7)) if st.get("splitSentences", True) else 0.0
    chars = 0
    with tempfile.TemporaryDirectory() as tmp:
        files, spans, cursor = [], {}, 0.0
        sil = Path(tmp) / "gap.mp3"
        if gap > 0:
            _silence_mp3(gap, sil)
        warned = set()
        for i, (s, emo, num, spk, say) in enumerate(parts):
            if spk and spk not in warned and not _has_voice(st, spk):
                warned.add(spk)
                log(f"    ⚠ 話者「{spk}」の声が決まっていないので、ナレーションの声で読みます（声と間の設定の「対話の話者」で選べます）")
            v, sp = _voice(st, spk) if spk else (vid, speed)
            _note_speaker_voice(st, spk, v)
            audio, c = synth(say, v, sp, st, emo, log)
            chars += c
            f = Path(tmp) / f"p{i:03d}.mp3"
            f.write_bytes(audio)
            d = duration(f)
            files.append(f)
            a, b = spans.get(num, (cursor, cursor))
            spans[num] = (a, cursor + d)
            cursor += d
            same_next = i + 1 < len(parts) and parts[i + 1][2] == num
            if gap > 0 and i + 1 < len(parts) and not same_next:
                files.append(sil)
                cursor += gap
        _concat(files, dst)
    sents = []
    for num in sorted(spans):
        txt = "".join(strip_tags(p[0]) for p in parts if p[2] == num)
        sents.append({"n": num, "text": txt, "start": round(spans[num][0], 3), "end": round(spans[num][1], 3)})
    timing = dst.with_name(dst.stem + ".narration-timing.json")
    timing.write_text(json.dumps({"audio": dst.name, "text": text, "gapSec": gap, "sentences": sents},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    old = dst.with_name(dst.stem + ".timing.json")     # 台本が変わって対話でなくなった：SkitScope に古い対話を読ませない
    if old.exists():
        old.unlink()
    return chars


def dialogue_lines(text):
    """対話のスライドの文章 → [(話者, セリフ)]（1行目の [対話] と、[表情] などの指示は除く）。"""
    lines = []
    for raw in text.split("\n")[1:]:
        if "：" not in raw:
            continue
        sp, line = raw.split("：", 1)
        line = re.sub(r"\[[^\]]*\]", "", line).strip()
        if line:
            lines.append((split_speaker(sp)[0], line))     # 「本人（店長）」の役は外す（声は話者名で決まる）
    return lines


def dialogue_roles(text):
    """対話のスライドの文章 → {話者名: 場面の役}（「本人（店長）：」のように役が書いてあるものだけ）。"""
    return roles_of(raw.split("：", 1)[0] for raw in text.split("\n")[1:] if "：" in raw)


def display_lines(script_text):
    """SkitScope の字幕に出す行（台本の文字のまま。読み替え辞書・間は当てない）。[(話者, 字幕)]"""
    return [(sp, strip_tags(line)) for sp, line in dialogue_lines(script_text)]


def make_dialogue(text, dst, st, log=print, display=None):
    """対話のスライド。行ごとに話者の声で作り、間（dialogueGapSec）をはさんでつなぐ。timing.json を書く。
    display：台本の文章（読み替え前）。字幕（timing.json の text）はこちらの文字を使う。"""
    lines = dialogue_lines(text)
    shown = display_lines(display) if display else []
    if len(shown) != len(lines):
        shown = [(sp, strip_tags(line)) for sp, line in lines]
    if not lines:
        raise TTSError("対話の行（話者：セリフ）がありません。")
    gap = float(st.get("dialogueGapSec", 0.4))
    chars = 0
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        files, cursor = [], 0.0
        sil = Path(tmp) / "gap.mp3"
        if gap > 0:
            _silence_mp3(gap, sil)
        for i, (sp, line) in enumerate(lines):
            if not _has_voice(st, sp):
                log(f"    ⚠ 話者「{sp}」の声が決まっていないので、ナレーションの声で読みます")
            vid, speed = _voice(st, sp)
            _note_speaker_voice(st, sp, vid)
            start = cursor
            for emo, chunk in _emotion_chunks(line, st.get("emotion") or None):
                audio, c = synth(chunk, vid, speed, st, emo, log)
                chars += c
                f = Path(tmp) / f"l{i:03d}_{len(files)}.mp3"
                f.write_bytes(audio)
                files.append(f)
                cursor += duration(f)
            out.append({"speaker": sp, "text": shown[i][1], "start": round(start, 3), "end": round(cursor, 3)})
            if gap > 0 and i + 1 < len(lines):
                files.append(sil)
                cursor += gap
        _concat(files, dst)
    timing = {"audio": dst.name, "gapSec": gap, "lines": out}
    roles = dialogue_roles(display or text)
    if roles:
        timing["labels"] = roles           # 名札に出す場面の役（SkitScope。スタジオが読み込むときに使う）
    dst.with_name(dst.stem + ".timing.json").write_text(json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8")
    return chars


# ---- プロジェクト（.mmxp） ----

def project_paths(project_dir, name):
    """TTS のプロジェクトのフォルダ。動画フォルダの直下に <名前>.mmxp があればそこ（TTS UI でそう作った動画）、
    無ければ <動画フォルダ>/<名前>/。"""
    top = Path(project_dir) / f"{name}.mmxp"
    d = Path(project_dir) if top.exists() else Path(project_dir) / name
    return d, d / f"{name}.mmxp", d / "audio"


def load_project(project_dir, name):
    d, mmxp, _ = project_paths(project_dir, name)
    if mmxp.exists():
        return json.loads(mmxp.read_text(encoding="utf-8"))
    return None


def save_project(project_dir, name, st, items):
    d, mmxp, audio = project_paths(project_dir, name)
    d.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    old = load_project(project_dir, name) or {}
    data = {"version": 1, "name": name,
            "project": {"name": name, "createdAt": (old.get("project") or {}).get("createdAt", now), "updatedAt": now},
            "projectDir": str(d), "projectFilePath": str(mmxp), "audioDir": str(audio), "settings": st,
            "output": {"outputDir": str(audio), "baseName": name}, "items": items}
    write_text_atomic(mmxp, json.dumps(data, ensure_ascii=False, indent=2))
    return mmxp


def made_engine(item):
    """その音声を作ったエンジン（記録が無い古い音声は MiniMax）。"""
    return item.get("engine") or "minimax"


def made_text(item, audio_file=None):
    """その音声を作ったときの文章。generatedText → 文のタイミングのファイルに記録した文章 →
    作成済み（SUCCESS）ならその文章、の順（古い TTS UI の .mmxp には generatedText が無く、状態が IDLE のこともある）。"""
    if item.get("generatedText") is not None:
        return item["generatedText"]
    if audio_file is not None:
        t = Path(audio_file).with_name(Path(audio_file).stem + ".narration-timing.json")
        if t.exists():
            try:
                return json.loads(t.read_text(encoding="utf-8")).get("text")
            except ValueError:
                pass
    return item.get("text") if item.get("status") in ("SUCCESS", "OK") else None


def status(project_dir, name, script_path):
    """台本のスライドごとに、音声ができているか・台本が変わっていないか。"""
    proj = load_project(project_dir, name) or {}
    items = {i: it for i, it in enumerate(proj.get("items") or [], 1)}
    _, _, audio = project_paths(project_dir, name)
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    st = settings()
    out = []
    for k, it in enumerate(items_from_script(script_path), 1):
        old = items.get(k) or {}
        f = audio / f"{name}_{k:03d}.mp3"
        say, how, stale = tts_text(it, readings, entries)
        other = f.exists() and made_engine(old) != engine(st)     # 今の設定と違うエンジンで作った（作り直しは要らない。表示だけ）
        done = f.exists() and made_text(old, f) == say
        out.append({"engineChanged": other, "engine": made_engine(old) if f.exists() else None, "n": it["n"], "index": k, "kind": it["kind"], "text": it["text"], "say": say, "readingFrom": how,
                    "staleReading": stale,
                    "chars": len(strip_tags(say)), "done": done,
                    "changed": f.exists() and not done, "audio": str(f) if f.exists() else None,
                    "seconds": round(duration(f), 1) if f.exists() else None})
    return out


def audio_state(project_dir, name, script_path):
    """一覧用の軽い確認（長さは測らない）：台本が変わった音声・まだ無い音声のスライド番号。"""
    proj = load_project(project_dir, name) or {}
    items = {i: it for i, it in enumerate(proj.get("items") or [], 1)}
    _, _, audio = project_paths(project_dir, name)
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    changed, missing = [], []
    for k, it in enumerate(items_from_script(script_path), 1):
        if it["kind"] == "silent":
            continue
        f = audio / f"{name}_{k:03d}.mp3"
        if not f.exists():
            missing.append(it["n"])
        elif made_text(items.get(k) or {}, f) != tts_text(it, readings, entries)[0]:
            changed.append(it["n"])
    return {"changed": changed, "missing": missing}


def generate(project_dir, name, script_path, st=None, only=None, force=False, log=print, progress=None):
    """台本から音声を作る（できていない・台本が変わったスライドだけ。force なら全部）。
    only：作るスライドの番号（台本の「スライドN」の N）。戻り値：動画用の書き出しのフォルダ"""
    st = st or settings()
    d, mmxp, audio = project_paths(project_dir, name)
    audio.mkdir(parents=True, exist_ok=True)
    costs.set_project_if_empty(Path(project_dir) / "x")
    proj = load_project(project_dir, name) or {}
    olds = proj.get("items") or []
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    src = []
    for it in items_from_script(script_path):
        say, how, stale = tts_text(it, readings, entries)
        if stale:
            log(f"    ⚠ スライド{it['n']}：台本が変わったため、前に直した読み上げ用の文章は使いません（確認してください）")
        src.append(dict(it, text=say, display=it["text"]))
    items, total_chars, made = [], 0, 0
    todo = [it for it in src if it["kind"] != "silent"]
    if engine(st) == "voicevox":
        vv_speakers(st, log)                          # エンジンの起動と、声の名前（ログ・クレジット用）
        log(f"[音声] {name}：{len(src)}枚（VOICEVOX・声 {vv_name(st['vvVoice'])}・速さ {st['vvSpeed']}）")
        log(f"    動画のどこかに、クレジット「{vv_credits(st)}」を入れてください（VOICEVOX の決まり）")
    else:
        log(f"[音声] {name}：{len(src)}枚（{st['model']}・声 {_voice(st)[0]}・速さ {st['speed']}）")
    labels = narration_labels([it["display"] for it in src if it["kind"] == "narration"], st)
    if labels:
        log(f"    行の頭の「{'：」「'.join(sorted(labels))}：」は話者の指定として読まず、その話者の声で読みます")
    def needs(k, it):
        old = olds[k - 1] if k - 1 < len(olds) else {}
        f = audio / f"{name}_{k:03d}.mp3"
        if only is not None:          # 選んだスライドは必ず作り直す
            return it["kind"] != "silent" and it["n"] in only
        return it["kind"] != "silent" and (force or not f.exists() or made_text(old, f) != it["text"])
    # 進み具合（画面のプログレスバー）：作る文字数で数える（短いスライドと長いスライドで時間が大きく違うため）
    plan = [len(strip_tags(it["text"])) if needs(k, it) else 0 for k, it in enumerate(src, 1)]
    p_total, p_done, p_n = sum(plan) or 1, 0, sum(1 for c in plan if c)
    if progress and p_n:
        progress(0, p_total, f"0/{p_n}枚")
    for k, it in enumerate(src, 1):
        old = olds[k - 1] if k - 1 < len(olds) else {}
        f = audio / f"{name}_{k:03d}.mp3"
        rel = f"audio/{f.name}"
        rec = {"id": old.get("id") or str(uuid.uuid4()), "title": f"スライド{it['n']}", "text": it["text"],
               "enabled": True, "charCount": len(strip_tags(it["text"])), "status": old.get("status", "IDLE"),
               "error": None, "fileName": f.name, "outputPath": rel,
               "generatedAt": old.get("generatedAt"), "generatedText": made_text(old, f), "engine": made_engine(old)}
        if old.get("voices"):
            rec["voices"] = old["voices"]
        need = needs(k, it)
        if need:
            log(f"    スライド{it['n']}（{'対話' if it['kind'] == 'dialogue' else 'ナレーション'}）を作っています …")
            _USED.names = []
            _USED.who = {}
            try:
                if it["kind"] == "dialogue":
                    c = make_dialogue(it["text"], f, st, log, display=it["display"])
                else:
                    c = make_narration(it["text"], f, st, log, labels=labels)
            except Exception:
                # どんな失敗でも、まだ作っていない後ろのスライドの記録（前に作った文・エンジン）を残す。
                # 残さないと、次に作るとき「台本が変わった」と見なされ、作ってある音声まで作り直して費用がかかる
                save_project(project_dir, name, st, items + [rec] + [dict(r) for r in olds[k:len(src)]])
                raise
            total_chars += c
            made += 1
            rec.update({"status": "SUCCESS", "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                        "generatedText": it["text"], "engine": engine(st)})
            rec.pop("voices", None)
            if _USED.names:                    # クレジット用：この音声に使ったキャラクター
                rec["voices"] = list(dict.fromkeys(_USED.names))
            rec.pop("speakerVoices", None)
            if getattr(_USED, "who", None):    # 字幕の帯の名前用：話す人 → 使った声のキャラクター
                rec["speakerVoices"] = dict(_USED.who)
            _USED.names = None
            _USED.who = None
            log(f"      → {duration(f):.1f}秒・{c}文字")
            p_done += plan[k - 1]
            if progress:
                progress(p_done, p_total, f"{made}/{p_n}枚")
        elif it["kind"] == "silent":
            rec.update({"status": "OK", "generatedText": it["text"]})
        items.append(rec)
        # 途中で止まっても、できたところまで残す（後ろのスライドは前の記録のまま）
        save_project(project_dir, name, st, items + [dict(r) for r in olds[k:len(src)]])
    log(f"    音声 {made}枚を作りました（{total_chars}文字）" if made else "    作り直しが必要な音声はありませんでした")
    # エンジンを切り替えたあと、一部だけ作った：1本の動画に2つのエンジンの声が混ざっていることを知らせる
    mixed = [it["n"] for it, r in zip(src, items) if it["kind"] != "silent" and r.get("generatedText") is not None
             and made_engine(r) != engine(st)]
    if mixed:
        other = "MiniMax" if engine(st) == "voicevox" else "VOICEVOX"
        log(f"    ⚠ スライド{'・'.join(map(str, mixed))}は {other} の声のままです。声をそろえるときは、"
            "それらにチェックを入れて「チェックした音声を作り直す」を押してください")
    return export_video(project_dir, name, script_path, st, log)


# ---- 動画用の書き出し（video_export） ----

def audio_title(script_path):
    """つなげた音声のファイル名（台本の2行目のタイトル＋「_ナレーション」）。タイトルが無ければ narration。"""
    try:
        text = Path(script_path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return "narration"
    lines = [re.sub(r"[*#]", "", l).strip() for l in text.splitlines() if l.strip()]
    title = re.sub(r'[\\/:*?"<>|]', "_", lines[1]).strip().rstrip(".")[:60] if len(lines) > 1 else ""
    return f"{title}_ナレーション" if title else "narration"


def fix_dialogue_display(project_dir, name, script_path, log=print):
    """前に作った対話の timing.json の字幕が、読み替え辞書の読み（ひらがな）になっていたら、台本の文字に戻す。
    行の数が同じときだけ（時刻はそのまま）。"""
    _, _, audio = project_paths(project_dir, name)
    olds = (load_project(project_dir, name) or {}).get("items") or []
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    for k, it in enumerate(items_from_script(script_path), 1):
        if it["kind"] != "dialogue":
            continue
        tf = audio / f"{name}_{k:03d}.timing.json"
        f = audio / f"{name}_{k:03d}.mp3"
        if not tf.exists() or not f.exists():
            continue
        old = olds[k - 1] if k - 1 < len(olds) else {}
        if made_text(old, f) != tts_text(it, readings, entries)[0]:
            continue      # 音声が今の台本と違う（台本を直した後、まだ作り直していない）：字幕だけ変えるとずれる
        try:
            data = json.loads(tf.read_text(encoding="utf-8"))
        except ValueError:
            continue
        shown = display_lines(it["text"])
        lines = data.get("lines") or []
        if len(shown) != len(lines):
            continue
        changed = False
        for ln, (sp, txt) in zip(lines, shown):
            if ln.get("text") != txt:              # 話者の名前は変えない（SkitScope の人物の割り当てが外れないように）
                ln["text"], changed = txt, True
        if changed:
            tf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"    スライド{it['n']}の対話の字幕を、台本の文字に直しました（SkitScope で読み込み直してください）")


def export_video(project_dir, name, script_path, st=None, log=print):
    """TTS UI の「動画用に書き出し」と同じ timeline.json（version 2）・narration.mp3 などを作る。"""
    st = st or settings()
    fix_dialogue_display(project_dir, name, script_path, log)
    d, _, audio = project_paths(project_dir, name)
    out = d / "video_export"
    tmp = out / ".tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    sr = 48000
    lead, tail = float(st["videoLeadSec"]), float(st["videoTailSec"])
    silent_sec, fps = float(st["videoSilentSlideSec"]), float(st["videoFps"]) or 24.0
    readings, entries = load_readings(project_dir, name), load_dict(project_dir, name)
    gaps = load_gaps(project_dir, name)        # スライドごとに直した間（タイムラインのプレビューで）
    src = [dict(it, text=tts_text(it, readings, entries)[0]) for it in items_from_script(script_path)]
    slides, pcm_parts, total = [], [], 0
    zero = lambda sec: b"\x00\x00" * int(round(sec * sr))
    for k, it in enumerate(src, 1):
        if it["kind"] == "dialogue":
            slides.append({"slide": k, "kind": "dialogue", "title": f"スライド{it['n']}", "start": None, "end": None})
            continue
        start = total
        lead, tail, sec = slide_gap(gaps, it["n"], st)
        if it["kind"] == "silent":
            pcm = zero(sec)
            pcm_parts.append(pcm)
            total += len(pcm) // 2
            slides.append({"slide": k, "kind": "silent", "title": f"スライド{it['n']}",
                           "start": round6(start / sr), "end": round6(total / sr)})
            continue
        f = audio / f"{name}_{k:03d}.mp3"
        if not f.exists():
            raise TTSError(f"スライド{it['n']}の音声がありません（先に音声を作ってください）。")
        wav = tmp / f"voice_{k:03d}.wav"
        subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-i", str(f), "-ar", str(sr), "-ac", "1",
                        "-c:a", "pcm_s16le", str(wav)], check=True)
        with wave.open(str(wav), "rb") as w:
            voice = w.readframes(w.getnframes())
        pcm_parts += [zero(lead), voice, zero(tail)]
        total += (len(zero(lead)) + len(voice) + len(zero(tail))) // 2
        rec = {"slide": k, "kind": "narration", "title": f"スライド{it['n']}", "start": round6(start / sr),
               "end": round6(total / sr), "voiceSec": round6(len(voice) // 2 / sr), "audioFile": f"audio/{f.name}"}
        timing = f.with_name(f.stem + ".narration-timing.json")
        if timing.exists():
            t = json.loads(timing.read_text(encoding="utf-8"))
            if t.get("text") == it["text"] and len(t.get("sentences", [])) == count_sentences(it["text"]):
                rec["lines"] = [{"n": s["n"], "at": round6(s["start"] + lead)} for s in t["sentences"]]
            else:
                log(f"    ⚠ スライド{it['n']}：文のタイミングが台本と合わないため、文に合わせた登場は使いません")
        slides.append(rec)
    # segments：対話でないスライドの連続と、対話のスライド
    segs = []
    for s in slides:
        kind = "dialogue" if s["kind"] == "dialogue" else "slides"
        if segs and segs[-1]["kind"] == kind == "slides":
            segs[-1]["slides"].append(s["slide"])
            segs[-1]["end"] = s["end"]
        else:
            seg = {"part": len(segs) + 1, "kind": kind, "slides": [s["slide"]]}
            if kind == "slides":
                seg.update({"start": s["start"], "end": s["end"]})
            segs.append(seg)
    # つなげた音声のファイル名は動画のタイトル（台本の2行目）から：吐く息で整える_ナレーション.mp3 など
    base = audio_title(script_path)
    nwav = tmp / f"{base}.wav"
    with wave.open(str(nwav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        for p in pcm_parts:
            w.writeframes(p)
    nmp3 = tmp / f"{base}.mp3"
    subprocess.run([_ff("ffmpeg"), "-y", "-v", "error", "-i", str(nwav), "-c:a", "libmp3lame", "-b:a", "192k",
                    "-ar", str(sr), "-ac", "1", str(nmp3)], check=True)
    timeline = {"version": 2, "audio": nmp3.name, "audioWav": nwav.name, "sampleRate": sr, "fps": fps,
                "totalSec": round6(total / sr),
                "settings": {"leadSec": float(st["videoLeadSec"]), "tailSec": float(st["videoTailSec"]),
                             "silentSlideSec": silent_sec, **({"slideGaps": gaps} if gaps else {})},
                "slides": slides, "segments": segs}
    durations = [0.0 if s["start"] is None else (round(s["end"] * fps) - round(s["start"] * fps)) / fps for s in slides]
    (tmp / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    (tmp / "durations.json").write_text(json.dumps([float(f"{x:.6f}") for x in durations]), encoding="utf-8")
    (tmp / "narration.txt").write_text("\n\n".join(strip_tags(it["text"]) for it in src if it["kind"] == "narration"),
                                       encoding="utf-8")
    for fn in (nwav.name, nmp3.name, "timeline.json", "durations.json", "narration.txt"):
        old = out / fn
        if fn.endswith(".json") and old.exists() and old.read_bytes() == (tmp / fn).read_bytes():
            continue      # 中身が同じなら書き換えない（スタジオは更新時刻で「書き出し直しが要るか」を見るため）
        (tmp / fn).replace(old)
    # 前の名前（narration.mp3）は消さない：書き出し済みの Premiere の XML・プロジェクトがそれを参照している
    shutil.rmtree(tmp, ignore_errors=True)
    log(f"✅ 動画用に書き出しました：{out}（{timeline['totalSec']:.1f}秒）")
    return out


_TOKEN_RE = re.compile(TAG_RE.pattern + r"|[\s\S]")


def merge_edit(base, start, edited):
    """人が直したところだけを台本に入れる。base＝台本、start＝直す前の読み上げる音（辞書の読み替え・前の読みの修正入り）、
    edited＝直したあと。start→edited で変えたところを base に当てる（辞書や読みの修正で変わっていたところは、
    人が触っていなければ台本の文字のまま）。印は外す。"""
    import difflib
    B, D, E = (_TOKEN_RE.findall(x or "") for x in (base, start, edited))
    kept = [False] * len(D)
    ins = [[] for _ in range(len(D) + 1)]           # D[d] の前に入った文字
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, D, E, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                kept[i1 + k] = True
        else:
            ins[i1] += E[j1:j2]
    out = []
    for op, b1, b2, d1, d2 in difflib.SequenceMatcher(None, B, D, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(b2 - b1):
                out += ins[d1 + k]
                if kept[d1 + k]:
                    out.append(B[b1 + k])
            continue
        # 台本と読み上げる音が違うところ（辞書の読み替えなど）：人が触っていなければ台本の文字のまま、触っていれば直したほう
        out += ins[d1]
        touched = any(not kept[d] for d in range(d1, d2)) or any(ins[d] for d in range(d1 + 1, d2))
        if touched:
            for d in range(d1, d2):
                if d > d1:
                    out += ins[d]
                if kept[d]:
                    out.append(D[d])
        else:
            out += B[b1:b2]
    out += ins[len(D)]
    return strip_tags("".join(out))


def reading_to_script(script_path, project_dir, name, n, base, reading, start=None):
    """読み上げる音の直し（語尾を変えた・言葉を足した）を、台本にも入れる（スライド・テロップの文字も変わる）。
    印（間・感情・サウンド）は台本には入れない。印があれば、読み上げる音の直しとして残す。戻り値：{saved, keptReading}"""
    import script_edit as SE
    item = next((it for it in items_from_script(script_path) if it["n"] == int(n)), None)
    if not item or item["text"] != base:
        raise TTSError("台本が、この画面を開いたあとに変わっています。画面を読み直してから、もう一度直してください。")
    if item["kind"] not in ("narration", "dialogue"):
        raise TTSError("タイトル・章扉のスライドは、台本に入れられません（台本の画面で直してください）。")
    text = P.read_input(script_path)
    order, blocks = P.split_slides(text)
    body = [l.strip() for l in blocks[int(n)].split("\n")[1:] if l.strip()]
    if "\n".join(body) != base:          # 読まない行（（…））などが混ざっている：形が崩れないよう、ここでは直さない
        raise TTSError("このスライドの台本には、読み上げない行が入っているので、ここからは直せません（台本の画面で直してください）。")
    merged = merge_edit(base, start if start is not None else base, reading)
    new = "\n".join(l.strip() for l in merged.split("\n") if l.strip())
    if count_sentences(new) != count_sentences(base):
        raise TTSError("「。」の数が台本と違うので、台本に入れられません（文の数を変えないでください）。")
    loaded = SE.load(script_path)["slides"]
    for s in loaded:
        if s["n"] == int(n):
            s["text"] = new
    r = SE.save(script_path, [{"n": s["n"], "text": s["text"]} for s in loaded])
    kept = reading.strip() != new          # 間などの印がある：新しい台本に対する読み上げの直しとして残す
    save_reading(project_dir, name, n, new, reading if kept else None)
    return {"saved": r["saved"], "keptReading": kept}
