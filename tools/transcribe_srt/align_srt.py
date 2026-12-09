#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
台本テキスト + 音声ファイル → SRT字幕（台本準拠）
──────────────────────────────────────────────
台本を「改行」または「、」「。」で区切ってテロップ単位を作り、
Whisper API の単語タイムスタンプにアライメントして開始/終了時刻を割り当てる。

字幕テキストは台本の文言そのまま（句読点は削除）を採用し、
実際の音声認識結果（言い間違い等）は無視する。

使い方（PowerShell）:
    $env:OPENAI_API_KEY = "sk-..."
    #  または transcribe_srt\api_key.txt にキーを貼る

    python align_srt.py <台本.txt> <音声ファイル> [出力.srt]
"""

import array
import difflib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from openai import OpenAI

BASE = Path(__file__).resolve().parent
OUTPUT = BASE / "output"

# 字幕から除去する句読点（表示テキストからは削除するが、区切り判定には使う）
SPLIT_PUNCT = "、。"
# アライメント用の文字列から無視する記号類（表示には影響しない）
IGNORE_CHARS = set("、。！？!?「」『』()（）　 \t\n")

ONSET_THRESHOLD = 0.03   # 声の出だし検出: 音量ピークに対する割合
MIN_VOICED_FRAMES = 5    # 10ms単位。これ未満の短い音は声ではなくノイズとして無視する
PAUSE_MIN_FRAMES = 10   # 10ms単位。これ以上続く無音の後の立ち上がりを「ポーズ明け」とみなす
SNAP_RANGE_SEC = 0.35    # Whisperの区切り時刻から、この範囲内のポーズ明けへ吸着させる
LONG_PAUSE_SEC = 0.25    # この長さ以上の無音明けは「読点の位置」とみなし、広い範囲から割り当てる
SNAP_LONG_RANGE_SEC = 0.9  # 長い間の後の声を、Whisperの区切り時刻からこの範囲内で探す
PAUSE_START_TOL_SEC = 0.2  # Whisperの時刻が「間の始まり」からこの範囲内なら、間の後の声へ割り当てる
TELOP_OFFSET_SEC = 0.0  # 全テロップの時刻補正(秒)。プラスで遅らせ、マイナスで早める(両方式に適用)
MAX_LINE_CHARS = 24 # 1行の最大文字数(全角換算)。超えたら文節の切れ目で改行。0で無効

try:
    import budoux
    _budoux_parser = budoux.load_default_japanese_parser()
except ImportError:
    _budoux_parser = None

MAX_UPLOAD_BYTES = 24 * 1024 * 1024  # Whisper API の上限(25MB)に余裕を持たせる

MIN_BLOCK_DURATION = 0.3   # 秒。アライメントが崩れて極端に短くなるのを防ぐ下限
END_PADDING = 0.6          # 秒。最後のブロックの終了時刻に余裕を持たせる


def load_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    key_file = BASE / "api_key.txt"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    sys.exit(
        "OPENAI_API_KEY が見つかりません。\n"
        '  $env:OPENAI_API_KEY = "sk-..." を実行するか、\n'
        f"  {key_file} にキーを貼り付けてください。"
    )


def split_pieces(line: str):
    """1行を「、」「。」の直後で分割し、区切り文字自体は捨てる。"""
    pieces = []
    for part in re.split(f"(?<=[{SPLIT_PUNCT}])", line):
        text = part.strip(SPLIT_PUNCT + " 　").strip()
        if text:
            pieces.append(text)
    return pieces


def parse_script_blocks(script_path: Path):
    """台本を改行・句読点で区切ってテロップ断片のリストにする。"""
    blocks = []
    for raw_line in script_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if line:
            blocks.extend(split_pieces(line))
    return blocks


def shrink_audio_if_needed(audio_path: Path, tmp_dir: Path, log=print) -> Path:
    """25MB超なら ffmpeg で 16kHzモノラルWAV → FLAC → mp3 の順に、収まるまで変換する。"""
    size = audio_path.stat().st_size
    if size <= MAX_UPLOAD_BYTES:
        return audio_path
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("音声が25MBを超えていますが ffmpeg が見つかりません。小さい形式に変換してから選んでください。")

    log(f"[ffmpeg] {size / 1e6:.1f}MB は上限超過のため変換します")
    # (拡張子, 追加オプション)。前の2つは可逆なのでタイミングは完全に保たれる
    candidates = [
        ("wav", ["-c:a", "pcm_s16le"]),
        ("flac", ["-c:a", "flac"]),
        ("mp3", ["-b:a", "64k"]),
    ]
    for ext, opts in candidates:
        out = tmp_dir / f"{audio_path.stem}_small.{ext}"
        subprocess.run(
            [ffmpeg, "-y", "-i", str(audio_path), "-ac", "1", "-ar", "16000", *opts, str(out)],
            check=True, capture_output=True,
        )
        out_size = out.stat().st_size
        log(f"  {ext}: {out_size / 1e6:.1f}MB")
        if out_size <= MAX_UPLOAD_BYTES:
            return out
    sys.exit("mp3に変換しても25MBを超えます。音声を分割してください。")


def get_word_timestamps(client: OpenAI, audio_path: Path):
    """Whisper API から単語単位のタイムスタンプを取得する。"""
    with audio_path.open("rb") as f:
        result = client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            language="ja",
            response_format="verbose_json",
            timestamp_granularities=["word"],
        )
    words = getattr(result, "words", None) or []
    duration = getattr(result, "duration", None)
    return [(w.word, w.start, w.end) for w in words], duration


def build_recognized_stream(words):
    """単語リストから (文字, 推定時刻) の列を作る。句読点・記号は除く。"""
    chars = []
    times = []
    for word, start, end in words:
        n = len(word)
        if n == 0:
            continue
        span = max(end - start, 0.0)
        for i, ch in enumerate(word):
            if ch in IGNORE_CHARS:
                continue
            t = start + span * (i / n)
            chars.append(ch)
            times.append(t)
    return "".join(chars), times


def build_anchors(script_string: str, recognized_string: str):
    """SequenceMatcher の一致区間を (script_idx, recognized_idx) のアンカーにする。"""
    sm = difflib.SequenceMatcher(None, script_string, recognized_string, autojunk=False)
    anchors = []
    for a, b, size in sm.get_matching_blocks():
        for i in range(size):
            anchors.append((a + i, b + i))
    return anchors


def lookup_time(anchors, times, script_idx, total_duration):
    """script_string 上の位置 script_idx に対応する時刻を、前後のアンカーから補間して求める。"""
    if not anchors:
        return 0.0

    # 二分探索でも良いが件数が多くないので線形探索で十分
    prev = None
    nxt = None
    for a_idx, r_idx in anchors:
        if a_idx <= script_idx:
            if prev is None or a_idx > prev[0]:
                prev = (a_idx, r_idx)
        if a_idx >= script_idx and nxt is None:
            nxt = (a_idx, r_idx)
            break

    if prev is not None and prev[0] == script_idx:
        return times[prev[1]]
    if prev is None and nxt is not None:
        return times[nxt[1]]
    if nxt is None and prev is not None:
        return times[prev[1]]
    if prev is None and nxt is None:
        return total_duration or 0.0

    # 前後アンカー間で線形補間
    a0, r0 = prev
    a1, r1 = nxt
    t0, t1 = times[r0], times[r1]
    if a1 == a0:
        return t0
    ratio = (script_idx - a0) / (a1 - a0)
    return t0 + (t1 - t0) * ratio


def _text_width(s: str) -> float:
    """全角=1、半角英数=0.5 として表示幅を数える。"""
    return sum(0.5 if ord(c) < 256 else 1 for c in s)


def wrap_text(text: str) -> str:
    """MAX_LINE_CHARS を超えるテロップを、文節の切れ目で折り返して改行を入れる。"""
    if _budoux_parser is None or MAX_LINE_CHARS <= 0 or _text_width(text) <= MAX_LINE_CHARS:
        return text
    lines, cur = [], ""
    for chunk in _budoux_parser.parse(text):
        if cur and _text_width(cur) + _text_width(chunk) > MAX_LINE_CHARS:
            lines.append(cur)
            cur = chunk
        else:
            cur += chunk
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def format_srt_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(blocks, anchors, times, total_duration) -> str:
    # 各ブロックの script_string 上の範囲を求める
    ranges = []
    cursor = 0
    for text in blocks:
        start_idx = cursor
        end_idx = cursor + len(text)
        ranges.append((start_idx, end_idx))
        cursor = end_idx

    starts = [lookup_time(anchors, times, s, total_duration) for s, _ in ranges]
    # 終了時刻＝次ブロックの開始時刻（最後は音声終端＋パディング）
    ends = starts[1:] + [ (total_duration or starts[-1] + END_PADDING) + END_PADDING ]

    # 下限保証 & 単調性の補正
    for i in range(len(starts)):
        if i > 0 and starts[i] < starts[i - 1] + MIN_BLOCK_DURATION:
            starts[i] = starts[i - 1] + MIN_BLOCK_DURATION
        if ends[i] < starts[i] + MIN_BLOCK_DURATION:
            ends[i] = starts[i] + MIN_BLOCK_DURATION

    lines = []
    for i, (text, start, end) in enumerate(zip(blocks, starts, ends), start=1):
        start, end = start + TELOP_OFFSET_SEC, end + TELOP_OFFSET_SEC
        lines.append(str(i))
        lines.append(f"{format_srt_time(start)} --> {format_srt_time(end)}")
        lines.append(wrap_text(text))
        lines.append("")
    return "\n".join(lines)


def run(script_path: Path, audio_path: Path, out_path: Path, api_key: str, log=print) -> Path:
    """台本＋音声 → SRT を1本分実行する。GUI からも呼べるように関数化。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    log(f"[parse] {script_path.name}")
    blocks = parse_script_blocks(script_path)
    log(f"  -> {len(blocks)} 個のテロップ断片")

    client = OpenAI(api_key=api_key)
    with tempfile.TemporaryDirectory() as tmp:
        upload_path = shrink_audio_if_needed(audio_path, Path(tmp), log)
        log(f"[whisper] {audio_path.name} を送信中...")
        words, duration = get_word_timestamps(client, upload_path)
    log(f"  -> {len(words)} 単語 / 音声長 {duration} 秒")

    recognized_string, times = build_recognized_stream(words)
    script_string = "".join(blocks)

    anchors = build_anchors(script_string, recognized_string)
    match_ratio = sum(1 for _ in anchors) / max(len(script_string), 1)
    log(f"[align] 一致率 {match_ratio:.1%}")

    srt_text = build_srt(blocks, anchors, times, duration)
    out_path.write_text(srt_text, encoding="utf-8")
    log(f"[done] -> {out_path}")
    return out_path


