#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
仕上げ：スライド動画（html2video）・対話動画（SkitScope）・ナレーション・テロップを1本にまとめる
────────────────────────────────────────────────────────────────────
timeline.json の segments（part1 スライド → part2 対話 → part3 スライド …）の順に並べる。
html2video の動画とナレーション音声・テロップは「対話を抜いた時間軸」なので、
対話の動画を差し込んだぶん、後ろの part の時刻をずらす。

書き出せるもの
  - Premiere 用：Final Cut Pro 7 XML（Premiere の「読み込み」でシーケンスになる）＋ 時刻をずらした SRT
  - 1本の MP4（Canva など、動画をそのまま使う先向け）。テロップの焼き込みも選べる

テロップ（SRT）は transcribe_srt の align_srt.run_timeline で作る（台本の文言どおり、Whisper で時刻合わせ）。
ffmpeg / ffprobe が必要。
"""

import hashlib
import json
from fsutil import write_text_atomic
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

BASE = Path(__file__).resolve().parent
TRANSCRIBE_DIR = BASE / "tools" / "transcribe_srt"   # 同梱（align_srt.py だけ。キーはスタジオから渡す）

WIDTH, HEIGHT = 1920, 1080
SAMPLE_RATE = 48000
# テロップの焼き込み（スライドは下 230px をテロップ用に空けてある）
TELOP_FONT = "Yu Gothic UI"
TELOP_SIZE = 54
TELOP_OUTLINE = 4
TELOP_MARGIN_V = 70
# テロップの見た目（字幕調整の画面で変えられる。settings.json の telop_style に保存）
TELOP_STYLE_DEFAULT = {"font": TELOP_FONT, "size": TELOP_SIZE, "weight": "bolder", "color": "#FFFFFF",
                       "outlineColor": "#202020", "outline": TELOP_OUTLINE, "marginV": TELOP_MARGIN_V,
                       "box": False, "boxColor": "#000000", "boxOpacity": 60,
                       # 縁を重ねる（2本目・3本目は、その内側の縁のさらに外に足す。太さ 0 なら無し）
                       "outline2": 0, "outline2Color": "#FFFFFF", "outline3": 0, "outline3Color": "#202020",
                       # 影（ずれ・ぼかしは画面のピクセル。濃さ 0 か、ずれもぼかしも 0 なら無し）
                       "shadow": False, "shadowX": 4, "shadowY": 4, "shadowBlur": 2, "shadowColor": "#000000", "shadowOpacity": 60}
# 文字の太さ：(フォントの Bold を使うか, 文字の線を太らせる量 px, 画面に出す名前)
# フォントの Bold だけでは細いフォント（游ゴシックなど）があるので、文字と同じ色の縁を足して太らせる
TELOP_WEIGHTS = {"normal": (False, 0, "ふつう"), "bold": (True, 0, "太字"),
                 "bolder": (True, 0.6, "もっと太く"), "heavy": (True, 1.2, "極太")}
# 選べるフォント：(ASS・ブラウザで使う名前, 画面に出す名前, Windows のフォントファイル)
# 同梱フォント（assets/fonts、OFL）は PC に入っていなくても使える。焼き込みでは fontsdir で ffmpeg に渡す
FONTS_DIR = BASE / "assets" / "fonts"
BUNDLED_FONTS = [("LINE Seed JP", "LINE Seed JP", "LINESeedJP/LINESeedJP-Regular.ttf"),
                 ("LINE Seed JP ExtraBold", "LINE Seed JP（極太の字形）", "LINESeedJP/LINESeedJP-ExtraBold.ttf")]
NO_BOLD_FONTS = {"LINE Seed JP ExtraBold"}     # もともと太い字形：Bold を付けると機械的に太らせてしまうので付けない
TELOP_FONTS = [("Yu Gothic UI", "游ゴシック UI", "YuGothR.ttc"),
               ("Meiryo", "メイリオ", "meiryo.ttc"),
               ("BIZ UDPGothic", "BIZ UDPゴシック", "BIZ-UDGothicR.ttc"),
               ("UD Digi Kyokasho N-B", "UD デジタル 教科書体", "UDDigiKyokashoN-B.ttc"),
               ("MS Gothic", "MS ゴシック", "msgothic.ttc")]
EDITS_FILE = ".テロップ調整.json"        # 完成フォルダ：手で調整したテロップの記録（仕上げで上書きしないため）
WHISPER_USD_PER_MIN = 0.006
TELOP_WRAP = 24          # テロップ1行の最大文字数（全角換算。半角は0.5）。超えたら文節の切れ目で折り返す
BAND_WRAP = 32           # 字幕の帯（左寄せ）のときの1行の最大文字数（帯の右端近くまで使う）


class FinishError(Exception):
    pass


# ---- ffprobe ------------------------------------------------------------------

def _tool(name):
    exe = shutil.which(name)
    if not exe:
        raise FinishError(f"{name} が見つかりません。ffmpeg をインストールし、PATH に入れてください。")
    return exe


# ---- 動画の圧縮（GPU があれば使う） ------------------------------------------------
# 長い書き出し（仕上げ・テロップの焼き込み）だけ GPU の圧縮を使う。CPU の倍くらい速く、CPU が空くので
# 何人かが同時に書き出しても詰まりにくい。使えない・失敗したときは CPU（libx264）でやり直す。
# 環境変数 STUDIO_HWENC=0 で使わない。h264_amf などの名前を入れると、それだけを試す。
HW_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf")
_HW = {"name": None, "probed": False}
_HW_LOCK = threading.Lock()


def _hw_args(name, crf):
    return {"h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(crf), "-b:v", "0"],
            "h264_qsv": ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", str(crf)],
            "h264_amf": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                         "-qp_i", str(crf), "-qp_p", str(crf + 2)]}[name]


def hw_encoder():
    """この PC で使える GPU の圧縮の名前（無ければ None）。最初の1回だけ小さく試して覚える。"""
    with _HW_LOCK:
        if _HW["probed"]:
            return _HW["name"]
        _HW["probed"] = True
        want = os.environ.get("STUDIO_HWENC", "").strip()
        if want == "0":
            return None
        for name in ([want] if want in HW_ENCODERS else HW_ENCODERS):
            try:
                r = subprocess.run([_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=black:s=640x360:r=30:d=0.5",
                                    "-pix_fmt", "yuv420p", *_hw_args(name, 20), "-f", "null", "-"],
                                   capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired, FinishError):
                continue
            if r.returncode == 0:
                _HW["name"] = name
                break
        return _HW["name"]


def h264_args(crf, hw=True):
    """映像の圧縮の指定。hw=False か GPU が無ければ CPU（libx264）。"""
    name = hw_encoder() if hw else None
    return _hw_args(name, crf) if name else ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf)]


def hw_failed(log=print):
    """GPU の圧縮で書き出せなかった：このあとは CPU だけで書き出す。"""
    with _HW_LOCK:
        if _HW["name"]:
            log(f"    GPU（{_HW['name']}）で書き出せなかったので、CPU で書き出し直します")
        _HW["name"] = None


def _encode(cmd, cwd, dur, label, log):
    """ffmpeg を動かして、進み具合を5%ごとに知らせる。(終了コード, エラーの文)"""
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")
    errs = []
    t = threading.Thread(target=lambda: errs.append(proc.stderr.read()), daemon=True)
    t.start()                          # エラーの文を別に読む（溜まって ffmpeg が止まらないように）
    last = -1
    for line in proc.stdout:
        m = re.match(r"out_time_us=(\d+)", line.strip())
        if m and dur:
            pct = min(int(int(m.group(1)) / 1e6 / dur * 100), 100)
            if pct // 5 > last // 5:
                log(f"    {label} … {pct}%")
                last = pct
    rc = proc.wait()
    t.join()
    return rc, "".join(errs)


def probe(path):
    """動画・音声の長さ（秒）と、音声・映像を持っているか。"""
    r = subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise FinishError(f"動画を読めません：{Path(path).name}\n{r.stderr.strip()[:300]}")
    d = json.loads(r.stdout or "{}")
    kinds = [s.get("codec_type") for s in d.get("streams", [])]
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration": float(d.get("format", {}).get("duration") or 0),
            "audio": "audio" in kinds, "video": "video" in kinds,
            "width": v.get("width"), "height": v.get("height")}


WAVE_RATE = 50          # 波形の細かさ（1秒あたりの点の数）


def audio_peaks(path, rate=WAVE_RATE):
    """字幕調整のタイムラインに描く音の波形。1/rate 秒ごとの音の大きさ（0〜100）のリスト。"""
    sr = 8000
    r = subprocess.run([_tool("ffmpeg"), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "s16le", "-"], capture_output=True)
    if r.returncode != 0:
        raise FinishError("音を読めませんでした：" + r.stderr.decode("utf-8", "replace")[-300:])
    import array
    a = array.array("h")
    a.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    if sys.byteorder != "little":
        a.byteswap()
    step = sr // rate
    peaks = [max(max(a[i:i + step]), -min(a[i:i + step])) for i in range(0, len(a) - step + 1, step)]
    top = sorted(peaks)[int(len(peaks) * 0.995)] if peaks else 0       # ごく一部の大きな音に引っぱられないように
    top = max(top, 1)
    return [min(100, round(100 * (p / top) ** 0.7)) for p in peaks]   # 小さい声も見えるよう少し持ち上げる


# ---- ピクセル比の書き方を直す（Premiere 対策） ------------------------------------------
# スタジオ（Edge のアプリ窓）の html2video / SkitScope は、H.264 にピクセル比を「拡張形式（255）」で書く。
# 値は 1:1 なのに、Premiere はこれを正しく扱えず、映像が約1.78倍に拡大されてしまう。
# 映像はそのままで、書き方だけ標準（1:1）に差し替えれば直る（2026-10-11 KJ が Premiere で確認）。

def needs_sar_fix(path):
    """H.264 のピクセル比が拡張形式（aspect_ratio_idc=255）で書かれているか。"""
    r = subprocess.run([_tool("ffmpeg"), "-hide_banner", "-loglevel", "debug", "-i", str(path), "-map", "0:v:0",
                        "-c", "copy", "-bsf:v", "trace_headers", "-frames:v", "1", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"aspect_ratio_idc\s+\S+\s*=\s*(\d+)", r.stderr)
    return bool(m and m.group(1) == "255")


def fix_sar(src, dst):
    """ピクセル比の書き方を標準（1:1）に差し替えたコピーを作る（映像・音声は作り直さない）。"""
    dst = Path(dst)
    tmp = dst.with_name("." + dst.stem + ".part.mp4")     # 隠しファイル名：一覧・担当の「変わった」に数えない
    r = subprocess.run([_tool("ffmpeg"), "-y", "-v", "error", "-i", str(src), "-map", "0", "-c", "copy",
                        "-bsf:v", "h264_metadata=sample_aspect_ratio=1/1", "-movflags", "+faststart", str(tmp)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise FinishError(f"動画のピクセル比を直せませんでした：{Path(src).name}\n{r.stderr.strip()[:300]}")
    tmp.replace(dst)
    return dst


def premiere_safe(path, material_dir, log=print):
    """Premiere で拡大されない動画のパス。直す必要があれば 動画素材\ に直したコピーを作ってそれを返す。"""
    path = Path(path)
    if not needs_sar_fix(path):
        return path
    material_dir = Path(material_dir)
    material_dir.mkdir(parents=True, exist_ok=True)
    dst = material_dir / f"{path.stem}_ピクセル比修正.mp4"
    if not dst.exists() or dst.stat().st_mtime < path.stat().st_mtime:
        fix_sar(path, dst)
        log(f"    {path.name}：Premiere で拡大されないよう、ピクセル比を直したコピーを使います（{dst.name}）")
    return dst


# ---- テロップ（transcribe_srt を使う） ------------------------------------------------

def telop_path(timeline_path):
    """timeline.json と同じフォルダの narration_telop.srt（align_srt の既定の名前）。"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    stem = Path(tl.get("audio", "narration")).stem
    p = Path(timeline_path).parent / f"{stem}_telop.srt"
    old = Path(timeline_path).parent / "narration_telop.srt"     # 音声の名前を変える前に作ったテロップ
    return old if not p.exists() and old.exists() else p


def telop_cost(timeline_path):
    """テロップの費用。12/9 から Whisper を使わないので 0（文の時刻と音声の間(ま)で合わせる）"""
    return 0.0


def _align_srt():
    if str(TRANSCRIBE_DIR) not in sys.path:
        sys.path.insert(0, str(TRANSCRIBE_DIR))
    import align_srt
    align_srt.MAX_LINE_CHARS = TELOP_WRAP
    return align_srt


BAND_TAIL_MIN = 8         # 字幕の帯：右端まで詰めたとき、最後の行がこれより短ければ1行目から少し回す（ぽつんと残さない）


def rewrap(entries, width=None):
    """テロップを TELOP_WRAP 文字（width があればその文字数）で折り返し直す（前に別の文字数で作ったテロップも揃える）。
    width を渡したとき（字幕の帯）は、1行目から右端近くまで詰める。ただし最後の行が BAND_TAIL_MIN 文字より短く
    なるときだけ、1行目を少し短くして最後の行に回す（「〜いる」だけの行がぽつんと残らないように）。"""
    try:
        a = _align_srt()
    except ImportError:
        return entries
    if not width:
        return [(s, e, a.wrap_text(t.replace("\n", ""))) for s, e, t in entries]
    import math
    out = []
    try:
        for s, e, t in entries:
            t = t.replace("\n", "")
            a.MAX_LINE_CHARS = width
            r = a.wrap_text(t)                                   # まず右端まで詰める
            lines = r.split("\n")
            if len(lines) > 1 and a._text_width(lines[-1]) < BAND_TAIL_MIN:
                # 最後の行が短すぎる：1行の上限を少しずつ下げ、行の数を増やさずに最後の行が十分の長さになる
                # いちばん長い詰め方を探す（半分ずつにはしない。1行目はなるべく右端まで使う）
                k = len(lines)
                for w in range(width - 1, math.ceil(a._text_width(t) / k) - 1, -1):
                    a.MAX_LINE_CHARS = w
                    bl = a.wrap_text(t).split("\n")
                    if len(bl) > k:
                        break
                    if a._text_width(bl[-1]) >= BAND_TAIL_MIN:
                        r = "\n".join(bl)
                        break
            out.append((s, e, r))
    finally:
        a.MAX_LINE_CHARS = TELOP_WRAP
    return out


