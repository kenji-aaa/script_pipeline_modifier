"""スタジオの動きの記録をファイルに残す（あとから「どこで詰まったか」を確かめるため）。

- 残すもの：黒い窓に出る文（print・エラー）、作業の頼み・始まり・終わり・作業の記録（だれ・どの動画・何秒）、
  断った頼み（4xx・5xx）、画像の確認待ち、メンバーの追加・停止など
- 場所：logs/<起動した日時>_<server|local>.log（起動ごとに1つ。新しい30個だけ残す）。git には入れない
- 合言葉（?t=… ・m_…）は伏せて書く（記録を人に見せても、なりすましに使えない）
使い方：start("server") を起動のときに1回。あとは write(文)。start する前の write は何もしない"""
import re
import sys
import threading
import time
from pathlib import Path

DIR = Path(__file__).resolve().parent / "logs"
KEEP = 30
PATH = None
_F = None
_LOCK = threading.Lock()
_MASK = re.compile(r"(t=|m_)[A-Za-z0-9_-]{6,}")


def mask(s):
    return _MASK.sub(r"\1***", str(s))


def start(tag):
    """記録のファイルを開き、黒い窓に出る文も一緒に書くようにする。戻り値：記録のファイルの場所"""
    global _F, PATH
    if _F:
        return PATH
    DIR.mkdir(exist_ok=True)
    old = sorted(DIR.glob("*.log"))
    for f in old[:max(0, len(old) - (KEEP - 1))]:      # 古いものから消して、今回の分を足すと KEEP 個になるように
        try:
            f.unlink()
        except OSError:
            pass
    PATH = DIR / f"{time.strftime('%Y-%m-%d_%H%M%S')}_{tag}.log"
    _F = open(PATH, "a", encoding="utf-8", buffering=1)
    if sys.stdout is not None:
        sys.stdout = _Tee(sys.stdout)
    if sys.stderr is not None:
        sys.stderr = _Tee(sys.stderr, "! ")
    return PATH


def write(line):
    if not _F:
        return
    t = time.strftime("%H:%M:%S")
    with _LOCK:
        try:
            for ln in str(line).rstrip("\n").split("\n"):
                _F.write(f"{t} {mask(ln)}\n")
        except Exception:
            pass                               # 記録が書けなくても、スタジオは止めない


class _Tee:
    """黒い窓にはそのまま出し、1行ごとに記録にも書く"""
    def __init__(self, stream, prefix=""):
        self._s, self._p, self._buf = stream, prefix, ""

    def write(self, x):
        try:
            self._s.write(x)
        except Exception:
            pass
        self._buf += x
        while "\n" in self._buf:
            ln, self._buf = self._buf.split("\n", 1)
            if ln.strip():
                write(self._p + ln)
        return len(x)

    def flush(self):
        try:
            self._s.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._s, name)