def find_timeline_near(*paths: Path):
    """渡されたファイルと同じフォルダにある timeline.json を探す。"""
    for p in paths:
        if p is None:
            continue
        cand = p.parent / "timeline.json"
        if cand.exists():
            return cand
    return None


def render_srt(entries) -> str:
    """entries: [(text, start, end)] → SRT文字列。"""
    lines = []
    for i, (text, start, end) in enumerate(entries, start=1):
        start, end = start + TELOP_OFFSET_SEC, end + TELOP_OFFSET_SEC
        lines.append(str(i))
        lines.append(f"{format_srt_time(start)} --> {format_srt_time(end)}")
        lines.append(wrap_text(text))
        lines.append("")
    return "\n".join(lines)


def detect_voice_onsets(audio_path: Path, sentences):
    """音量から (各文の声の出だし, ポーズ明けの声の立ち上がり時刻のリスト) を返す。

    TTS音声は各文クリップの頭に約0.2秒の無音があり、Whisperの語頭時刻もポーズ明けで遅れやすい。
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return [st["start"] for st in sentences], []
    raw = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(audio_path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    hop = 160  # 10ms
    rms = [
        math.sqrt(sum(x * x for x in samples[i:i + hop]) / hop)
        for i in range(0, len(samples) - hop, hop)
    ]
    if not rms:
        return [st["start"] for st in sentences], []
    thr = max(rms) * ONSET_THRESHOLD
    onsets = []
    for st in sentences:
        lo = max(int((st["start"] - 0.02) * 100), 0)
        hi = min(int(st["end"] * 100), len(rms))
        idx = next((i for i in range(lo, hi) if rms[i] > thr), None)
        onsets.append(max(idx / 100, st["start"]) if idx is not None else st["start"])

    # 声の区間を求める。30ms以内の谷は同じ区間とみなし、50ms未満の短い音(息・クリックなど)は無視する
    runs, i, n_fr = [], 0, len(rms)
    while i < n_fr:
        if rms[i] > thr:
            j = i
            while j + 1 < n_fr and rms[j + 1] > thr:
                j += 1
            if runs and i - runs[-1][1] <= 3:
                runs[-1] = (runs[-1][0], j)
            else:
                runs.append((i, j))
            i = j + 1
        else:
            i += 1
    pause_onsets, prev_end = [], None
    for a, b in runs:
        if b - a + 1 < MIN_VOICED_FRAMES:
            continue
        sil = (a - prev_end - 1) / 100 if prev_end is not None else a / 100
        if sil >= PAUSE_MIN_FRAMES / 100:
            pause_onsets.append((a / 100, sil))  # (立ち上がり時刻, 直前の無音の長さ)
        prev_end = b
    return onsets, pause_onsets


def _sentence_piece_times(pieces, est, win_start, win_end, pause_onsets=()):
    """1文の断片ごとの開始時刻(スライド音声内)を、文の区間内に収めて返す。"""
    n = len(pieces)
    if n == 1:
        return [win_start]
    total_chars = sum(len(p) for p in pieces) or 1
    guess = []
    acc = 0
    for p, e in zip(pieces, est):
        # Whisper で決まらなかった断片は文字数按分で代替
        prop = win_start + (win_end - win_start) * (acc / total_chars)
        t = prop if e is None else e
        guess.append(min(max(t, win_start), win_end))
        acc += len(p)
    guess[0] = win_start
    starts = list(guess)

    # 1) 長い間(ま)の後の声は、読点の位置とみなして近い断片の境界へ割り当てる。
    #    Whisperは間の後の語頭を、直前の語の終わり(=間の手前)に置きやすいため。
    inner = [(o, sil) for o, sil in pause_onsets if win_start < o <= win_end]
    assigned, last_j, used = {}, 0, set()

    # 0) Whisperの時刻が「直前の声が終わった直後(=間の始まり)」にある境界は、その間が明けた声へ
    #    割り当てる。間の長さに依らず効く(Whisperは間のある語頭を前の語の終わりに置くため)
    for j in range(1, n):
        best = None
        for o, sil in inner:
            if sil < LONG_PAUSE_SEC or o in used:
                continue
            gap_start = o - sil
            if abs(gap_start - guess[j]) <= PAUSE_START_TOL_SEC and (
                best is None or abs(gap_start - guess[j]) < abs(best[0] - guess[j])
            ):
                best = (gap_start, o)
        if best:
            assigned[j] = best[1]
            used.add(best[1])

    for o, sil in inner:
        if sil < LONG_PAUSE_SEC or o in used:
            continue
        cands = [j for j in range(last_j + 1, n) if j not in assigned]
        if not cands:
            break
        j = min(cands, key=lambda k: abs(guess[k] - o))
        if abs(guess[j] - o) <= SNAP_LONG_RANGE_SEC:
            assigned[j] = o
            last_j = j
    for j, o in assigned.items():
        starts[j] = o

    # 2) 残りの境界は、近く(±SNAP_RANGE_SEC)の無音明けの声があればそこへ吸着させる
    for j in range(1, n):
        if j in assigned:
            continue
        near = [o for o, _ in inner if abs(o - guess[j]) <= SNAP_RANGE_SEC]
        if near:
            starts[j] = min(near, key=lambda o: abs(o - guess[j]))

    starts[0] = win_start
    for i in range(1, n):
        starts[i] = max(starts[i], starts[i - 1])
    return starts


def _display_pieces(display_sentence: str):
    pieces = []
    for line in display_sentence.splitlines():
        pieces.extend(split_pieces(line.strip()))
    return pieces


def _map_display(spoken, starts, end, shown):
    """読み上げた文字列(spoken)で決めた時刻を、テロップに出す文字列(shown)に移す。
    区切りの数が同じなら1対1、違えば文字数の割合で時刻を割り振る。戻り値: [(テキスト, 開始)]"""
    if len(shown) == len(spoken):
        return list(zip(shown, starts))
    total = sum(len(p) for p in spoken) or 1
    marks, acc = [], 0                      # (文字の位置の割合, 時刻)
    for p, t in zip(spoken, starts):
        marks.append((acc / total, t))
        acc += len(p)
    marks.append((1.0, end))

    def at(f):
        for (f0, t0), (f1, t1) in zip(marks, marks[1:]):
            if f <= f1:
                return t0 + (t1 - t0) * ((f - f0) / (f1 - f0) if f1 > f0 else 0)
        return end
    stotal = sum(len(p) for p in shown) or 1
    out, acc = [], 0
    for p in shown:
        out.append((p, at(acc / stotal)))
        acc += len(p)
    return out


def run_timeline(timeline_path: Path, out_path: Path, api_key: str, log=print, display=None) -> Path:
    """timeline.json がある場合: 文の開始/終了は確定値、文内の「、」位置だけ Whisper で決める。
    api_key が None なら Whisper を使わない（費用なし）：文内の位置は文字数で按分し、音声の長い間(ま)に合わせる。
    （whisper-1 は 2027-02-26 に提供が終わり、後継のモデルは単語ごとの時刻を返さない）
    display: {スライド番号: [台本の文, ...]}。渡すと、テロップには読み上げ用の文章(読み替え辞書などで
    ひらがなにしたもの)ではなく台本の文字を出す(時刻は読み上げた文章で合わせる)。"""
    tl = json.loads(timeline_path.read_text(encoding="utf-8-sig"))
    lead = float(tl.get("settings", {}).get("leadSec", 0.0))
    roots = [timeline_path.parent.parent, timeline_path.parent]
    client = OpenAI(api_key=api_key) if api_key else None
    entries = []

    for s in tl.get("slides", []):
        no = s.get("slide")
        if s.get("kind") != "narration" or s.get("start") is None or not s.get("audioFile"):
            log(f"[skip] スライド{no}: ナレーション音声なし({s.get('kind')})")
            continue
        audio = next((r / s["audioFile"] for r in roots if (r / s["audioFile"]).exists()), None)
        timing = audio.with_name(audio.stem + ".narration-timing.json") if audio else None
        if not audio or not timing.exists():
            log(f"[skip] スライド{no}: 音声または timing.json が見つかりません")
            continue

        newest = max(audio.stat().st_mtime, timing.stat().st_mtime)
        if newest > timeline_path.stat().st_mtime + 2:
            log(f"[警告] スライド{no}: timeline.json/narration.wav の書き出し後に音声が再生成されています。"
                "テロップが大きくずれます。TTS UI で「html2video用に書き出し」をやり直してください")
        sents = json.loads(timing.read_text(encoding="utf-8-sig")).get("sentences", [])
        # lines が無い/文数が合わない = 原稿編集後に再生成していない古いタイミング
        if len(s.get("lines") or []) != len(sents):
            log(f"[skip] スライド{no}: timeline.json の lines と文数が一致しません。"
                "原稿の編集後に音声を再生成していない可能性があります（古いタイミングは使いません）")
            continue
        pieces = []  # (文の番号, テキスト)
        for k, st in enumerate(sents):
            for line in st["text"].splitlines():
                pieces.extend((k, p) for p in split_pieces(line.strip()))
        if not pieces:
            continue

        if client:
            log(f"[whisper] スライド{no}: {audio.name}")
            words, _ = get_word_timestamps(client, audio)
        else:
            words = []
        script_string = "".join(p for _, p in pieces)
        recognized, times = build_recognized_stream(words)
        anchors = build_anchors(script_string, recognized) if words else []
        ratio = len(anchors) / max(len(script_string), 1)

        est, cursor = [], 0
        for _, p in pieces:
            est.append(lookup_time(anchors, times, cursor, None) if anchors else None)
            cursor += len(p)

        onsets, pause_onsets = detect_voice_onsets(audio, sents)
        base = float(s["start"]) + lead
        idx = 0
        for k, st in enumerate(sents):
            ps = [p for kk, p in pieces if kk == k]
            if not ps:
                continue
            starts = _sentence_piece_times(
                ps, est[idx:idx + len(ps)], onsets[k], st["end"], pause_onsets
            )
            disp = (display or {}).get(no)
            if disp and len(disp) == len(sents) and _display_pieces(disp[k]):
                timed = _map_display(ps, starts, st["end"], _display_pieces(disp[k]))
            else:
                timed = list(zip(ps, starts))
            tstarts = [a for _, a in timed]
            ends = tstarts[1:] + [st["end"]]
            for (text, a), b in zip(timed, ends):
                entries.append((text, base + a, base + max(b, a + MIN_BLOCK_DURATION)))
            idx += len(ps)
        log(f"  -> {len(sents)}文 / {len(pieces)}断片" + (f" / 一致率 {ratio:.1%}" if client else "（文の時刻と音声の間で合わせる）"))

    if not entries:
        sys.exit("テロップを生成できませんでした。timeline.json の内容を確認してください。")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_srt(entries), encoding="utf-8")
    log(f"[done] -> {out_path}")
    return out_path


def main():
    if len(sys.argv) >= 2 and sys.argv[1].lower().endswith(".json"):
        tl_path = Path(sys.argv[1])
        stem = Path(json.loads(tl_path.read_text(encoding="utf-8-sig")).get("audio", "narration")).stem
        out = Path(sys.argv[2]) if len(sys.argv) > 2 else tl_path.parent / f"{stem}_telop.srt"
        run_timeline(tl_path, out, load_api_key())
        return

    if len(sys.argv) < 3:
        sys.exit("使い方: python align_srt.py <台本.txt> <音声ファイル> [出力.srt]\n        python align_srt.py <timeline.json> [出力.srt]")

    script_path = Path(sys.argv[1])
    audio_path = Path(sys.argv[2])
    out_path = Path(sys.argv[3]) if len(sys.argv) > 3 else (script_path.parent / (audio_path.stem + ".srt"))

    run(script_path, audio_path, out_path, load_api_key())


if __name__ == "__main__":
    main()