def script_display(script_path, timeline_path=None):
    """テロップに出す台本の文：{timeline のスライド番号: [文, ...]}（読み替え辞書などを通す前の文字）。
    timeline_path を渡すと、音声が今の台本から作られたスライドだけにする（台本をあとで直したのに音声を
    作り直していないスライドは、話していない言葉が出てしまうので、読み上げた文章のままにする）。"""
    import tts
    norm = lambda t: re.sub(r"\s", "", tts.strip_tags(t or ""))
    readings, d = {}, None
    if timeline_path:
        d = Path(timeline_path).parent.parent
        try:
            readings = json.loads((d / tts.READING_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            readings = {}
        entries = tts.load_dict_in(d)          # 共通＋この動画の辞書（音声を作ったときと同じ）
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig")) if timeline_path else {}
    audio_of = {s.get("slide"): s.get("audioFile") for s in tl.get("slides", [])}
    quotes = tts.settings().get("readQuotes", True)
    out = {}
    for k, it in enumerate(tts.items_from_script(script_path), 1):
        if it["kind"] != "narration":
            continue
        if d is not None:
            r = readings.get(str(it["n"])) or {}
            expected = r["reading"] if r.get("reading") and r.get("base") == it["text"] else tts.apply_dict(it["text"], entries)
            if not quotes:                   # 「」を外して読んだ音声（tts.tts_text と同じ扱い）
                expected = tts.drop_quotes(expected)
            try:
                a = d / audio_of.get(k, "")
                spoken = json.loads(a.with_name(a.stem + ".narration-timing.json").read_text(encoding="utf-8")).get("text")
            except (OSError, ValueError, TypeError):
                spoken = None
            if spoken is None or norm(spoken) != norm(expected):
                continue
        out[k] = [tts.strip_tags(x).strip() for x in tts.sentences(it["text"])]
    return out


# テロップを長めに出す（12/8 のチームの声：「、」ごとに短く変わり続けると、ずっと字幕を見ていないといけない）。
# align_srt は「、」「。」ごとの短いテロップを作るので、それを数語ずつまとめ、文と文の間も消さずに出しておく。
TELOP_GROUP_CHARS = 40       # 1枚にまとめる文字数の目安（2行に収まるくらい。1行 TELOP_WRAP 文字）
TELOP_JOIN_GAP = 1.0         # 前のテロップとの間がこれ以下なら、同じ1枚にまとめてよい（文と文の間。スライドの変わり目は分ける）
TELOP_CUT_BEFORE = 1.0       # スライドが切り替わる（カット）この秒数前に消す（話し終わるのがもっと遅ければ、話し終わるまで）
_TELOP_SPEAKER = re.compile(r"^[^\s：:、。]{1,16}[：:]")     # 「めたん：」で始まる＝話す人が変わる


def slide_cuts(timeline_path):
    """スライドの切り替わり（カット）の時刻と、動画の終わり：([時刻, ...], 終わり)。テロップと同じ時間軸（対話を抜いた時間軸）。"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    starts = sorted(float(s["start"]) for s in tl.get("slides", []) if s.get("start") is not None)
    return starts[1:], float(tl.get("totalSec") or 0) or None


def lengthen_telop(entries, cuts=(), total=None):
    """[(出る, 消える, 文字)] → まとめて長めにしたもの。
    文ごとに、2行に収まるくらいまでまとめる（長い文は同じくらいの長さに分ける）。短い文が続くときは、
    話す人が同じで間が短ければ、文ごと1枚にまとめる。話す人が変わるところ・スライドの変わり目では分ける。
    次のテロップが出るまで出しておく。次がスライドの切り替わり（cuts）のあとなら、切り替わりの1秒前に消す。"""
    cuts = sorted(cuts)
    cut_after = lambda t: next((c for c in cuts if c > t + 1e-6), total)     # t のあとの最初の切り替わり（無ければ動画の終わり）
    import math
    # 1) 文に分ける：文の中の区切りは、前のテロップの終わり＝次の出だし（align_srt がそう作る）
    sents = []
    for a, b, t in entries:
        t = t.replace("\n", "")
        s = sents[-1] if sents else None
        if s is None or a - s[-1][1] > 0.05 or _TELOP_SPEAKER.match(t):
            sents.append([(a, b, t)])
        else:
            s.append((a, b, t))
    # 2) 1つの文を、TELOP_GROUP_CHARS に収まるように、同じくらいの長さに分ける
    chunks = []          # [出る, 消える, 文字, 文の全部か, 話す人が変わる]
    for s in sents:
        n_chars = sum(len(t) for _, _, t in s) + len(s) - 1
        k = max(1, math.ceil(n_chars / TELOP_GROUP_CHARS))
        target = n_chars / k
        start, cur = len(chunks), None
        for a, b, t in s:
            if cur is not None and (len(cur[2]) + 1 + len(t) > TELOP_GROUP_CHARS
                                    or (len(cur[2]) >= target and len(chunks) - start < k - 1)):
                chunks.append(cur)
                cur = None
            if cur is None:
                cur = [a, b, t]
            else:
                cur[1], cur[2] = b, cur[2] + "　" + t
        chunks.append(cur)
        whole = len(chunks) - start == 1
        for j, c in enumerate(chunks[start:]):
            c += [whole, j == 0 and bool(_TELOP_SPEAKER.match(s[0][2]))]
    # 3) 文1つで1枚の短いものが続くときは、まとめる
    groups = []
    for c in chunks:
        g = groups[-1] if groups else None
        if (g is not None and g[3] and c[3] and not c[4] and c[0] - g[1] <= TELOP_JOIN_GAP
                and len(g[2]) + 1 + len(c[2]) <= TELOP_GROUP_CHARS
                and cut_after(g[0]) == cut_after(c[0])):            # スライドをまたいでまとめない
            g[1], g[2] = c[1], g[2] + "　" + c[2]
        else:
            groups.append(list(c))
    # 4) 次のテロップが出るまで出しておく。次がスライドの切り替わりのあとなら、切り替わりの1秒前まで
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0] if i + 1 < len(groups) else None
        cut = cut_after(g[0])
        if nxt is not None and (cut is None or nxt <= cut + 1e-6):
            g[1] = max(g[1], nxt)                         # 同じスライドの中：次のテロップまで
        elif cut is not None:
            g[1] = min(max(g[1], cut - TELOP_CUT_BEFORE), cut)   # 切り替わりの1秒前（話し終わるのが遅ければ話し終わりまで。切り替わりは越えない）
            if nxt is not None:
                g[1] = min(g[1], nxt)
    return [(g[0], g[1], g[2]) for g in groups]


def make_telop(timeline_path, api_key=None, log=print, script_path=None):
    """台本どおりのテロップ（SRT）を作る。transcribe_srt の align_srt を呼ぶ。
    12/9 から Whisper（AI の聞き取り）を使わない：文の出だし・終わりは音声を作ったときの記録（確定値）、
    文の中の「、」の区切りは文字数で按分して、音声の間(ま)に合わせる。費用はかからない。
    （whisper-1 は 2027-02-26 に提供が終わり、後継のモデルは単語ごとの時刻を返さない。
    5本の見本で比べると、文の中の区切り 258 か所のうち 248 か所は Whisper と同じ時刻だった）
    api_key は前との互換のために残している（使わない）。"""
    if not (TRANSCRIBE_DIR / "align_srt.py").exists():
        raise FinishError(f"テロップ作成のプログラムが見つかりません：{TRANSCRIBE_DIR}")
    try:
        align_srt = _align_srt()
    except ImportError as e:
        raise FinishError(f"テロップ作成に必要なライブラリがありません（{e}）。pip install openai を実行してください。")
    out = telop_path(timeline_path)
    try:
        display = script_display(script_path, timeline_path) if script_path and Path(script_path).exists() else None
        if display:
            log("    テロップには台本の文字を使います（読み替え辞書などは音声だけ）")
        align_srt.run_timeline(Path(timeline_path), out, None, log=log, display=display)
        cuts, total = slide_cuts(timeline_path)
        entries = lengthen_telop(read_srt(out), cuts, total)
        write_srt([(a, b, align_srt.wrap_text(t)) for a, b, t in entries], out)
        log(f"    テロップは数語ずつまとめて、長めに出します（{len(entries)}枚）")
    except SystemExit as e:           # align_srt は失敗すると sys.exit する
        raise FinishError(str(e))
    return out


# ---- SRT ----------------------------------------------------------------------

def _srt_time(t):
    t = max(t, 0)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _parse_time(s):
    h, m, rest = s.strip().replace(".", ",").split(":")
    sec, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def read_srt(path):
    """[(開始秒, 終了秒, テキスト)]"""
    text = Path(path).read_text(encoding="utf-8-sig")
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        i = next((k for k, l in enumerate(lines) if "-->" in l), None)
        if i is None:
            continue
        a, b = lines[i].split("-->")
        out.append((_parse_time(a), _parse_time(b), "\n".join(lines[i + 1:]).strip()))
    return out


def write_srt(entries, path):
    lines = []
    for k, (a, b, t) in enumerate(entries, 1):
        lines += [str(k), f"{_srt_time(a)} --> {_srt_time(b)}", t, ""]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


# ---- テロップの見た目・手で調整したテロップ ----------------------------------------------

def available_fonts():
    """入っているフォントだけ [(名前, 画面に出す名前)]。"""
    import os
    dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    return [(n, label) for n, label, f in TELOP_FONTS if any((d / f).exists() for d in dirs)] \
        + [(n, label) for n, label, f in BUNDLED_FONTS if (FONTS_DIR / f).exists()]


def font_ratio(path):
    """フォントファイルの行の高さ（em に対する比）。ffmpeg（libass）は OS/2 の winAscent+winDescent を
    文字の大きさに合わせるので、プレビューも同じ比で大きさを決める（ブラウザは hhea を使うため、ずれるフォントがある）。"""
    import struct
    try:
        b = Path(path).read_bytes()
        n = struct.unpack(">H", b[4:6])[0]
        t = {}
        for i in range(n):
            tag, _, off, _ = struct.unpack(">4sIII", b[12 + 16 * i:28 + 16 * i])
            t[tag] = off
        upem = struct.unpack(">H", b[t[b"head"] + 18:t[b"head"] + 20])[0]
        wa, wd = struct.unpack(">HH", b[t[b"OS/2"] + 74:t[b"OS/2"] + 78])
        return round((wa + wd) / upem, 4)
    except Exception:
        return None


def bundled_ratios():
    return {n: r for n, _, f in BUNDLED_FONTS if (FONTS_DIR / f).exists() and (r := font_ratio(FONTS_DIR / f))}


def _hex(v, default):
    return v.upper() if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) else default


def clean_style(s):
    """画面から来た見た目を、使える値にそろえる。"""
    d = dict(TELOP_STYLE_DEFAULT)
    s = s or {}

    def num(k, lo, hi):
        try:
            d[k] = max(lo, min(hi, round(float(s[k]))))
        except (KeyError, TypeError, ValueError):
            pass
    num("size", 24, 120)
    num("outline", 0, 12)
    num("marginV", 0, 400)
    num("boxOpacity", 0, 100)
    num("outline2", 0, 12)
    num("outline3", 0, 12)
    num("shadowX", -20, 20)
    num("shadowY", -20, 20)
    num("shadowBlur", 0, 20)
    num("shadowOpacity", 0, 100)
    if isinstance(s.get("font"), str) and s["font"] in [n for n, _, _ in TELOP_FONTS + BUNDLED_FONTS]:
        d["font"] = s["font"]
    if s.get("weight") in TELOP_WEIGHTS:
        d["weight"] = s["weight"]
    elif "bold" in s:                     # 前の形（太字のオン・オフ）
        d["weight"] = "bold" if s["bold"] else "normal"
    if "box" in s:
        d["box"] = bool(s["box"])
    if "shadow" in s:                     # ドロップシャドウのオン・オフ
        d["shadow"] = bool(s["shadow"])
    for k in ("color", "outlineColor", "boxColor", "outline2Color", "outline3Color", "shadowColor"):
        d[k] = _hex(s.get(k), d[k])
    return d


def telop_style():
    try:
        sys.path.insert(0, str(BASE))
        import llm
        return clean_style(llm.load_settings().get("telop_style"))
    except Exception:
        return dict(TELOP_STYLE_DEFAULT)


# 字幕の帯がある画面の形（A・B）で「全部の動画で共通」にした見た目。帯の無い画面の見た目（telop_style）とは別に持つ
# （帯の上は濃い字、帯の無い画面は白い字に縁、と向きが違うため。12/18：前は帯の画面で保存しても、書き出しで帯のはじめの見た目に戻っていた）
def telop_band_style():
    try:
        sys.path.insert(0, str(BASE))
        import llm
        s = llm.load_settings().get("telop_style_band")
        return clean_style(s) if s else None
    except Exception:
        return None


def save_telop_style(style, band=False):
    sys.path.insert(0, str(BASE))
    import llm
    st = clean_style(style)
    llm.update_settings(lambda data: data.__setitem__("telop_style_band" if band else "telop_style", st))
    return st


def global_style(finish_dir=None):
    """「全部の動画で共通」の見た目（この動画の画面の形に合わせて：帯があれば帯の共通の見た目）。"""
    sc = screen_of(finish_dir) if finish_dir else None
    if sc:
        return telop_band_style() or band_style(sc)
    return telop_style()


# この動画だけの見た目（字幕調整の画面で「この動画だけ」を選んだとき）。完成フォルダに置き、あれば全体の設定より優先する
VIDEO_STYLE_FILE = ".テロップの見た目.json"


def video_style(finish_dir):
    """この動画だけの見た目（無ければ None）。finish_dir：完成フォルダ"""
    try:
        return clean_style(json.loads((Path(finish_dir) / VIDEO_STYLE_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def save_video_style(finish_dir, style):
    """この動画だけの見た目を保存する。style が None なら消す（全体の設定に戻す）。戻り値：使う見た目"""
    f = Path(finish_dir) / VIDEO_STYLE_FILE
    if style is None:
        f.unlink(missing_ok=True)
        return global_style(finish_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    s = clean_style(style)
    write_text_atomic(f, json.dumps(s, ensure_ascii=False, indent=2))
    return s


def effective_style(finish_dir=None):
    """この動画で使う見た目：この動画だけの見た目があればそれ、無ければ全体の設定。
    字幕の帯がある画面の形（A・B）で、この動画だけの見た目が無いときは、帯の上で読みやすい見た目（濃い字・縁なし）。"""
    vs = video_style(finish_dir) if finish_dir else None
    if vs:
        return vs
    return global_style(finish_dir)


# ---- 画面の形（12/9） -------------------------------------------------------------
# band：A　スライドを縮めて上に置き、下に字幕の帯（背景・帯の色はテーマから）
# overlay：B　スライドは全画面（下を空けて作る）、下に字幕の帯を重ねる
# 字幕は帯の中に左寄せで出す（12/11：ニュース風。左に話す人の色の柱、名前を上に小さく。名前は動画ごとにオン・オフ）。
# 形は slides.json の "screen" に持ち、書き出した動画の形は
# 完成フォルダの SCREEN_FILE に残す（字幕調整の画面での焼き込みも、同じ位置・見た目にするため）
SCREENS = {
    "band": {"label": "スライド＋字幕の帯", "slide": (224, 24, 1472, 828), "frame": 4,
             "band": (872, 208), "line": 0, "opacity": 1.0},
    "overlay": {"label": "スライドを全画面・字幕の帯を重ねる", "band": (872, 208), "line": 3, "opacity": 0.94},
}
DEFAULT_SCREEN = "band"
SCREEN_FILE = ".画面の形.json"
# 帯の中の字幕の並び（1920×1080 のピクセル）：左の色の柱と、字幕の書き出しの位置
BAND_BAR_X, BAND_BAR_W, BAND_BAR_PAD = 96, 14, 26
BAND_TEXT_X = 140
BAND_NAME_RATIO = 0.6        # 名前の字の大きさ（字幕の字に対する割合）


def _mix(hexcolor, other, k):
    """2つの色を混ぜる（k：other の割合 0〜1）。"""
    a = [int(hexcolor[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * k):02X}" for x, y in zip(a, b))


def screen_layout(screen, theme=None):
    """画面の形の寸法と色（None：帯なし＝前の作り）。theme：テーマの名前（色をテーマから決める）"""
    if screen not in SCREENS:
        return None
    sys.path.insert(0, str(BASE))
    try:
        import render
        c = render.load_theme(theme or render.DEFAULT_THEME)["colors"]
    except Exception:
        c = {}
    base = _hex(c.get("accent2"), "#2747A6")
    lay = {"screen": screen, **SCREENS[screen],
           "bg": _mix(base, "#FFFFFF", 0.93), "frameColor": _mix(base, "#FFFFFF", 0.78),
           "bandColor": "#FFFFFF", "lineColor": _mix(base, "#FFFFFF", 0.6),
           "barColor": base, "ink": "#262626", "names": telop_names_default()}
    y, h = lay["band"]
    lay["textY"] = y + h // 2
    return lay


def telop_names_default():
    """帯の字幕に話す人の名前を出すか（はじめの値。動画ごとに字幕調整の画面で変えられる）"""
    try:
        sys.path.insert(0, str(BASE))
        import llm
        v = llm.load_settings().get("telop_names")
        return True if v is None else bool(v)
    except Exception:
        return True


def screen_of(finish_dir):
    """書き出した動画の画面の形（完成フォルダの SCREEN_FILE。無ければ None＝帯なし）"""
    try:
        d = json.loads((Path(finish_dir) / SCREEN_FILE).read_text(encoding="utf-8"))
        return d if d.get("screen") in SCREENS else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_screen(finish_dir, lay, keep_names=True):
    """keep_names：前に書き出したときの「名前を出す・出さない」を引き継ぐ（字幕調整の画面で変えたもの）"""
    f = Path(finish_dir) / SCREEN_FILE
    if not lay:
        f.unlink(missing_ok=True)
        return
    prev = screen_of(finish_dir) if keep_names else None
    if prev and "names" in prev:
        lay = {**lay, "names": bool(prev["names"])}
    f.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(f, json.dumps(lay, ensure_ascii=False, indent=1))


def set_screen_names(finish_dir, on):
    """帯の字幕に話す人の名前を出すか（この動画だけ）。帯の無い動画なら False を返す"""
    lay = screen_of(finish_dir)
    if not lay:
        return False
    lay["names"] = bool(on)
    write_text_atomic(Path(finish_dir) / SCREEN_FILE, json.dumps(lay, ensure_ascii=False, indent=1))
    return True


def band_style(lay):
    """帯の上の字幕のはじめの見た目：全体の設定の字・太さのまま、色は濃い字にして縁・影・後ろの四角をなくす。"""
    s = dict(telop_style())
    s.update({"size": 66, "color": lay.get("ink", "#262626"), "outline": 0, "outline2": 0, "outline3": 0,
              "shadow": False, "box": False})
    return clean_style(s)


def screen_filter(lay):
    """ffmpeg のフィルタ：1920×1080 の映像を、画面の形にする。"""
    y, h = lay["band"]
    line = (f",drawbox=x=0:y={y}:w={WIDTH}:h={lay['line']}:color={lay['lineColor']}:t=fill"
            if lay.get("line") else "")
    band = f"drawbox=x=0:y={y}:w={WIDTH}:h={h}:color={lay['bandColor']}@{lay['opacity']:g}:t=fill{line}"
    if "slide" not in lay:
        return band
    x, sy, w, sh = lay["slide"]
    fr = lay.get("frame") or 0
    frame = (f"drawbox=x={x - fr}:y={sy - fr}:w={w + 2 * fr}:h={sh + 2 * fr}:color={lay['frameColor']}:t={fr},"
             if fr else "")
    return (f"scale={w}:{sh},pad={WIDTH}:{HEIGHT}:{x}:{sy}:color={lay['bg']},{frame}{band}")


# テロップ1行ごとの見た目（字幕調整の画面で「選んだテロップだけ」変えたもの）。SRT の横に置く。
# 行の番号は直すとずれるので、文字と出る時間で結びつける（仕上げでずらしても、文字が同じなら残る）
def block_styles_path(srt):
    srt = Path(srt)
    return srt.with_name("." + srt.name[: -len(".srt")] + "の見た目.json")


def clean_block_style(ov):
    """テロップ1行だけの見た目：変えたところだけ残す（使えない値は捨てる）。"""
    if not isinstance(ov, dict) or not ov:
        return None
    full = clean_style(ov)
    keep = {k: full[k] for k in ov if k in TELOP_STYLE_DEFAULT}
    return keep or None


def speakers_path(srt):
    srt = Path(srt)
    return srt.with_name("." + srt.name[: -len(".srt")] + "の話す人.json")


def save_speakers(srt, entries, who, colors):
    """掛け合いのテロップの、行ごとの話す人（帯の字幕の名前と柱の色に使う）。話す人がいなければ消す。"""
    f = speakers_path(srt)
    rows = [{"a": round(e[0], 3), "b": round(e[1], 3), "w": w, "c": colors.get(w)}
            for e, w in zip(entries, who) if w]
    if not rows:
        f.unlink(missing_ok=True)
        return
    write_text_atomic(f, json.dumps(rows, ensure_ascii=False, indent=1))


def load_speakers(srt):
    try:
        rows = json.loads(speakers_path(srt).read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict) and r.get("w")]
    except (OSError, ValueError, TypeError):
        return []


def speakers_for(srt, entries):
    """テロップの行ごとの話す人 [(名前, 色) or None]。字幕調整の画面で文字や時間を直しても、
    いちばん長く重なる元の行の人にする（重ならない行は、前の行の人のまま）。"""
    rows = load_speakers(srt)
    if not rows:
        return [None] * len(entries)
    out, cur = [], None
    for e in entries:
        a, b = e[0], e[1]
        best, over = None, 0.0
        for r in rows:
            o = min(b, r["b"]) - max(a, r["a"])
            if o > over:
                best, over = r, o
        if best:
            cur = (best["w"], _hex(best.get("c"), "#1F2430"))
        out.append(cur)
    return out


def save_block_styles(srt, entries):
    """entries：[(出る, 消える, 文字, 見た目 or None)]。1つも無ければファイルを消す。"""
    rows = [{"a": round(e[0], 3), "t": e[2], "s": e[3]} for e in entries if len(e) > 3 and e[3]]
    f = block_styles_path(srt)
    if not rows:
        f.unlink(missing_ok=True)
        return
    write_text_atomic(f, json.dumps(rows, ensure_ascii=False, indent=1))


def with_block_styles(srt, entries):
    """SRT から読んだ [(出る, 消える, 文字)] に、テロップ1行ごとの見た目を4つ目として付ける（無い行は None）。
    同じ文字の行が2つ以上あるときは、出る時間がいちばん近いものに付ける。"""
    try:
        rows = json.loads(block_styles_path(srt).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    out, used = [], set()
    for a, b, t, *_ in entries:
        best = None
        for k, r in enumerate(rows):
            if k in used or not isinstance(r, dict) or r.get("t") != t:
                continue
            d = abs(float(r.get("a") or 0) - a)
            if best is None or d < best[0]:
                best = (d, k)
        ov = None
        if best is not None:
            used.add(best[1])
            ov = clean_block_style(rows[best[1]].get("s"))
        out.append((a, b, t, ov))
    return out


def _edits_path(srt):
    return Path(srt).parent / EDITS_FILE


def load_edits(srt):
    try:
        return json.loads(_edits_path(srt).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark_edited(srt, duration=None):
    """手で調整した、という記録。どのテロップ（作った元）・どの長さの動画に合わせたかも残す。"""
    srt = Path(srt)
    edits = load_edits(srt)
    rec = edits.get(srt.name) or {}
    rec.update({"savedAt": time.time()})
    if duration is not None:
        rec["duration"] = round(float(duration), 3)
    edits[srt.name] = rec
    write_text_atomic(_edits_path(srt), json.dumps(edits, ensure_ascii=False, indent=1))


def _note_source(srt, source, duration):
    """仕上げで書いた SRT の元（Whisper で作ったテロップ）と動画の長さを記録する。手の調整は消える。"""
    srt = Path(srt)
    edits = load_edits(srt)
    edits[srt.name] = {"source": str(source), "sourceMtime": Path(source).stat().st_mtime,
                       "duration": round(float(duration), 3)}
    write_text_atomic(_edits_path(srt), json.dumps(edits, ensure_ascii=False, indent=1))


MIX_FILE = ".仕上げの音.json"            # 完成フォルダ：テロップなしの MP4 に入れた BGM・声の音量の記録


def record_mix(mp4, bgm, narration_gain, inputs=None, scenes=None, transition="?"):
    """テロップなしの MP4 に入れた音の設定を記録する（字幕調整の画面で、変わったら組み立て直すため）。
    inputs：作るのに使った素材（{名前: パス}）。あとで素材が変わったか（書き出し直しが要るか）を調べるのに使う。
    動画フォルダの中の素材は、動画フォルダからの相対の位置で覚える（動画フォルダの名前を変えても追えるように）。"""
    mp4 = Path(mp4)
    f = mp4.parent / MIX_FILE
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    proj = mp4.parent.parent.resolve()
    ins = {}
    for k, v in (inputs or {}).items():
        if v and Path(v).exists():
            rp = Path(v).resolve()
            ins[k] = {"path": str(rp), "mtime": rp.stat().st_mtime}
            if proj in rp.parents:
                ins[k]["rel"] = str(rp.relative_to(proj))
    data[mp4.name] = {"bgm": bgm, "narrationGain": narration_gain, "mtime": mp4.stat().st_mtime, "inputs": ins}
    if transition != "?":      # 仕上げでかけたスライドの切り替え（None：スライドの動画に切り替えが入っていて足していない）
        data[mp4.name]["slideTransition"] = transition
    if scenes:      # スライドごとの、完成の動画での時刻（字幕調整の画面で「いまスライド何枚目か」を出す）
        data[mp4.name]["scenes"] = scenes
    write_text_atomic(f, json.dumps(data, ensure_ascii=False, indent=1))


def _scene_kinds(timeline_path):
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    return tl, {s["slide"]: s.get("kind") or "narration" for s in tl.get("slides", [])}


def scenes_from_plan(plan, timeline_path):
    """[[スライド番号, 出る, 消える, 種類]]（完成の動画の時間軸。対話を差し込んだぶんもずらしてある）"""
    try:
        _, kinds = _scene_kinds(timeline_path)
        times = slide_times(plan, timeline_path)
    except Exception:
        return None
    return [[n, round(a, 3), round(b, 3), kinds.get(n, "narration")] for n, (a, b) in sorted(times.items())]


def scenes_of(mp4):
    """字幕調整の画面用：完成の動画のスライドごとの時刻。書き出したときの記録があればそれ。
    無ければ（前に書き出した動画）、対話の無い動画に限って timeline.json から作る（対話があると時刻がずれるため出さない）。"""
    mix = load_mix(mp4)
    if not mix:
        return None
    if mix.get("scenes"):
        return mix["scenes"]
    tl_in = (mix.get("inputs") or {}).get("音声（timeline）") or {}
    p = Path(mp4).parent.parent / tl_in["rel"] if tl_in.get("rel") else Path(tl_in.get("path") or "-")
    try:
        tl, kinds = _scene_kinds(p)
    except Exception:
        return None
    if any(s.get("kind") == "dialogue" for s in tl.get("segments") or []):
        return None
    return [[s["slide"], round(float(s["start"]), 3), round(float(s["end"]), 3), kinds.get(s["slide"], "narration")]
            for s in tl.get("slides", []) if s.get("start") is not None]


def load_mix(mp4):
    """記録した音の設定。MP4 が記録の後に作り直されていたら（別の方法で書き出した等）None。"""
    mp4 = Path(mp4)
    try:
        rec = json.loads((mp4.parent / MIX_FILE).read_text(encoding="utf-8")).get(mp4.name)
    except (OSError, ValueError):
        return None
    if not rec or not mp4.exists() or abs(mp4.stat().st_mtime - rec.get("mtime", 0)) > MTIME_SLACK:
        return None
    return rec


# 「あとで変わった」と見なす更新時刻の差（秒）。これより小さい差は同じと見る
# （exFAT・USB メモリの時刻は2秒きざみ。写し・書き出しの終わりの数秒の揺れで、変わったと誤って知らせない）。
# 「1つのファイルが、もう1つより新しいか」を比べるところは、どこもこの値を使う（STATE_MACHINES.md の 6）
MTIME_SLACK = 2


def changed_inputs(mp4):
    """テロップなしの MP4 を作ったあとに、変わった・無くなった素材の名前の一覧（記録が無ければ []）。"""
    rec = load_mix(mp4)
    out = []
    proj = Path(mp4).parent.parent
    if not Path(mp4).exists():
        return out
    if not rec or "inputs" not in rec:
        # 素材の記録が無い（前の版で書き出した動画）：動画フォルダの音声・テロップ・動画素材の日時と比べる
        made = Path(mp4).stat().st_mtime
        names = {"音声（timeline）": list(proj.glob("*/video_export/timeline.json")),
                 "テロップ": list(proj.glob("*/video_export/*_telop.srt")),
                 "スライド・対話の動画": list((proj / "動画素材").glob("*.mp4"))}
        return [k for k, fs in names.items() if any(f.stat().st_mtime > made + MTIME_SLACK for f in fs)]
    for k, v in ((rec or {}).get("inputs") or {}).items():
        p = proj / v["rel"] if v.get("rel") else Path(v["path"])
        if not p.exists():
            out.append(f"{k}（見つかりません）")
        elif p.stat().st_mtime > v["mtime"] + MTIME_SLACK:
            out.append(k)
    return out


def kept_edit(srt, source, duration, lead=0.0):
    """手で調整した SRT をそのまま使えるか（元のテロップも、タイトルを除いた動画の長さも変わっていない）。
    使えるときは、ずらす秒数（冒頭のタイトルを足した・外したぶん。0.0 もありうる）を返す。
    使えないときは False、調整していないときは None。lead：今回、冒頭に足すタイトルの秒数。"""
    rec = load_edits(srt).get(Path(srt).name) or {}
    if not rec.get("savedAt") or not Path(srt).exists():
        return None
    if Path(rec.get("source") or "").name != Path(source).name or not Path(source).exists():
        return False
    if Path(source).stat().st_mtime > rec.get("sourceMtime", 0) + MTIME_SLACK:
        return False
    was = rec.get("duration", -1)
    for before in (lead, 0.0, TITLE_SEC):          # 調整したときの動画の、冒頭のタイトルの秒数
        if abs((was - before) - (duration - lead)) < 0.05:
            return lead - before
    return False


EDIT_BACKUPS = 5          # 手で直したテロップの控えを、いくつまで残すか（古いものから消す）


def backup_edited_telop(srt):
    """手で直したテロップを作り直す前に、控え（<名前>_テロップ_手直し_日時.srt）を同じフォルダに残す。
    手の直し（文字の打ち直し・時間の調整）は、元のテロップが新しくなると使えなくなり、前は控えを取らずに上書きして消えていた。
    控えのパスを返す（控えるものが無ければ None）"""
    srt = Path(srt)
    if not srt.exists() or not (load_edits(srt).get(srt.name) or {}).get("savedAt"):
        return None
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(srt.stat().st_mtime))
    bak = srt.with_name(f"{srt.stem}_手直し_{stamp}{srt.suffix}")
    try:
        if not bak.exists():
            shutil.copy2(srt, bak)
        olds = sorted(srt.parent.glob(f"{srt.stem}_手直し_*{srt.suffix}"))
        for f in olds[:-EDIT_BACKUPS]:
            f.unlink()
    except OSError:
        return None
    return bak


def shift_kept(srt, shift, duration):
    """手で直した SRT を shift 秒ずらして書き直し、記録の長さも今の動画に合わせる（手で直した印は残す）。"""
    srt = Path(srt)
    entries = [(max(0.0, a + shift), max(0.0, b + shift), t) for a, b, t in read_srt(srt)]
    if shift:
        write_srt(entries, srt)
        edits = load_edits(srt)
        edits.setdefault(srt.name, {})["duration"] = round(float(duration), 3)
        write_text_atomic(_edits_path(srt), json.dumps(edits, ensure_ascii=False, indent=1))
    return entries


NO_TELOP_TYPES = ("title", "chapter")     # テロップを出さないスライド（タイトル・章扉は画面に大きく文字が出ている）


def drop_title_telop(entries, timeline_path, slides_json):
    """タイトル・章扉のスライドで話している間のテロップを外す（ナレーションの時間軸のまま）。"""
    try:
        data = json.loads(Path(slides_json).read_text(encoding="utf-8"))
        tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return entries
    types = {sl.get("n"): sl.get("type") for sl in data.get("slides", [])}
    spans = [(float(s["start"]), float(s["end"])) for s in tl.get("slides", [])
             if types.get(s.get("slide")) in NO_TELOP_TYPES and s.get("start") is not None and s.get("end") is not None]
    return [e for e in entries if not any(a - 0.001 <= (e[0] + e[1]) / 2 < b for a, b in spans)]


# ---- 掛け合いのテロップ：話す人の名前を外し、人ごとに字幕の色を変える（12/9） -------------------
# 色は、字幕の帯（淡い色）の上でも、帯なしの白い縁の字でも読める濃い色だけを候補にする（並びの順に1人目・2人目…）
SPEAKER_COLORS = [["#C2185B", "濃いピンク"], ["#2E7D2E", "濃い緑"], ["#1F4E9E", "濃い青"],
                  ["#B4530A", "濃いオレンジ"], ["#6A3FA0", "濃いむらさき"], ["#1F2430", "黒"]]
_SPEAKER_HEAD = re.compile(r"^\s*([^\s：:、。「」]{1,16})\s*[：:]\s*")


def telop_speakers(entries):
    """テロップの頭の「名前：」のうち、話す人の名前とみなすもの（2人以上がそれぞれ2回以上出るとき）。出た順。"""
    count, order = {}, []
    for e in entries:
        m = _SPEAKER_HEAD.match(e[2])
        if m:
            k = m.group(1)
            if k not in count:
                order.append(k)
            count[k] = count.get(k, 0) + 1
    many = [k for k in order if count[k] >= 2]
    return many if len(many) >= 2 else []


def voice_names_for_band(who, cols, timeline_path, log=print):
    """帯の字幕に出す名前を、台本の話す人の名前から、選んだ声のキャラクター名（VOICEVOX）にする（12/18）。
    色は台本の名前で決めたものをそのまま使う。声の名前が引けない人は台本の名前のまま。
    2人が同じキャラクターの声だと見分けられないので、そのときは台本の名前のままにする。"""
    names = [n for n in dict.fromkeys(who) if n]
    if not names:
        return who, cols
    try:
        import tts
        vmap = tts.speaker_voice_names(timeline_path, log)
    except Exception:
        vmap = {}
    shown = {n: vmap.get(n) or n for n in names}
    if len(set(shown.values())) < len(names):
        log("    テロップ：同じキャラクターの声の人がいるので、帯の名前は台本の名前のままにします")
        return who, cols
    if any(shown[n] != n for n in names):
        log("    テロップ：帯の名前は声の名前にします（" + "・".join(f"{n}→{shown[n]}" for n in names if shown[n] != n) + "）")
    return [shown[w] if w else w for w in who], {shown[n]: c for n, c in cols.items()}


def narrator_lines(entries, who, plan, timeline_path):
    """帯の字幕で、ナレーションの行（掛け合いのスライドの外の行）に True。
    掛け合いのスライド＝話す人の名前の付いた行があるスライド。名前の無い行が前の話す人のままになるのは、そのスライドの中だけにする。"""
    try:
        times = slide_times(plan, timeline_path)
    except (OSError, ValueError, KeyError):
        times = {}
    def slide_of(t):
        return next((n for n, (a, b) in times.items() if a - 0.001 <= t < b), None)
    talk, prev = set(), None
    for e, w in zip(entries, who):
        if w and w != prev:
            talk.add(slide_of(e[0]))
        prev = w
    talk.discard(None)
    if not talk and any(who):
        return [not w for w in who]
    return [slide_of(e[0]) not in talk for e in entries]


def speaker_colors(names):
    """話す人ごとの字幕の色：声と間の設定の「対話の話者」で選んだ色、無ければ候補を順に。"""
    try:
        import tts
        chosen = {sp.get("speaker"): sp.get("telopColor") for sp in tts.settings().get("speakerMap") or []}
    except Exception:
        chosen = {}
    valid = {c for c, _ in SPEAKER_COLORS}
    try:                    # 掛け合いの2人（説明役・聞き手役）の順に、1つ目・2つ目の色（先に話したのが聞き手でも同じ色に）
        sys.path.insert(0, str(BASE))
        import llm
        pair = [str(x) for x in (llm.load_settings().get("kakeai_speakers") or ["めたん", "ずんだもん"])]
    except Exception:
        pair = ["めたん", "ずんだもん"]
    names = sorted(names, key=lambda n: pair.index(n) if n in pair else len(pair) + list(names).index(n))
    out, k = {}, 0
    for n in names:
        if chosen.get(n) in valid:
            out[n] = chosen[n]
        else:
            free = [c for c, _ in SPEAKER_COLORS if c not in out.values() and c not in chosen.values()]
            out[n] = (free or [SPEAKER_COLORS[k % len(SPEAKER_COLORS)][0]])[0]
        k += 1
    return out


def speaker_telop(entries):
    """掛け合いのテロップ：名前を外した [(出る, 消える, 文字)] と、行ごとの話す人のリスト（名前の無い行は前の人のまま）。
    掛け合いでなければ、そのまま返す（話す人は全部 None）。"""
    names = telop_speakers(entries)
    if not names:
        return list(entries), [None] * len(entries)
    out, who, cur = [], [], None
    for e in entries:
        m = _SPEAKER_HEAD.match(e[2])
        if m and m.group(1) in names:
            cur = m.group(1)
            out.append((e[0], e[1], e[2][m.end():]))
        else:
            out.append(tuple(e[:3]))
        who.append(cur)
    return out, who


def shift_srt(entries, plan):
    """ナレーションの時間軸のテロップを、対話を差し込んだ完成の時間軸に直す。"""
    out = []
    for a, b, t in entries:
        for c in plan["clips"]:
            if c["kind"] == "slides" and c["src_in"] - 0.001 <= a < c["src_out"]:
                d = c["at"] - c["src_in"]
                out.append((a + d, min(b, c["src_out"]) + d, t))
                break
    return out


# ---- 並べ方 ---------------------------------------------------------------------

DIALOGUE_MATCH_LIMIT = 12.0     # 対話の音量をナレーションに揃えるときの、上げ下げの上限（dB）


def match_dialogue_loudness(plan, log=print):
    """対話の動画の音を、ナレーションと同じ聞こえ方の大きさ（LUFS）に揃える。そのうえで声の音量（+5dB など）を足す。
    SkitScope で書き出した対話は、ナレーションの音声より大きい（または小さい）ことがあるため。"""
    try:
        narr = loudness(plan["narration"])
    except Exception:
        return
    base = plan.get("narrationGain") or 0
    for c in plan["clips"]:
        if c["kind"] == "slides" or not c.get("audio"):
            continue
        try:
            diff = narr - loudness(c["src"])
        except Exception:
            continue
        diff = max(-DIALOGUE_MATCH_LIMIT, min(DIALOGUE_MATCH_LIMIT, diff))
        c["gainDb"] = round(base + diff, 1)
        log(f"    対話（スライド{c.get('slide', '?')}）の音量：ナレーションに揃えて {diff:+.1f}dB → {c['gainDb']:+.1f}dB")


def build_plan(timeline_path, slides_video, dialogue_videos):
    """完成の並び。dialogue_videos：{スライド番号: 対話動画のパス}"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    narration = Path(timeline_path).parent / tl.get("audio", "narration.mp3")
    if not narration.exists():
        raise FinishError(f"ナレーション音声が見つかりません：{narration}")
    if not slides_video:
        raise FinishError("スライドの動画（html2video で書き出したもの）を選んでください。")
    if not Path(slides_video).exists():
        raise FinishError(f"選んでいるスライドの動画が見つかりません（{Path(slides_video).name}）。"
                          "消したか名前を変えたときは、「4 html2video」で書き出し直すか、仕上げで選び直してください。")
    sv = probe(slides_video)
    total = float(tl.get("totalSec") or 0)
    if total and abs(sv["duration"] - total) > 2.0:
        import time as _t
        tl_m, sv_m = Path(timeline_path).stat().st_mtime, Path(slides_video).stat().st_mtime
        hm = lambda m: _t.strftime("%m/%d %H:%M", _t.localtime(m))
        if tl_m > sv_m:      # よくある原因：スライドの動画を書き出したあとに、音声を作り直した
            raise FinishError(f"スライドの動画（{sv['duration']:.1f}秒・{hm(sv_m)} 書き出し）が、音声（{total:.1f}秒）と合いません。"
                              f"音声を書き出し直したあと（{hm(tl_m)}）に、スライドの動画が作り直されていません。"
                              "「4 html2video」で「読み込み直す」を押して、書き出し直してください。")
        raise FinishError(f"スライドの動画の長さ（{sv['duration']:.1f}秒）が timeline.json（{total:.1f}秒）と合いません。"
                          "timeline.json を読み込んで書き出した html2video の動画を選んでください。")
    segs = tl.get("segments") or [{"part": 1, "kind": "slides", "start": 0.0, "end": total}]
    clips, at = [], 0.0
    for seg in segs:
        if seg.get("kind") == "dialogue":
            for n in seg.get("slides", []):
                v = dialogue_videos.get(n) or dialogue_videos.get(str(n))
                if not v:
                    raise FinishError(f"スライド{n}の対話動画（SkitScope で書き出したもの）を選んでください。")
                if not Path(v).exists():
                    raise FinishError(f"スライド{n}の対話動画が見つかりません（{Path(v).name}）。"
                                      "消したか名前を変えたときは、「5 SkitScope」で書き出し直すか、仕上げで選び直してください。")
                info = probe(v)
                clips.append({"kind": "dialogue", "slide": n, "src": str(v), "src_in": 0.0,
                              "src_out": info["duration"], "at": at, "audio": info["audio"]})
                at += info["duration"]
        else:
            a, b = float(seg["start"]), float(seg["end"])
            clips.append({"kind": "slides", "part": seg.get("part"), "src": str(slides_video),
                          "src_in": a, "src_out": b, "at": at})
            at += b - a
    return {"fps": float(tl.get("fps") or 30), "narration": str(narration), "clips": clips,
            "duration": at, "slidesVideo": str(slides_video)}


# ---- 動画スライド（AI で作った動画を、スライドの画像の枠にはめ込む） ----------------------------

def _run(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise FinishError(f"{what}に失敗しました。\n" + r.stderr.strip()[-600:])


def pingpong(src, dst):
    """8秒の動画を「進めて、逆に戻す」16秒にする（繰り返してもつなぎ目で飛ばない）。音は使わない。"""
    if Path(dst).exists() and Path(dst).stat().st_mtime >= Path(src).stat().st_mtime:
        return Path(dst)
    _run([_tool("ffmpeg"), "-y", "-v", "error", "-i", str(src), "-filter_complex",
          "[0:v]split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0,format=yuv420p[v]", "-map", "[v]", "-an",
          "-c:v", "libx264", "-preset", "fast", "-crf", "16", str(tmp := _part(dst))], "動画の往復再生づくり")
    os.replace(tmp, dst)           # 書き終わってから置き換える（途中で止まった書きかけを、次に「できた」と使わない）
    return Path(dst)


def _part(dst):
    """書きかけの名前（隠しファイル・同じ拡張子。ffmpeg は拡張子で形式を決める）。"""
    dst = Path(dst)
    return dst.with_name("." + dst.stem + ".part" + dst.suffix)


def _round_mask(w, h, r, dst):
    """角の丸い枠の形（白＝見える）。"""
    R = max(int(r), 1)
    expr = (f"if(gt(abs({w}/2-X),{w}/2-{R})*gt(abs({h}/2-Y),{h}/2-{R}),"
            f"if(lte(hypot({R}-({w}/2-abs({w}/2-X)),{R}-({h}/2-abs({h}/2-Y))),{R}),255,0),255)")
    _run([_tool("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={w}x{h}",
          "-vf", f"format=gray,geq=lum='{expr}'", "-frames:v", "1", str(dst)], "動画の枠の形づくり")
    return Path(dst)


VIDEO_END_MODES = {"hold": "1回流してエンドフレームで止める", "loop": "往復再生で繰り返す"}
DEFAULT_VIDEO_END = "hold"


def video_end_mode():
    """動画が終わったあと：hold＝エンドフレームで止める（既定）／loop＝往復再生で繰り返す。"""
    try:
        sys.path.insert(0, str(BASE))
        import llm
        m = llm.load_settings().get("video_end")
    except Exception:
        m = None
    return m if m in VIDEO_END_MODES else DEFAULT_VIDEO_END


def video_slide_clip(slides_video, start, end, video, rect, dst, fps, end_mode=None):
    """スライドの映像（start〜end）の、画像の枠の位置に動画をはめ込んだクリップを作る。
    動画は1回流してエンドフレームで止める（end_mode="loop" なら往復再生で繰り返す）。
    枠いっぱいに合わせて切り抜く（スライドの画像と同じ object-fit:cover。Veo の黒い帯もここで落ちる）。"""
    x, y, w, h = (int(v) for v in rect[:4])
    radius = rect[4] if len(rect) > 4 else 0
    dur = end - start
    end_mode = end_mode or video_end_mode()
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [_tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.4f}", "-t", f"{dur:.4f}", "-i", str(slides_video)]
        if end_mode == "loop":
            loop = pingpong(video, Path(dst).with_name(Path(video).stem + "_往復.mp4"))
            cmd += ["-stream_loop", "-1", "-i", str(loop)]
            hold = ""
        else:
            cmd += ["-i", str(video)]
            hold = f",tpad=stop_mode=clone:stop_duration={dur:.4f}"     # 最後のコマを残りの時間ずっと出す
        ov = (f"[1:v]setpts=PTS-STARTPTS,fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,"
              f"crop={w}:{h},setsar=1{hold}")
        if radius > 0.5:
            cmd += ["-loop", "1", "-i", str(_round_mask(w, h, radius, Path(tmp) / "mask.png"))]
            graph = f"{ov},format=yuva420p[o0];[2:v]format=gray[m];[o0][m]alphamerge[o]"
        else:
            graph = f"{ov}[o]"
        graph += f";[0:v]setpts=PTS-STARTPTS,fps={fps}[b];[b][o]overlay={x}:{y}:shortest=1,format=yuv420p[v]"
        cmd += ["-filter_complex", graph, "-map", "[v]", "-an", "-t", f"{dur:.4f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-r", f"{fps}", str(dst)]
        _run(cmd, "動画スライドのクリップづくり")
    return Path(dst)


def video_overlays(plan, timeline_path, slides_json, material_dir, log=print):
    """slides.json の動画スライドを、完成の時間軸に重ねるクリップの一覧にする。"""
    data = json.loads(Path(slides_json).read_text(encoding="utf-8"))
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    times = {s["slide"]: s for s in tl.get("slides", [])}
    base_dir = Path(slides_json).parent
    out = []
    html = base_dir / "training_animated.html"
    if html.exists() and "data-slide-video" in html.read_text(encoding="utf-8", errors="ignore"):
        # 動画を埋め込んだスライドは、html2video が動画ごと書き出している（切り替えでも一緒に動く）ので重ねない
        log("    動画スライドは html2video の映像に入っているので、そのまま使います")
        return out
    for sl in data.get("slides", []):
        v = sl.get("video") if isinstance(sl.get("video"), dict) else None
        if not v or not v.get("file"):
            continue
        n = sl["n"]
        if not v.get("rect"):
            log(f"    ⚠ スライド{n}：動画の枠の位置が無いため、動画を入れません（3 スライド作成の「作り直す ▾」から「HTML だけ作り直す」をしてください）")
            continue
        t = times.get(n)
        if not t or t.get("start") is None:
            log(f"    ⚠ スライド{n}：timeline.json に時間が無いため、動画を入れません")
            continue
        start, end = float(t["start"]), float(t["end"])
        c = next((c for c in plan["clips"] if c["kind"] == "slides" and c["src_in"] - 0.001 <= start < c["src_out"]), None)
        if not c:
            continue
        src = base_dir / v["file"]
        if not src.exists():
            log(f"    ⚠ スライド{n}：動画のファイルがありません（{src.name}）")
            continue
        Path(material_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(material_dir) / f"動画スライド{n:02d}.mp4"
        log(f"    スライド{n}：動画をはめ込んだクリップを作ります（{end - start:.1f}秒）")
        video_slide_clip(plan["slidesVideo"], start, end, src, v["rect"], dst, plan["fps"])
        out.append({"slide": n, "src": str(dst), "at": c["at"] + (start - c["src_in"]), "dur": end - start})
    return out


# ---- BGM（章ごとに曲を付け、最後のスライドは ED。章の終わりでフェードアウト） ----------------------

BGM_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
DEFAULT_BGM_DIR = r"D:\素材\se_bgm\BGMパック"
BGM_BELOW_VOICE_DB = 12.0        # BGM の大きさ：どの曲も同じ聞こえ方に揃え、声（ナレーション＋声の音量）よりこれだけ小さくする（KJ 2026-10-20）
BGM_GAIN_DB = -20.0              # BGM のクリップの音量（元の曲から一律にこれだけ下げる：KJ 指定 -15 → 2026-10-19 に -20）
NARRATION_GAIN_DB = 5.0          # 声（ナレーションと対話シーンの音声）のクリップの音量（KJ 指定）
BGM_FADE_IN = 1.0                # 第2章以降（ED も）の頭のフェードイン。第1章はタイトルと同時に始めるので付けない
BGM_FADE_OUT = 1.0               # 章の終わり（次の章扉への切り替えが始まる所）に向けたフェードアウト
BGM_TRANSITION_SEC = 1.0         # html2video の「切り替えの長さ」（既定はプッシュ・左へ・1秒。切り替えは出ていくスライドの最後で行う）
_MEAN_CACHE = {}


def bgm_dir():
    try:
        sys.path.insert(0, str(BASE))
        import llm
        d = llm.load_settings().get("bgm_dir")
    except Exception:
        d = None
    return Path(d or DEFAULT_BGM_DIR)


# ---- Premiere のプロジェクト（.prproj） ---------------------------------------------
# 正しい場所・名前の空のプロジェクトを用意する（仕様_Premiereプロジェクト自動作成.md）。
# 読み込み用の jsx は、Premiere に実行するメニューが無く作業者には重いのでやめた（XML・SRT は手で読み込む）。
PREMIERE_ASSETS = BASE / "assets" / "premiere"
DEFAULT_PRPROJ_TEMPLATE = PREMIERE_ASSETS / "template_blank_26.2.prproj"


def prproj_template():
    try:
        sys.path.insert(0, str(BASE))
        import llm
        t = llm.load_settings().get("premiere_template")
    except Exception:
        t = None
    return Path(t) if t else DEFAULT_PRPROJ_TEMPLATE


def make_prproj(template, out, series_dir):
    """空のテンプレートから .prproj を作る（中身は gzip した XML）。
    プロジェクトの GUID・表示の ID は新しくし、最後に開いた場所を out と連番フォルダに書き換える。
    古い値はテンプレートから取り出す（テンプレートを差し替えても動くように）。"""
    import gzip
    import uuid
    from xml.sax.saxutils import escape
    raw = gzip.open(template, "rb").read().decode("utf-8")
    for tag in ("MZ.Project.GUID", "ProjectViewState.ID"):
        m = re.search(rf"<{re.escape(tag)}>([^<\s]+)</{re.escape(tag)}>", raw)
        if not m:
            raise FinishError(f"prproj のテンプレートに {tag} が見つかりません：{template}")
        raw = raw.replace(m.group(1), str(uuid.uuid4()))      # 出てくる所はすべて同じ新しい値に
    # パスは連番フォルダが .prproj のパスの頭と同じ文字列なので、タグの中身だけを書き換える
    for tag, value in (("project.settings.lastknowngoodprojectpath", "\\\\?\\" + str(Path(out).resolve())),
                       ("project.settings.lastknownparentdirectorypathaboveprojectpath", str(Path(series_dir).resolve()))):
        pat = re.compile(rf"(<{re.escape(tag)}>)[^<\s][^<]*(</{re.escape(tag)}>)")
        if not pat.search(raw):
            raise FinishError(f"prproj のテンプレートに {tag} が見つかりません：{template}")
        raw = pat.sub(lambda m: m.group(1) + escape(value) + m.group(2), raw)
    with gzip.open(out, "wb") as f:
        f.write(raw.encode("utf-8"))


def premiere_project_files(part_dir, title, log=print, template=None):
    """パートフォルダに「<title>.prproj」を置く（無いときだけ）。戻り値：作ったファイル"""
    part_dir = Path(part_dir)
    made = []
    prproj = part_dir / f"{title}.prproj"
    if prproj.exists():
        log(f"    Premiere プロジェクトはもうあるので作りません（編集済みを壊さないため）：{prproj.name}")
    else:
        template = Path(template) if template else prproj_template()
        if not template.is_file():
            raise FinishError(f"prproj のテンプレートが見つかりません：{template}")
        make_prproj(template, prproj, part_dir.parent)
        made.append(str(prproj))
        log(f"✅ Premiere プロジェクト：{prproj}")
    log(f"    Premiere では：{prproj.name} を開く → 「完成」の {title}_Premiere.xml と {title}_テロップ.srt を"
        "読み込む（Ctrl+I）→ SRT を本編のシーケンスにドラッグ")
    return made


def bgm_tracks(folder=None):
    """BGM の曲の一覧と、ED の曲（名前に ending / ED / エンディング を含むもの）。"""
    folder = Path(folder) if folder else bgm_dir()
    if not folder.is_dir():
        return [], None
    files = sorted(f for f in folder.iterdir() if f.suffix.lower() in BGM_EXTS)
    ed = next((f for f in files if re.search(r"ending|(^|[^a-z])ed([^a-z]|$)|エンディング", f.stem, re.I)), None)
    return [f for f in files if f != ed], ed


def loudness(path):
    """聞こえ方の大きさ（LUFS・無音を除いて測る）。ナレーションの間や、曲の静かな部分に左右されない。"""
    key = ("lufs", str(path), Path(path).stat().st_mtime)
    if key not in _MEAN_CACHE:
        r = subprocess.run([_tool("ffmpeg"), "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        found = re.findall(r"I:\s*(-?[\d.]+) LUFS", r.stderr)
        _MEAN_CACHE[key] = float(found[-1]) if found else mean_volume(path)
    return _MEAN_CACHE[key]


def mean_volume(path):
    """平均の音量（dB）。曲ごとの音量の差を揃えるため。"""
    key = (str(path), Path(path).stat().st_mtime)
    if key not in _MEAN_CACHE:
        r = subprocess.run([_tool("ffmpeg"), "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", r.stderr)
        _MEAN_CACHE[key] = float(m.group(1)) if m else -20.0
    return _MEAN_CACHE[key]


def slide_times(plan, timeline_path):
    """スライドごとの完成の時間軸での [開始, 終了]（対話のスライドは差し込んだ対話動画の位置）。"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    out = {}
    for s in tl.get("slides", []):
        n = s["slide"]
        if s.get("kind") == "dialogue" or s.get("start") is None:
            c = next((c for c in plan["clips"] if c["kind"] == "dialogue" and c.get("slide") == n), None)
            if c:
                out[n] = (c["at"], c["at"] + c["src_out"] - c["src_in"])
            continue
        a, b = float(s["start"]), float(s["end"])
        c = next((c for c in plan["clips"] if c["kind"] == "slides" and c["src_in"] - 0.001 <= a < c["src_out"]), None)
        if c:
            out[n] = (c["at"] + a - c["src_in"], c["at"] + b - c["src_in"])
    return out


def bgm_sections(plan, timeline_path, slides_json):
    """章ごとの区切り。タイトルは第1章に含める。ED は最終章の章扉から（最終章に会話パートがあるときは最後のスライドだけ）。
    [{label, first, last, start, end, ed}]"""
    data = json.loads(Path(slides_json).read_text(encoding="utf-8"))
    types = {sl["n"]: sl.get("type") for sl in data.get("slides", [])}
    titles = {sl["n"]: sl.get("title") or "" for sl in data.get("slides", [])}
    times = slide_times(plan, timeline_path)
    order = sorted(times)
    if not order:
        return []
    last = order[-1]
    # ED の始まり：最終章（最後の章扉から後ろ）に会話パートが無ければ、最後の章扉から ED（KJ）。
    # 最終章に会話パートがあれば、最後のスライドだけ ED（会話の前後で曲が切れないように）。
    # 会話パートが前の章にあるだけなら、最終章（まとめ など）の章扉から ED にする（章扉だけ別の曲が数秒鳴らないように）
    chapters = [n for n in order if types.get(n) == "chapter"]
    final_has_dialogue = bool(chapters) and any(types.get(n) == "dialogue" for n in order if n > chapters[-1])
    ed_from = chapters[-1] if (len(chapters) >= 2 and not final_has_dialogue) else last
    secs = []
    for n in order:
        if n >= ed_from and len(order) > 1:
            if secs and secs[-1]["ed"]:
                secs[-1]["last"] = n
            else:
                secs.append({"first": n, "last": n, "ed": True, "chapter": n if types.get(n) == "chapter" else None})
        elif not secs:
            secs.append({"first": n, "last": n, "ed": False, "chapter": n if types.get(n) == "chapter" else None})
        elif types.get(n) == "chapter" and secs[-1]["chapter"] is not None:
            secs.append({"first": n, "last": n, "ed": False, "chapter": n})     # 次の章
        else:
            if types.get(n) == "chapter":
                secs[-1]["chapter"] = n          # タイトルのあとの最初の章扉は、タイトルと同じ区切り
            secs[-1]["last"] = n
    no = 0
    for sc in secs:
        if sc["ed"]:
            sc["label"] = (f"ED（最終章「{titles.get(sc['chapter'], '')}」から）" if sc["chapter"]
                           else "ED（最後のスライド）")
        else:
            no += 1
            name = titles.get(sc["chapter"]) if sc["chapter"] else ""
            sc["label"] = f"第{no}章" + (f"「{name}」" if name else "")
    for i, sc in enumerate(secs):
        sc["start"] = 0.0 if i == 0 else times[sc["first"]][0]
        sc["end"] = plan["duration"] if i == len(secs) - 1 else times[secs[i + 1]["first"]][0]
        # 章の最後が対話なら、html2video の切り替えは入らない（対話動画を差し込む境目）
        sc["endsWithDialogue"] = types.get(sc["last"]) == "dialogue"
        sc["isLast"] = i == len(secs) - 1
    return secs


def bgm_cut(sc, transition_sec):
    """BGM を切る時刻（区切りの頭からの秒数）。次の章扉への切り替えが始まる所。最後の区切りは動画の終わり。"""
    length = sc["end"] - sc["start"]
    if sc.get("isLast") or sc.get("endsWithDialogue"):
        return length
    return max(length - float(transition_sec or 0), 1.0)


def assign_bgm(sections, tracks, ed):
    """章ごとに曲を割り当てる。長い章ほど長い曲にして、曲が途中で頭に戻らないようにする
    （曲が章より多ければ全部違う曲、足りなければ繰り返し使う）。ED は ED の曲。"""
    chs = [sc for sc in sections if not sc["ed"]]
    by_len = sorted(tracks, key=lambda f: -probe(f)["duration"]) if tracks else []
    for k, sc in enumerate(sorted(chs, key=lambda x: -(x["end"] - x["start"]))):
        sc["track"] = str(by_len[k % len(by_len)]) if by_len else None
    for sc in sections:
        if sc["ed"]:
            sc["track"] = str(ed) if ed else (str(by_len[0]) if by_len else None)
    return sections


def bgm_track_gains(tracks, narration, narration_gain, below=None, log=print):
    """曲ごとの音量（dB）：どの曲も同じ聞こえ方の大きさ（LUFS）にそろえ、声より below dB 小さくする。"""
    below = BGM_BELOW_VOICE_DB if below is None else float(below)
    voice = loudness(narration) + (narration_gain or 0)
    out = {}
    for t in dict.fromkeys(tracks):
        try:
            g = voice - below - loudness(t)
        except Exception:
            g = BGM_GAIN_DB
        out[t] = round(max(-40.0, min(10.0, g)), 1)
    log(f"    BGM：どの曲も声（{voice:.1f} LUFS）より {below:.0f}dB 小さく（{voice - below:.1f} LUFS）にそろえます")
    return out


def render_bgm(sections, narration, material_dir, log=print, gain_db=None, transition_sec=None, fade=None,
               fade_in=None):
    """区切りごとの BGM を、音量を下げてフェードを付けた WAV にする。戻り値：[{src, at, dur, label}]
    gain_db：全部の曲に同じ値、または {曲のパス: 値}（曲ごとに揃えたとき）。"""
    gains = gain_db if isinstance(gain_db, dict) else None
    gain = BGM_GAIN_DB if gain_db is None or gains is not None else float(gain_db)
    Path(material_dir).mkdir(parents=True, exist_ok=True)
    out = []
    for i, sc in enumerate(sections, 1):
        if not sc.get("track") or not Path(sc["track"]).exists():
            continue
        dur = bgm_cut(sc, BGM_TRANSITION_SEC if transition_sec is None else transition_sec)
        if dur < 1:
            continue
        fo = min(BGM_FADE_OUT if fade is None else float(fade), dur / 3)
        fi = 0.0 if i == 1 else min(BGM_FADE_IN if fade_in is None else float(fade_in), dur / 4)
        fin = f"afade=t=in:d={fi:.2f}," if fi > 0 else ""
        dst = Path(material_dir) / f"BGM_{i:02d}.wav"
        if gains is not None:
            gain = gains.get(sc["track"], BGM_GAIN_DB)
        _run([_tool("ffmpeg"), "-y", "-v", "error", "-stream_loop", "-1", "-i", str(sc["track"]), "-t", f"{dur:.4f}",
              "-af", f"volume={gain:.2f}dB,{fin}"
                     f"afade=t=out:st={dur - fo:.4f}:d={fo:.2f},aresample={SAMPLE_RATE}",
              "-ac", "2", "-c:a", "pcm_s16le", str(dst)], "BGM の書き出し")
        log(f"    BGM {sc['label']}：{Path(sc['track']).name}（{dur:.0f}秒・{gain:+.1f}dB）")
        out.append({"src": str(dst), "at": sc["start"], "dur": dur, "label": sc["label"]})
    return out


# ---- Premiere（Final Cut Pro 7 XML） ------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _pathurl(p):
    p = str(Path(p).resolve()).replace("\\", "/")
    return "file://localhost/" + urllib.parse.quote(p, safe="/:")


def write_premiere_xml(plan, path, name):
    fps = plan["fps"]
    tb = int(round(fps))
    ntsc = "TRUE" if abs(fps - round(fps)) > 0.001 else "FALSE"
    f = lambda t: int(round(t * fps))
    rate = f"<rate><timebase>{tb}</timebase><ntsc>{ntsc}</ntsc></rate>"
    # 画面の設定は Final Cut Pro 7 / Premiere が書き出す XML と同じ項目をすべて書く
    # （省くと Premiere が読み取れず、既定のサイズでシーケンスを作ってしまう）
    codec = ("<codec><name>Apple ProRes 422</name><appspecificdata><appname>Final Cut Pro</appname>"
             "<appmanufacturer>Apple Inc.</appmanufacturer><appversion>7.0</appversion><data><qtcodec>"
             "<codecname>Apple ProRes 422</codecname><codectypename>Apple ProRes 422</codectypename>"
             "<codectypecode>apcn</codectypecode><codecvendorcode>appl</codecvendorcode>"
             "<spatialquality>1024</spatialquality><temporalquality>0</temporalquality>"
             "<keyframerate>0</keyframerate><datarate>0</datarate></qtcodec></data></appspecificdata></codec>")

    def picture(w, h, with_codec=False):
        return (f"<samplecharacteristics>{rate}{codec if with_codec else ''}<width>{w}</width><height>{h}</height>"
                "<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
                "<fielddominance>none</fielddominance><colordepth>24</colordepth></samplecharacteristics>")

    timecode = (f"<timecode>{rate}<string>00:00:00:00</string><frame>0</frame>"
                "<displayformat>NDF</displayformat></timecode>")
    files, defined = {}, set()
    # ID は動画（ファイル）ごとに違うものにする。どの XML も file-1… だと、同じ Premiere のプロジェクトに
    # 2本目を読み込んだとき、1本目の同じ ID のファイル（音声など）につながってしまう
    tag = hashlib.sha1(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:8]
    fid_of = lambda src: "file-" + hashlib.sha1(str(Path(src).resolve()).encode("utf-8")).hexdigest()[:12]

    def file_xml(src, has_video=True, has_audio=True):
        fid = files.setdefault(src, fid_of(src))
        if fid in defined:
            return f'<file id="{fid}"/>'
        defined.add(fid)
        info = probe(src)
        media = ""
        if has_video and info["video"]:
            media += f"<video>{picture(info['width'] or WIDTH, info['height'] or HEIGHT)}</video>"
        if has_audio and info["audio"]:
            media += (f"<audio><samplecharacteristics><depth>16</depth><samplerate>{SAMPLE_RATE}</samplerate>"
                      "</samplecharacteristics><channelcount>2</channelcount></audio>")
        return (f'<file id="{fid}"><name>{_esc(Path(src).name)}</name><pathurl>{_esc(_pathurl(src))}</pathurl>'
                f"{rate}<duration>{f(info['duration'])}</duration>{timecode}<media>{media}</media></file>")

    def clip(cid, src, a, b, at, audio=False, gain_db=None):
        src_dur = f(probe(src)["duration"])
        track = ("<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>"
                 if audio else "")
        level = ""
        if gain_db is not None:      # クリップの音量（Final Cut Pro 7 の Audio Levels。値は倍率、最大 +12dB）
            v = min(10 ** (gain_db / 20), 3.98109)
            level = ("<filter><enabled>TRUE</enabled><effect><name>Audio Levels</name><effectid>audiolevels</effectid>"
                     "<effectcategory>audiolevels</effectcategory><effecttype>audiolevels</effecttype>"
                     "<mediatype>audio</mediatype><parameter><parameterid>level</parameterid><name>Level</name>"
                     f"<valuemin>0</valuemin><valuemax>3.98109</valuemax><value>{v:.5f}</value></parameter>"
                     "</effect></filter>")
        fx = file_xml(src)
        return (f'<clipitem id="{tag}-{cid}"><masterclipid>mc-{files[src]}</masterclipid>'
                f"<name>{_esc(Path(src).name)}</name><enabled>TRUE</enabled>"
                f"<duration>{src_dur}</duration>{rate}<start>{f(at)}</start><end>{f(at) + f(b) - f(a)}</end>"
                f"<in>{f(a)}</in><out>{f(b)}</out>{fx}{track}{level}</clipitem>")

    def master(src):
        """ビンに入れるマスタークリップ（ここでファイルを定義し、シーケンスのクリップはそれを参照する）。"""
        info = probe(src)
        fx = file_xml(src)
        fid = files[src]
        dur = f(info["duration"])
        body = (f"<masterclipid>mc-{fid}</masterclipid><name>{_esc(Path(src).name)}</name>"
                f"<duration>{dur}</duration>{rate}<start>0</start><end>{dur}</end><in>0</in><out>{dur}</out>")
        media = ""
        if info["video"]:
            media += f'<video><track><clipitem id="mv-{fid}">{body}{fx}</clipitem></track></video>'
            fx = f'<file id="{fid}"/>'
        if info["audio"]:
            media += (f'<audio><track><clipitem id="ma-{fid}">{body}{fx}'
                      "<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>"
                      "</clipitem></track></audio>")
        return (f'<clip id="mc-{fid}"><masterclipid>mc-{fid}</masterclipid><ismasterclip>TRUE</ismasterclip>'
                f"<name>{_esc(Path(src).name)}</name><duration>{dur}</duration>{rate}<in>-1</in><out>-1</out>"
                f"<media>{media}</media></clip>")

    # ビン（Premiere のプロジェクトパネルのフォルダ）：映像／ナレーション／BGM。先に書くのでファイルはここで定義される
    groups = {"映像": [], "ナレーション": [], "BGM": []}
    for c in plan["clips"]:
        groups["映像"].append(c["src"])
    for o in plan.get("overlays", []):
        groups["映像"].append(o["src"])
    groups["ナレーション"].append(plan.get("narrationXml") or plan["narration"])
    for b in plan.get("bgm_xml", []):
        groups["BGM"].append(b["src"])
    bins = ""
    for label, srcs in groups.items():
        uniq = list(dict.fromkeys(srcs))
        if uniq:
            bins += f"<bin><name>{label}</name><children>{''.join(master(x) for x in uniq)}</children></bin>"

    v1, v2, a1, a2 = [], [], [], []
    for k, o in enumerate(plan.get("overlays", []), 1):     # 動画スライドは V2（V1 のスライドの上）
        v2.append(clip(f"o{k}", o["src"], 0.0, o["dur"], o["at"]))
    for k, c in enumerate(plan["clips"], 1):
        v1.append(clip(f"v{k}", c["src"], c["src_in"], c["src_out"], c["at"]))
        if c["kind"] == "slides":
            a1.append(clip(f"n{k}", plan.get("narrationXml") or plan["narration"], c["src_in"], c["src_out"], c["at"], audio=True,
                           gain_db=plan.get("narrationGain") or None))
        elif c.get("audio"):
            a2.append(clip(f"d{k}", c["src"], c["src_in"], c["src_out"], c["at"], audio=True,
                           gain_db=c.get("gainDb", plan.get("narrationGain")) or None))
    # BGM：元の曲をそのまま章の頭に置く（章より長い曲は章の長さで切る。長さは Premiere のリミックスで合わせる）
    a3 = []
    audio_fade = ("<effect><name>Cross Fade (+3dB)</name><effectid>KGAudioTransCrossFade3dB</effectid>"
                  "<effectcategory>audiotransition</effectcategory><effecttype>transition</effecttype>"
                  "<mediatype>audio</mediatype></effect>")
    for k, b in enumerate(plan.get("bgm_xml", []), 1):
        if b.get("fadeIn"):          # 第2章以降：クリップの頭にフェードイン
            st = f(b["at"])
            a3.append(f"<transitionitem><start>{st}</start><end>{st + f(min(b['fadeIn'], b['dur'] / 2))}</end>"
                      f"<alignment>start</alignment>{rate}{audio_fade}</transitionitem>")
        a3.append(clip(f"b{k}", b["src"], 0.0, b["dur"], b["at"], audio=True, gain_db=b.get("gain")))
        if b.get("fade"):
            end = f(b["at"]) + f(b["dur"])
            a3.append(f"<transitionitem><start>{end - f(min(b['fade'], b['dur'] / 2))}</start><end>{end}</end>"
                      f"<alignment>end</alignment>{rate}{audio_fade}</transitionitem>")
    # シーケンスは2つ：「○○_素材」（映像・ナレーション・対話）を、「○○」（完成）に入れ子で置き（音声は A1）、A2 に BGM を並べる。
    # 素材と BGM を分けて触れる（BGM のリミックス・差し替えで素材を動かさない）。完成のシーケンスをそのまま書き出せる
    D = f(plan["duration"])
    audio_format = ("<numOutputChannels>2</numOutputChannels><format><samplecharacteristics>"
                    f"<depth>16</depth><samplerate>{SAMPLE_RATE}</samplerate></samplecharacteristics></format>")
    src_id, src_name = f"sequence-src-{tag}", f"{name}_素材"
    inner = (
        f'<sequence id="{src_id}"><name>{_esc(src_name)}</name><duration>{D}</duration>{rate}'
        f"{timecode}<in>-1</in><out>-1</out>"
        f"<media><video><format>{picture(WIDTH, HEIGHT, with_codec=True)}</format>"
        f"<track>{''.join(v1)}</track>{'<track>' + ''.join(v2) + '</track>' if v2 else ''}</video>"
        f"<audio>{audio_format}<track>{''.join(a1)}</track><track>{''.join(a2)}</track></audio></media></sequence>")

    def nest(cid, seq, extra=""):
        return (f'<clipitem id="{tag}-{cid}"><name>{_esc(src_name)}</name><enabled>TRUE</enabled>'
                f"<duration>{D}</duration>{rate}<start>0</start><end>{D}</end><in>0</in><out>{D}</out>"
                f"{seq}{extra}</clipitem>")
    ref = f'<sequence id="{src_id}"/>'
    ch = lambda n: f"<sourcetrack><mediatype>audio</mediatype><trackindex>{n}</trackindex></sourcetrack>"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5">\n'
        f"<project><name>{_esc(name)}</name><children>{bins}"
        f'<sequence id="sequence-{tag}"><name>{_esc(name)}</name><duration>{D}</duration>{rate}'
        f"{timecode}<in>-1</in><out>-1</out>"
        f"<media><video><format>{picture(WIDTH, HEIGHT, with_codec=True)}</format>"
        f"<track>{nest('nest-v', inner)}</track></video>"
        f"<audio>{audio_format}"
        f"<track>{nest('nest-a1', ref, ch(1))}</track>"      # 入れ子の素材の音声は1トラック（左右に分けて2つ並べると同じ音が2本に見える）
        f"{'<track>' + ''.join(a3) + '</track>' if a3 else ''}"
        "</audio></media></sequence></children></project>\n</xmeml>\n"
    )
    Path(path).write_text(xml, encoding="utf-8")
    return Path(path)


# ---- 1本の MP4（ffmpeg） ------------------------------------------------------------

def _ass_time(t):
    cs = int(round(max(t, 0) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_color(hexcolor, opacity=100):
    """#RRGGBB → ASS の &HAABBGGRR（AA は透明度：00 が不透明）。"""
    r, g, b = hexcolor[1:3], hexcolor[3:5], hexcolor[5:7]
    a = round(255 * (100 - opacity) / 100)
    return f"&H{a:02X}{b}{g}{r}".upper()


def _ass_layers(s, suf=""):
    """1つの見た目の ASS の Style 行と、テロップ1行を重ねて描く Dialogue 行を作る関数。suf：Style の名前の後ろ"""
    bold, fat, _ = TELOP_WEIGHTS[s["weight"]]
    fill = _ass_color(s["color"])
    if s["box"]:     # 帯：BorderStyle 3 は文字の後ろに四角（色は縁の色の欄・余白は縁の太さ）
        border, outline_col, outline = 3, _ass_color(s["boxColor"], s["boxOpacity"]), max(s["outline"], 8)
    else:            # 太らせるぶん、縁はその外側に出す
        border, outline_col, outline = 1, _ass_color(s["outlineColor"]), s["outline"] + fat
    b = -1 if bold and s["font"] not in NO_BOLD_FONTS else 0
    fat_style = (f"Style: Fat{suf},{s['font']},{s['size']},{fill},{fill},{fill},{fill},{b},0,0,0,100,100,0,0,"
                 f"1,{fat},0,2,80,80,{s['marginV']},1\n") if fat else ""

    def style_line(name, col, width):        # 縁の1枚（文字も縁の色で塗る。上の層に隠れる）
        c = _ass_color(col)
        return (f"Style: {name}{suf},{s['font']},{s['size']},{c},{c},{c},{c},{b},0,0,0,100,100,0,0,"
                f"1,{width},0,2,80,80,{s['marginV']},1\n")
    # 重ねる縁：内側の縁（Telop）の外に、2本目・3本目を順に足す。奥（外側）ほど下の層
    outer, extra = (outline if not s["box"] else 0), []
    if not s["box"]:
        for k in ("outline2", "outline3"):
            if s[k] > 0:
                outer += s[k]
                extra.append((f"Ol{k[-1]}", s[k + "Color"], outer))
    extra_styles = "".join(style_line(n, c, w) for n, c, w in extra)
    # 影：文字と縁を透明にした層の影だけを見せる（libass は透明な文字の下の影も描く）。帯のときは帯の影
    has_shadow = s["shadow"] and s["shadowOpacity"] > 0 and (s["shadowX"] or s["shadowY"] or s["shadowBlur"])
    shad_tag = ""
    if has_shadow:
        sc = _ass_color(s["shadowColor"], s["shadowOpacity"])
        shad_tag = (f"{{\\xshad{s['shadowX']}\\yshad{s['shadowY']}\\4c&H{sc[4:]}&\\4a&H{sc[2:4]}&"
                    + (f"\\blur{s['shadowBlur']}" if s["shadowBlur"] and not s["box"] else "") + "}")
    shad_style = ""
    if has_shadow and not s["box"]:
        t_ = "&HFF000000"
        shad_style = (f"Style: Shad{suf},{s['font']},{s['size']},{t_},{t_},{t_},{t_},{b},0,0,0,100,100,0,0,"
                      f"1,{max(outer, 0.01)},0,2,80,80,{s['marginV']},1\n")
    styles = (f"Style: Telop{suf},{s['font']},{s['size']},{fill},{fill},{outline_col},"
              f"{outline_col},{b},0,0,0,100,100,0,0,"
              f"{border},{outline},0,2,80,80,{s['marginV']},1\n{fat_style}{extra_styles}{shad_style}")

    def events(ta, tz, t):           # 奥から：影 → いちばん外の縁 → 外側の縁 → 内側の縁と文字 → 太らせる層
        ev = []
        if shad_style:
            ev.append(f"Dialogue: 0,{ta},{tz},Shad{suf},,0,0,0,,{shad_tag}{t}")
        for i, (n, _, _) in enumerate(reversed(extra)):
            ev.append(f"Dialogue: {1 + i},{ta},{tz},{n}{suf},,0,0,0,,{t}")
        top = 1 + len(extra)
        ev.append(f"Dialogue: {top},{ta},{tz},Telop{suf},,0,0,0,,{shad_tag if s['box'] else ''}{t}")
        if fat:
            ev.append(f"Dialogue: {top + 1},{ta},{tz},Fat{suf},,0,0,0,,{t}")
        return ev
    return styles, events


def _band_extra(screen, who, eff):
    """帯の字幕の1行の、左の色の柱（ASS の図形）と、頭に付ける名前。who：(名前, 色) or None"""
    y, h = screen["band"]
    col = who[1] if who else screen.get("barColor") or "#2747A6"
    bar_h = h - 2 * BAND_BAR_PAD
    c = "&H" + _ass_color(col)[4:]          # 色だけ（&HBBGGRR）
    bar = ("{\\an7\\pos(%d,%d)\\bord0\\shad0\\1c%s&\\p1}m 0 0 l %d 0 l %d %d l 0 %d{\\p0}"
           % (BAND_BAR_X, y + BAND_BAR_PAD, c, BAND_BAR_W, BAND_BAR_W, bar_h, bar_h))
    head = ""
    if who and screen.get("names", True):
        head = ("{\\fs%d\\1c%s&\\3c%s&}%s\\N{\\r}"
                % (max(18, round(eff["size"] * BAND_NAME_RATIO)), c, c, who[0]))
    return bar, head


def write_ass(entries, path, style=None, screen=None, who=None):
    """焼き込み用の字幕（画面のピクセルで大きさを決めるため ASS にする）。見た目は telop_style。
    entries の4つ目に、そのテロップだけの見た目（変えたところだけ）があれば、それを重ねて使う。
    screen：画面の形（screen_layout）。帯があれば、字幕は帯の中に左寄せで出し、後ろの四角は付けない。
    左に話す人の色の柱、名前を出す設定なら上に小さく名前（who：行ごとの (名前, 色) or None）。"""
    s = clean_style(style) if style is not None else telop_style()
    pos = ""
    band = bool(screen and screen.get("band"))
    if band:
        s["box"] = False
        pos = "{\\an4\\pos(%d,%d)}" % (BAND_TEXT_X, screen["band"][0] + screen["band"][1] // 2)
    elif screen and screen.get("textY"):
        s["box"] = False
        pos = "{\\an5\\pos(%d,%d)}" % (WIDTH // 2, screen["textY"])
    who = list(who or [])
    kinds = {}                         # 見た目ごとに Style をまとめる（同じ見た目のテロップは同じ Style）

    def kind(ov):
        eff = clean_style({**s, **ov}) if ov else s
        if pos:
            eff["box"] = False
        key = json.dumps(eff, sort_keys=True)
        if key not in kinds:
            kinds[key] = _ass_layers(eff, "" if not kinds else f"_{len(kinds)}")
        return kinds[key]
    kind(None)
    ev = []
    for i, e in enumerate(entries):
        a, z, t = e[0], e[1], e[2]
        ov = e[3] if len(e) > 3 else None
        w = who[i] if i < len(who) else None
        if band and ov and w and str(ov.get("color", "")).upper() == w[1].upper():
            ov = {k: v for k, v in ov.items() if k != "color"} or None    # 前の作り（字を話す人の色に）は、帯では濃い字に戻す
        _, events = kind(ov)
        text = t.replace(chr(10), chr(92) + "N")
        if band:
            bar, head = _band_extra(screen, w, clean_style({**s, **ov}) if ov else s)
            ev.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(z)},Telop,,0,0,0,,{bar}")
            ev += events(_ass_time(a), _ass_time(z), pos + head + text)
        else:
            ev += events(_ass_time(a), _ass_time(z), pos + text)
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {WIDTH}\nPlayResY: {HEIGHT}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        + "".join(st for st, _ in kinds.values()) + "\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    Path(path).write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


def ass_filter(tmp):
    """作業フォルダの telop.ass を焼く ffmpeg のフィルタ。同梱フォントは作業フォルダにコピーして fontsdir で渡す
    （Windows のパスはフィルタの書き方で崩れやすいので、相対パスにする）。"""
    fonts = [f for f in FONTS_DIR.rglob("*") if f.suffix.lower() in (".ttf", ".otf")] if FONTS_DIR.is_dir() else []
    if not fonts:                       # Bold などの太さ違いのファイルも全部渡す（太字のときに使われる）
        return "ass=telop.ass"
    d = Path(tmp) / "fonts"
    d.mkdir(exist_ok=True)
    for f in fonts:
        shutil.copy2(f, d / f.name)
    return "ass=telop.ass:fontsdir=fonts"


def burn_telop(src, entries, out, log=print, style=None):
    """テロップなしの MP4 にテロップを焼き込む（音声はそのまま。組み立て直さないので速い）。"""
    src, out = Path(src).resolve(), Path(out).resolve()
    dur = probe(src)["duration"] or 0
    tmp_out = out.with_name("." + out.stem + ".書き出し中.mp4")     # 「.」始まり：完成フォルダの一覧に出さない
    with tempfile.TemporaryDirectory() as tmp:
        write_ass(entries, Path(tmp) / "telop.ass", style, screen_of(src.parent),
                  speakers_for(src.with_name(src.stem + "_テロップ.srt"), entries))
        for hw in (True, False):
            used_hw = bool(hw and hw_encoder())
            cmd = [_tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
                   "-i", str(src), "-vf", ass_filter(tmp), "-map", "0:v:0", "-map", "0:a?",
                   *h264_args(20, hw), "-pix_fmt", "yuv420p",
                   "-c:a", "copy", "-movflags", "+faststart", str(tmp_out)]
            rc, err = _encode(cmd, tmp, dur, "テロップの焼き込み中", log)
            if rc == 0:
                break
            tmp_out.unlink(missing_ok=True)
            if not used_hw:
                raise FinishError("テロップの焼き込みに失敗しました。\n" + err.strip()[-800:])
            hw_failed(log)
    return _put_in_place(tmp_out, out)


def _put_in_place(tmp_out, out):
    """書き出し中の名前で作ったファイルを、本当の名前に置き換える。
    前のファイルを動画プレーヤーなどが開いていると置き換えられないので、少し待って試す。
    だめなら別の名前にはせず（字幕調整・納品が古い方を使ってしまう）、分かる言葉で止める。"""
    tmp_out, out = Path(tmp_out), Path(out)
    for _ in range(10):
        try:
            tmp_out.replace(out)
            return out
        except PermissionError:
            time.sleep(0.5)
    try:
        tmp_out.unlink(missing_ok=True)
    except OSError:
        pass
    raise FinishError(f"「{out.name}」がほかのソフト（動画プレーヤーなど）で開かれていて、新しい動画に置き換えられませんでした。"
                      "そのソフトを閉じてから、もう一度書き出してください。")


# ---- スライドの切り替え（12/9）：素材（html2video）には入れず、仕上げでかける ------------------------
# 素材に焼き込むと、1枚だけ作り直したり Premiere で並べ替えたりしたとき、切り替えに前の絵が残る。
# 仕上げでは、スライドの区切りの時刻（timeline.json）で、前のスライドの最後の「長さ」ぶんに、
# 次のスライドの最初の絵を重ねて切り替える（動画の長さ・声との合い方は変えない。html2video と同じ考え方）
SLIDE_TRANSITIONS = {"push": ("プッシュ", "slideleft"), "fade": ("フェード", "fade"),
                     "wipe": ("ワイプ", "wipeleft"), "none": ("なし（カット）", None)}
DEFAULT_SLIDE_TRANSITION = "none"          # 初めはカットだけ（12/18）
SLIDE_TRANSITION_SEC = 1.0


def baked_note_path(video):
    v = Path(video)
    return v.with_name("." + v.name + ".切り替え.json")


def save_baked_transition(video, baked):
    """html2video で書き出したスライドの動画に、切り替えが入っているか（"none"＝入っていない／"baked"＝入っている）。"""
    try:
        write_text_atomic(baked_note_path(video), json.dumps({"baked": "none" if baked == "none" else "baked"}))
    except OSError:
        pass


def baked_transition(video):
    """スライドの動画の切り替え："none"（入っていない）／"baked"（入っている。印が無い前の動画も、入っているとみなす）。"""
    try:
        return json.loads(baked_note_path(video).read_text(encoding="utf-8")).get("baked") or "baked"
    except (OSError, ValueError, AttributeError):
        return "baked"


def transition_cuts(timeline_path):
    """スライドの区切りの時刻（素材の時間）。2枚目以降のスライドの始まり。"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8-sig"))
    return [float(s["start"]) for s in (tl.get("slides") or [])[1:] if s.get("start") is not None]


def slides_chain(src_label, a, b, cuts, tr, norm_v, tag):
    """素材の [a, b] を、中の区切りで切り替えながらつなぐ filter の行。戻り値：(行のリスト, 出口のラベル)。"""
    xf, sec = SLIDE_TRANSITIONS[tr["type"]][1], float(tr["sec"])
    inner = [t for t in cuts if a + 0.05 < t < b - 0.05]
    if not xf or not inner:
        return [f"{src_label}trim=start={a:.4f}:end={b:.4f},setpts=PTS-STARTPTS,{norm_v}[{tag}]"], tag
    edges = [a] + inner + [b]
    n = len(edges) - 1
    lines = [f"{src_label}split={n}" + "".join(f"[{tag}s{i}]" for i in range(n))]
    for i in range(n):
        lines.append(f"[{tag}s{i}]trim=start={edges[i]:.4f}:end={edges[i + 1]:.4f},setpts=PTS-STARTPTS,{norm_v}[{tag}p{i}]")
    cur, length = f"{tag}p0", edges[1] - edges[0]
    for i in range(1, n):
        d = min(sec, (edges[i] - edges[i - 1]) / 2, (edges[i + 1] - edges[i]) / 2)
        if d < 0.1:                                 # 短すぎるスライド：切り替えずにつなぐ
            lines.append(f"[{cur}][{tag}p{i}]concat=n=2:v=1:a=0[{tag}x{i}]")
        else:                                       # 次のスライドの最初の絵を d 秒のばして重ねる（長さは変わらない）
            lines.append(f"[{tag}p{i}]tpad=start_duration={d:.4f}:start_mode=clone[{tag}q{i}]")
            lines.append(f"[{cur}][{tag}q{i}]xfade=transition={xf}:duration={d:.4f}:offset={length - d:.4f}[{tag}x{i}]")
        cur, length = f"{tag}x{i}", length + edges[i + 1] - edges[i]
    lines.append(f"[{cur}]null[{tag}]")
    return lines, tag


DIALOGUE_DIP_SEC = 1.0      # 対話パートの前後のつなぎ：暗転の長さ（暗くなる半分＋明るくなる半分）。0 で切り替えなし
DIALOGUE_DIP_AUDIO = 0.2    # 暗転のところの声のフェード（片側の秒数。プツッという音を防ぐ。声を食わないよう短く）


def dialogue_dips(plan, sec=DIALOGUE_DIP_SEC):
    """対話パートの前後のつなぎ目の時刻と、片側の長さ：[(時刻, 片側の秒数)]。動画の長さは変えない。"""
    out, clips = [], plan["clips"]
    for k in range(1, len(clips)):
        p, c = clips[k - 1], clips[k]
        if (p["kind"] == "dialogue") == (c["kind"] == "dialogue") or not sec:
            continue
        half = min(sec / 2, (p["src_out"] - p["src_in"]) / 2, (c["src_out"] - c["src_in"]) / 2)
        if half > 0.04:
            out.append((c["at"], half))
    return out


def dip_filters(dips):
    """暗転の ffmpeg フィルタ（映像・声）。つなぎ目の前後だけ効かせる（enable）ので、何か所でも続けて書ける。"""
    v, a = [], []
    for t, h in dips:
        v.append(f"fade=t=out:st={t - h:.4f}:d={h:.4f}:enable='between(t,{t - h:.4f},{t:.4f})'")
        v.append(f"fade=t=in:st={t:.4f}:d={h:.4f}:enable='between(t,{t:.4f},{t + h:.4f})'")
        d = min(DIALOGUE_DIP_AUDIO, h)
        a.append(f"afade=t=out:st={t - d:.4f}:d={d:.4f}:enable='between(t,{t - d:.4f},{t:.4f})'")
        a.append(f"afade=t=in:st={t:.4f}:d={d:.4f}:enable='between(t,{t:.4f},{t + d:.4f})'")
    return ",".join(v), ",".join(a)


def stem_paths(mp4):
    """字幕調整で音量を聞き比べるための、声だけ・BGM だけの音（「.」始まりの隠しファイル。MP4 と同じフォルダ）。"""
    mp4 = Path(mp4)
    return mp4.with_name(f".{mp4.stem}.声.m4a"), mp4.with_name(f".{mp4.stem}.BGM.m4a")


def stems(mp4):
    """その MP4 といっしょに作った、声だけ・BGM だけの音。{"voice": パス, "bgm": パス or None}（無ければ None）"""
    mp4 = Path(mp4)
    voice, bgm = stem_paths(mp4)
    if not mp4.exists() or not voice.exists() or abs(voice.stat().st_mtime - mp4.stat().st_mtime) > 300:
        return None                                    # 前の版で書き出した MP4、または MP4 だけ作り直した
    ok_bgm = bgm.exists() and abs(bgm.stat().st_mtime - mp4.stat().st_mtime) <= 300
    return {"voice": str(voice), "bgm": str(bgm) if ok_bgm else None}


def assemble_mp4(plan, out, telop_entries=None, log=print):
    """並びどおりに1本の MP4 にする。telop_entries（完成の時間軸）を渡すと焼き込む。
    テロップなし（字幕調整で使う MP4）のときは、声だけ・BGM だけの音も一緒に書き出す（音量の聞き比べ用）。"""
    ffmpeg = _tool("ffmpeg")
    with_stems = not telop_entries
    fps = plan["fps"]
    inputs = [plan["slidesVideo"], plan["narration"]]
    graph, cat = [], []
    norm_v = f"fps={fps},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease," \
             f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    norm_a = f"aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"
    for k, c in enumerate(plan["clips"]):
        dur = c["src_out"] - c["src_in"]
        if c["kind"] == "slides":
            if plan.get("transition"):            # スライドの区切りで切り替える（素材に切り替えが入っていないとき）
                lines, _ = slides_chain("[0:v]", c["src_in"], c["src_out"], plan["transition"]["cuts"],
                                        plan["transition"], norm_v, f"v{k}")
                graph.extend(lines)
            else:
                graph.append(f"[0:v]trim=start={c['src_in']:.4f}:end={c['src_out']:.4f},setpts=PTS-STARTPTS,{norm_v}[v{k}]")
            ng = plan.get("narrationGain") or 0
            boost = f",volume={ng:.2f}dB,alimiter=limit=0.95:level=disabled" if ng else ""
            graph.append(f"[1:a]atrim=start={c['src_in']:.4f}:end={c['src_out']:.4f},asetpts=PTS-STARTPTS,{norm_a}{boost}[a{k}]")
        else:
            inputs.append(c["src"])
            i = len(inputs) - 1
            graph.append(f"[{i}:v]trim=duration={dur:.4f},setpts=PTS-STARTPTS,{norm_v}[v{k}]")
            if c.get("audio"):
                ng = c.get("gainDb", plan.get("narrationGain")) or 0
                boost = f",volume={ng:.2f}dB,alimiter=limit=0.95:level=disabled" if ng else ""
                graph.append(f"[{i}:a]atrim=duration={dur:.4f},asetpts=PTS-STARTPTS,{norm_a}{boost}[a{k}]")
            else:
                graph.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=duration={dur:.4f},{norm_a}[a{k}]")
        cat.append(f"[v{k}][a{k}]")
    graph.append(f"{''.join(cat)}concat=n={len(plan['clips'])}:v=1:a=1[vc][ac00]")
    dips = dialogue_dips(plan)
    dip_v, dip_a = dip_filters(dips)
    if dips:
        log(f"    対話パートの前後を暗転でつなぎます（{len(dips)}か所・{DIALOGUE_DIP_SEC:g}秒）")
        graph.append(f"[ac00]{dip_a}[ac0x]")
    else:
        graph.append("[ac00]anull[ac0x]")
    if with_stems:                                              # 声だけの音（音量の聞き比べ用）
        graph.append("[ac0x]asplit=2[ac0][vstem]")
    else:
        graph.append("[ac0x]anull[ac0]")
    bgm_stem = with_stems and bool(plan.get("bgm"))
    if plan.get("bgm"):                                         # BGM を、その区切りの時刻から混ぜる
        mix, only = ["[ac0]"], []
        for k, b in enumerate(plan["bgm"]):
            inputs.append(b["src"])
            i = len(inputs) - 1
            ms = int(round(b["at"] * 1000))
            if bgm_stem:
                graph.append(f"[{i}:a]{norm_a},adelay={ms}|{ms},asplit=2[bg{k}][bs{k}]")
                only.append(f"[bs{k}]")
            else:
                graph.append(f"[{i}:a]{norm_a},adelay={ms}|{ms}[bg{k}]")
            mix.append(f"[bg{k}]")
        graph.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0[ac]")
        if bgm_stem:                                            # BGM だけの音（長さは動画と同じ）
            graph.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=duration={plan['duration']:.4f},{norm_a}[bsil]")
            graph.append(f"[bsil]{''.join(only)}amix=inputs={len(only) + 1}:duration=first:normalize=0[bstem]")
    else:
        graph.append("[ac0]anull[ac]")
    vout = "[vc]"
    for k, o in enumerate(plan.get("overlays", [])):        # 動画スライドを、その時間だけ上に重ねる
        inputs.append(o["src"])
        i = len(inputs) - 1
        graph.append(f"[{i}:v]{norm_v},setpts=PTS-STARTPTS+{o['at']:.4f}/TB[ov{k}]")
        graph.append(f"{vout}[ov{k}]overlay=0:0:eof_action=pass[vo{k}]")
        vout = f"[vo{k}]"
    if dips:                                                # 暗転は動画スライドを重ねた後に（重ねた動画も一緒に暗くする）
        graph.append(f"{vout}{dip_v}[vd]")
        vout = "[vd]"
    lay = plan.get("screen")
    if lay:                                                 # 画面の形：スライドを縮める・字幕の帯（暗転の後に。帯は暗くしない）
        talk = [(c["at"], c["at"] + c["src_out"] - c["src_in"]) for c in plan["clips"] if c["kind"] == "dialogue"]
        if talk:    # 対話の場面は、対話の動画に字幕があるので、帯をかけずに全画面のまま出す（12/18）
            on = "+".join(f"between(t,{a:.4f},{b:.4f})" for a, b in talk)
            graph.append(f"{vout}split=2[vsa][vsb]")
            graph.append(f"[vsa]{screen_filter(lay)}[vsc]")
            graph.append(f"[vsc][vsb]overlay=0:0:enable='{on}'[vs]")
        else:
            graph.append(f"{vout}{screen_filter(lay)}[vs]")
        vout = "[vs]"
    out = Path(out).resolve()
    tmp_mp4 = out.with_name("." + out.stem + ".書き出し中.mp4")     # 「.」始まり：完成フォルダの一覧に出さない
    voice_stem, bgm_stem_path = stem_paths(out)
    tmp_voice = voice_stem.with_name(voice_stem.stem + ".書き出し中.m4a")
    tmp_bgm = bgm_stem_path.with_name(bgm_stem_path.stem + ".書き出し中.m4a")
    with tempfile.TemporaryDirectory() as tmp:
        if telop_entries:
            write_ass(telop_entries, Path(tmp) / "telop.ass", effective_style(out.parent), lay)
            graph.append(f"{vout}{ass_filter(tmp)}[vt]")      # パスの書き方の問題を避けるため、作業フォルダで実行する
            vout = "[vt]"
        for hw in (True, False):
            used_hw = bool(hw and hw_encoder())
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
            for p in inputs:
                cmd += ["-i", str(Path(p).resolve())]
            cmd += ["-filter_complex", ";".join(graph), "-map", vout, "-map", "[ac]",
                    *h264_args(20, hw), "-pix_fmt", "yuv420p", "-r", f"{fps}",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp_mp4)]
            if with_stems:
                cmd += ["-map", "[vstem]", "-c:a", "aac", "-b:a", "128k", str(tmp_voice)]
                if bgm_stem:
                    cmd += ["-map", "[bstem]", "-c:a", "aac", "-b:a", "128k", str(tmp_bgm)]
            rc, err = _encode(cmd, tmp, plan["duration"], "書き出し中", log)
            if rc == 0:
                break
            for f in (tmp_mp4, tmp_voice, tmp_bgm):
                f.unlink(missing_ok=True)
            if not used_hw:
                raise FinishError("動画の書き出しに失敗しました。\n" + err.strip()[-800:])
            hw_failed(log)
    # 書き出し中の名前で作ってから置き換える（途中で止まっても、前の動画が壊れたまま残らない）
    done = _put_in_place(tmp_mp4, out)
    if with_stems:                    # 聞き比べ用の音は、置き換えられなくても動画には関係ないので止めない
        for tmp_f, dst in ((tmp_voice, voice_stem), (tmp_bgm, bgm_stem_path)):
            try:
                if tmp_f.exists():
                    tmp_f.replace(dst)
                else:
                    dst.unlink(missing_ok=True)       # BGM なしで作り直した：前の BGM だけの音は消す
            except OSError:
                tmp_f.unlink(missing_ok=True)
    return done


# ---- 見本：書き出さずに字幕を調整する（12/18） ------------------------------------------
# 字幕調整の画面は、組み立てた動画の代わりに、素材の動画をブラウザーで順に流して見せる（描き直さないので待たない）。
# ここでは声だけ・BGM だけの音（数秒で作れる）と、どの時刻にどの動画のどこを出すかの並びを作る。
PREVIEW_FILE = ".{name}.見本.json"


def preview_paths(out_dir, name):
    out_dir = Path(out_dir)
    # 音は WAV（AAC に圧縮すると十数秒かかる。WAV なら1秒ほど。見本なので大きさは気にしない）
    return (out_dir / PREVIEW_FILE.format(name=name), out_dir / f".{name}.見本.声.wav", out_dir / f".{name}.見本.BGM.wav")


def render_preview_audio(plan, voice_out, bgm_out, log=print):
    """声だけ（ナレーション・対話。暗転のところは小さく）と BGM だけの音を作る。完成の動画と同じ時間軸。"""
    ffmpeg = _tool("ffmpeg")
    inputs = [plan["narration"]]
    graph, cat = [], []
    norm_a = f"aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"
    for k, c in enumerate(plan["clips"]):
        dur = c["src_out"] - c["src_in"]
        if c["kind"] == "slides":
            ng = plan.get("narrationGain") or 0
            boost = f",volume={ng:.2f}dB,alimiter=limit=0.95:level=disabled" if ng else ""
            graph.append(f"[0:a]atrim=start={c['src_in']:.4f}:end={c['src_out']:.4f},asetpts=PTS-STARTPTS,{norm_a}{boost}[a{k}]")
        elif c.get("audio"):
            inputs.append(c["src"])
            ng = c.get("gainDb", plan.get("narrationGain")) or 0
            boost = f",volume={ng:.2f}dB,alimiter=limit=0.95:level=disabled" if ng else ""
            graph.append(f"[{len(inputs) - 1}:a]atrim=duration={dur:.4f},asetpts=PTS-STARTPTS,{norm_a}{boost}[a{k}]")
        else:
            graph.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=duration={dur:.4f},{norm_a}[a{k}]")
        cat.append(f"[a{k}]")
    graph.append(f"{''.join(cat)}concat=n={len(plan['clips'])}:v=0:a=1[ac00]")
    _, dip_a = dip_filters(dialogue_dips(plan))
    graph.append(f"[ac00]{dip_a}[voice]" if dip_a else "[ac00]anull[voice]")
    maps = [("[voice]", voice_out)]
    if plan.get("bgm"):
        only = []
        for k, b in enumerate(plan["bgm"]):
            inputs.append(b["src"])
            ms = int(round(b["at"] * 1000))
            graph.append(f"[{len(inputs) - 1}:a]{norm_a},adelay={ms}|{ms}[bs{k}]")
            only.append(f"[bs{k}]")
        graph.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=duration={plan['duration']:.4f},{norm_a}[bsil]")
        graph.append(f"[bsil]{''.join(only)}amix=inputs={len(only) + 1}:duration=first:normalize=0[bstem]")
        maps.append(("[bstem]", bgm_out))
    else:
        Path(bgm_out).unlink(missing_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for x in inputs:
        cmd += ["-i", str(Path(x).resolve())]
    cmd += ["-filter_complex", ";".join(graph)]
    for lab, f in maps:
        cmd += ["-map", lab, "-c:a", "pcm_s16le", str(Path(f).resolve())]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise FinishError("見本の音を作れませんでした。\n" + (r.stderr or "").strip()[-800:])


def write_preview(plan, out_dir, name, timeline_path, inputs, log=print, mix=None):
    """見本の並び（どの時刻に、どの動画のどこを出すか）と音を作って、完成フォルダに置く。"""
    manifest, voice, bgm = preview_paths(out_dir, name)
    render_preview_audio(plan, voice, bgm, log)
    segs = [{"src": c["src"], "from": round(c["src_in"], 3), "at": round(c["at"], 3),
             "dur": round(c["src_out"] - c["src_in"], 3), "kind": c["kind"]} for c in plan["clips"] if c.get("src")]
    ovs = [{"src": o["src"], "at": round(o["at"], 3), "dur": round(o["dur"], 3)} for o in plan.get("overlays") or []]
    data = {"duration": round(plan["duration"], 3), "segments": segs, "overlays": ovs, "screen": plan.get("screen"),
            "voice": str(voice), "bgm": str(bgm) if bgm.exists() else None,
            "scenes": scenes_from_plan(plan, timeline_path), "made": time.time(), "mix": mix,
            "inputs": {k: str(v) for k, v in (inputs or {}).items() if v}}
    write_text_atomic(manifest, json.dumps(data, ensure_ascii=False, indent=1))
    # 画面の形も記録する（字幕の見た目を帯の形で決めるため）。見本の方が新しい間は、焼き込みだけの書き出しはせず、
    # 「テロップ入りで書き出す」で組み立てから作るので、古い形の動画に新しい形の字幕を焼き込むことはない
    save_screen(out_dir, plan.get("screen"))
    log(f"✅ 字幕調整の見本：{len(segs)}本の動画を並べて見せます（書き出しは「テロップ入りで書き出す」で1回だけ）")
    return manifest


def load_preview(out_dir, name):
    """見本の並び（無ければ None）。"""
    manifest = preview_paths(out_dir, name)[0]
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not Path(data.get("voice") or "-").exists():
        return None
    data["mtime"] = manifest.stat().st_mtime
    # 見本を作ったあとに変わった・無くなった素材（あれば、開くときに見本を作り直す）
    data["changed"] = [k for k, v in (data.get("inputs") or {}).items()
                       if not Path(v).exists() or Path(v).stat().st_mtime > data["mtime"] + MTIME_SLACK]
    return data


# ---- まとめ ---------------------------------------------------------------------

TITLE_SEC = 3.0           # 冒頭のタイトルの画面の長さ（⑥ タイトル＋VOICEVOX のクレジット。サムネイルにも使う）
TITLE_BG, TITLE_FG, TITLE_SUB, TITLE_ACCENT = "#FFFFFF", "#1F2430", "#6B7280", "#2E8B7A"
TITLE_WRAP = 16           # タイトル1行の最大文字数（全角換算）


def _width(t):
    return sum(0.5 if ord(ch) < 0x2E80 else 1 for ch in t)


def wrap_title(title, n=TITLE_WRAP):
    """タイトルを n 文字ぐらいで折り返す。空白（全角も）の切れ目を優先し、長い塊だけ途中で切る。"""
    out = []
    for word in [w for w in re.split(r"[\s\u3000]+", title.strip()) if w]:
        if out and _width(out[-1]) + 0.5 + _width(word) <= n:
            out[-1] += " " + word
            continue
        while _width(word) > n:
            k, w = 0, 0.0
            while k < len(word) and w + _width(word[k]) <= n:
                w += _width(word[k])
                k += 1
            out.append(word[:k])
            word = word[k:]
        if word:
            out.append(word)
    return out or [title]


def title_card(title, credits, dst, fps, thumb=None, font=None):
    """冒頭のタイトルの画面（音なしの MP4）。thumb を渡すと、同じ絵の PNG（サムネイル用）も書く。
    文字はテロップと同じ ASS（同梱フォント）で描く。credits：["VOICEVOX:ずんだもん", …]（空でもよい）"""
    dst = Path(dst)
    font = font or telop_style()["font"]
    lines = wrap_title(title)[:4]
    size = 96 if len(lines) <= 2 else 80
    csize = 34 if len(credits) <= 4 else 28
    st = lambda name, sz, col, bold: (f"Style: {name},{font},{sz},{_ass_color(col)},{_ass_color(col)},{_ass_color(TITLE_BG)},"
                                      f"{_ass_color(TITLE_BG)},{bold},0,0,0,100,100,0,0,1,0,0,5,80,80,0,1\n")
    head = ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {WIDTH}\nPlayResY: {HEIGHT}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding\n"
            + st("Title", size, TITLE_FG, -1) + st("Credit", csize, TITLE_SUB, 0) + st("Bar", 10, TITLE_ACCENT, 0)
            + "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    end = _ass_time(TITLE_SEC + 1)
    gap = int(size * 1.35)
    cgap = int(csize * 1.5)
    block = gap * len(lines) + (60 + cgap * len(credits) if credits else 0)
    y = HEIGHT // 2 - block // 2 + gap // 2 - 20
    ev = []
    for k, t in enumerate(lines):
        ev.append(f"Dialogue: 0,0:00:00.00,{end},Title,,0,0,0,,{{\\pos({WIDTH // 2},{y + k * gap})}}{t}")
    bar_y = y + gap * len(lines) - gap // 2 + 30
    ev.append(f"Dialogue: 0,0:00:00.00,{end},Bar,,0,0,0,,{{\\pos({WIDTH // 2},{bar_y})\\p1}}m 0 0 l 120 0 120 6 0 6{{\\p0}}")
    for k, t in enumerate(credits):
        ev.append(f"Dialogue: 0,0:00:00.00,{end},Credit,,0,0,0,,{{\\pos({WIDTH // 2},{bar_y + 60 + k * cgap})}}{t}")
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "telop.ass").write_text(head + "\n".join(ev) + "\n", encoding="utf-8")
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name("." + dst.stem + ".書き出し中.mp4")
        r = subprocess.run([_tool("ffmpeg"), "-y", "-v", "error", "-f", "lavfi",
                            "-i", f"color=c={TITLE_BG.replace('#', '0x')}:s={WIDTH}x{HEIGHT}:r={fps:g}:d={TITLE_SEC}",
                            "-vf", f"{ass_filter(tmp)},format=yuv420p", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                            "-an", str(part)], cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            part.unlink(missing_ok=True)
            raise FinishError("タイトルの画面を作れませんでした。\n" + r.stderr.strip()[-600:])
        card = _put_in_place(part, dst)
    if thumb:
        thumb = Path(thumb)
        tmp_png = thumb.with_name("." + thumb.stem + ".書き出し中.png")
        _run([_tool("ffmpeg"), "-y", "-v", "error", "-ss", "1", "-i", str(card), "-frames:v", "1", str(tmp_png)],
             "サムネイルの画像づくり")
        _put_in_place(tmp_png, thumb)
    return card


def add_title(plan, title, credits, material_dir, thumb, name, log=print):
    """並びの最初にタイトルの画面を足し、ほかのクリップを後ろにずらす。足した秒数を返す。"""
    card = title_card(title, credits, Path(material_dir) / "タイトル" / f"{name}_タイトル.mp4", plan["fps"], thumb)
    for c in plan["clips"]:
        c["at"] += TITLE_SEC
    plan["clips"].insert(0, {"kind": "title", "src": str(card), "src_in": 0.0, "src_out": TITLE_SEC,
                             "at": 0.0, "audio": False})
    plan["duration"] += TITLE_SEC
    log(f"    冒頭にタイトル（{TITLE_SEC:g}秒）：{title}" + (f"／{'、'.join(credits)}" if credits else ""))
    return TITLE_SEC


def finish(timeline_path, slides_video, dialogue_videos, out_dir, name, telop_srt=None,
           premiere=True, mp4=False, burn=False, log=print, slides_json=None, bgm=None, narration_gain=None,
           premiere_project=False, title=None, credits=None, insert_title=False, slide_transition=None,
           preview=False):
    """仕上げの書き出し。戻り値：書き出したファイルの一覧。
    title：冒頭のタイトルの画面に出す題（None なら足さない）。credits：その下に出す文（["VOICEVOX:ずんだもん", …]）。
    タイトルの絵は「完成」に <名前>_サムネイル.png としても書く。
    insert_title：冒頭に3秒のタイトルの画面を入れるか（既定は入れない。表紙のスライドに題とクレジットがあるため。サムネイルは作る）
    preview：書き出さずに、字幕調整の見本（テロップ・声・BGM の音・並び）だけ作る（数秒）"""
    out_dir = Path(out_dir)
    if preview:
        premiere = mp4 = burn = False
    out_dir.mkdir(parents=True, exist_ok=True)
    baked = baked_transition(slides_video) if slides_video else "baked"     # 差し替える前の動画で見る
    if premiere:      # Premiere が拡大してしまう書き方の動画は、直したコピーに差し替える
        mat = out_dir.parent / "動画素材"
        slides_video = premiere_safe(slides_video, mat, log) if slides_video else slides_video
        dialogue_videos = {k: (premiere_safe(v, mat, log) if v else v) for k, v in dialogue_videos.items()}
    plan = build_plan(timeline_path, slides_video, dialogue_videos)
    tr = slide_transition if slide_transition in SLIDE_TRANSITIONS else DEFAULT_SLIDE_TRANSITION
    if baked != "none":
        if tr != "none":
            log("    スライドの切り替え：スライドの動画に、html2video の切り替えが入っているので、仕上げでは足しません"
                "（「4 html2video」で書き出し直すと、仕上げで選んだ切り替えになります）")
    elif tr != "none":
        plan["transition"] = {"type": tr, "sec": SLIDE_TRANSITION_SEC, "cuts": transition_cuts(timeline_path)}
        log(f"    スライドの切り替え：{SLIDE_TRANSITIONS[tr][0]}（{SLIDE_TRANSITION_SEC:g}秒）")
    plan["narrationGain"] = NARRATION_GAIN_DB if narration_gain is None else float(narration_gain)
    if plan["narrationGain"]:
        log(f"    声の音量（ナレーション・対話）：{plan['narrationGain']:+.1f}dB")
    match_dialogue_loudness(plan, log)
    lead = 0.0
    if title and insert_title:
        lead = add_title(plan, title, credits or [], out_dir.parent / "動画素材", out_dir / f"{name}_サムネイル.png",
                         name, log)
    elif title and not preview:     # 動画には入れず、同じ絵のサムネイルの画像だけ作る
        title_card(title, credits or [], out_dir.parent / "動画素材" / "タイトル" / f"{name}_タイトル.mp4", plan["fps"],
                   out_dir / f"{name}_サムネイル.png", font=effective_style(out_dir)["font"])
        log(f"    サムネイルの画像：{name}_サムネイル.png（題：{title}）")
    plan["screen"] = None
    if slides_json and Path(slides_json).exists():
        try:
            sdata = json.loads(Path(slides_json).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sdata = {}
        plan["screen"] = screen_layout(sdata.get("screen"), sdata.get("theme"))
        prev = screen_of(out_dir)
        if plan["screen"] and prev and "names" in prev:      # 字幕調整の画面で決めた「名前を出す・出さない」を引き継ぐ
            plan["screen"]["names"] = bool(prev["names"])
        if plan["screen"]:
            log(f"    画面の形：{plan['screen']['label']}")
    order = " → ".join(f"対話(スライド{c['slide']})" if c["kind"] == "dialogue" else
                       "タイトル" if c["kind"] == "title" else f"part{c['part']}" for c in plan["clips"])
    log(f"[仕上げ] 並び：{order}／全体 {plan['duration']:.1f}秒")
    if slides_json and Path(slides_json).exists():
        plan["overlays"] = video_overlays(plan, timeline_path, slides_json, out_dir.parent / "動画素材", log)
    if bgm and bgm.get("on") and slides_json and Path(slides_json).exists():
        # bgm = {"on": True, "tracks": {区切りの番号: 曲のパス}, "gain": BGM の音量（dB、既定 -15）}
        secs = assign_bgm(bgm_sections(plan, timeline_path, slides_json), *bgm_tracks(bgm.get("dir")))
        for i, sc in enumerate(secs):
            t = (bgm.get("tracks") or {}).get(str(i)) or (bgm.get("tracks") or {}).get(i)
            if t:
                sc["track"] = t
        bgm_copy = out_dir.parent / "動画素材" / "BGM"          # 使った曲を動画フォルダにまとめる（D ドライブが無くても開ける）
        for sc in secs:
            if sc.get("track") and not Path(sc["track"]).exists():
                kept = bgm_copy / Path(sc["track"]).name        # 前に動画フォルダへ写した同じ曲があれば、それを使う
                if kept.exists():
                    log(f"    BGM：{Path(sc['track']).name} が元の場所に無いので、動画素材\BGM の写しを使います")
                    sc["track"] = str(kept)
                else:
                    log(f"    ⚠ BGM：{sc['label']} の曲が見つかりません（{sc['track']}）。この章は BGM なしになります")
        for sc in secs:
            if sc.get("track") and Path(sc["track"]).exists():
                src = Path(sc["track"])
                dst = bgm_copy / src.name
                if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                    bgm_copy.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    log(f"    BGM を動画フォルダにコピー：{dst.name}")
                sc["track"] = str(dst)
        # 音量：曲ごとに揃える（below：声より何 dB 小さく）。前の画面から gain だけが来たときは一律
        used = [sc["track"] for sc in secs if sc.get("track") and Path(sc["track"]).exists()]
        if bgm.get("gain") is not None and bgm.get("below") is None:
            gain = float(bgm["gain"])
            gains = {t: gain for t in used}
        else:
            gains = bgm_track_gains(used, plan["narration"], plan.get("narrationGain"), bgm.get("below"), log)
        trans = BGM_TRANSITION_SEC if bgm.get("transition") is None else float(bgm["transition"])
        fade = BGM_FADE_OUT if bgm.get("fade") is None else float(bgm["fade"])
        fade_in = BGM_FADE_IN if bgm.get("fadeIn") is None else float(bgm["fadeIn"])
        plan["bgm_xml"] = []
        for k, sc in enumerate(secs):
            if sc.get("track") and Path(sc["track"]).exists():
                tdur = probe(sc["track"])["duration"]
                cut = bgm_cut(sc, trans)
                # 曲が切る位置より長いときだけ切って、そこに向けてフェードアウト（短い曲は自然に終わらせる）
                plan["bgm_xml"].append({"src": sc["track"], "at": sc["start"], "label": sc["label"],
                                        "dur": min(tdur, cut), "fade": fade if tdur > cut and fade > 0 else 0,
                                        "fadeIn": fade_in if k > 0 and fade_in > 0 else 0, "gain": gains.get(sc["track"], BGM_GAIN_DB)})
                log(f"    BGM {sc['label']}：{Path(sc['track']).name}（{sc['end'] - sc['start']:.0f}秒の章・"
                    f"曲 {tdur:.0f}秒・{plan['bgm_xml'][-1]['gain']:+.1f}dB）")
        if mp4 or burn or preview:   # 1本の MP4 は Premiere を通らないので、繰り返し・フェードを付けた BGM を作って混ぜる
            plan["bgm"] = render_bgm(secs, plan["narration"], out_dir.parent / "動画素材", log, gains, trans, fade,
                                     fade_in)
    entries = read_srt(telop_srt) if telop_srt and Path(telop_srt).exists() else None
    if entries and slides_json and Path(slides_json).exists():
        n = len(entries)
        entries = drop_title_telop(entries, timeline_path, slides_json)
        if n != len(entries):
            log(f"    テロップ：タイトル・章扉の {n - len(entries)}行は出しません")
    who = []
    if entries:
        entries, who = speaker_telop(shift_srt(entries, plan))
        entries = rewrap(entries, BAND_WRAP if plan.get("screen") else None)    # 帯は左寄せで右端近くまで使う
        names = [n for n in dict.fromkeys(who) if n]
        if names:
            cols = speaker_colors(names)
            log("    テロップ：掛け合いなので、話す人の名前を外し、"
                + ("帯の左の柱の色と名前で分けます（" if plan.get("screen") else "人ごとに色を変えます（")
                + "・".join(f"{n}＝{dict(SPEAKER_COLORS).get(cols[n], cols[n])}" for n in names) + "）")
    else:
        entries = None
    if (burn or premiere) and telop_srt and not entries:
        log("    ⚠ テロップを読めませんでした（テロップなしで続けます）")
    made = []
    if entries:
        srt = out_dir / f"{name}_テロップ.srt"
        if plan.get("screen"):      # 帯の字幕：掛け合いの外の行は、ナレーションの声の名前を出す（12/18）
            narr = narrator_lines(entries, who, plan, timeline_path)
            who = [None if n else w for w, n in zip(who, narr)]
        else:
            narr = [False] * len(who)
        cols = speaker_colors([n for n in dict.fromkeys(who) if n]) if any(who) else {}
        shown, shown_cols = voice_names_for_band(who, cols, timeline_path, log)
        if any(narr):
            try:
                import tts
                nname = tts.narrator_voice_name(timeline_path, log)
            except Exception:
                nname = None
            if nname:
                shown = [nname if n else w for w, n in zip(shown, narr)]
                shown_cols = {**shown_cols, nname: shown_cols.get(nname) or plan["screen"].get("barColor") or "#2747A6"}
                log(f"    テロップ：ナレーションの行は、帯にナレーターの声の名前（{nname}）を出します")
        save_speakers(srt, entries, shown, shown_cols)     # 行ごとの話す人（帯の字幕の名前・柱の色。手で直したテロップにも時間で合わせる）
        keep = kept_edit(srt, telop_srt, plan["duration"], lead)
        if keep is not None and keep is not False:
            # 字幕調整の画面で手で直したもの：元のテロップも動画の長さも同じなら、そのまま使う
            # （冒頭のタイトルを足した・外したときは、そのぶんずらす）
            entries = shift_kept(srt, keep, plan["duration"])
            log(f"    テロップ：字幕調整の画面で直したものを使います（{srt.name}　{len(entries)}行"
                + (f"・冒頭のタイトルのぶん {keep:+g}秒ずらしました" if keep else "") + "）")
        else:
            if keep is False:
                bak = backup_edited_telop(srt)
                log("    ⚠ 前に字幕調整の画面で直したテロップは、テロップか動画が変わったため使えません。"
                    "作り直したので、もう一度調整してください"
                    + (f"（前に直したものは「{bak.name}」に残しました。直した文を見ながら調整できます）" if bak else ""))
            write_srt(entries, srt)
            if any(who) and not plan.get("screen"):
                # 帯の無い形：話す人ごとの色は、テロップ1行ごとの見た目として残す（字幕調整の画面で1行ずつ変えられる）
                save_block_styles(srt, [(a, b, t, {"color": cols[w]} if w else None)
                                        for (a, b, t), w in zip(entries, who)])
            else:
                save_block_styles(srt, [])
            _note_source(srt, telop_srt, plan["duration"])
            log(f"    テロップ（完成の時間軸）：{srt.name}　{len(entries)}行")
        made.append(str(srt))
    if premiere:
        # ナレーションは動画のタイトル付きの名前で 動画素材 に置いて、それを XML から使う。
        # どの動画も narration.mp3 だと、Premiere は同じプロジェクトにある別の動画の narration.mp3 につないでしまう
        src = Path(plan["narration"])
        if src.stem.endswith("_ナレーション"):
            plan["narrationXml"] = str(src)
        else:
            dst = out_dir.parent / "動画素材" / f"{name}_ナレーション{src.suffix}"
            if not dst.exists() or dst.stat().st_size != src.stat().st_size or dst.stat().st_mtime < src.stat().st_mtime:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                log(f"    ナレーションをタイトル付きの名前で置きました：動画素材\\{dst.name}")
            plan["narrationXml"] = str(dst)
        xml = write_premiere_xml(plan, out_dir / f"{name}_Premiere.xml", name)
        made.append(str(xml))
        log(f"✅ Premiere 用：{xml}")
        if premiere_project:        # パートフォルダ（完成 の1つ上）に .prproj
            made += premiere_project_files(out_dir.parent, name, log)
    if burn and not entries:
        raise FinishError("テロップを焼き込むには、テロップ（SRT）が必要です。")
    ins = {"音声（timeline）": timeline_path, "スライドの動画": slides_video, "テロップ": telop_srt}
    for k, v in sorted((dialogue_videos or {}).items()):
        ins[f"対話の動画（スライド{k}）"] = v
    if preview:
        made.append(str(write_preview(plan, out_dir, name, timeline_path, ins, log,
                                      mix={"bgm": bgm if bgm and bgm.get("on") else None, "narrationGain": narration_gain})))
        return made
    if mp4 or burn:     # テロップなしを組み立ててから、それにテロップを焼き込む
        # （1回の ffmpeg で2本を同時に作るより、続けて2回の方が速かった。12/18 に測定：126秒 対 103秒）
        log("    1本の MP4 に書き出し …" if mp4 else "    テロップなしの MP4 に書き出し …")
        clean = assemble_mp4(plan, out_dir / f"{name}.mp4", None, log)
        record_mix(clean, bgm if bgm and bgm.get("on") else None, plan.get("narrationGain"), ins,
                   scenes=scenes_from_plan(plan, timeline_path), transition=tr if baked == "none" else None)
        # 字幕調整の画面での焼き込みも、同じ形にする。組み立てに失敗したときは記録を変えない
        # （先に書くと、古い形の MP4 に新しい形の字幕を焼き込んでしまう）
        save_screen(out_dir, plan["screen"])
        for f in preview_paths(out_dir, name):       # 書き出したので、字幕調整の見本はもう使わない（音が大きいので消す）
            f.unlink(missing_ok=True)
        made.append(str(clean))
        log(f"✅ MP4：{clean}")
    if burn:
        log("    テロップを焼き込んだ MP4 に書き出し …")
        made.append(str(burn_telop(clean, with_block_styles(out_dir / f"{name}_テロップ.srt", entries),
                                   out_dir / f"{name}_テロップ入り.mp4", log, style=effective_style(out_dir))))
        log(f"✅ テロップ入り MP4：{made[-1]}")
    return made
