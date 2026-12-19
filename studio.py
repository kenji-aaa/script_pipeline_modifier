#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
紙芝居スタジオ（統合GUI）
────────────────────────────────────────────
台本作成 → スライド生成 → 動画化（html2video / SkitScope）を、ブラウザの1画面で扱う。
標準ライブラリだけで動く小さなローカルサーバー（127.0.0.1）＋ Edge のアプリ画面。

  python studio.py            … サーバーを起動して画面を開く（start_studio.bat と同じ）
  python studio.py --no-open  … 画面を開かない（開発用）

- 画面を閉じると（応答が途絶えて1分たつと）、実行中の作業がなければ自動で終了する
- 外部からは接続できない（127.0.0.1 のみ）。API とファイルの配信には起動ごとのトークンが必要
"""

import glob
import hashlib
import json
from speaker_role import split_speaker
from fsutil import write_text_atomic
import mimetypes
import os
import math
import re
import secrets
import tempfile
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from collections import defaultdict

import images
import llm
import runlog as RL
import pipeline as P
import render
import slides as SL
import finish as FN
import videos as VD
import script_edit as SE
import costs as CO
import tts as TT
import readcheck as RC

BASE = Path(__file__).resolve().parent
WEB = BASE / "studio_web"
TOOLS = {
    "html2video": BASE / "tools" / "html2video-web",   # 同梱（リポジトリの中）
    "skitscope": BASE / "tools" / "SkitScope",         # 同梱。元は dialogue-web を build-standalone.js で1枚にしたもの
}
MATERIAL_DIR = "動画素材"     # html2video / SkitScope で書き出した MP4 を自動で保存する場所
FINISH_DIR = "完成"           # 仕上げ（Premiere 用 XML・MP4）の書き出し先
_PROBE_CACHE = {}
DEFAULT_ROOT = Path.home() / "Desktop" / "manebi再構築版動画"
PORT = int(os.environ.get("STUDIO_PORT") or (8797 if "--server" in sys.argv else 8782))  # サーバーは普段のと別のポート（8790 はキキトルもん）
TOKEN = os.environ.get("STUDIO_TOKEN") or secrets.token_urlsafe(16)   # 開発用に固定もできる
HEARTBEAT_TIMEOUT = 30 * 60   # 画面から応答がこれだけ無ければ終了（念のため）。窓を最小化すると Edge はタイマーを
                              # 止めたり1分おきにしたりするので、短くすると作業中に止まってしまう
BYE_GRACE = 90                # 窓を閉じた合図（/api/bye）のあと、これだけ応答が無ければ終了（開き直し・別の窓を待つ）
SERVER_MODE = "--server" in sys.argv       # みんなで使う（トンネル越し）。窓を開かず、閉じても止まらない
TUNNEL = {"url": None, "proc": None}       # クイックトンネル（cloudflared）の共有用アドレス
UPLOAD_EXTS = {".prproj", ".mp4", ".docx", ".txt", ".md", ".mp3", ".wav", ".m4a", ".srt", ".json", ".png", ".jpg", ".jpeg", ".webp"}
MEMBER_SETTINGS = {"theme", "imageTaste", "maxImages", "telopSafe", "screen", "kakeaiSpeakers", "reviewImages", "imageLayout", "titleCredit", "slideStill",
                   "videoModel", "videoResolution", "videoEnd"}    # メンバーが変えてよい設定（キー・場所は不可）
ROLES = {"admin": "管理者（確認・承認）", "member": "メンバー"}
# 頼みごとの中で、値がファイル・フォルダのパスになるキー（値は相対パスでも場所を確かめる。Handler._bad_paths）
PATH_KEYS = {"dir", "path", "input", "inputs", "script", "slidesJson", "timeline", "telop", "srt", "slidesVideo",
             "dialogues", "mmxp", "course", "src", "premiereProject", "audio", "timing", "outDir", "pictures"}
_BAD_NAME = re.compile(r"[\\/:]|\.\.")      # 名前（音声の名前など）にフォルダの区切り・.. を入れさせない
_ABS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")     # 絶対パスに見える文字（キーが何でも確かめる）
OWNER_NAME = "管理者"                         # サーバーの PC で開いた画面（起動時のトークン）の名前


def members():
    return llm.load_settings().get("server_users") or {}


def save_members(m):
    llm.update_settings(lambda st: st.__setitem__("server_users", m))


def member_by_token(tok):
    if not tok:
        return None
    for name, u in members().items():
        if u.get("active", True) and secrets.compare_digest(str(u.get("token", "")), tok):
            return name, u.get("role", "member")
    return None


def member_url(u):
    return f"{TUNNEL['url']}/?t={u['token']}" if TUNNEL["url"] else None


def member_list():
    return [{"name": n, "role": u.get("role", "member"), "active": u.get("active", True), "created": u.get("created", ""),
             "url": member_url(u), "localUrl": f"http://127.0.0.1:{PORT}/?t={u['token']}"} for n, u in members().items()]


def member_action(body):
    """メンバーの追加・役割・停止・アドレスの作り直し・削除。読む→直す→書くを settings のロックの中で1回にする
    （管理者が2つの画面で同時に直しても、片方の変更が消えない）"""
    name = str(body.get("name", "")).strip()[:40]
    act = body.get("action")
    if not name:
        raise ValueError("名前を入れてください")
    if act == "add" and name == OWNER_NAME:
        # 「管理者」はサーバーの PC の画面の名前。同じ名前のメンバーは、担当・納品・作業で管理者と同じ人に見えてしまう
        raise ValueError(f"「{OWNER_NAME}」はサーバーの PC の名前なので使えません。別の名前にしてください")

    def upd(st):
        m = dict(st.get("server_users") or {})
        if act == "add":
            if name in m:
                raise ValueError(f"{name}さんはもういます")
            m[name] = {"token": "m_" + secrets.token_urlsafe(18),
                       "role": body.get("role") if body.get("role") in ROLES else "member",
                       "active": True, "created": time.strftime("%Y-%m-%d")}
        elif name not in m:
            raise ValueError(f"{name}さんはいません")
        elif act == "role":
            m[name] = {**m[name], "role": body.get("role") if body.get("role") in ROLES else "member"}
        elif act in ("disable", "enable"):
            m[name] = {**m[name], "active": act == "enable"}
        elif act == "reset":                  # アドレスが漏れたとき：作り直すと前のアドレスは使えなくなる
            m[name] = {**m[name], "token": "m_" + secrets.token_urlsafe(18)}
        elif act == "remove":
            del m[name]
            (st.get("member_prefs") or {}).pop(name, None)     # その人のスライドの見た目などの好みも消す
        else:
            raise ValueError("不明な操作です")
        st["server_users"] = m
    llm.update_settings(upd)
    RL.write(f"メンバー：{name}さんを{ {'add': '追加', 'role': '役割を変更', 'disable': '停止', 'enable': '再開', 'reset': 'アドレスを作り直し', 'remove': '削除'}.get(act, act)}")
    return member_list()


mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")


# ---- 設定 ------------------------------------------------------------------

def get_root():
    p = llm.load_settings().get("studio_root")
    return Path(p) if p and Path(p).exists() else DEFAULT_ROOT


def recent_roots():
    """最近使った一覧の起点（今のものを先頭に、存在するものだけ）。"""
    st = llm.load_settings()
    out = [str(get_root())] + [r for r in st.get("recent_roots") or [] if r != str(get_root())]
    return [r for r in dict.fromkeys(out) if Path(r).is_dir()][:8]


def set_root(path):
    """一覧の起点を変え、最近使ったフォルダに加える。"""
    if not str(path or "").strip():
        raise ValueError("フォルダが選ばれていません")
    d = Path(path).resolve()
    if not d.is_dir():
        raise ValueError(f"フォルダが見つかりません：{path}")
    prev = str(get_root())               # 変える前の起点も履歴に残す（戻れるように）

    def upd(st):
        st["studio_root"] = str(d)
        old = [prev] + list(st.get("recent_roots") or [])
        st["recent_roots"] = [str(d)] + [r for r in dict.fromkeys(old) if r != str(d)][:7]
    llm.update_settings(upd)
    return str(d)


PICK_FOLDER_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false}
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '紙芝居スタジオで見るフォルダを選んでください'
$d.ShowNewFolderButton = $false
$d.SelectedPath = $env:STUDIO_PICK_START
if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }
$owner.Dispose()
"""


def pick_folder(start=None):
    """Windows のフォルダ選択の窓を出す（スタジオはこの PC で動いているので、窓はこの PC に出る）。"""
    env = dict(os.environ, STUDIO_PICK_START=str(start or get_root()))
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", PICK_FOLDER_PS], capture_output=True,
                       env=env, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = r.stdout.decode("utf-8", "ignore").strip()
    return out.splitlines()[-1].strip() if out else None


def allowed_path(p):
    """配信・操作してよい場所か（作品フォルダと script_pipeline の中だけ）。"""
    try:
        rp = Path(p).resolve()
    except OSError:
        return False
    for root in (get_root().resolve(), BASE.resolve()):
        if rp == root or root in rp.parents:
            return True
    return False


SERVABLE_SUBDIRS = ("cache", "output", "assets", "themes", "input", "studio_web", "theme_samples")


def servable(p):
    """画面に渡してよいファイルか。作品フォルダの中か、script_pipeline の中でも作ったもの（cache・output など）だけ。
    キー（api_key.txt など）・settings.json は渡さない。"""
    if not allowed_path(p):
        return False
    rp = Path(p).resolve()
    if rp == get_root().resolve() or get_root().resolve() in rp.parents:
        return True
    return any((BASE / d).resolve() in rp.parents for d in SERVABLE_SUBDIRS)


def in_root(p):
    """作品フォルダの中か（アップロード・フォルダ作成はここだけ）。"""
    try:
        rp, root = Path(p).resolve(), get_root().resolve()
    except OSError:
        return False
    return rp == root or root in rp.parents


DONE_FILE = ".studio_done.json"       # 動画フォルダの「完成」の印（だれが・いつ）。ある間は変更できない
# 「完成」かどうかは、この印だけで決める（.studio_status.json の stage はこの印に合わせて読む。stage_info を参照）。
# 印を付ける・外すのは set_done() だけ（段階の記録も同じ鍵の中で一緒に書く）。


SKIP_FILE = ".studio_skip.json"       # 「対応不要」の印（管理者が付ける）。講座フォルダに付けると中の動画も全部対応不要


def skip_info(p):
    """そのフォルダ（か、その上の講座フォルダ）が「対応不要」なら、その印の中身（{by, at, reason, dir}）。"""
    try:
        rp, root = Path(p).resolve(), get_root().resolve()
    except (OSError, TypeError):
        return None
    for d in [rp] + list(rp.parents):
        if d == root or root not in d.parents:
            break
        f = d / SKIP_FILE
        if f.is_file():
            try:
                return {**json.loads(f.read_text(encoding="utf-8")), "dir": str(d)}
            except ValueError:
                return {"by": "?", "at": "", "reason": "", "dir": str(d)}
    return None


def done_info(p):
    """そのファイル・フォルダを含む動画フォルダが「完了」なら、その印の中身（{by, at}）。"""
    try:
        rp, root = Path(p).resolve(), get_root().resolve()
    except (OSError, TypeError):
        return None
    for d in [rp] + list(rp.parents):
        if d == root or root not in d.parents:
            break
        f = d / DONE_FILE
        if f.is_file():
            try:
                return {**json.loads(f.read_text(encoding="utf-8")), "dir": str(d)}
            except ValueError:
                return {"by": "?", "at": "", "dir": str(d)}
    return None


STATUS_FILE = ".studio_status.json"   # 動画フォルダの段階・担当・納品の版・やりとり
DELIVER_DIR = "納品"
STAGES = {"making": "素材作成中", "editing": "編集中", "review": "確認待ち", "done": "完成"}
STATUS_LOCK = threading.Lock()


def video_dir_for(path):
    """ファイル（またはフォルダ）が属する動画のフォルダ。動画\・動画\講座\・動画\○○\…の3段まで上って、
    記録（.studio_status.json）のあるフォルダを選ぶ。無ければいちばん近いフォルダ（記録が無い＝担当もいない）"""
    p = Path(path)
    first = p if p.is_dir() else p.parent
    for d in (first, first.parent, first.parent.parent):
        if (d / STATUS_FILE).is_file() and in_root(d):
            return d
    return first


# 担当でない人の直接の保存を断る（12/20）。作業（/api/run）は PART_OF_JOB で断っている。
# 入り口 → (その工程, 動画のフォルダを決めるのに使う body の欄)。全部の動画で共通の辞書・設定は、ここでは止めない
SAVE_PARTS = {"/api/scriptSave": ("script", "path"), "/api/scriptDropDialogue": ("script", "path"),
              "/api/ttsReading": ("tts", "dir"), "/api/slideTiming": ("tts", "dir"),
              "/api/preparedImage": ("slides", "script"), "/api/telopSave": ("finish", "srt"),
              "/api/telopNames": ("finish", "dir")}


def save_part_of(path, body):
    """その保存が、どの工程の・どの動画のものか。(工程, 動画のフォルダ) か None"""
    if path == "/api/ttsDict" and body.get("scope") == "local":
        part, key = "tts", "dir"
    elif path == "/api/telopStyle" and body.get("scope") in ("video", "dropVideo"):
        part, key = "finish", "dir"
    elif path in SAVE_PARTS:
        part, key = SAVE_PARTS[path]
    else:
        return None
    where = body.get(key)
    if not where:
        return None
    return part, video_dir_for(where)


def slides_video_dir(slides_json, project=None):
    """slides.json が属する動画のフォルダ。スライドのフォルダは 動画\○○_スライド\ か 動画\サブ\○○_スライド\。
    画面が送る project（開いている動画）に入っていればそれ。無ければ、記録（.studio_status.json）のある方を選ぶ"""
    sd = Path(slides_json).parent
    if project:
        try:
            sd.resolve().relative_to(Path(project).resolve())
            return Path(project)
        except (ValueError, OSError):
            pass
    one, two = sd.parent, sd.parent.parent
    if not (one / STATUS_FILE).is_file() and (two / STATUS_FILE).is_file() and in_root(two):
        return two
    return one


def write_status(d, st, by=None):
    """段階の記録を書く。途中で落ちても壊れないよう、別名に書いてから置き換える。
    changedBy：最後に書いた人（by を渡さなければ、やりとりの最後の人）。画面は、自分が書いた変更を
    「ほかの人がこの動画を変えました」と取り違えないよう、これを見る（/api/watch の by）"""
    if st.get("corrupt"):
        raise StatusCorrupt(f"この動画の記録のファイル（{STATUS_FILE}）が壊れていて読めません。"
                            "上書きすると納品の版・やりとり・担当が消えるので、変更を止めました。管理者に知らせてください。")
    hist = st.get("history") or []
    st["changedBy"] = by if by is not None else (hist[-1].get("by", "") if hist else "")
    f = Path(d) / STATUS_FILE
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def watch_sig(d):
    """動画の段階・担当・完成・対応不要の印が変わったかを見る目印（記録のファイルの更新時刻）。
    画面は開いたときの値と比べて、ほかの人の変更に気づく（/api/watch）"""
    d = Path(d)
    parts = []
    for f in (d / STATUS_FILE, d / DONE_FILE, d / SKIP_FILE):
        try:
            parts.append(str(f.stat().st_mtime_ns))
        except OSError:
            parts.append("-")
    return ":".join(parts)


DICT_LOCK = threading.Lock()      # 読み替え辞書・間の辞書の 読む→合わせる→書く を1つずつ


def merge_entries(current, base, new, key):
    """全員で共通の一覧（辞書など）を、ほかの人の変更を消さずに保存する（3方向の突き合わせ）。
    base：画面が読んだときの一覧、new：画面で直した一覧、current：いまファイルにある一覧。
    画面で消した行（base にあって new に無い）は消し、足した・直した行（base と違う）は入れる。
    それ以外（ほかの人が足した・直した行）は current のまま残す。base が無い（古い画面）ときは new で置き換える"""
    if not isinstance(base, list):
        return new
    b = {key(x): x for x in base if isinstance(x, dict)}
    n = {key(x): x for x in new if isinstance(x, dict)}
    out = {key(x): x for x in current}
    for k in b:
        if k not in n:
            out.pop(k, None)                       # 画面で消した
    for k, x in n.items():
        if k not in b or b[k] != x:
            out[k] = x                             # 画面で足した・直した（同じ行をほかの人も直していたら、後の保存が勝つ）
    return list(out.values())


def file_hash(p):
    """ファイルの中身の印（無ければ空）。更新時刻ではなく中身で比べる（exFAT の2秒きざみ・写しで変わる時刻に左右されない）"""
    try:
        return hashlib.sha1(Path(p).read_bytes()).hexdigest()
    except OSError:
        return ""


class StatusCorrupt(ValueError):
    """記録のファイル（.studio_status.json）が読めない。上書きすると版・やりとり・担当が消えるので、書かずに止める"""


def stage_info(d):
    f = Path(d) / STATUS_FILE
    try:
        st = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(st, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        st = {}
    except (OSError, ValueError):
        st = {"corrupt": True}                   # 読めない記録：表示は「作成中」扱い。write_status が上書きを断る
    st.setdefault("stage", "making")
    st.setdefault("editor", "")
    st.setdefault("history", [])
    st.setdefault("versions", [])
    # 「完成」は印（DONE_FILE）が正。記録と食い違っていたら、印に合わせて読む（次に書くときに記録も直る）
    if (Path(d) / DONE_FILE).is_file():
        st["stage"] = "done"
    elif st["stage"] == "done":                  # 印だけが外された（古い /api/lock・手で消した）：もう完成ではない
        st["stage"] = "editing" if st["editor"] else "making"
    return st


def set_done(d, st, me, now, on):
    """「完成」の印を付ける・外す。段階の記録（st）も合わせて変える。呼ぶのは STATUS_LOCK の中だけ。"""
    f = Path(d) / DONE_FILE
    if on:
        st["stage"] = "done"
        st["approved"] = {"by": me, "at": now, "version": len(st["versions"])}
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(json.dumps({"by": me, "at": now}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
    else:
        f.unlink(missing_ok=True)
        st["stage"] = "editing" if st.get("editor") else "making"


def latest_script(d):
    scripts = sorted(Path(d).glob("*完成台本.txt"), key=lambda f: f.stat().st_mtime)
    return scripts[-1] if scripts else None


def deliver_sets(d):
    """納品する一式：「完成」フォルダの、動画ごとの テロップ入り MP4・テロップなし MP4・字幕 SRT。
    そろっているか（ok）と、古いまま納品しそうなとき（warn）も返す。"""
    fd = Path(d) / FINISH_DIR
    out = []
    for srt in sorted(fd.glob("*_テロップ.srt")) if fd.is_dir() else []:
        name = srt.name[: -len("_テロップ.srt")]
        files = {"burned": fd / f"{name}_テロップ入り.mp4", "clean": fd / f"{name}.mp4", "srt": srt}
        info = {k: ({"path": str(f), "name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                    if f.is_file() else None) for k, f in files.items()}
        warn = []
        if not info["burned"]:
            warn.append("テロップ入りの動画がありません。字幕の調整画面の「テロップ入りで書き出す」で作ってください")
        if not info["clean"]:
            warn.append("テロップなしの動画がありません。仕上げの「動画を書き出す」で作ってください")
        if info["burned"] and info["srt"]["mtime"] > info["burned"]["mtime"] + FN.MTIME_SLACK:
            warn.append("字幕を直したあと、テロップ入りの動画を書き出し直していません")
        if info["burned"] and info["clean"] and info["clean"]["mtime"] > info["burned"]["mtime"] + FN.MTIME_SLACK:
            warn.append("テロップなしの動画を作り直したあと、テロップ入りの動画を書き出し直していません")
        changed = FN.changed_inputs(files["clean"]) if info["clean"] else []
        if changed:
            warn.append(f"動画を書き出したあとに、素材が変わっています（{'・'.join(changed)}）。"
                        "仕上げの「動画を書き出す」で書き出し直してください")
        if (fd / f".{name}_テロップ入り.書き出し中.mp4").is_file() or (fd / f".{name}.書き出し中.mp4").is_file():
            warn.append("書き出しの途中のファイルがあります（書き出し中か、途中で止まった書き出しの残りです）")
        mix = FN.load_mix(files["clean"]) if info["clean"] else None
        # 書き出したときのスライドの切り替え（"?"：記録が無い＝前の版で書き出した。None：切り替え入りの動画で、足していない）
        trans = mix.get("slideTransition", "?") if mix else "?"
        out.append({"name": name, **info, "ok": bool(info["burned"] and info["clean"]), "warn": warn, "transition": trans})
    return out


class StaleView(ValueError):
    """画面が見ていた状態（担当・段階・版の数）が、もう変わっている。画面は読み直して、もう一度確かめてもらう。"""


def stale_check(body, now):
    """body["seen"]（画面が押したときに見ていた状態）と今の状態を比べる。違えば StaleView。
    サーバーモードでは、ほかの人が先に担当・段階を変えていることがある。古い画面のまま押して、
    人の担当を黙って奪う・納品済みの版に重ねる、を防ぐ（seen を送らない古い画面・道具は、今までどおり通す）"""
    seen = body.get("seen")
    if not isinstance(seen, dict):
        return
    label = {"stage": "段階", "editor": "担当", "versions": "納品の版", "owner": "担当"}
    diff = [label.get(k, k) for k, v in seen.items() if k in now and str(now[k]) != str(v)]
    if diff:
        raise StaleView(f"画面を開いたあとに、ほかの人が{'・'.join(dict.fromkeys(diff))}を変えました。"
                        "画面を読み直したので、今の状態を確かめてから、もう一度押してください")


def stage_action(d, body, me, role):
    """段階を進める。編集を始める → 納品（確認待ち）→ 承認で完成（鍵）／差し戻しで編集中に戻る。"""
    d = Path(d)
    act, comment = body.get("action"), str(body.get("comment") or "").strip()[:2000]
    admin = role == "admin"
    with STATUS_LOCK:
        st = stage_info(d)
        stage, editor = st["stage"], st["editor"]
        stale_check(body, {"stage": stage, "editor": editor or "", "versions": len(st["versions"])})
        now = time.strftime("%Y-%m-%d %H:%M")
        entry = {"at": now, "by": me, "action": act, "comment": comment}
        if act == "startEdit":
            if stage not in ("making", "editing"):
                raise ValueError(f"「{STAGES[stage]}」の動画は編集を始められません")
            if stage == "editing" and editor and editor != me and not admin:
                raise ValueError(f"{editor}さんが編集中です")
            st.update(stage="editing", editor=me)
        elif act == "submit":
            if stage != "editing":
                raise ValueError("編集中の動画だけ納品できます")
            if editor and editor != me and not admin:
                raise ValueError(f"納品は担当の{editor}さんか管理者だけができます")
            if active_jobs(d):                        # 書き出しの途中の動画（前の版・書きかけ）を納品しない
                raise ValueError("この動画で作業が動いています。終わってから納品してください")
            n = int(body.get("version") or 0)
            vdir = d / DELIVER_DIR / f"v{n}"
            if body.get("fromFinish") and n == len(st["versions"]) + 1:
                # 「完成」フォルダの一式（テロップ入り・テロップなしの MP4 と字幕の SRT）を、そのまま納品の版に写す
                ds = next((x for x in deliver_sets(d) if x["name"] == body["fromFinish"]), None)
                if not ds or not ds["ok"]:
                    raise ValueError("「完成」フォルダに、テロップ入り・テロップなしの動画と字幕（SRT）がそろっていません")
                vdir.mkdir(parents=True, exist_ok=True)
                for k in ("burned", "clean", "srt"):
                    shutil.copy2(ds[k]["path"], vdir / Path(ds[k]["path"]).name)
            mp4s = sorted(vdir.glob("*.mp4")) if vdir.is_dir() else []
            if n != len(st["versions"]) + 1 or not mp4s:
                raise ValueError("完成動画（MP4）をアップロードしてから納品してください")
            sc = latest_script(d)
            if sc:
                shutil.copy2(sc, vdir / sc.name)      # その時点の台本も一緒に残す
            files = sorted(str(f) for f in vdir.iterdir() if f.is_file() and not f.name.endswith(".part"))
            st["versions"].append({"v": n, "at": now, "by": me, "files": files, "comment": comment})
            entry["version"] = n
            st["stage"] = "review"
        elif act in ("approve", "reject"):
            if not admin:
                raise ValueError("確認（承認・差し戻し）は管理者だけができます")
            if stage != "review":
                raise ValueError("確認待ちの動画ではありません")
            if act == "reject":
                if not comment:
                    raise ValueError("差し戻しの理由を書いてください")
                st["stage"] = "editing"
            else:
                if active_jobs(d):
                    raise ValueError("この動画で作業が動いています。終わってから承認してください")
                set_done(d, st, me, now, True)
        elif act == "lock":                           # 確認を通さずに完成にする（管理者・/api/lock から）
            if not admin:
                raise ValueError("完成にするのは、確認（承認）で管理者が行います")
            if stage == "done":
                return st
            if active_jobs(d):
                raise ValueError("作業中は完成にできません")
            set_done(d, st, me, now, True)
        elif act == "reopen":
            if not admin:
                raise ValueError("完成の取り消しは管理者だけができます")
            if stage != "done":
                raise ValueError("完成した動画ではありません")
            set_done(d, st, me, now, False)
            st["stage"] = "editing"                   # 取り消したら編集中に戻す（これまでどおり）
        elif act == "release":                        # 担当を外す（作成中に戻す）
            if stage != "editing" or (editor != me and not admin):
                raise ValueError("担当を外せません")
            st.update(stage="making", editor="")
        else:
            raise ValueError("不明な操作です")
        st["history"].append(entry)
        st["updated"] = now
        write_status(d, st)
    return st


# ---------- パート（工程）ごとの担当と確定 ----------
# 確定は「印」だけ（変更は止めない）。確定したときのそのパートのファイルの指紋を残し、
# あとでファイルが変わったら「確定のあとに変更あり」として知らせる。
PARTS = {"script": "台本", "tts": "音声", "slides": "スライド", "h2v": "スライドの動画", "skit": "対話の動画",
         "finish": "仕上げ", "edit": "編集"}
PART_OF_JOB = {"script": "script", "reviseScript": "script", "all": "slides", "slides": "slides", "rebuild": "slides",
               "addVideos": "slides", "slidesPartial": "slides", "regenImage": "slides", "slidesPictures": "slides", "tts": "tts", "ttsExport": "tts",
               "readCheck": "tts", "telop": "finish", "finish": "finish", "telopBurn": "finish", "telopPreview": "finish",
               "mergeScript": "script"}


def member_upload_ok(dest):
    """メンバーが送ってよい置き場か（作業でできるもの）：動画素材\・納品番号\・○○_スライド\images\_upload_…"""
    dest = Path(dest)
    if dest.parent.name == MATERIAL_DIR:
        return True
    if re.fullmatch(r"v\d+", dest.parent.name) and dest.parent.parent.name == DELIVER_DIR:
        return True
    if dest.parent.parent.name == SL.PREPARED_DIR and dest.name.startswith("_upload_"):
        return True             # スライドを作る前に選ぶ自分の画像（動画フォルダ\用意した画像\台本の名前\）
    return dest.parent.name == "images" and dest.parent.parent.name.endswith("_スライド") and dest.name.startswith("_upload_")


def part_owner_block(d, kind, me, admin, part=None):
    """その作業の工程に、ほかの人が担当になっていれば、断る理由の文（担当の人と管理者は作業できる）。無ければ None。
    担当がいなければ作業でき、始めた人が担当になる（auto_take_part）。part を渡すと、作業の種類ではなくその工程で確かめる
    （画像の差し替え＝slides、書き出した動画の取り込み＝h2v・skit）"""
    part = part or PART_OF_JOB.get(kind)
    if admin or not part or not d or not Path(d).is_dir():
        return None
    owner = ((stage_info(d).get("parts") or {}).get(part) or {}).get("owner") or ""
    if owner and owner != me:
        return (f"{PARTS[part]}の担当は{owner}さんです。作業できるのは、担当の人か管理者だけです"
                "（担当を代わるときは、右の「この工程の担当」から頼んでください）。")
    return None


def part_files(d, part):
    """そのパートで作る（変わる）ファイル。"""
    d = Path(d)
    pats = {"script": ["*完成台本.txt", "*/*完成台本.txt"],
            "tts": ["*/video_export/timeline.json", "video_export/timeline.json", "*/audio/*.mp3", "audio/*.mp3",
                    "*/audio/*.timing.json", "audio/*.timing.json"],
            "slides": ["*/slides.json", "*/*/slides.json", "*/*.html", "*/*/*.html"],
            "h2v": [f"{MATERIAL_DIR}/スライド_*.mp4"],
            "skit": [f"{MATERIAL_DIR}/対話_*.mp4"],
            "finish": [f"{FINISH_DIR}/*"],
            "edit": [f"{DELIVER_DIR}/*/*"]}[part]
    out = set()
    for pat in pats:
        out.update(f for f in d.glob(pat) if f.is_file() and ".part" not in f.name
                   and not f.name.startswith("."))          # 画像の差し替えのプレビューの下書きなど（作業中だけの隠しファイル）
    return sorted(out)


def part_sig(d, part):
    h = hashlib.sha1()
    for f in part_files(d, part):
        stt = f.stat()
        h.update(f"{f.relative_to(d)}|{stt.st_size}|{int(stt.st_mtime)}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def parts_view(d, st):
    """画面用：パートごとの担当・確定・確定のあとに変わったか。編集は段階（編集を始める・承認）と連動。"""
    out = {}
    for k, label in PARTS.items():
        p = dict((st.get("parts") or {}).get(k) or {})
        if k == "edit":
            p["owner"] = st.get("editor") or p.get("owner") or ""
            if st.get("stage") == "done" and st.get("approved"):
                p["confirmed"] = {"by": st["approved"]["by"], "at": st["approved"]["at"]}
        conf = p.get("confirmed")
        stale = bool(conf and conf.get("sig") and conf["sig"] != part_sig(d, k))
        out[k] = {"label": label, "owner": p.get("owner", ""), "confirmed": conf, "stale": stale,
                  "hasFiles": bool(part_files(d, k))}
    return out


def part_action(d, body, me, role):
    d, part, act = Path(d), body.get("part"), body.get("action")
    admin = role == "admin"
    if part not in PARTS or part == "edit":
        raise ValueError("この工程はここでは変えられません（編集は上の帯の「編集を始める」「納品」で）")
    with STATUS_LOCK:
        st = stage_info(d)
        parts = st.setdefault("parts", {})
        p = parts.setdefault(part, {})
        owner = p.get("owner", "")
        stale_check(body, {"owner": owner})
        now = time.strftime("%Y-%m-%d %H:%M")
        if act == "take":
            if owner and owner != me and not admin:
                raise ValueError(f"{PARTS[part]}の担当は{owner}さんです")
            p["owner"] = me
        elif act == "assign":
            if not admin:
                raise ValueError("担当を決めるのは管理者だけができます")
            name = str(body.get("name") or "").strip()
            if name and name != OWNER_NAME and name not in members():
                raise ValueError(f"{name}さんはメンバーにいません")
            p["owner"] = name
        elif act == "release":
            if owner != me and not admin:
                raise ValueError("担当を外せるのは本人か管理者だけです")
            p["owner"] = ""
        elif act == "confirm":
            if owner and owner != me and not admin:
                raise ValueError(f"確定できるのは担当の{owner}さんか管理者だけです")
            if not part_files(d, part):
                raise ValueError(f"{PARTS[part]}のファイルがまだありません")
            if not owner:
                p["owner"] = me
            p["confirmed"] = {"by": me, "at": now, "sig": part_sig(d, part)}
        elif act == "unconfirm":
            if owner and owner != me and not admin:
                raise ValueError("確定を取り消せるのは担当か管理者だけです")
            p.pop("confirmed", None)
        else:
            raise ValueError("不明な操作です")
        st["history"].append({"at": now, "by": me, "action": f"part:{act}", "part": part,
                              "comment": str(body.get("name") or "") if act == "assign" else ""})
        st["updated"] = now
        write_status(d, st)
    return parts_view(d, st)


def auto_take_part(d, part, me):
    """そのパートの作業を初めてした人を、担当がいなければ担当にする。"""
    if not d or not part or not me or not in_root(d) or not Path(d).is_dir():
        return
    try:
        with STATUS_LOCK:
            st = stage_info(d)
            p = st.setdefault("parts", {}).setdefault(part, {})
            if p.get("owner"):
                return
            p["owner"] = me
            write_status(d, st, by=me)
    except (OSError, StatusCorrupt):              # 記録が壊れていても、作業そのものは止めない（担当だけ付けない）
        pass


def latest_mp4(st):
    """いちばん新しい版の完成動画（MP4）。"""
    for v in reversed(st.get("versions") or []):
        files = v.get("files") or []
        # テロップ入り・なしの2本を納品したときは、テロップ入りを先に見る
        for f in sorted(files, key=lambda x: not x.endswith("_テロップ入り.mp4")):
            if f.lower().endswith(".mp4") and Path(f).is_file():
                return f
    return None


# ---------- トランスクリプトの概要（台本を作る前に） ----------
TS_RE = re.compile(r"(\d+):(\d+):(\d+(?:\.\d+)?)\s*-->\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def summary_path(path):
    p = Path(path)
    return p.with_name(p.stem + "_概要.json")


def transcript_body(path):
    """タイムスタンプの行を除いた本文と、最後のタイムスタンプ（秒）。"""
    text = P.read_input(path)
    end, lines = 0.0, []
    for line in text.splitlines():
        m = TS_RE.search(line)
        if m:
            h, mi, se = int(m.group(4)), int(m.group(5)), float(m.group(6))
            end = max(end, h * 3600 + mi * 60 + se)
            rest = TS_RE.sub("", line).strip()
            if rest:
                lines.append(rest)
        elif line.strip():
            lines.append(line.strip())
    return "\n".join(lines), end


def transcript_info(path):
    body, end = transcript_body(path)
    chars = len(re.sub(r"\s", "", body))
    sp = summary_path(path)
    summary = None
    if sp.exists() and sp.stat().st_mtime >= Path(path).stat().st_mtime:
        try:
            summary = json.loads(sp.read_text(encoding="utf-8"))
        except ValueError:
            summary = None
    return {"path": str(path), "chars": chars, "durationSec": round(end, 1) or None,
            "estSec": round(chars / 6.5) if not end else None,          # タイムスタンプが無いときは読む速さから目安
            "summary": summary, "summaryCost": "約0.1円"}


def transcript_summary(path, user=""):
    """AI に概要を書かせて、トランスクリプトの横に保存する（2回目からは費用なし）。"""
    body, end = transcript_body(path)
    system = ("研修動画のトランスクリプトを読み、台本を作る前の下見として概要をまとめる。"
              "JSON で返す：{\"overview\": 2〜3文の要約, \"points\": 主な内容の箇条書き3〜6個, "
              "\"audience\": 想定される受講者（1文）, \"tone\": 話し方・雰囲気（短く）}。日本語で、事実だけを書く。")
    CO.begin(Path(path).parent, "原稿の概要", "", user)
    try:
        conn = llm.Connection(llm.current_connection_name("text"))
        raw = llm.chat(conn, system, body[:24000], json_schema={
            "type": "object", "additionalProperties": False, "required": ["overview", "points", "audience", "tone"],
            "properties": {"overview": {"type": "string"}, "points": {"type": "array", "items": {"type": "string"}},
                           "audience": {"type": "string"}, "tone": {"type": "string"}}})
    finally:
        CO.end()
    m = re.search(r"\{.*\}", raw, re.S)
    data = json.loads(m.group(0) if m else raw)
    data["madeAt"] = time.strftime("%Y-%m-%d %H:%M")
    write_text_atomic(summary_path(path), json.dumps(data, ensure_ascii=False, indent=1))
    return transcript_info(path)


def natural_key(p):
    """名前の中の数字を数として並べる（9 → 10 → 100 の順。文字のままだと 100 が 11 より前に来る）。"""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", p.name) if t]


def owners_of(d, st=None):
    """対応中の担当（編集の担当と、パートの担当）。完成した動画・印の無い動画は空。"""
    st = st or stage_info(d)
    if st.get("stage") == "done":
        return []
    names = [st.get("editor") or ""] + [(p or {}).get("owner") or "" for p in (st.get("parts") or {}).values()]
    return list(dict.fromkeys(n for n in names if n))


def video_dirs(root, depth=3):
    """作品フォルダの中の動画フォルダ（台本や docx があるもの）。"""
    out = []

    def walk(d, lv):
        try:
            subs = [x for x in d.iterdir() if x.is_dir() and not x.name.startswith((".", "Adobe Premiere"))]
        except OSError:
            return
        for x in sorted(subs, key=natural_key):
            if looks_like_video(x):
                out.append(x)
            elif lv < depth:
                walk(x, lv + 1)
    walk(Path(root), 1)
    return out


COST_IN_LOG = [re.compile(r"\s*[/／]\s*約?\$\d[\d.,]*"),                 # 「/ 約$0.013」
               re.compile(r"[（(]\s*約?\$\d[\d.,]*[^）)]*[）)]"),          # 「（約$0.13）」「（$0.40・…）」
               re.compile(r"[（(]約?\d[\d,]*円[^）)]*[）)]"),                 # 「（約20円）」
               re.compile(r"\s*約?\$\d[\d.,]*")]


def hide_costs(lines):
    """メンバー向けの作業の記録から、料金を消す（料金は管理者だけに見せる）。"""
    out = []
    for line in lines:
        text = line if isinstance(line, str) else str(line)
        if "この作業の費用" in text or text.lstrip().startswith("💰"):
            continue
        for rx in COST_IN_LOG:
            text = rx.sub("", text)
        out.append(text if isinstance(line, str) else line)
    return out


def overview():
    root = get_root()
    cost = defaultdict(float)
    for r in CO._rows():
        cost[str(Path(r.get("project") or ".").resolve()).lower()] += float(r.get("usd") or 0)
    rows = []
    for d in video_dirs(root):
        st = stage_info(d)
        sc = latest_script(d)
        title = script_summary(sc).get("title") if sc else ""
        rows.append({"dir": str(d), "name": d.name, "folder": str(d.parent.relative_to(root)) if d.parent != root else "",
                     "title": title or "", "stage": st["stage"], "editor": st["editor"], "owners": owners_of(d, st),
                     "versions": len(st["versions"]), "updated": st.get("updated") or time.strftime(
                         "%Y-%m-%d %H:%M", time.localtime(d.stat().st_mtime)),
                     # やりとりのコメント（担当の割り当ての「名前」はコメントではないので除く）
                     "lastComment": next((h["comment"] for h in reversed(st["history"])
                                          if h.get("comment") and not str(h.get("action", "")).startswith("part:")), ""),
                     "usd": round(cost.get(str(d.resolve()).lower(), 0.0), 4),
                     "latestMp4": latest_mp4(st), "skip": bool(skip_info(d)),
                     "history": [{k: h.get(k) for k in ("at", "by", "action", "comment", "version", "part")} for h in st["history"]],
                     "approvedAt": (st.get("approved") or {}).get("at") if st["stage"] == "done" else None,
                     "parts": {k: {"owner": v["owner"], "confirmed": bool(v["confirmed"]), "stale": v["stale"],
                                   "hasFiles": v["hasFiles"]} for k, v in parts_view(d, st).items()}})
    return {"rows": rows, "stages": STAGES, "parts": PARTS, "target": llm.load_settings().get("progress_target"),
            "now": time.strftime("%Y-%m-%d %H:%M")}


# ---------- Premiere 一式（どの PC でも同じ場所に展開すれば、そのまま開ける） ----------
EDIT_ROOT_DEFAULT = r"C:\紙芝居スタジオ\編集"


KIT_FOLDERS = {"video": "映像", "voice": "音声", "bgm": "BGM", "telop": "テロップ"}


def kit_category(src):
    """素材一式の中のフォルダ：映像／音声（ナレーション・対話の音）／BGM／テロップ。"""
    src = Path(src)
    if src.parent.name == "BGM":
        return KIT_FOLDERS["bgm"]
    if src.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac"):
        return KIT_FOLDERS["voice"]
    if src.suffix.lower() == ".srt":
        return KIT_FOLDERS["telop"]
    return KIT_FOLDERS["video"]


def kit_sheet(xml_text, name):
    """並べ方の表：シーケンスとトラックごとに、どの素材を何秒から何秒に置くか。"""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_text)
    tc = lambda fr, fps: f"{int(fr / fps // 3600):02d}:{int(fr / fps // 60 % 60):02d}:{fr / fps % 60:05.2f}"
    lines = []
    seqs = {sq.get("id"): sq for sq in root.iter("sequence") if sq.find("name") is not None}
    for sq in seqs.values():
        fps = float(sq.findtext("rate/timebase") or 30)
        lines.append(f"■ シーケンス「{sq.findtext('name')}」（{tc(int(sq.findtext('duration') or 0), fps)}）")
        for kind, label in (("video", "V"), ("audio", "A")):
            for i, tr in enumerate(sq.findall(f"media/{kind}/track"), 1):
                clips = tr.findall("clipitem")
                if not clips:
                    continue
                lines.append(f"  {label}{i}")
                for c in clips:
                    nm = c.findtext("name") or ""
                    st, en = int(c.findtext("start") or 0), int(c.findtext("end") or 0)
                    lv = c.find("filter/effect/parameter[parameterid='level']/value")     # そのクリップ自身の音量だけ（入れ子の中は見ない）
                    gain = ""
                    if lv is not None:
                        import math
                        v = float(lv.text or 1)
                        gain = f"　音量 {20 * math.log10(v):+.1f}dB" if v > 0 else ""
                    inner = "（入れ子：下の「素材」シーケンス）" if c.find("sequence") is not None else ""
                    lines.append(f"    {tc(st, fps)} 〜 {tc(en, fps)}　{nm}{inner}{gain}")
        lines.append("")
    return "\r\n".join([f"{name} の並べ方（XML を読み込むと、この形に並びます）", ""] + lines)


def latest_prproj(d):
    """いちばん新しい納品の版の Premiere の編集ファイル（.prproj）。無ければ None。"""
    for v in reversed(stage_info(d).get("versions") or []):
        for f in v.get("files") or []:
            if f.lower().endswith(".prproj") and Path(f).is_file():
                return Path(f)
    return None


def kit_materials(d):
    """仕上げの XML が使っている素材と字幕を、種類ごとのフォルダ（映像・音声・BGM・テロップ）に分けたもの。
    戻り値：({zip の中の場所: 元のファイル}, いちばん新しい XML または None)"""
    d = Path(d)
    xmls = sorted((d / FINISH_DIR).glob("*.xml"), key=lambda f: f.stat().st_mtime) if (d / FINISH_DIR).is_dir() else []
    files = {}
    if xmls:
        for m in re.findall(r"<pathurl>file://localhost/([^<]+)</pathurl>", xmls[-1].read_text(encoding="utf-8")):
            src = Path(urllib.parse.unquote(m))
            files[f"{kit_category(src)}/{src.name}"] = src
    if (d / FINISH_DIR).is_dir():
        for srt in (d / FINISH_DIR).glob("*.srt"):
            if "_手直し_" in srt.stem:       # 手で直したテロップの控え（finish.backup_edited_telop）は一式に入れない
                continue
            files[f"{KIT_FOLDERS['telop']}/{srt.name}"] = srt
    return {r: f for r, f in files.items() if f.is_file()}, (xmls[-1] if xmls else None)


def prproj_kit(d, prproj):
    """納品された編集ファイル（.prproj）と、それが使っている素材を zip にする。
    .prproj には素材の場所が「絶対パス」と「.prproj から見た相対パス（.\\動画素材\\…）」の両方で入っていて、
    Premiere は絶対パスで見つからないと相対パスを探す。だから .prproj の周りに同じ並びで素材を置けば、
    どの PC で展開してもそのまま開ける（XML は要らない）。"""
    import gzip
    import ntpath
    import posixpath
    import zipfile
    d = Path(d)
    text = gzip.open(prproj).read().decode("utf-8", "ignore")
    abss = [Path(x) for x in dict.fromkeys(re.findall(r"<(?:ActualMediaFilePath|FilePath)>([A-Za-z]:\\[^<]+)</", text))]
    rels = list(dict.fromkeys(re.findall(r"<RelativePath>(\.{1,2}\\[^<]+)</RelativePath>", text)))
    by_name = {}
    for a in abss:
        by_name.setdefault(a.name, a)
    files, missing = {}, []
    for r in rels:
        rel = posixpath.normpath(r.replace("\\", "/"))
        name = ntpath.basename(r)
        src = by_name.get(name)
        if not src or not src.is_file():
            cand = (d / rel)
            src = cand if cand.is_file() else next((f for f in d.rglob(name) if f.is_file()), None)
        if not src:
            missing.append(name)
            continue
        if rel.startswith(".."):                      # .prproj より上の場所：相対パスでは届かないので、横の「外部素材」に置く
            rel = f"外部素材/{name}"
        files[rel] = src
    linked = len(files)
    # 編集ファイルが使っていなくても、素材はいつも種類ごとのフォルダで入れる（差し替え・追加の編集用）
    have = {Path(f).resolve() for f in files.values()}
    mats, _ = kit_materials(d)
    for rel, src in mats.items():
        if src.resolve() not in have:
            files[rel] = src
    tmp = Path(tempfile.gettempdir()) / f"kit_{secrets.token_hex(4)}.zip"
    top = d.name
    st = stage_info(d)
    ver = next((v["v"] for v in reversed(st.get("versions") or []) if str(prproj) in (v.get("files") or [])), "?")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        z.write(prproj, f"{top}/{prproj.name}")
        for rel, src in files.items():
            z.write(src, f"{top}/{rel}")
        z.writestr(f"{top}/はじめにお読みください.txt", (
            f"「{d.name}」の素材一式です（納品 v{ver} の編集ファイルつき）。\r\n\r\n"
            "■ 使い方\r\n"
            "  1. この zip をどこでもよいので展開する\r\n"
            f"  2. {prproj.name} をダブルクリックで開く（素材はこのファイルの周りに同じ並びで入っているので、そのまま開けます）\r\n"
            "  3. 編集が終わったら、紙芝居スタジオの「納品する」で完成動画（MP4）と .prproj を入れる\r\n\r\n"
            "■ 素材\r\n"
            "  映像\\ 音声\\ BGM\\ テロップ\\ に、スタジオで作った素材が種類ごとに入っています\r\n"
            + ("" if linked else "  ※ この編集ファイルには素材がつながっていません（空のプロジェクト）。上のフォルダの素材を読み込んでください\r\n")
            + "\r\n"
            "素材が「オフライン」になったときは、どれか1つを右クリック →「メディアをリンク」で、このフォルダの中のファイルを選ぶと、\r\n"
            "ほかの素材もまとめてつながります。\r\n"
            + (f"\r\n見つからなかった素材：{'、'.join(missing)}\r\n" if missing else "")).encode("utf-8-sig"))
    final = tmp.with_name(f"{d.name}_素材一式_v{ver}.zip")
    if final.exists():
        final.unlink()
    tmp.replace(final)
    return final


def premiere_kit(d):
    """素材一式（zip）。納品された編集ファイル（.prproj）があればそれと素材（prproj_kit）。
    無ければ（最初の編集）、Premiere の XML ＋ 素材を種類ごとのフォルダ（映像・音声・BGM・テロップ）＋ 並べ方の表。
    XML の素材の場所は「編集用の場所／動画名／フォルダ／ファイル」に書き換える（全員が同じ場所に展開すれば、
    だれかが保存した .prproj もそのまま開ける）。"""
    import zipfile
    d = Path(d)
    pr = latest_prproj(d)
    if pr:
        return prproj_kit(d, pr)
    _, xml = kit_materials(d)
    if not xml:
        raise ValueError("Premiere 用の XML がありません（6 仕上げで書き出してください）")
    title = xml.stem[:-len("_Premiere")] if xml.stem.endswith("_Premiere") else xml.stem
    edit_root = Path(llm.load_settings().get("edit_root") or EDIT_ROOT_DEFAULT)
    base = edit_root / d.name
    text = xml.read_text(encoding="utf-8")
    files = {}

    def swap(m):
        src = Path(urllib.parse.unquote(m.group(1)))
        rel = f"{kit_category(src)}/{src.name}"
        files[rel] = src
        return "<pathurl>file://localhost/" + urllib.parse.quote(str(base / rel).replace("\\", "/"), safe="/:") + "</pathurl>"
    text = re.sub(r"<pathurl>file://localhost/([^<]+)</pathurl>", swap, text)
    tmp = Path(tempfile.gettempdir()) / f"kit_{secrets.token_hex(4)}.zip"
    top = d.name
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        z.writestr(f"{top}/{xml.name}", text.encode("utf-8"))
        for srt in (d / FINISH_DIR).glob("*.srt"):
            if "_手直し_" in srt.stem:
                continue
            z.write(srt, f"{top}/{KIT_FOLDERS['telop']}/{srt.name}")
        for rel, src in files.items():
            if src.is_file():
                z.write(src, f"{top}/{rel}")
        try:
            z.writestr(f"{top}/並べ方.txt", kit_sheet(text, title).encode("utf-8-sig"))
        except Exception as e:
            print("並べ方の表を作れませんでした:", e)
        z.writestr(f"{top}/はじめにお読みください.txt", (
            f"「{title}」の素材一式です。\r\n\r\n"
            "■ 中身\r\n"
            "  映像\\     スライドの動画・対話の動画・動画スライド\r\n"
            "  音声\\     ナレーション（タイトル付きの名前）\r\n"
            "  BGM\\      章ごとの BGM・ED\r\n"
            "  テロップ\\ 字幕（SRT。完成の時間軸に合わせたもの）\r\n"
            f"  {xml.name}  Premiere 用（読み込むと並んだ状態のシーケンスができる）\r\n"
            "  並べ方.txt  どの素材をどのトラックの何秒から何秒に置くかの一覧\r\n\r\n"
            "■ 使い方\r\n"
            f"  1. この zip を {edit_root} に展開する（{base} ができます）\r\n"
            f"  2. Premiere の「ファイル → 読み込み」で {xml.name} を選ぶ\r\n"
            f"     「{title}_素材」（映像・ナレーション・対話）を「{title}」に入れ子で置き、その下に BGM が並びます\r\n"
            "  3. 「ファイル → 名前を付けて保存」で、展開したフォルダに .prproj を保存する\r\n"
            "  4. 字幕は テロップ\\ の SRT を読み込んでタイムラインに置く\r\n\r\n"
            "全員が同じ場所に展開するので、保存した .prproj はほかの人の PC でもそのまま開けます。\r\n"
            "編集が終わったら、紙芝居スタジオの「納品する」で完成動画（MP4）と .prproj を入れてください。\r\n").encode("utf-8-sig"))
    final = tmp.with_name(f"{d.name}_素材一式.zip")
    if final.exists():
        final.unlink()
    tmp.replace(final)
    return final


def done_message(info):
    return f"この動画は完了済みのため変更できません（{info.get('by', '?')}さんが {info.get('at', '')[:10]} に完了）。"


def list_files(d):
    """フォルダの中のファイル（離れた場所からダウンロードするため）。"""
    d = Path(d)
    out = []
    for f in sorted(d.rglob("*")):
        if f.is_file() and len(f.relative_to(d).parts) <= 3 and not f.name.endswith(".part"):
            out.append({"name": str(f.relative_to(d)), "path": str(f), "size": f.stat().st_size})
        if len(out) >= 500:
            break
    return {"dir": str(d), "files": out}


def state():
    st = llm.load_settings()
    conns = {}
    for name, pr in llm.PRESETS.items():
        conns[name] = {
            "label": pr["label"], "baseUrl": llm.get_base_url(name),
            "keyFile": str(llm.get_key_file(name)), "keyOk": bool(llm.key_source(name)),
            "keySource": llm.key_source(name), "keyEnv": llm.key_env(name),
            "model": llm.get_model(name), "models": pr["models"],
            "imageModel": llm.get_model(name, "image"), "imageModels": llm.IMAGE_MODELS[name],
        }
    images.reload_tastes()
    return {
        "root": str(get_root()), "recentRoots": recent_roots(),
        "connections": conns,
        "textConnection": llm.current_connection_name("text"),
        "imageConnection": llm.current_connection_name("image"),
        "themes": render.list_themes(),
        "themeSamples": {k: str(BASE / "theme_samples" / k / "training_animated.html")
                         for k in render.list_themes() if (BASE / "theme_samples" / k / "training_animated.html").exists()},
        "theme": st.get("theme") or render.DEFAULT_THEME,
        "themeStyles": {k: render.load_theme(k).get("style", "calm") for k in render.list_themes()},
        # 「テーマの既定」の画像のテイストと、「ほかの組み合わせ」の見本の絵（manual_shots/shots_combos.py で作る）
        "themeTastes": {k: render.load_theme(k).get("imageTaste", images.NO_IMAGE) for k in render.list_themes()},
        "themeColors": {k: [render.load_theme(k)["colors"]["accent2"], render.load_theme(k)["colors"]["accent"]] for k in render.list_themes()},
        "comboSamples": sorted(f.stem for f in (WEB / "img" / "combo").glob("*__*.jpg")),
        "tastes": {"theme": "テーマの既定", **{k: v["label"] for k, v in images.TASTES.items()},
                   images.NO_IMAGE: "画像なし"},
        "tasteDefs": images.TASTES,
        "imageTaste": st.get("image_taste", "theme"),
        "maxImages": int(st.get("max_images", SL.DEFAULT_MAX_IMAGES)),
        "telopSafe": bool(st.get("telop_safe", True)),
        # 画面の形（A＝band／B＝overlay）。管理者の設定 screen が全員のはじめの形
        "screen": st.get("screen") if st.get("screen") in FN.SCREENS else FN.DEFAULT_SCREEN,
        "screens": {k: v["label"] for k, v in FN.SCREENS.items()},
        # 掛け合いの2人（1人目＝説明役・2人目＝聞き手役）。管理者の設定が全員のはじめの2人
        "kakeaiSpeakers": P.kakeai_speakers(st.get("kakeai_speakers")),
        "speakerColors": FN.SPEAKER_COLORS,
        "imageLayout": st.get("image_layout", "theme"),
        "titleCredit": bool(st.get("title_credit", True)),
        "slideStill": bool(st.get("slide_still", True)),      # スライドの中の動き（文字・枠が順に出る）をなくす。初めはなし（12/18）
        "imageLayouts": {"theme": "テーマに合わせる", **render.IMAGE_LAYOUTS},
        "reviewImages": bool(st.get("review_images", True)),
        "videoModels": {k: v["label"] for k, v in VD.MODELS.items()},
        "videoModel": VD.settings()[0], "videoResolution": VD.settings()[1],
        "videoCost": VD.cost(),                     # 動画1本（8秒）の費用の目安
        "videoEnd": FN.video_end_mode(), "videoEndModes": FN.VIDEO_END_MODES,
        "imageCost": CO.image_estimate(llm.get_model(llm.current_connection_name("image"), "image")),   # 画像1枚の目安
        "tts": TT.settings(), "ttsVoices": TT.VOICES, "ttsModels": TT.MODELS, "ttsEmotions": TT.EMOTIONS, "ttsEmotionJa": TT.EMOTION_JA, "ttsSounds": TT.SOUNDS,
        "ttsKeySource": TT.key_source(), "ttsKeyFile": str(TT.key_file()), "ttsPrice": TT.PRICE_PER_M_CHARS,
        "premiereTemplate": str(FN.prproj_template()), "premiereTemplateDefault": str(FN.DEFAULT_PRPROJ_TEMPLATE),
        "bgmDir": str(FN.bgm_dir()), "bgmGain": FN.BGM_GAIN_DB, "bgmBelow": FN.BGM_BELOW_VOICE_DB, "narrationGain": FN.NARRATION_GAIN_DB,
        "bgmTransition": FN.BGM_TRANSITION_SEC, "bgmFade": FN.BGM_FADE_OUT, "bgmFadeIn": FN.BGM_FADE_IN,
    }


SETTINGS_KEYS = (("theme", "theme"), ("imageTaste", "image_taste"), ("maxImages", "max_images"),
                 ("telopSafe", "telop_safe"), ("screen", "screen"), ("kakeaiSpeakers", "kakeai_speakers"), ("reviewImages", "review_images"),
                 ("imageLayout", "image_layout"), ("titleCredit", "title_credit"), ("slideStill", "slide_still"),
                 ("videoModel", "video_model"), ("videoResolution", "video_resolution"),
                 ("videoEnd", "video_end"), ("bgmDir", "bgm_dir"), ("ttsKeyFile", "tts_key_file"),
                 ("premiereTemplate", "premiere_template"),
                 ("progressTarget", "progress_target"))


# サーバーモードのメンバーが変えた設定（スライドの見た目・画像の枚数など MEMBER_SETTINGS）は、その人の分として覚える。
# 全員で共通の settings.json の値（管理者が決める既定）は書き換えない（ほかの人が開き直すと見た目が変わっている、を防ぐ）
def save_member_prefs(user, body):
    vals = {k: body[k] for k in MEMBER_SETTINGS if k in body}
    if user and vals:
        llm.update_settings(lambda data: data.setdefault("member_prefs", {}).setdefault(user, {}).update(vals))


def with_member_prefs(st, user):
    """state() の返事に、その人の好みを重ねる（無い項目は管理者の既定のまま）"""
    prefs = (llm.load_settings().get("member_prefs") or {}).get(user) or {}
    st.update({k: v for k, v in prefs.items() if k in MEMBER_SETTINGS})
    if st.get("theme") not in render.list_themes():
        st["theme"] = llm.load_settings().get("theme") or render.DEFAULT_THEME
    return st


def save_settings(body):
    # 見るフォルダ（root）はここでは変えない。/api/setRoot だけ（サーバーの PC の管理者だけ・フォルダがあるか確かめる）
    llm.update_settings(lambda data: data.update({skey: body[key] for key, skey in SETTINGS_KEYS if key in body}))
    if "textConnection" in body:
        llm.set_current_connection(body["textConnection"], "text")
    if "imageConnection" in body:
        llm.set_current_connection(body["imageConnection"], "image")
    for name, c in (body.get("connections") or {}).items():
        if name not in llm.PRESETS:
            continue
        vals = {}
        for key, skey in (("model", "model"), ("imageModel", "image_model"), ("keyFile", "key_file"),
                          ("baseUrl", "base_url")):
            if key in c:
                vals[skey] = str(c[key]).strip()
        if vals:
            llm.update_connection(name, **vals)


# ---- プロジェクト（動画フォルダ）の状態 ----------------------------------------

def browse(d):
    d = Path(d) if d else get_root()
    if not allowed_path(d) or not d.is_dir():
        d = get_root()
    dirs = []
    for p in sorted(d.iterdir(), key=natural_key):
        if p.is_dir() and not p.name.startswith(("Adobe Premiere", ".")):
            video = looks_like_video(p)
            row = {"name": p.name, "path": str(p), "isVideo": video,
                   "done": (p / DONE_FILE).is_file(), "hasChildren": has_subdirs(p), "skip": skip_info(p)}
            if video:
                row["owners"] = owners_of(p)
                row["progress"] = video_progress(p)
            if not video and row["hasChildren"]:          # 中の動画が全部完了していたら、親のフォルダにも鍵（対応不要は数えない）
                kids = [k for k in video_dirs(p, depth=2) if not skip_info(k)]
                row["workingCount"] = sum(1 for k in kids if owners_of(k))
                row["doneCount"], row["videoCount"] = sum((k / DONE_FILE).is_file() for k in kids), len(kids)
                row["done"] = bool(kids) and row["doneCount"] == len(kids)
            dirs.append(row)
    parent = str(d.parent) if d != get_root() and allowed_path(d.parent) else None
    return {"dir": str(d), "parent": parent, "dirs": dirs}


def video_progress(d):
    """左の一覧の進み具合（ファイルがあるかだけ見る・軽い）。{steps: [[名前, できたか]…], stage}"""
    def has(pattern, base=None):
        base = base or d
        try:
            # 隠しファイル（見た目の設定・書き出し中の下書き）と書きかけ（.part）は「できた」に数えない（part_files と同じ決まり）
            return base.is_dir() and any(f.is_file() and not f.name.startswith(".") and ".part" not in f.name
                                         for f in base.glob(pattern))
        except OSError:
            return False
    steps = [["台本", has("*完成台本.txt")],
             ["音声", has("*/video_export/timeline.json")],
             ["スライド", has("*/training_animated.html")],
             ["動画に", has("スライド_*.mp4", d / MATERIAL_DIR)],
             ["仕上げ", has("*", d / FINISH_DIR)]]
    try:
        stage = stage_info(d).get("stage") or "making"
    except Exception:
        stage = "done" if (d / DONE_FILE).is_file() else "making"
    return {"steps": steps, "stage": stage}


def has_subdirs(p):
    """中に（見せる）フォルダがあるか。左の一覧のツリーで ▸ を出すため。"""
    try:
        return any(x.is_dir() and not x.name.startswith((".", "Adobe Premiere")) for x in p.iterdir())
    except OSError:
        return False


def looks_like_video(p):
    try:
        names = [x.name for x in p.iterdir()]
    except OSError:
        return False
    return any(n.endswith(("_完成台本.txt", ".docx")) or n == "完成台本.txt" for n in names)


def current_dialogue(timing, timeline):
    """対話の timing.json が、今の音声のものか。台本を直して対話でなくなったスライドは、
    同じ番号の音声がナレーションで作り直され、古い timing.json だけが残る（それを SkitScope に読ませない）。"""
    mp3 = timing.with_name(timing.name.replace(".timing.json", ".mp3"))
    if not mp3.exists() or timing.stat().st_mtime + 5 < mp3.stat().st_mtime:
        return False                                     # 音声のほうが新しい＝対話の後に作り直された
    m = re.search(r"_(\d+)\.timing\.json$", timing.name)
    if m and timeline.exists():
        try:
            tl = json.loads(timeline.read_text(encoding="utf-8-sig"))
            dlg = {int(n) for sg in tl.get("segments", []) if sg.get("kind") == "dialogue" for n in sg.get("slides", [])}
            return int(m.group(1)) in dlg
        except (ValueError, OSError, TypeError):
            pass
    return True


def tts_projects(d):
    """動画フォルダの中の TTS プロジェクト（.mmxp か audio/ と video_export/ を持つフォルダ）。"""
    out = []
    for p in [d] + [x for x in d.iterdir() if x.is_dir()]:
        if any(p.glob("*.mmxp")) or (p / "audio").is_dir():
            tl = p / "video_export" / "timeline.json"
            audio = p / "audio"
            dialogues = [t for t in sorted(audio.glob("*.timing.json")) if audio.is_dir() and current_dialogue(t, tl)] \
                if audio.is_dir() else []
            out.append({
                "name": p.name, "path": str(p),
                "timeline": str(tl) if tl.exists() else None,
                "audioCount": len(list(audio.glob("*.mp3"))) if audio.is_dir() else 0,
                "dialogues": [{"timing": str(t), "audio": str(t.with_name(t.name.replace(".timing.json", ".mp3"))),
                               "audioMtime": t.with_name(t.name.replace(".timing.json", ".mp3")).stat().st_mtime,
                               "slide": int(m.group(1)) if (m := re.search(r"_(\d+)\.timing\.json$", t.name)) else None}
                              for t in dialogues],
            })
    return out


def script_summary(path):
    """完成台本のスライド構成（種類・文の数）。"""
    try:
        text = P.read_input(path)
        parsed = SL.parse_script(text)
    except Exception as e:
        return {"error": str(e)}
    # 台本の2行目（タイトルスライドの題名）。仕上げのファイル名に使う
    lines = [re.sub(r"[*#]", "", l).strip() for l in text.splitlines() if l.strip()]
    title = lines[1] if len(lines) > 1 else ""
    def label(p):
        if p["fixed"] == "title":
            return p.get("title", "")
        if p["fixed"] == "chapter":
            return ("まとめ " if p.get("chapterNo") == 0 else f"第{p.get('chapterNo', '')}章 ") + p.get("chapterTitle", "")
        if p["fixed"] == "dialogue":
            return "対話シーン"
        t = re.sub(r"<[^>]+>", "", p["sentences"][0]) if p["sentences"] else ""
        return t[:46] + ("…" if len(t) > 46 else "")
    prep = SL.prepared_images(path)       # スライドを作る前に選んでおいた自分の画像
    return {"title": title,
            "prepared": {str(n): {"path": str(f), "mtime": f.stat().st_mtime} for n, f in prep.items()},
            "slides": [{"n": p["n"], "kind": p["fixed"] or "content", "sentences": len(p["sentences"]),
                        "label": label(p)} for p in parsed]}


def compare(script, timeline_path, label="台本"):
    """台本と timeline.json の食い違い（枚数・対話の位置・文の数）。"""
    tl = json.loads(Path(timeline_path).read_text(encoding="utf-8"))
    tls = {s["slide"]: s for s in tl.get("slides", [])}
    issues = []
    ss = script.get("slides", [])
    if len(ss) != len(tls):
        issues.append(f"枚数が違う（{label} {len(ss)}枚／音声 {len(tls)}枚）")
    for s in ss:
        t = tls.get(s["n"])
        if not t:
            continue
        if (s["kind"] == "dialogue") != (t.get("kind") == "dialogue"):
            issues.append(f"スライド{s['n']}：対話の位置が違う（{label} {s['kind']}／音声 {t.get('kind')}）")
        elif s["kind"] == "content" and t.get("lines") is not None and len(t["lines"]) != s["sentences"]:
            issues.append(f"スライド{s['n']}：文の数が違う（{label} {s['sentences']}文／音声 {len(t['lines'])}文）")
    return issues


def project(d):
    d = Path(d)
    if not allowed_path(d) or not d.is_dir():
        raise ValueError("フォルダが見つかりません")
    files = [p for p in d.iterdir() if p.is_file()]
    transcripts = [str(p) for p in files if p.suffix.lower() in (".docx", ".txt")
                   and not p.stem.endswith("完成台本") and p.name not in ("narration.txt",)]
    scripts = [str(p) for p in files if p.name.endswith("完成台本.txt")]
    for sub in d.iterdir():                      # gpt-6-luna版 のような一段下のフォルダの台本も拾う
        if sub.is_dir():
            scripts += [str(p) for p in sub.glob("*完成台本.txt")]
    slide_dirs = []
    for sj in list(d.glob("*/slides.json")) + list(d.glob("*/*/slides.json")):
        try:
            data = json.loads(sj.read_text(encoding="utf-8"))
        except ValueError:
            continue
        slide_dirs.append({
            "path": str(sj.parent), "name": str(sj.parent.relative_to(d)),
            "html": str(sj.parent / "training_animated.html") if (sj.parent / "training_animated.html").exists() else None,
            "slidesJson": str(sj), "source": SL.source_script(sj, data), "version": data.get("version", 1),
            "theme": data.get("theme"), "count": len(data.get("slides", [])), "telopSafe": data.get("telopSafe", False), "screen": data.get("screen"), "still": bool(data.get("still")),
            "pictures": bool(data.get("pictures")),
            "imageLayout": data.get("imageLayout") or "theme",
            "mtime": sj.stat().st_mtime,
            "htmlMtime": (sj.parent / "training_animated.html").stat().st_mtime if (sj.parent / "training_animated.html").exists() else 0,
            # スライドそのもの（slides.json）と各 timeline.json の食い違い。元の台本が無くても確かめられる
            # スライドを作ったあとに台本が変わったか（変わったスライドの番号）
            "scriptChanges": script_changes_safe(sj),
            # スライドごとの今の画像・動画（「画像・動画を変えて作り直す」画面用）
            "slidesMedia": [{"n": x["n"], "type": x.get("type"), "title": (x.get("title") or "")[:40],
                             "media": ("video" if isinstance(x.get("video"), dict) and x["video"].get("file")
                                       else "image" if isinstance(x.get("image"), dict) and x["image"].get("mode") != "icon"
                                       else "none")} for x in data.get("slides", [])],
            # 動画を足せるスライド（画像のある本文スライド）
            "media": [{"n": x["n"], "label": (x.get("title") or "")[:40],
                       "motion": (x.get("image") or {}).get("motion") or "",
                       "video": bool(isinstance(x.get("video"), dict) and x["video"].get("file"))}
                      for x in data.get("slides", []) if x.get("type") == "content"
                      and isinstance(x.get("image"), dict) and x["image"].get("mode") != "icon"
                      and x["image"].get("file")],
            "summary": {"slides": [{"n": x["n"], "kind": x["type"] if x["type"] in SL.FIXED_TYPES else "content",
                                    "sentences": len(x.get("sentences", []))} for x in data.get("slides", [])]},
        })
    slide_dirs.sort(key=lambda x: -x["mtime"])
    tts = tts_projects(d)
    summaries = {s: script_summary(s) for s in scripts}
    checks = []
    for t in tts:
        if not t["timeline"]:
            continue
        for s, summ in summaries.items():
            if "slides" in summ:
                checks.append({"script": s, "timeline": t["timeline"], "issues": compare(summ, t["timeline"])})
    for sd in slide_dirs:
        summ = sd.pop("summary")
        sd["audio"] = {t["timeline"]: compare(summ, t["timeline"], "スライド") for t in tts if t["timeline"]}
    videos = [str(p) for p in files if p.suffix.lower() == ".mp4"]
    for t in tts:
        if t["timeline"]:
            try:
                tl = json.loads(Path(t["timeline"]).read_text(encoding="utf-8-sig"))
                t["totalSec"] = float(tl.get("totalSec") or 0)
                t["timelineMtime"] = Path(t["timeline"]).stat().st_mtime   # 音声を書き出し直した時刻（スライドの動画より新しいか）
                t["dialogueSlides"] = [n for sg in tl.get("segments", []) if sg.get("kind") == "dialogue"
                                       for n in sg.get("slides", [])]
                tp = FN.telop_path(t["timeline"])
                t["telop"] = str(tp) if tp.exists() else None
                t["telopMtime"] = tp.stat().st_mtime if tp.exists() else None   # 音声を書き出し直した後か
                t["telopCost"] = round(FN.telop_cost(t["timeline"]), 3)
            except (ValueError, OSError):
                pass
    materials = []
    for f in sorted(set(list((d / MATERIAL_DIR).glob("*.mp4")) + [Path(v) for v in videos])):
        materials.append({"path": str(f), "name": str(f.relative_to(d)), "duration": video_duration(f),
                          "mtime": f.stat().st_mtime,
                          # スライドの動画に html2video の切り替えが入っているか（入っていなければ、仕上げでかける）
                          "baked": FN.baked_transition(f) if f.name.startswith("スライド_") else None})
    finished = sorted(str(f) for f in (d / FINISH_DIR).glob("*")
                      if f.is_file() and not f.name.startswith(".")) if (d / FINISH_DIR).is_dir() else []
    return {"materials": materials, "materialDir": str(d / MATERIAL_DIR), "finishDir": str(d / FINISH_DIR),
            "finished": finished, "done": done_info(d), "skip": skip_info(d), "status": stage_info(d), "stages": STAGES,
            "watchSig": watch_sig(d),
            "parts": parts_view(d, stage_info(d)),
            "hasXml": bool(list((d / FINISH_DIR).glob("*.xml"))) if (d / FINISH_DIR).is_dir() else False,
            "hasPrproj": bool(latest_prproj(d)),
            "deliverDir": str(d / DELIVER_DIR), "deliverSets": deliver_sets(d),
            "dir": str(d), "name": d.name, "transcripts": transcripts, "scripts": scripts,
            "scriptSummaries": summaries, "slideDirs": slide_dirs,
            "pictureSources": picture_sources_safe(d), "tts": tts, "checks": checks, "videos": videos,
            "audioState": {s: audio_state_safe(d, s) for s in scripts}}


def video_duration(f):
    """MP4 の長さ（秒）。ffprobe の結果は更新日時ごとに覚えておく。"""
    key = (str(f), f.stat().st_mtime)
    if key not in _PROBE_CACHE:
        try:
            _PROBE_CACHE[key] = round(FN.probe(f)["duration"], 2)
        except Exception:
            _PROBE_CACHE[key] = None
    return _PROBE_CACHE[key]


# ---- 作業（台本・スライド）をバックグラウンドで ------------------------------------

JOBS = {}
JOBS_LOCK = threading.Lock()


# 同時に動かす作業の数（ほかは順番待ち）。待つ列は2つに分ける：
#   ai    … AI・外のサービスを待つ作業（台本・画像・音声など）。この PC はほとんど働かないので多めに動かす
#   media … ffmpeg で動画を書き出す作業。この PC の CPU・GPU を使い切るので少なく
# AI の作業が詰まっていても書き出しは待たされない（逆も同じ）。
POOL_SIZES = {"ai": 6 if SERVER_MODE else 4, "media": 2}
POOLS = {k: threading.Semaphore(n) for k, n in POOL_SIZES.items()}
POOL_NAMES = {"ai": "AI の作業", "media": "動画の書き出し"}
MEDIA_KINDS = ("finish", "telopBurn", "ttsExport")


def pool_of(kind):
    return "media" if kind in MEDIA_KINDS else "ai"


JOB_TIMES_FILE = BASE / "cache" / "作業の時間.json"   # 作業の種類ごとに、最近かかった時間（数えられない作業のプログレスバーの目安）
JOB_TIMES_LOCK = threading.Lock()


def _job_times():
    try:
        d = json.loads(JOB_TIMES_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note_job_time(job):
    """終わった作業のかかった時間を残す（画像の確認で人を待った作業・数秒で終わる作業は数えない）。最近の5回まで"""
    if not job.started or job.reviewed:
        return
    sec = time.time() - job.started
    if sec < 5:
        return
    with JOB_TIMES_LOCK:
        d = _job_times()
        d[job.kind] = ([float(x) for x in d.get(job.kind, []) if isinstance(x, (int, float))] + [round(sec, 1)])[-5:]
        try:
            JOB_TIMES_FILE.parent.mkdir(parents=True, exist_ok=True)
            JOB_TIMES_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def expected_time(kind):
    """この種類の作業に、ふだんかかる秒数（最近の回の真ん中の値）。まだ記録が無ければ None"""
    xs = sorted(x for x in _job_times().get(kind, []) if isinstance(x, (int, float)))
    return xs[len(xs) // 2] if xs else None


class Job:
    def __init__(self, kind, project=None, user=""):
        self.id = secrets.token_hex(6)
        self.kind = kind
        self.project = str(project or "")
        self.user = user or ""
        self.created = time.time()
        self.logs = []
        self.status = "running"         # running / review / done / error
        self.pool = pool_of(kind)       # 待つ列（POOLS）
        self.result = None
        self.error = None
        self.review = None              # 画像の確認：{"items": [...]}
        self.review_done = threading.Event()
        self.regen = None
        self.relay = None               # 子のPCの VOICEVOX で作るとき：その中継（TT.VVRelay）
        self.redo = []                  # 確認中の「作り直す」のスレッド（確認を終える前に待つ）
        self.seen = time.time()         # 画面が最後に様子を見に来た時刻（確認の画面が閉じられたかの目安）
        self.lock = threading.Lock()
        self.started = None             # 順番待ちが終わって動き始めた時刻
        self.reviewed = False
        self.prog = None                # 進み具合：{"done", "total", "label", "since"}（数えられる作業だけ。画面のプログレスバー）

    def progress(self, done, total, label="", phase=""):
        """進み具合を知らせる。phase（「音声」「読みのチェック」など）が変わったら数え直す。
        since はその段階で最初に知らせた時刻（残り時間の見積もりは、ここからの速さで画面が出す）"""
        with self.lock:
            same = self.prog and self.prog.get("phase") == phase and self.prog.get("total") == max(1, total)
            self.prog = {"done": max(0, min(done, total)), "total": max(1, total), "label": label, "phase": phase,
                         "since": self.prog["since"] if same else time.time()}

    def log(self, msg):
        with self.lock:
            self.logs.append(msg)
        RL.write(f"{self.tag()} {msg}")

    def tag(self):
        """記録の行の頭：[だれ｜作業｜動画]"""
        return f"[{self.user or '管理者'}｜{JOB_TITLES.get(self.kind, self.kind)}｜{Path(self.project).name if self.project else '-'}]"

    def to_json(self, since=0):
        self.seen = time.time()
        with self.lock:
            pos = 0
            if self.status == "queued":       # 同じ列で、先に待っている作業の数＋1
                pos = 1 + sum(1 for j in list(JOBS.values())
                              if j.status == "queued" and j.pool == self.pool and j.created < self.created)
            return {"id": self.id, "kind": self.kind, "status": self.status, "logs": self.logs[since:],
                    "position": pos, "pool": POOL_NAMES[self.pool],
                    "user": self.user, "title": JOB_TITLES.get(self.kind, self.kind),
                    "relay": bool(self.relay and not self.relay.closed),
                    "next": len(self.logs), "result": self.result, "error": self.error, "review": self.review,
                    "progress": dict(self.prog, elapsed=time.time() - self.prog["since"]) if self.prog else None,
                    "elapsed": time.time() - self.started if self.started else 0,
                    "expect": None if self.prog else expected_time(self.kind)}


ACTIVE = ("queued", "running", "review")   # 作業が終わっていない状態


def active_jobs(project=None):
    """終わっていない作業（project を渡すと、その動画のものだけ）。JOBS を写してから数える（ほかのスレッドが足しても落ちない）。"""
    # 書き方の違い（/ と \、大文字・小文字、末尾の区切り）で別の動画と見なさないよう、比べる前にそろえる
    norm = lambda x: os.path.normcase(os.path.normpath(str(x))) if x else ""
    p = norm(project) if project is not None else None
    return [j for j in list(JOBS.values()) if j.status in ACTIVE and (p is None or norm(j.project) == p)]


JOB_TITLES = {"script": "台本を作る", "all": "台本からスライドまで", "slides": "スライドを作る",
              "rebuild": "HTMLの作り直し", "tasteTest": "画像テイストの試し生成", "telop": "テロップを作る",
              "finish": "仕上げの書き出し", "addVideos": "動画を足す", "reviseScript": "台本を AI で直す",
              "tts": "音声を作る", "ttsExport": "動画用に書き出す", "slidesPartial": "画像を変えて作り直す", "slidesPictures": "用意した絵でスライドを作る",
              "mergeScript": "まとめて1本の台本にする", "readCheck": "音声の読みのチェック",
              "telopBurn": "テロップの焼き込み", "regenImage": "画像を作り直す", "telopPreview": "字幕調整の見本を作る"}


# 作業が書き直すファイルと、同じファイルを画面から保存する操作（作業中に保存すると、どちらかの直しが消える）。
# 作業中は、同じファイルを書く保存だけを断る（ほかの保存は、作業中でもできる）
SLIDES_WRITERS = {"all", "slides", "rebuild", "addVideos", "slidesPartial", "regenImage", "slidesPictures"}   # slides.json ← 画像の差し替え
SCRIPT_WRITERS = {"script", "all", "mergeScript"}                                         # 完成台本 ← 台本の保存・対話を外す
FINISH_SRT_WRITERS = {"finish", "telopBurn", "telopPreview"}   # 完成フォルダのテロップ ← 字幕調整の保存（焼き込み中に保存すると、できた動画に直しが入らない）


def busy_writer(project, kinds):
    """その動画で、kinds の作業が動いていれば、断る理由の文。無ければ None。"""
    j = next((j for j in active_jobs(project) if j.kind in kinds), None)
    return f"「{JOB_TITLES.get(j.kind, j.kind)}」の作業中は保存できません。終わってからもう一度押してください。" if j else None


def take_slot(job):
    """job の列の枠が空くまで待つ（待つ間は queued）。"""
    sem = POOLS[job.pool]
    if not sem.acquire(blocking=False):
        job.status = "queued"
        job.log(f"    ほかの作業が終わるのを待っています（{POOL_NAMES[job.pool]}の順番待ち） …")
        sem.acquire()
    job.status = "running"


def start_job(kind, fn, project=None, user=""):
    with JOBS_LOCK:
        # 終わってから1日たった作業の記録は片付ける（サーバーモードで何日も動かすと、ログと結果がたまり続けるため）
        for jid in [k for k, j in JOBS.items() if j.status not in ACTIVE and time.time() - j.created > 24 * 3600]:
            JOBS.pop(jid, None)
        if project:      # 同じ動画で、ほかの作業が動いている・待っているときは始めない
            busy = next(iter(active_jobs(project)), None)
            if busy:
                who = f"{busy.user}さんの" if busy.user else ""
                raise ValueError(f"この動画では{who}「{JOB_TITLES.get(busy.kind, busy.kind)}」が動いています。終わってから実行してください。")
        job = Job(kind, project, user)
        job.status = "queued"
        JOBS[job.id] = job
    RL.write(f"{job.tag()} ▶ 頼まれました（作業 {job.id}）")

    def run():
        take_slot(job)
        job.started = time.time()
        CO.begin(project, JOB_TITLES.get(kind, kind), job.id, user)
        job._cost_ctx = CO._local.ctx      # 確認画面の「作り直す」（別のスレッド）も、この作業の費用として記録する
        try:
            job.result = fn(job)
            total = CO.end()
            if total:
                job.log(CO.describe(total))
            job.status = "done"
            note_job_time(job)
        except (P.PipelineError, SL.SlideError, llm.LLMError, images.ImageError, ValueError, TT.TTSError,
                FN.FinishError, RC.CheckError) as e:      # 想定内の失敗：理由だけ出す（「想定外のエラー」と長い記録は出さない）
            job.error = str(e)
            total = CO.end()
            if total:
                job.log(CO.describe(total))
            job.status = "error"
            job.log(f"❌ {e}")
        except Exception as e:
            job.error = f"想定外のエラー：{e}"
            try:
                total = CO.end()
                if total:
                    job.log(CO.describe(total))
            except Exception:
                pass
            job.status = "error"
            job.log(f"❌ 想定外のエラー：{e}")
            job.log(traceback.format_exc())
        finally:
            POOLS[job.pool].release()
            # 終わったときに、画面が様子を見に来ていなければ記録に残す（画面が「作業中」のまま止まって見えていた目安）
            away = time.time() - job.seen
            RL.write(f"{job.tag()} ■ {'終わりました' if job.status == 'done' else 'エラーで止まりました'}"
                     f"（{round(time.time() - job.created)}秒）"
                     + (f"　⚠ 画面が{round(away)}秒、様子を見に来ていません" if away > 60 else ""))
    threading.Thread(target=run, daemon=True).start()
    return job


def review_script(sl):
    """確認画面に出す、そのスライドの台本（見出しとナレーション）。"""
    head = " ".join(str(sl.get(k) or "") for k in ("kicker", "title") if sl.get(k)).strip()
    return {"head": head, "text": SL.narration_of(sl)}


def review_items(out, data, kind="image"):
    items = []
    for sl in data["slides"]:
        img = sl.get("image") if isinstance(sl.get("image"), dict) else None
        if kind == "video":
            v = sl.get("video") if isinstance(sl.get("video"), dict) else None
            if img and (v or sl.get("_videoDropped")):
                f = out / v["file"] if v else None
                pic = out / img["file"] if img.get("file") else None
                items.append({"n": sl["n"], "type": sl["type"], "kind": "video", "scene": img.get("motion") or "",
                              "aspect": img.get("aspect"), "mode": "video" if v else "image",
                              "video": str(f) if f and f.exists() else None,
                              "file": str(pic) if pic and pic.exists() else None,
                              "v": int(f.stat().st_mtime) if f and f.exists() else 0, "busy": False,
                              "script": review_script(sl)})
            continue
        if img:
            f = out / img["file"] if img.get("file") else None
            items.append({"n": sl["n"], "type": sl["type"], "scene": img.get("scene", ""),
                          "aspect": img.get("aspect"), "mode": img.get("mode"), "icon": img.get("icon"),
                          "forVideo": bool(img.get("forVideo")),
                          "file": str(f) if f and f.exists() else None,
                          "v": int(f.stat().st_mtime) if f and f.exists() else 0, "busy": False,
                          "script": review_script(sl)})
    return items


REVIEW_ABANDON = 15 * 60     # 確認の画面がこの秒数だれにも開かれていなければ、そのまま続ける


def make_review(job):
    """slides.generate の review 引数：画面で確認が終わるまで待つ。"""
    def review(out, data, regenerate, kind="image"):
        job.review = {"items": review_items(out, data, kind), "cast": data.get("cast"), "kind": kind}
        job._review_ctx = (out, data, regenerate, kind)
        job.review_done.clear()
        job.status = "review"
        job.reviewed = True              # 人を待った時間が入るので、かかった時間の目安には数えない
        job.log("    画像の確認を待っています（画面の「画像の確認」で選んでください）")
        job.seen = time.time()
        POOLS[job.pool].release()          # 人が選んでいる間は、枠をほかの作業に空ける
        try:
            t_review = time.time()
            while not job.review_done.wait(30):
                if time.time() - job.seen > REVIEW_ABANDON:      # 画面を閉じた・開き直したまま戻ってこない
                    job.log(f"    確認の画面が{REVIEW_ABANDON // 60}分開かれていないので、今の内容のまま続けます")
                    break
            RL.write(f"{job.tag()} 画像の確認が済みました（待った時間 {round(time.time() - t_review)}秒）")
            busy = [t for t in job.redo if t.is_alive()]
            if busy:
                job.log("    作り直している画像・動画が終わるのを待っています …")
            for t in busy:
                t.join()
            job.redo.clear()
            job.review = None
        finally:
            take_slot(job)                 # 続きは、もう一度枠を取ってから（start_job の finally が返す）
    return review


def review_action(job, action, n, scene=None):
    out, data, regenerate, kind = job._review_ctx
    if kind == "video":
        return video_review_action(job, out, data, regenerate, action, n, scene)
    sl = next((s for s in data["slides"] if s["n"] == n), None)
    if action == "done":
        job.review_done.set()
        return
    if not sl or not isinstance(sl.get("image"), dict) or job.review is None:   # 確認がもう終わった（時間切れ）
        return
    if action in ("icon", "image"):
        sl["image"]["mode"] = action
        if action == "icon":
            sl.pop("video", None)          # アイコンにしたスライドに動画を残さない（画像の差し替えのアイコンと同じ）
        job.log(f"    スライド{n}：{'アイコン' if action == 'icon' else '画像'}に切り替えた")
        job.review["items"] = review_items(out, data)
    elif action == "redo":
        if scene and scene.strip() and scene.strip() != sl["image"].get("scene"):
            sl["image"]["scene"] = scene.strip()      # 場面を書き換えて作り直す
            job.log(f"    スライド{n}：場面を変えて作り直す（{scene.strip()}）")
        for it in job.review["items"]:
            if it["n"] == n:
                it["busy"] = True

        def work():
            CO._local.ctx = getattr(job, "_cost_ctx", None)    # 費用をこの作業・この動画に付ける
            regenerate(sl)
            if job.review is not None and job._review_ctx[3] == "image":
                job.review["items"] = review_items(out, data)
        t = threading.Thread(target=work, daemon=True)
        job.redo.append(t)
        t.start()


def video_review_action(job, out, data, regenerate, action, n, motion=None):
    """動画の確認：作り直す（動きの説明を書き換えて）／画像のままにする／動画に戻す。"""
    sl = next((s for s in data["slides"] if s["n"] == n), None)
    if action == "done":
        for s in data["slides"]:
            s.pop("_videoDropped", None)
        job.review_done.set()
        return
    if not sl:
        return
    if action == "icon":                       # 画像のままにする（動画は使わない）
        sl["_videoDropped"] = sl.pop("video", None) or True
        job.log(f"    スライド{n}：動画を使わず画像のままにした")
    elif action == "image":                    # 動画に戻す
        prev = sl.pop("_videoDropped", None)
        if isinstance(prev, dict):
            sl["video"] = prev
    elif action == "redo":
        if motion and motion.strip():
            sl["image"]["motion"] = motion.strip()
            job.log(f"    スライド{n}：動きを変えて動画を作り直す（{motion.strip()}）")
        for it in job.review["items"]:
            if it["n"] == n:
                it["busy"] = True

        def work():
            CO._local.ctx = getattr(job, "_cost_ctx", None)    # 費用をこの作業・この動画に付ける
            regenerate(sl)
            sl.pop("_videoDropped", None)
            if job.review is not None and job._review_ctx[3] == "video":
                job.review["items"] = review_items(out, data, "video")
        t = threading.Thread(target=work, daemon=True)
        job.redo.append(t)
        t.start()
        return
    job.review["items"] = review_items(out, data, "video")


def run_script(job, body):
    conn = llm.Connection(llm.current_connection_name("text"))
    # 作り方：忠実（言葉を変えずに区切るだけ）／拡張（中身は変えずに膨らませる）／ふつう
    mode = body.get("mode") or ("faithful" if body.get("faithful") else "normal")
    run = {"faithful": P.run_pipeline_faithful, "expand": P.run_pipeline_expand}.get(mode, P.run_pipeline)
    # 2人の掛け合いにする（話す2人の名前。どの作り方とも組み合わせられる）
    kakeai = P.kakeai_speakers(body.get("kakeaiSpeakers")) if body.get("kakeai") else None
    if mode == "faithful":
        final = run(body["input"], conn, log=job.log, chapters=body.get("chapters", True) is not False, kakeai=kakeai)
    else:
        final = run(body["input"], conn, log=job.log, kakeai=kakeai)
    return {"script": str(final)}


def merge_candidates(d):
    """まとめられるトランスクリプト：この動画フォルダの講座フォルダ（1つ上）の中の動画フォルダにある docx/txt。"""
    d = Path(d)
    course = d.parent if d.parent != get_root() and in_root(d.parent) else d
    items = []
    for v in [course] + video_dirs(course, depth=2):
        for f in sorted([x for x in v.iterdir() if x.is_file() and x.suffix.lower() in (".docx", ".txt")
                         and not x.stem.endswith("完成台本") and x.name not in ("narration.txt", "まとめの元.txt")],
                        key=natural_key):
            info = transcript_info(f)
            items.append({"path": str(f), "folder": v.name if v != course else "", "name": f.name,
                          "sec": info["durationSec"] or info["estSec"], "chars": info["chars"]})
    return {"course": str(course), "courseName": course.name, "items": items}


def run_merge_script(job, body):
    """複数のトランスクリプトを1本の完成台本にまとめる（新しい動画フォルダに）。"""
    course = Path(body["course"])
    name = re.sub(r'[\\/:*?"<>|]', "_", str(body.get("outName") or "").strip()) or f"まとめ_{course.name}"
    out = course / name
    if out.exists() and any(out.glob("*完成台本.txt")):
        raise ValueError(f"「{name}」にはもう完成台本があります。別の名前にしてください。")
    conn = llm.Connection(llm.current_connection_name("text"))
    final = P.run_pipeline_merge(body["inputs"], out, name, conn, log=job.log)
    return {"script": str(final), "mergedDir": str(out)}


def slide_credit(body, st, log=print):
    """表紙に入れるクレジット。VOICEVOX の声を使っていれば「VOICEVOX:○○、VOICEVOX:△△」、使っていなければ ""。
    合わせる音声（timeline）があれば、その音声を作った声から。無ければ、いま VOICEVOX の設定なら設定の声から。"""
    if not body.get("titleCredit", st.get("titleCredit", True)):
        return ""
    tl = body.get("timeline")
    names = []
    if tl and Path(tl).is_file():
        try:
            names = [n for n in TT.used_voicevox(tl, log) if not n.startswith("ID ")]
        except Exception:
            names = []
        if names or TT.engine(TT.settings()) != "voicevox":
            return "、".join(f"VOICEVOX:{n}" for n in names)
    st2 = TT.settings()
    if TT.engine(st2) != "voicevox":
        return ""
    try:
        TT.vv_speakers(st2, log)          # 声の名前を引くため（VOICEVOX が動いていなければ ID のまま → 入れない）
    except Exception:
        pass
    ids = [st2.get("vvVoice")] + [sp.get("vvVoice") for sp in st2.get("speakerMap") or []]
    names = [n for n in dict.fromkeys(TT.vv_name(i) for i in ids if i not in (None, "")) if not n.startswith("ID ")]
    return "、".join(f"VOICEVOX:{n}" for n in names)


def run_slides(job, body):
    st = state()
    conn = llm.Connection(llm.current_connection_name("text"))
    theme = body.get("theme") or st["theme"]
    taste = body.get("imageTaste", st["imageTaste"])
    max_images = int(body.get("maxImages", st["maxImages"]))
    img_conn = None
    image_slides = body.get("imageSlides")          # 人が選んだ画像のスライド（None ならおまかせ）
    if image_slides is not None:
        image_slides = [int(n) for n in image_slides]
    video_slides = [int(n) for n in body.get("videoSlides") or []]   # 動画にするスライド（Veo）
    if video_slides:
        image_slides = sorted(set(image_slides or []) | set(video_slides))
    t2, m2 = SL.image_settings(theme, taste, max_images)
    if image_slides is not None:
        m2 = len(image_slides)
    if t2 != images.NO_IMAGE and m2 > 0:
        img_conn = llm.Connection(llm.current_connection_name("image"), role="image")
    out_dir = None
    if body.get("outName"):
        name = re.sub(r'[\\/:*?"<>|]', "_", body["outName"].strip())
        out_dir = Path(body["script"]).parent / name
    review = make_review(job) if body.get("review", st["reviewImages"]) and img_conn else None
    out = SL.generate(body["script"], conn, theme=theme, log=job.log, image_conn=img_conn, taste=taste,
                      max_images=max_images, review=review,
                      telop=(body.get("screen") or st["screen"]) == "overlay",
                      screen=body.get("screen") or st["screen"],
                      out_dir=out_dir, image_slides=image_slides, video_slides=video_slides,
                      diagram_slides=_ints(body.get("diagramSlides")),
                      layout=body.get("imageLayout", st["imageLayout"]),
                      slide_layouts=body.get("slideLayouts"), credit=slide_credit(body, st, job.log) or None,
                      still=bool(body.get("still", st["slideStill"])), own_images=own_images_for(body, job.log))
    return {"outDir": str(out), "html": str(out / "training_animated.html")}


def own_images_for(body, log):
    """スライドを作る前に「自分の画像」を選んだスライド：{番号: 用意した画像}（見つからないものは知らせる）"""
    want = _ints(body.get("ownSlides")) or []
    have = SL.prepared_images(body["script"])
    for n in want:
        if n not in have:
            log(f"    ⚠ スライド{n}：用意した画像が見つかりません（AI の画像か、画像なしで作ります）")
    return {n: have[n] for n in want if n in have}


def picture_sources_safe(d):
    try:
        return SL.picture_sources(d)
    except Exception:
        return []


def run_slides_pictures(job, body):
    """用意した絵（画像のフォルダ／絵だけのパワポ）と完成台本でスライドを作る（AI なし・費用なし）。"""
    st = state()
    out_dir = None
    if body.get("outName"):
        name = re.sub(r'[\\/:*?"<>|]', "_", body["outName"].strip())
        out_dir = Path(body["script"]).parent / name
    out = SL.from_pictures(body["script"], body["pictures"], log=job.log, out_dir=out_dir,
                           theme=body.get("theme") or st["theme"], screen=body.get("screen") or st["screen"],
                           credit=slide_credit(body, st, job.log) or None)
    return {"outDir": str(out), "html": str(out / "training_animated.html")}


def _ints(v):
    return None if v is None else [int(n) for n in v]


def visual_plan(script, user=""):
    """スライドごとの見せ方（画像・図解・文字）を AI に決めさせる（費用：テキストの AI 1回）。"""
    CO.begin(Path(script).parent, "見せ方の判定", "", user)
    try:
        return SL.plan_visuals(script, llm.Connection(llm.current_connection_name("text")))
    finally:
        CO.end()


def run_all(job, body):
    r = run_script(job, body)
    body = dict(body, script=r["script"])
    return {**r, **run_slides(job, body)}


def run_slides_partial(job, body):
    """できたスライドを元に、画像・動画を足す・外す。画像を足すスライドと選んだスライドだけ AI で組み直す。"""
    sj = Path(body["slidesJson"])
    data = json.loads(sj.read_text(encoding="utf-8"))
    script = SL.source_script(sj, data)
    if not script:
        raise ValueError("このスライドの元の完成台本が見つかりません（作り直せません）。")
    st = state()
    conn = llm.Connection(llm.current_connection_name("text"))
    taste = body.get("imageTaste") or next((x["image"].get("taste") for x in data["slides"]
                                            if isinstance(x.get("image"), dict) and x["image"].get("taste")), None) \
        or st["imageTaste"]
    img_conn = llm.Connection(llm.current_connection_name("image"), role="image")
    review = make_review(job) if body.get("review", st["reviewImages"]) else None
    out = SL.generate(script, conn, theme=data.get("theme"), log=job.log, image_conn=img_conn, taste=taste,
                      review=review, telop=data.get("telopSafe"), base=sj, screen=data.get("screen"),
                      image_slides=[int(n) for n in body.get("imageSlides") or []],
                      video_slides=[int(n) for n in body.get("videoSlides") or []],
                      targets=[int(n) for n in body.get("targets") or []],
                      diagram_slides=_ints(body.get("diagramSlides")), still=bool(data.get("still")))
    return {"outDir": str(out), "html": str(Path(out) / "training_animated.html")}


def run_add_videos(job, body):
    """できたスライドに動画だけを足す（Veo の費用がかかる）。"""
    review = make_review(job) if body.get("review", True) else None
    motions = {int(k): v for k, v in (body.get("motions") or {}).items() if v}
    out = SL.add_videos(body["slidesJson"], [int(n) for n in body["slides"]], log=job.log, review=review,
                        motions=motions, rewrite=True)
    return {"outDir": str(out), "html": str(Path(out) / "training_animated.html")}


def run_regen_image(job, body):
    """画像を差し替える画面の「画像を作り直す」：そのスライドの画像だけ AI で作り直す。"""
    return {"slot": SL.regen_image(body["slidesJson"], int(body["n"]), body.get("scene"), log=job.log)}


def run_rebuild(job, body):
    out = SL.rebuild_html(body["slidesJson"], theme=body.get("theme"), log=job.log,
                          telop=body.get("telop"), layout=body.get("imageLayout"), screen=body.get("screen"),
                          still=body.get("still"), credit=slide_credit(body, state(), job.log) if "titleCredit" in body else None)
    return {"outDir": str(out), "html": str(Path(out) / "training_animated.html")}


def run_telop(job, body):
    """テロップ（SRT）を作る（transcribe_srt の align_srt。AI は使わない・費用なし）。"""
    out = FN.make_telop(body["timeline"], log=job.log, script_path=body.get("script"))
    return {"telop": str(out)}


WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_file_name(name, fallback="動画"):
    """Windows で作れるファイル名にする（使えない文字・最後の点や空白・予約された名前・長すぎ・空）。"""
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or "")).strip().rstrip(". ")
    n = n[:80].rstrip(". ")
    if not n:
        n = re.sub(r'[\\/:*?"<>|]', "_", fallback or "動画")[:80] or "動画"
    if n.split(".")[0].upper() in WIN_RESERVED:
        n = "_" + n
    return n


def run_finish(job, body):
    """仕上げ：Premiere 用 XML・1本の MP4・テロップ入り MP4。"""
    d = Path(body["dir"])
    if not allowed_path(d):
        raise ValueError("フォルダが見つかりません")
    name = safe_file_name(body.get("name") or d.name, d.name)
    if name != (body.get("name") or d.name):
        job.log(f"    ファイル名に使えない文字・名前があったので「{name}」にしました")
    credits, title = [], None
    if True:            # サムネイルの画像（題＋VOICEVOX のクレジット）。冒頭の3秒の画面は titleCard のときだけ動画に入れる
        title = (body.get("title") or "").strip() or name
        names = TT.used_voicevox(body["timeline"], job.log)
        unknown = [n for n in names if n.startswith("ID ")]
        if unknown:
            job.log(f"    ⚠ 声の名前が分からないものがあります（{'・'.join(unknown)}）。VOICEVOX を起動してから書き出し直すか、"
                    "動画の説明などにクレジットを書いてください")
        credits = [f"VOICEVOX:{n}" for n in names if not n.startswith("ID ")]
    made = FN.finish(body["timeline"], body["slidesVideo"], {int(k): v for k, v in body.get("dialogues", {}).items()},
                     d / FINISH_DIR, name, telop_srt=body.get("telop"), premiere=bool(body.get("premiere")),
                     mp4=bool(body.get("mp4")), burn=bool(body.get("burn")), log=job.log,
                     narration_gain=body.get("narrationGain"),
                     slides_json=body.get("slidesJson"), bgm=body.get("bgm"),
                     premiere_project=bool(body.get("premiere")) and bool(body.get("premiereProject")),
                     title=title, credits=credits, insert_title=bool(body.get("titleCard", False)),
                     slide_transition=body.get("slideTransition"), preview=bool(body.get("preview")))
    return {"files": made, "outDir": str(d / FINISH_DIR)}


def telop_info(d):
    """字幕調整の画面：完成フォルダのテロップ（SRT）ごとに、確認に使うテロップなしの MP4・行・調整済みか。"""
    fd = Path(d) / FINISH_DIR
    items = []
    for srt in sorted(fd.glob("*_テロップ.srt")) if fd.is_dir() else []:
        name = srt.name[: -len("_テロップ.srt")]
        video, burned = fd / f"{name}.mp4", fd / f"{name}_テロップ入り.mp4"
        rec = FN.load_edits(srt).get(srt.name) or {}
        # 見本（書き出さずに素材を並べて見せる）：書き出した動画より新しいときだけ使う（12/18）
        pv = FN.load_preview(fd, name)
        if pv and video.exists() and pv["mtime"] <= video.stat().st_mtime + FN.MTIME_SLACK:
            pv = None
        items.append({"name": name, "srt": str(srt), "preview": pv,
                      "video": str(video) if video.exists() else None,
                      "videoMtime": video.stat().st_mtime if video.exists() else None,
                      "mix": FN.load_mix(video) if video.exists() else None,
                      "scenes": FN.scenes_of(video) if video.exists() else None,     # いまスライド何枚目か（編集へ移る）
                      "stems": FN.stems(video) if video.exists() else None,     # 音量の聞き比べ用（声だけ・BGM だけ）
                      "changed": FN.changed_inputs(video) if video.exists() else [],
                      "burned": str(burned) if burned.exists() else None,
                      "burnedMtime": burned.stat().st_mtime if burned.exists() else None,
                      "srtMtime": srt.stat().st_mtime, "edited": bool(rec.get("savedAt")),
                      "speakers": FN.load_speakers(srt),      # 行ごとの話す人（帯の字幕の名前・柱の色。時間で合わせる）
                      # 4つ目：そのテロップだけの見た目（変えたところだけ。無ければ None）
                      "entries": [[round(a, 3), round(b, 3), t, ov]
                                  for a, b, t, ov in FN.with_block_styles(srt, FN.read_srt(srt))]})
    vs = FN.video_style(fd)
    return {"items": items, "style": FN.effective_style(fd), "globalStyle": FN.global_style(fd), "videoStyle": bool(vs),
            "screen": FN.screen_of(fd),         # 画面の形（字幕の帯の位置。無ければ None）
            # 「最初の見た目に戻す」の見た目：字幕の帯があるときは、帯の上で読みやすい見た目
            "defaultStyle": FN.band_style(FN.screen_of(fd)) if FN.screen_of(fd) else FN.TELOP_STYLE_DEFAULT,
            "fonts": FN.available_fonts(), "noBold": sorted(FN.NO_BOLD_FONTS), "ratios": FN.bundled_ratios(),
            "weights": [[k, v[0], v[1], v[2]] for k, v in FN.TELOP_WEIGHTS.items()], "width": FN.WIDTH, "height": FN.HEIGHT}


_WAVE_CACHE = {}


def telop_wave(p):
    """タイムラインの波形（動画ごと・更新日時ごとに覚えておく）。"""
    f = Path(p)
    key = (str(f.resolve()), f.stat().st_mtime)
    if key not in _WAVE_CACHE:
        if len(_WAVE_CACHE) > 20:
            _WAVE_CACHE.clear()
        try:
            _WAVE_CACHE[key] = {"rate": FN.WAVE_RATE, "peaks": FN.audio_peaks(f)}
        except FN.FinishError as e:
            return {"rate": FN.WAVE_RATE, "peaks": [], "error": str(e)}
    return _WAVE_CACHE[key]


def telop_save(body):
    """字幕調整の画面で直したテロップを保存（仕上げをやり直しても、元のテロップが同じなら残る）。"""
    srt = Path(body["srt"])
    if srt.parent.name != FINISH_DIR or not srt.name.endswith("_テロップ.srt") or not in_root(srt):
        raise ValueError("このファイルは保存できません")
    # 画面を開いたあとに、仕上げの書き出しなどでテロップが作り直されていたら、古い直しで上書きしない
    if body.get("srtMtime") and srt.exists() and abs(srt.stat().st_mtime - float(body["srtMtime"])) > FN.MTIME_SLACK:
        raise ValueError("この画面を開いたあとに、テロップが作り直されています（仕上げで書き出し直した など）。"
                         "いまの直しは保存していません。画面を閉じて開き直してから、もう一度直してください")
    entries = []
    for e in body.get("entries") or []:
        try:
            a, b = float(e[0]), float(e[1])
        except (TypeError, ValueError, IndexError):
            continue
        # 空の行は SRT では「次の行の区切り」になり、そのあとの文字が消えるので詰める
        t = re.sub(r"\n\s*\n+", "\n", str(e[2]).replace("\r", "")).strip()
        if t and b > a >= 0 and math.isfinite(a) and math.isfinite(b):
            entries.append((a, b, t, FN.clean_block_style(e[3] if len(e) > 3 else None)))
    if not entries:
        raise ValueError("テロップが1行もありません（全部の行の文字が空です）。保存していません")
    entries.sort(key=lambda x: x[0])
    FN.write_srt([e[:3] for e in entries], srt)
    FN.save_block_styles(srt, entries)          # テロップ1行ごとの見た目（変えた行だけ）
    video = srt.with_name(srt.name[: -len("_テロップ.srt")] + ".mp4")
    FN.mark_edited(srt, FN.probe(video)["duration"] if video.exists() else None)
    return {"ok": True, "count": len(entries), "srtMtime": srt.stat().st_mtime}


def run_telop_burn(job, body):
    """字幕調整の画面から：テロップなしの MP4 に、今のテロップと見た目で焼き込む。"""
    srt = Path(body["srt"])
    name = srt.name[: -len("_テロップ.srt")]
    video = srt.with_name(f"{name}.mp4")
    if srt.parent.name != FINISH_DIR or not in_root(srt) or not video.exists():
        raise ValueError("テロップなしの動画が見つかりません。仕上げの「動画を書き出す」で書き出してください。")
    entries = FN.with_block_styles(srt, FN.read_srt(srt))
    if not entries:
        raise ValueError("テロップが空です")
    job.log(f"[字幕調整] {video.name} に {len(entries)}行のテロップを焼き込みます")
    vs = FN.video_style(srt.parent)
    if vs:
        job.log("    テロップの見た目：この動画だけの見た目を使います")
    if any(e[3] for e in entries):
        job.log(f"    テロップの見た目：{sum(1 for e in entries if e[3])}行は、その行だけの見た目を使います")
    out = FN.burn_telop(video, entries, srt.with_name(f"{name}_テロップ入り.mp4"), job.log, style=FN.effective_style(srt.parent))
    job.log(f"✅ テロップ入り MP4：{out}")
    return {"files": [str(out)], "outDir": str(srt.parent), "burned": str(out)}


def bgm_plan(body):
    """仕上げの BGM：章ごとの区切りと、自動で割り当てた曲（画面で変えられる）。"""
    tracks, ed = FN.bgm_tracks()
    names = [str(t) for t in tracks] + ([str(ed)] if ed else [])
    if not names:
        return {"tracks": [], "sections": [], "dir": str(FN.bgm_dir()),
                "error": f"BGM のフォルダに曲がありません：{FN.bgm_dir()}"}
    try:
        plan = FN.build_plan(body["timeline"], body["slidesVideo"],
                             {int(k): v for k, v in (body.get("dialogues") or {}).items()})
        secs = FN.assign_bgm(FN.bgm_sections(plan, body["timeline"], body["slidesJson"]), tracks, ed)
    except Exception as e:
        return {"tracks": names, "sections": [], "dir": str(FN.bgm_dir()), "error": str(e)}
    return {"tracks": names, "dir": str(FN.bgm_dir()), "ed": str(ed) if ed else None,
            "sections": [{"label": sc["label"], "track": sc["track"], "seconds": round(sc["end"] - sc["start"], 1),
                          "slides": f"スライド{sc['first']}" + (f"〜{sc['last']}" if sc["last"] != sc["first"] else "")}
                         for sc in secs]}


def run_revise_script(job, body):
    """台本を AI で直す案を作る（保存はしない。採用は画面で選ぶ）。"""
    conn = llm.Connection(llm.current_connection_name("text"))
    return SE.revise(body["slides"], body["instruction"], body.get("targets") or [], conn, log=job.log)


def script_changes_safe(sj):
    try:
        return SL.script_changes(sj)
    except Exception as e:      # 台本が読めない等：黙って「変わっていない」にせず、画面に出す
        return {"changed": [], "content": [], "structural": False, "error": str(e) or type(e).__name__}


def audio_state_safe(d, script):
    try:
        return TT.audio_state(d, tts_name_for(d, script), script)
    except Exception as e:
        return {"changed": [], "missing": [], "error": str(e) or type(e).__name__}


def tts_name_for(d, script):
    """音声のフォルダ名：動画フォルダにある TTS のプロジェクト（.mmxp）があればそれ、無ければ台本の2行目（題名）。"""
    d = Path(d)
    top = sorted(m.stem for m in d.glob("*.mmxp"))           # 動画フォルダの直下（TTS UI でそう作った動画）
    if top:
        return top[0]
    found = sorted({m.stem for m in d.glob("*/*.mmxp")})
    if found:
        return found[0]
    title = (script_summary(script) or {}).get("title") or Path(script).stem.replace("_完成台本", "")
    return re.sub(r'[\\/:*?"<>|]', "_", title).strip() or "音声"


_IMPACT_CHAR = r"[一-龥々ァ-ヶーA-Za-z0-9]"     # ひらがなは含めない（言葉の途中に当たる＝漢字・カタカナの続き）


def dict_impact(words, limit=400):
    """共通の辞書に入れようとしている言葉ごとに、今のフォルダの完成台本で
    {"word", "videos": 出てくる動画の数, "others": その言葉を含むほかの言葉（多い順に6つまで）}。
    「方 → かた」のように、言葉の途中にも当たって 方法・両方 の読みまで変わるのを、保存の前に知らせる"""
    words = [str(w).strip() for w in words if str(w).strip()][:20]
    if not words:
        return []
    texts = []
    try:
        for f in sorted(get_root().rglob("*完成台本*.txt"))[:limit]:
            try:
                texts.append((f.parent, f.read_text(encoding="utf-8-sig", errors="ignore")))
            except OSError:
                pass
    except OSError:
        pass
    out = []
    for w in words:
        dirs, others = set(), {}
        pat = re.compile(f"{_IMPACT_CHAR}{{0,2}}{re.escape(w)}{_IMPACT_CHAR}{{0,2}}")
        for d, t in texts:
            if w not in t:
                continue
            dirs.add(d)
            for m in pat.finditer(t):
                x = m.group(0)
                if x != w:
                    others[x] = others.get(x, 0) + 1
        # 前後の文字を2つまで含めると似た形が並ぶ：短いものから、ほかに含まれないものだけ残す
        picked = []
        for x, _ in sorted(others.items(), key=lambda kv: (-kv[1], len(kv[0]))):
            if not any(y in x for y in picked):
                picked.append(x)
            if len(picked) >= 6:
                break
        out.append({"word": w, "videos": len(dirs), "others": picked})
    return out


def tts_info(q):
    d, script = q.get("dir", [""])[0], q.get("script", [""])[0]
    name = q.get("name", [""])[0] or tts_name_for(d, script)
    items = TT.status(d, name, script)
    st = TT.settings()
    labels = TT.narration_labels([it["text"] for it in items if it["kind"] == "narration"], st)
    speakers = sorted({split_speaker(l.split("：", 1)[0])[0] for it in items if it["kind"] == "dialogue"
                       for l in it["text"].split("\n")[1:] if "：" in l} | labels)
    todo = [it for it in items if it["kind"] != "silent" and not it["done"]]
    chars = sum(it["chars"] for it in todo)
    mmxps = [str(m) for m in sorted(get_root().glob("**/*.mmxp"))][:40]
    return {"name": name, "items": items, "speakers": speakers, "kakeai": sorted(labels), "todoChars": chars, "dict": TT.load_common_dict(), "localDict": TT.load_local_dict(d, name), "pauses": TT.load_pauses(),
            "todoCost": 0 if TT.engine(st) == "voicevox" else round(chars * TT.PRICE_PER_M_CHARS.get(st["model"], 100.0) / 1e6, 3),
            "engineChanged": [it["n"] for it in items if it.get("engineChanged")],
            "allChars": sum(it["chars"] for it in items if it["kind"] != "silent"), "mmxps": mmxps,
            "exportDir": str(Path(d) / name / "video_export"), "keySource": TT.key_source(),
            "readCheck": read_check_view(d, name, items)}


def _say_mark(it):
    """読みのチェックの結果がどの文のものかの印（番号がずれても、別のスライドの結果を出さないため）"""
    return hashlib.sha1(TT.strip_tags(it.get("say") or it.get("text") or "").encode("utf-8")).hexdigest()[:12]


def read_check_view(d, name, items):
    """スライドごとの読みのチェックの結果（音声を作り直したあとの結果は「古い」）。"""
    data = RC.load(TT.project_paths(d, name)[0])
    out = {}
    for it in items:
        r = data.get(str(it["n"]))
        if not r:
            continue
        a = it.get("audio")
        stale = not a or not Path(a).exists() or abs(Path(a).stat().st_mtime - r.get("audioMtime", 0)) > FN.MTIME_SLACK
        if r.get("mark") and r["mark"] != _say_mark(it):    # 番号がずれて、別の文のスライドの結果になった（対話を外したなど）
            stale = True
        out[str(it["n"])] = {"issues": r.get("issues") or [], "at": r.get("at"), "stale": stale,
                             "error": r.get("error")}
    return out


def run_tts(job, body):
    """台本から音声を作り、動画用に書き出す（MiniMax の費用がかかる）。"""
    only = [int(n) for n in body["only"]] if body.get("only") else None
    check_reading = bool(body.get("checkReading", TT.settings().get("autoReadCheck", True)))
    targets = [it["n"] for it in TT.status(body["dir"], body["name"], body["script"])
               if it["kind"] != "silent" and (it["n"] in only if only is not None
                   else bool(body.get("force")) or not it["done"])] if check_reading else []
    relay = None
    if body.get("vvClient") and TT.engine(TT.settings()) == "voicevox":   # 子のPCの VOICEVOX で作る
        relay = job.relay = TT.VVRelay(body.get("vvSpeakers"))
        TT.use_relay(relay)
        job.log("    声は、このPCの VOICEVOX で作ります（スタジオの画面を開いたままにしてください）")
    try:
        out = TT.generate(body["dir"], body["name"], body["script"], only=only, force=bool(body.get("force")),
                          log=job.log, progress=lambda d, t, l: job.progress(d, t, l, "音声"))
    finally:
        if relay:
            TT.use_relay(None)
            relay.close()
    result = {"exportDir": str(out)}
    if targets:
        job.log("    作った音声の読みも確認します（自動判定。気になる所は再生して確かめてください）")
        try:
            result["readCheck"] = run_read_check(job, dict(body, only=targets))
        except (RC.CheckError, llm.LLMError, ValueError) as e:
            job.log(f"    ⚠ 音声は保存済みですが、読みのチェックは完了していません：{e}")
            result["readCheck"] = {"found": 0, "checked": 0, "failed": len(targets), "error": str(e)}
    return result


def run_read_check(job, body):
    """音声の読みのチェック（Gemini に聞かせる。費用：Gemini の音声の入力）。"""
    d, name, script = body["dir"], body["name"], body["script"]
    only = {int(n) for n in body["only"]} if body.get("only") else None
    proj = TT.project_paths(d, name)[0]
    items = [it for it in TT.status(d, name, script) if it["kind"] in ("narration", "dialogue") and it.get("audio")
             and Path(it["audio"]).exists() and (only is None or it["n"] in only)]
    if not items:
        raise ValueError("チェックできる音声がありません（先に音声を作ってください）。")
    data = RC.load(proj)
    labels = TT.narration_labels([it["text"] for it in TT.status(d, name, script) if it["kind"] == "narration"], TT.settings())
    found = checked = failed = 0
    job.log(f"[読みのチェック] {len(items)}枚（Gemini に音声を聞かせます）")
    prog = getattr(job, "progress", None)      # 作業の帯のプログレスバー（試験の作業の代わりの物には無い）
    for i, it in enumerate(items):
        if prog:
            prog(i, len(items), f"{i}/{len(items)}枚", "読みのチェック")
        try:
            script_text, say_text = it["text"], it.get("say") or it["text"]
            if it["kind"] == "dialogue":
                script_text = "\n".join(text for _, text in TT.display_lines(script_text))
                say_text = "\n".join(TT.strip_tags(text) for _, text in TT.dialogue_lines(say_text))
            elif labels:            # ナレーションの「めたん：」は読まない（音声と比べる文章からも外す）
                script_text, say_text = TT.strip_labels(script_text, labels), TT.strip_labels(say_text, labels)
            issues = RC.check_audio(it["audio"], script_text, say_text, log=job.log, kind=it["kind"])
        except (RC.CheckError, llm.LLMError) as e:
            failed += 1
            data[str(it["n"])] = {"issues": [], "error": str(e), "mark": _say_mark(it),
                                  "audioMtime": Path(it["audio"]).stat().st_mtime,
                                  "at": time.strftime("%Y-%m-%d %H:%M")}
            RC.save(proj, data)
            job.log(f"    ⚠ スライド{it['n']}：{e}")
            continue
        checked += 1
        data[str(it["n"])] = {"issues": issues, "mark": _say_mark(it), "audioMtime": Path(it["audio"]).stat().st_mtime,
                              "at": time.strftime("%Y-%m-%d %H:%M")}
        RC.save(proj, data)
        found += len(issues)
        job.log(f"    スライド{it['n']}：" + ("問題なし" if not issues else "、".join(
            f"「{x.get('word')}」{x.get('expected')}→{x.get('heard')}" for x in issues)))
    prefix = "⚠" if failed else "✅"
    job.log(f"{prefix} 読みのチェック：{checked}/{len(items)}枚を確認・気になる所 {found}件・確認できなかった音声 {failed}枚")
    return {"found": found, "checked": checked, "failed": failed}


def run_tts_export(job, body):
    out = TT.export_video(body["dir"], body["name"], body["script"], log=job.log)
    return {"exportDir": str(out)}


def run_taste_test(job, body):
    """画像テイストの試し生成（保存前の指示で試せる）。"""
    key = body["key"]
    t = body["taste"]
    saved = images.TASTES.get(key)
    images.TASTES[key] = {"label": t.get("label", key), "style": t["style"],
                          **({"usePalette": False} if t.get("usePalette") is False else {}),
                          **({"colorRule": t["colorRule"]} if t.get("colorRule") else {})}
    try:
        c = render.load_theme(body.get("theme") or render.DEFAULT_THEME)["colors"]
        prompt = images.build_prompt(key, body.get("scene") or "オフィスの打ち合わせスペースで、先輩と後輩が穏やかに話している",
                                     body.get("cast", ""), f"{c['accent']}, {c['accent2']}, {c['bg2']}, {c['ink']}")
    finally:
        if saved is None:
            images.TASTES.pop(key, None)
        else:
            images.TASTES[key] = saved
    conn = llm.Connection(llm.current_connection_name("image"), role="image")
    dst = BASE / "cache" / "taste_samples" / f"{key}.jpg"
    images.generate(conn, prompt, body.get("aspect", "wide"), dst, log=job.log, use_cache=not body.get("redo"))
    return {"file": str(dst), "v": int(time.time())}


# ---- HTTP -------------------------------------------------------------------

LAST_PING = [0.0]
LAST_BYE = [0.0]
SERVER = [None]


class Handler(BaseHTTPRequestHandler):
    server_version = "Studio/1.0"

    def log_message(self, fmt, *args):
        pass

    def handle(self):
        # 返事を書く前に画面が閉じた・ページを移った（トンネル越しでは多い）：黒い窓に長いエラーを出さない
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if code >= 400 and code != 404:
            try:
                q0 = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                given = self.headers.get("X-Token") or q0.get("t", [""])[0]
                who = self._user(q0) or ("使えないアドレス" if given else "合言葉なし")
            except Exception:
                who = "?"
            err = body.get("error", "") if isinstance(body, dict) else ""
            if "10053" in str(err) or "10054" in str(err):   # 返事の前に画面が閉じた（窓を閉じたときの bye など）：断ったのではない
                err = None
        if code >= 400 and code != 404 and err is not None:
            RL.write(f"[{who}] 断りました {code} {self.command} {urllib.parse.urlparse(self.path).path}　{str(err)[:120]}")
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("X-Content-Type-Options", "nosniff")   # 拡張子と違う中身を、ブラウザーに HTML として読ませない
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path, download=False):
        path = Path(path)
        if not path.is_file():
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        size = path.stat().st_size
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
        if m and size and not download:            # 動画の途中から再生（シーク）できるよう、一部だけ返す
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        partial = bool(m) and not download and size > 0
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("X-Content-Type-Options", "nosniff")   # 拡張子と違う中身を、ブラウザーに HTML として読ませない
        self.send_header("Content-Length", str(end - start + 1 if size else 0))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(path.name))
        self.end_headers()
        left = end - start + 1 if size else 0
        try:
            with path.open("rb") as f:
                f.seek(start)
                while left > 0:
                    chunk = f.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass                                    # 再生を止めた・シークしたときは途中で切れる

    # ---- だれが・どこから ----
    def _who(self, q):
        """(名前, 役割)。起動時のトークン＝サーバーの PC の管理者、メンバーの合言葉＝その人。"""
        t = self.headers.get("X-Token") or q.get("t", [""])[0]
        if t and secrets.compare_digest(t, TOKEN):
            return OWNER_NAME, "admin"
        if SERVER_MODE:
            return member_by_token(t)
        return None

    def _role(self, q):
        w = self._who(q)
        return w[1] if w else None

    def _authed(self, q):
        return self._who(q) is not None

    def _remote(self):
        """トンネル越しのアクセスか（Cloudflare が付ける目印で見分ける）。"""
        return bool(self.headers.get("Cf-Ray") or self.headers.get("Cf-Connecting-Ip"))

    def _ok_path(self, q, path):
        """読み書きしてよい場所か。サーバーの PC の管理者は作品フォルダと script_pipeline の中、
        それ以外（メンバー・トンネル越し）は作品フォルダの中だけ（プログラム側のファイルを触らせない）。"""
        if self._role(q) == "admin" and not self._remote():
            return allowed_path(path)
        return in_root(path)

    def _bad_paths(self, q, body):
        """頼みごと（JSON）の中の、扱ってはいけないパスの一覧（空なら全部よい）。
        パスの入るキー（PATH_KEYS）の値は相対パスも含めて全部、ほかのキーでも絶対パスに見える文字は確かめる。
        メンバー・トンネル越しは作品フォルダの中だけ（_ok_path）。キーごとに確かめると、足したキーで漏れるので一括で見る"""
        bad = []

        def walk(v, is_path, depth):
            if depth > 6:
                return
            if isinstance(v, str):
                if v and (is_path or _ABS_PATH.match(v)) and not self._ok_path(q, v):
                    bad.append(v)
            elif isinstance(v, dict):
                for k, x in v.items():
                    walk(x, is_path or k in PATH_KEYS, depth + 1)
            elif isinstance(v, list):
                for x in v:
                    walk(x, is_path, depth + 1)
        walk(body, False, 0)
        return bad

    def _auth_fail(self):
        """合言葉が通らないとき。サーバーモードでは、メンバーが止められた・アドレスを作り直された・外されたとき
        なので、本人に分かる言葉で返す（401 と auth の印で、画面は「使えなくなった」と出して、それ以上は送らない）"""
        if SERVER_MODE:
            return self._send(401, {"auth": True, "error": "このアドレスは、いまは使えません（管理者が止めた・アドレスを作り直した・"
                                                           "メンバーから外した、のどれかです）。管理者に新しいアドレスをもらってください。"})
        return self._send(403, {"error": "この画面は前に起動したスタジオのものです。窓を閉じて start_studio.bat から開き直してください。"})

    def _owns(self, q, job, admin_ok=True):
        """その作業を頼んだ本人か（admin_ok なら管理者も）。サーバーモード以外は全部同じ人"""
        return job.user == self._user(q) or (admin_ok and self._role(q) == "admin")

    def _local_admin(self, q):
        """サーバーの PC の画面の管理者か（トンネル越しの管理者・メンバーは違う）。キー・場所の設定はここだけ"""
        return self._role(q) == "admin" and not self._remote()

    def _user(self, q):
        w = self._who(q)
        return w[0] if w else ""

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = urllib.parse.unquote(u.path)
        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html")
        if path == "/favicon.ico":                     # ブラウザーが勝手に取りに来る：合言葉なしで断って記録を汚さない（タブの絵は画面が出す）
            self.send_response(204); self.send_header("Content-Length", "0"); self.end_headers()
            return
        if path.startswith("/static/"):
            f = (WEB / path[len("/static/"):]).resolve()
            return self._file(f) if WEB.resolve() in f.parents else self._send(403, {"error": "forbidden"})
        if path.startswith("/fonts/"):                 # 同梱フォント（字幕調整のプレビュー用。OFL のフォントだけ）
            f = (FN.FONTS_DIR / path[len("/fonts/"):]).resolve()
            if FN.FONTS_DIR.resolve() not in f.parents or f.suffix.lower() not in (".ttf", ".otf"):
                return self._send(403, {"error": "forbidden"})
            return self._file(f)
        for name, root in TOOLS.items():
            pre = f"/tools/{name}/"
            if path.startswith(pre):
                f = (root / path[len(pre):]).resolve()
                if root.resolve() not in f.parents:
                    return self._send(403, {"error": "forbidden"})
                return self._file(f)
        if not self._authed(q):
            return self._auth_fail()
        try:
            if path == "/files":
                p = q.get("path", [""])[0]
                if not servable(p):
                    return self._send(403, {"error": "forbidden"})
                return self._file(p, download=q.get("dl", [""])[0] == "1")
            if path == "/bgm":                         # BGM の試聴：BGM のフォルダの曲（一覧に出している曲）だけ渡す
                p = q.get("path", [""])[0]
                tracks, ed = FN.bgm_tracks()
                ok = {str(Path(t).resolve()) for t in list(tracks) + ([ed] if ed else [])}
                try:
                    rp = str(Path(p).resolve())
                except (OSError, ValueError):
                    rp = ""
                if not p or rp not in ok:
                    return self._send(403, {"error": "forbidden"})
                return self._file(rp)
            if path == "/api/files":                   # フォルダの中のファイル一覧（ダウンロード用）
                d = q.get("dir", [""])[0]
                if not in_root(d) or not Path(d).is_dir():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, list_files(d))
            if path == "/api/state":
                st = state()
                role = self._role(q)
                if SERVER_MODE and role == "member":
                    with_member_prefs(st, self._user(q))
                st.update({"serverMode": SERVER_MODE, "role": role, "remote": self._remote(), "user": self._user(q)})
                if SERVER_MODE and role == "admin":
                    st["tunnelUrl"] = TUNNEL["url"]
                st["roles"] = ROLES
                st["parts"] = PARTS
                if role == "admin":
                    st["memberNames"] = [OWNER_NAME] + [n for n, u in members().items() if u.get("active", True)]
                return self._send(200, st)
            if path == "/api/members":                 # メンバーの一覧（管理者だけ。合言葉入りのアドレスが見える）
                if self._role(q) != "admin":
                    return self._send(403, {"error": "管理者だけが見られます"})
                return self._send(200, {"members": member_list(), "tunnelUrl": TUNNEL["url"]})
            if path == "/api/overview":                # 全部の動画の段階・担当・費用（一覧の画面）
                data = overview()
                if self._role(q) != "admin":           # 料金は管理者だけ
                    for r in data.get("rows", []) if isinstance(data, dict) else data:
                        r.pop("usd", None)
                return self._send(200, data)
            if path == "/api/premiereKit":             # Premiere 一式（zip）
                d = Path(q.get("dir", [""])[0])
                if not in_root(d) or not d.is_dir():
                    return self._send(403, {"error": "forbidden"})
                z = premiere_kit(d)
                try:
                    return self._file(z, download=True)
                finally:
                    z.unlink(missing_ok=True)
            if path == "/api/browse":
                return self._send(200, browse(q.get("dir", [""])[0]))
            if path == "/api/project":
                return self._send(200, project(q.get("dir", [""])[0]))
            if path == "/api/watch":                   # サーバーモード：ほかの人の変更・作業を見る（軽い問い合わせ。20秒ごと）
                p = q.get("dir", [""])[0]
                if not self._ok_path(q, p) or not Path(p).is_dir():
                    return self._send(403, {"error": "forbidden"})
                me = self._user(q)
                return self._send(200, {"sig": watch_sig(p), "by": stage_info(p).get("changedBy", ""),
                                        "others": [{"user": j.user, "title": JOB_TITLES.get(j.kind, j.kind)}
                                                   for j in sorted(active_jobs(p), key=lambda j: j.created) if j.user != me]})
            if path == "/api/jobs":                    # その動画の、終わっていない作業（画面を開き直したときに続きを見る）
                p = q.get("project", [""])[0]
                if not self._ok_path(q, p):
                    return self._send(403, {"error": "forbidden"})
                # ほかの人の作業は、だれが何をしているかだけ見せる（id は渡さない：様子・確認・中継に割り込めないように）
                return self._send(200, {"jobs": [{"id": j.id if self._owns(q, j) else None, "kind": j.kind, "status": j.status,
                                                  "user": j.user, "title": JOB_TITLES.get(j.kind, j.kind), "created": j.created}
                                                 for j in sorted(active_jobs(p), key=lambda j: j.created)]})
            if path == "/api/vvRelay":                 # 子のPCの VOICEVOX：次に作る声の依頼を待つ（長く待つ）
                job = JOBS.get(q.get("id", [""])[0])
                if not job or not self._owns(q, job, admin_ok=False):   # 声の依頼は頼んだ本人の画面だけが取る
                    return self._send(200, {"req": None, "done": True})
                if not job.relay:
                    # 頼んだ直後は、作業がまだ中継の準備（run_tts の VVRelay）をしていない（順番待ちのこともある）。
                    # ここで「終わり」と答えると、画面が中継をやめて、60秒後に「やりとりが止まりました」で止まる。
                    # 作業が動いている間は「まだ」と答えて、また聞いてもらう
                    for _ in range(20):
                        if job.relay or job.status not in ACTIVE:
                            break
                        time.sleep(0.25)
                    if not job.relay:
                        return self._send(200, {"req": None, "done": job.status not in ACTIVE})
                req = job.relay.take(20)
                return self._send(200, {"req": req, "done": job.relay.closed})
            if path == "/api/job":
                job = JOBS.get(q.get("id", [""])[0])
                if not job or not self._owns(q, job):     # ほかの人の作業の様子・結果は、本人と管理者だけ
                    return self._send(404, {"error": "作業が見つかりません"})
                out = job.to_json(int(q.get("since", ["0"])[0]))
                if self._role(q) != "admin":           # 料金は管理者だけ
                    out["logs"] = hide_costs(out.get("logs") or [])
                return self._send(200, out)
            if path == "/api/slideImages":             # 画像の差し替え：画像を置けるスライドと今の画像
                p = q.get("slidesJson", [""])[0]
                if not self._ok_path(q, p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, {"slots": SL.image_slots(p)})
            if path == "/api/vvSpeakers":              # VOICEVOX の声の一覧（エンジンが動いていなければ起動する）
                try:
                    sp = TT.vv_speakers(TT.settings(), log=lambda m: None)
                    return self._send(200, {"speakers": sp, "credits": TT.vv_credits()})
                except TT.TTSError as e:
                    return self._send(200, {"speakers": [], "error": str(e)})
            if path == "/api/vvTry":                   # VOICEVOX の声の試聴（短い文を作って返す）
                st = dict(TT.settings())
                try:
                    for k in ("vvSpeed", "vvPitch", "vvIntonation", "vvVolume"):
                        if q.get(k):
                            st[k] = float(q[k][0])
                    sid = int(q.get("voice", [st["vvVoice"]])[0])
                    audio, _ = TT.vv_synth("こんにちは。この声で、研修のナレーションを読み上げます。", sid, float(st["vvSpeed"]), st,
                                           log=lambda m: None)
                except (TT.TTSError, ValueError) as e:
                    return self._send(400, {"error": str(e)})
                f = BASE / "cache" / f"vv_試聴_{secrets.token_hex(4)}.mp3"   # 同時に試聴しても混ざらないよう、1回ごとに別のファイル
                f.parent.mkdir(exist_ok=True)
                f.write_bytes(audio)
                try:
                    return self._file(f)
                finally:
                    f.unlink(missing_ok=True)
            if path == "/api/slideTiming":             # スライドと音声のプレビュー：声の長さ・文の出だし・スライドごとの間
                d, script, name = q.get("dir", [""])[0], q.get("script", [""])[0], q.get("name", [""])[0]
                if not self._ok_path(q, d) or not self._ok_path(q, script) or _BAD_NAME.search(name):
                    return self._send(403, {"error": "forbidden"})
                name = name or tts_name_for(d, script)
                return self._send(200, {**TT.timeline_preview(d, name, script), "name": name})
            if path == "/api/tts":                     # 音声：スライドごとの状態・話者・費用の目安
                if (not self._ok_path(q, q.get("dir", [""])[0]) or _BAD_NAME.search(q.get("name", [""])[0])
                        or (q.get("script", [""])[0] and not self._ok_path(q, q.get("script", [""])[0]))):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, tts_info(q))
            if path in ("/api/costRows", "/api/costs") and self._role(q) != "admin":
                return self._send(403, {"error": "費用は管理者だけが見られます"})
            if path == "/api/costRows":                # 費用の記録の全部（ダッシュボードで集計する）
                return self._send(200, {"rows": CO._rows(), "kinds": CO.KIND_JA})
            if path == "/api/costs":                   # 費用の集計（今月・この動画）
                d = q.get("dir", [""])[0]
                return self._send(200, CO.summary(d or None))
            if path == "/api/script":                  # 台本をスライドごとに（確認・修正の画面）
                p = q.get("path", [""])[0]
                if not self._ok_path(q, p):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, {**SE.load(p), "hash": file_hash(p)})   # 保存のとき、読んだあとに変わっていないか比べる
            if path == "/api/mergeCandidates":         # まとめて1本にできるトランスクリプト（同じ講座の中）
                d = q.get("dir", [""])[0]
                if not in_root(d) or not Path(d).is_dir():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, merge_candidates(d))
            if path == "/api/telop":                   # 字幕調整の画面：完成フォルダのテロップと動画
                d = q.get("dir", [""])[0]
                if not in_root(d) or not Path(d).is_dir():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, telop_info(d))
            if path == "/api/telopWave":               # 字幕調整のタイムライン：音の波形
                p = q.get("path", [""])[0]
                if not servable(p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, telop_wave(p))
            if path == "/api/transcriptInfo":          # トランスクリプトの長さ・保存済みの概要
                p = q.get("path", [""])[0]
                if not servable(p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, transcript_info(p))
            if path == "/api/text":
                p = q.get("path", [""])[0]
                if not servable(p):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, {"text": P.read_text_any(Path(p))})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def _upload(self, q, n):
        """ファイルを動画フォルダに保存する（体はそのままのバイト列）。トンネルは1回100MBまでなので、
        part / parts / uid で分けて送ってもらい、順につなげる。ツールの MP4（動画素材\）はピクセル比も直す。"""
        dest = Path(q.get("path", [""])[0])
        info = done_info(dest.parent)
        if info:
            self.rfile.read(n)
            return self._send(423, {"error": done_message(info)})
        part, parts = int(q.get("part", ["0"])[0]), int(q.get("parts", ["1"])[0])
        uid = re.sub(r"[^A-Za-z0-9]", "", q.get("uid", ["x"])[0])[:24] or "x"
        if dest.suffix.lower() not in UPLOAD_EXTS or not in_root(dest.parent) or ".." in dest.parts:
            self.rfile.read(n)
            return self._send(403, {"error": "保存できない場所・種類です"})
        # 納品の版（動画\納品\v番号\）は、まだ納品していない次の版にだけ送れる（古い画面の版の番号のまま、
        # 納品済みの版の動画を置き換えない）
        # ファイルの管理（原稿・台本などを動画フォルダに入れる）は管理者だけ。メンバーが送れるのは、作業でできるものの置き場だけ：
        # 動画素材\（html2video・SkitScope の書き出し）・納品番号\（納品）・○○_スライド\images\_upload_…（画像の差し替え）
        if self._role(q) != "admin" and not member_upload_ok(dest):
            self.rfile.read(n)
            return self._send(403, {"error": "ファイルを入れられるのは管理者だけです。原稿や台本は、管理者に動画フォルダへ入れてもらってください。"})
        # html2video・SkitScope で書き出した動画（動画素材のスライド_… ・対話_…）は、その工程の担当の人か管理者だけ取り込める
        # （画面は書き出す前に止めているが、古い画面・道具から直接送られたときの守り）
        if dest.parent.name == MATERIAL_DIR and dest.name.startswith(("スライド_", "対話_")):
            block = part_owner_block(dest.parent.parent, None, self._user(q), self._role(q) == "admin",
                                     part="h2v" if dest.name.startswith("スライド_") else "skit")
            if block:
                self.rfile.read(n)
                return self._send(409, {"error": block, "partOwner": True})
        vm = re.fullmatch(r"v(\d+)", dest.parent.name)
        if vm and dest.parent.parent.name == DELIVER_DIR:
            done_n = len(stage_info(dest.parent.parent.parent)["versions"])
            if int(vm.group(1)) != done_n + 1:
                self.rfile.read(n)
                return self._send(409, {"error": f"v{vm.group(1)} には送れません（納品済みは v{done_n} まで）。"
                                                 "画面を開いたあとに、ほかで納品されています。画面を閉じて、もう一度納品してください"})
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + f".{uid}.part")
        if part == 0 and tmp.exists():
            tmp.unlink()
        if part == 0:          # 途中でやめた送信の書きかけ（6時間より古いもの）を片付ける。送っている最中のものは消さない
            for old in dest.parent.glob(glob.escape(dest.name) + ".*.part"):
                try:
                    if time.time() - old.stat().st_mtime > 6 * 3600:
                        old.unlink()
                except OSError:
                    pass
        # offset（この部分より前に送った大きさ）が来たら、書きかけの大きさと突き合わせる。
        # 送り直し（返事だけ届かなかった）で同じ部分が2回届いても、二重に足して壊さない。順番がずれたら断る
        dup = False
        if part > 0 and q.get("offset"):
            off, cur = int(q["offset"][0]), (tmp.stat().st_size if tmp.exists() else -1)
            if cur == off + n:
                dup = True
            elif cur != off:
                self.rfile.read(n)
                return self._send(409, {"error": "送った順番が合いません。もう一度、最初から送ってください", "restart": True})
        if dup:
            self.rfile.read(n)
            left = 0
        else:
            with tmp.open("ab") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
        if left:
            tmp.unlink(missing_ok=True)
            return self._send(400, {"error": "途中で切れました"})
        if part + 1 < parts:
            return self._send(200, {"part": part, "received": tmp.stat().st_size})
        note = ""
        for k in range(8):           # 前のファイルを Premiere などが開いていると置き換えられない → 少し待って何度か試す
            try:
                tmp.replace(dest)
                break
            except PermissionError:
                time.sleep(0.5)
        else:                        # まだ開かれている：別の名前で保存して知らせる（前のファイルは残る）
            alt = dest.with_name(f"{dest.stem}_{time.strftime('%m%d_%H%M')}{dest.suffix}")
            tmp.replace(alt)
            note = (f"前の「{dest.name}」がほかのソフト（Premiere など）で開かれていて置き換えられなかったため、"
                    f"「{alt.name}」として保存しました。")
            dest = alt
        if dest.parent.name == MATERIAL_DIR and dest.name.startswith(("スライド_", "対話_")):
            auto_take_part(dest.parent.parent, "h2v" if dest.name.startswith("スライド_") else "skit", self._user(q))
        if dest.parent.name == MATERIAL_DIR and dest.name.startswith("スライド_") and dest.suffix.lower() == ".mp4":
            # html2video で切り替えを入れずに書き出したか（入れていなければ、仕上げで切り替えをかける）
            FN.save_baked_transition(dest, q.get("trans", ["baked"])[0])
        if dest.suffix.lower() == ".mp4" and dest.parent.name == MATERIAL_DIR:
            try:          # Premiere で拡大されないよう、ピクセル比の書き方を標準に直す（finish.premiere_safe と同じ理由）
                if FN.needs_sar_fix(dest):
                    FN.fix_sar(dest, dest)
            except Exception as e:
                print("ピクセル比の修正に失敗:", e)
        return self._send(200, {"path": str(dest), "size": dest.stat().st_size, "note": note})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not self._authed(urllib.parse.parse_qs(u.query)):
            return self._auth_fail()
        q = urllib.parse.parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0)
        if u.path == "/api/upload":
            return self._upload(urllib.parse.parse_qs(u.query), n)
        if u.path == "/api/vvRelay":                   # 子のPCの VOICEVOX で作った声（wav のバイト列）を受け取る
            job = JOBS.get(q.get("id", [""])[0])
            if n > 64 * 1024 * 1024:
                self.rfile.read(n)
                return self._send(413, {"error": "大きすぎます"})
            data = self.rfile.read(n)
            if not job or not job.relay or not self._owns(q, job, admin_ok=False):
                return self._send(404, {"error": "作業が見つかりません"})
            err = q.get("error", [""])[0]
            if not err and data[:4] != b"RIFF":
                err = "VOICEVOX から wav 以外が返ってきました"
            ok = job.relay.put(q.get("rid", [""])[0], None if err else data, err[:300] or None)
            return self._send(200 if ok else 409, {"ok": ok})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except ValueError:
            return self._send(400, {"error": "JSONが読めません"})
        path = u.path
        if path not in ("/api/ping", "/api/lock", "/api/open", "/api/review", "/api/bgmPlan", "/api/stage", "/api/members", "/api/skip"):
            for key in ("project", "dir", "path", "script", "input", "slidesJson", "timeline"):
                info = isinstance(body.get(key), str) and body[key] and done_info(body[key])
                if info:
                    return self._send(423, {"error": done_message(info)})
        try:
            if path == "/api/stage":                   # 段階：編集を始める・納品・承認・差し戻し・完成の取り消し
                d = Path(body.get("dir", ""))
                if not in_root(d) or not d.is_dir():
                    return self._send(400, {"error": "動画フォルダを選んでください"})
                try:
                    return self._send(200, {"status": stage_action(d, body, self._user(q), self._role(q))})
                except ValueError as e:
                    return self._send(409, {"error": str(e)})
            if path == "/api/visualPlan":              # 見せ方の判定（cachedOnly なら保存済みだけ。費用：テキストの AI 1回）
                p = body.get("script", "")
                if not self._ok_path(q, p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                if body.get("cachedOnly"):
                    return self._send(200, {"plan": SL.load_visual_plan(p)})
                try:
                    return self._send(200, {"plan": visual_plan(p, self._user(q))})
                except Exception as e:
                    return self._send(500, {"error": f"見せ方を判定できませんでした：{e}"})
            if path == "/api/transcriptSummary":       # AI で概要を作る（費用：テキストの AI 1回）
                p = body.get("path", "")
                if not in_root(p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, transcript_info(p) if body.get("cachedOnly") else transcript_summary(p, self._user(q)))
            if path == "/api/skip":                    # 対応不要にする／外す（管理者だけ）
                if self._role(q) != "admin":
                    return self._send(403, {"error": "対応不要は管理者だけが設定できます"})
                d = Path(body.get("dir", ""))
                if not in_root(d) or not d.is_dir() or d.resolve() == get_root().resolve():
                    return self._send(400, {"error": "フォルダを選んでください"})
                f = d / SKIP_FILE
                if body.get("on"):
                    write_text_atomic(f, json.dumps({"by": self._user(q), "at": time.strftime("%Y-%m-%d %H:%M"),
                                                     "reason": str(body.get("reason") or "").strip()[:200]}, ensure_ascii=False))
                else:
                    if not f.exists() and skip_info(d):
                        return self._send(409, {"error": f"上の講座フォルダ（{Path(skip_info(d)['dir']).name}）が対応不要になっています。そちらを外してください。"})
                    f.unlink(missing_ok=True)
                return self._send(200, {"skip": skip_info(d)})
            if path == "/api/part":                    # パートの担当・確定
                d = Path(body.get("dir", ""))
                if not in_root(d) or not d.is_dir():
                    return self._send(400, {"error": "動画フォルダを選んでください"})
                try:
                    return self._send(200, {"parts": part_action(d, body, self._user(q), self._role(q))})
                except ValueError as e:
                    return self._send(409, {"error": str(e)})
            if path == "/api/members":                 # メンバーの追加・役割・停止・アドレスの作り直し（管理者だけ）
                if self._role(q) != "admin":
                    return self._send(403, {"error": "管理者だけができます"})
                try:
                    return self._send(200, {"members": member_action(body), "tunnelUrl": TUNNEL["url"]})
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if path == "/api/lock":                    # 完成にする／取り消す（管理者だけ。段階の記録も一緒に変える）
                d = Path(body.get("dir", ""))
                if not in_root(d) or not d.is_dir() or d.resolve() == get_root().resolve():
                    return self._send(400, {"error": "動画フォルダを選んでください"})
                if self._role(q) != "admin":
                    return self._send(403, {"error": "完成にするのは、確認（承認）で管理者が行います"})
                if not body.get("on") and not (d / DONE_FILE).is_file():
                    return self._send(200, {"done": done_info(d)})
                try:
                    stage_action(d, {"action": "lock" if body.get("on") else "reopen"}, self._user(q), "admin")
                except ValueError as e:
                    return self._send(409, {"error": str(e)})
                return self._send(200, {"done": done_info(d)})
            if path == "/api/ping":
                LAST_PING[0] = time.time()
                return self._send(200, {"ok": True})
            if path == "/api/bye":                     # 窓を閉じた（navigator.sendBeacon）
                LAST_BYE[0] = time.time()
                return self._send(200, {"ok": True})
            if path == "/api/shutdown":                 # 新しいプログラムで起動し直すとき
                if SERVER_MODE:
                    return self._send(403, {"error": "サーバーは画面からは止められません"})
                if active_jobs():
                    return self._send(409, {"error": "作業中です"})
                threading.Thread(target=SERVER[0].shutdown, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/settings":
                # キー・接続先・場所（BGM のフォルダなど）は、サーバーの PC の管理者だけが変えられる。
                # メンバーと、トンネル越しの管理者は MEMBER_SETTINGS だけ（キーの送り先を外に向けられないように）
                if not self._local_admin(q):
                    body = {k: v for k, v in body.items() if k in MEMBER_SETTINGS}
                if SERVER_MODE and self._role(q) == "member":
                    save_member_prefs(self._user(q), body)
                    return self._send(200, with_member_prefs(state(), self._user(q)))
                save_settings(body)
                return self._send(200, state())
            if path == "/api/tastes":
                if not self._local_admin(q):
                    return self._send(403, {"error": "画像テイストは、サーバーの PC の管理者だけが変えられます"})
                tastes = {k: v for k, v in body.get("tastes", {}).items() if v.get("label") and v.get("style")}
                if not tastes:
                    return self._send(400, {"error": "テイストが空です"})
                images.save_tastes(tastes)
                return self._send(200, state())
            for key in ("input", "script", "slidesJson"):
                if key in body and not self._ok_path(q, body[key]):
                    return self._send(403, {"error": "このファイルは扱えません"})
            if path == "/api/run" and (self._bad_paths(q, body) or _BAD_NAME.search(str(body.get("name") or ""))):
                return self._send(403, {"error": "このファイル・フォルダは扱えません（作品フォルダの中だけ）"})
            if any(not in_root(x) for x in body.get("inputs") or []) or ("course" in body and not in_root(body["course"])):
                return self._send(403, {"error": "このファイルは扱えません"})
            runners = {"script": run_script, "slides": run_slides, "all": run_all,
                       "rebuild": run_rebuild, "tasteTest": run_taste_test, "slidesPictures": run_slides_pictures,
                       "telop": run_telop, "telopBurn": run_telop_burn, "finish": run_finish,
                       "telopPreview": lambda job, body: run_finish(job, {**body, "preview": True}), "addVideos": run_add_videos,
                       "reviseScript": run_revise_script,
                       "tts": run_tts, "ttsExport": run_tts_export, "slidesPartial": run_slides_partial,
                       "mergeScript": run_merge_script, "readCheck": run_read_check,
                       "regenImage": run_regen_image}
            sp = save_part_of(path, body) if self._role(q) != "admin" else None
            if sp and self._ok_path(q, str(sp[1])):      # 担当でない人の直接の保存は断る（画面でも止めているが、サーバーでも）
                block = part_owner_block(sp[1], None, self._user(q), False, part=sp[0])
                if block:
                    return self._send(409, {"error": block, "partOwner": True})
            if path in ("/api/scriptDropDialogue", "/api/scriptSave") and self._ok_path(q, body.get("path", "")):
                busy = busy_writer(Path(body["path"]).parent, SCRIPT_WRITERS)
                if busy:
                    return self._send(409, {"error": busy})
            if path == "/api/scriptDropDialogue":      # 完成台本から対話の場面を外す（前の版は「台本の履歴」へ）
                if not self._ok_path(q, body.get("path", "")):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, SE.drop_dialogue(body["path"]))
            if path == "/api/scriptSave":              # 手で直した台本を保存（前の版は「台本の履歴」へ）
                if not self._ok_path(q, body.get("path", "")):
                    return self._send(403, {"error": "forbidden"})
                # 開いたあとに、ほかの人（別の画面・AI の修正・対話を外す）が台本を変えていたら、上書きしない
                if body.get("baseHash") and body["baseHash"] != file_hash(body["path"]):
                    return self._send(409, {"stale": True, "error": "この台本は、開いたあとにほかで変わっています（ほかの人の保存など）。"
                                                                    "上書きすると、その直しが消えます。"})
                return self._send(200, SE.save(body["path"], body["slides"]))
            if path in ("/api/pickFolder", "/api/setRoot") and (self._role(q) != "admin" or self._remote()):
                return self._send(403, {"error": "見るフォルダは、サーバーの PC で管理者だけが変えられます。"})
            if path == "/api/pickFolder":              # Windows のフォルダ選択 → 一覧の起点にする
                chosen = pick_folder(body.get("start"))
                if not chosen:
                    return self._send(200, {"root": None})
                return self._send(200, {"root": set_root(chosen), "recentRoots": recent_roots()})
            if path == "/api/setRoot":                 # 最近使ったフォルダから選ぶ
                return self._send(200, {"root": set_root(body["root"]), "recentRoots": recent_roots()})
            if path == "/api/dictImpact":              # 共通の辞書に入れる前に：その言葉が出てくる動画の数と、当たってしまうほかの言葉
                return self._send(200, {"impact": dict_impact(body.get("words") or [])})
            if path == "/api/ttsDict" and body.get("scope") == "local":   # この動画だけの読み替え辞書
                d, name = body.get("dir", ""), body.get("name", "")
                if not self._ok_path(q, d) or not name or _BAD_NAME.search(name):
                    return self._send(403, {"error": "forbidden"})
                with DICT_LOCK:
                    new = merge_entries(TT.load_local_dict(d, name), body.get("base"), body.get("dict") or [], lambda x: str(x.get("from", "")).strip())
                    return self._send(200, {"dict": TT.save_local_dict(d, name, new)})
            if path == "/api/ttsDict":                 # 読み替え辞書を保存（全部の動画で共通）
                with DICT_LOCK:
                    new = merge_entries(TT.load_dict(), body.get("base"), body.get("dict") or [], lambda x: str(x.get("from", "")).strip())
                    return self._send(200, {"dict": TT.save_dict(new)})
            if path == "/api/ttsPauses":               # 間の辞書を保存（全部の動画で共通）
                with DICT_LOCK:
                    new = merge_entries(TT.load_pauses(), body.get("base"), body.get("pauses") or [],
                                        lambda x: (str(x.get("word", "")).strip(), "before" if x.get("where") == "before" else "after"))
                    return self._send(200, {"pauses": TT.save_pauses(new)})
            if path == "/api/slideTiming":             # スライドごとの間を保存（このあと「動画用に書き出す」で timeline に入る）
                if not self._ok_path(q, body.get("dir", "")) or _BAD_NAME.search(body.get("name", "")) or not body.get("name"):
                    return self._send(403, {"error": "forbidden"})
                return self._send(200, {"ok": True, "gaps": TT.save_gaps(body["dir"], body["name"], body.get("gaps"))})
            if path == "/api/ttsReading":              # スライド1枚の読み上げ用の文章（空なら取り消し）
                if not self._ok_path(q, body.get("dir", "")):
                    return self._send(403, {"error": "forbidden"})
                if body.get("toScript"):               # 台本にも同じ直しを入れる（スライド・テロップの文字も変わる）
                    if not self._ok_path(q, body.get("script", "")):
                        return self._send(403, {"error": "forbidden"})
                    busy = busy_writer(Path(body["script"]).parent, SCRIPT_WRITERS)
                    if busy:
                        return self._send(409, {"error": busy})
                    return self._send(200, {"ok": True, **TT.reading_to_script(body["script"], body["dir"], body["name"],
                                                                                 body["n"], body["base"], body.get("reading") or "",
                                                                                 start=body.get("start"))})
                TT.save_reading(body["dir"], body["name"], body["n"], body["base"], body.get("reading"))
                return self._send(200, {"ok": True})
            if path == "/api/slideImage":              # 画像の差し替え：自分の画像を入れる・AI の画像に戻す・アイコンにする
                p = body.get("slidesJson", "")
                src = body.get("src")
                if not self._ok_path(q, p) or not Path(p).is_file() or (src and not self._ok_path(q, src)):
                    return self._send(403, {"error": "forbidden"})
                # スライドのフォルダは 動画\○○_スライド\ か 動画\講座\○○_スライド\（一段下）。担当と記録は「動画」のフォルダで見る
                vdir = slides_video_dir(p, body.get("project"))
                block = part_owner_block(vdir, None, self._user(q), self._role(q) == "admin", part="slides")
                if block:
                    return self._send(409, {"error": block, "partOwner": True})
                busy = busy_writer(Path(p).parent.parent, SLIDES_WRITERS) or busy_writer(Path(p).parent.parent.parent, SLIDES_WRITERS)
                if busy:                               # 作業が slides.json を書き直している間に書くと、どちらかの直しが消える
                    return self._send(409, {"error": busy.replace("保存できません", "画像を差し替えられません")})
                try:
                    slot = SL.set_slide_image(p, body.get("n"), body.get("action"), src)
                except SL.SlideError as e:
                    return self._send(400, {"error": str(e)})
                auto_take_part(vdir, "slides", self._user(q))
                return self._send(200, {"slot": slot})
            if path == "/api/preparedImage":           # スライドを作る前に、スライドごとに自分の画像を決める（src が無ければ取り消す）
                script, src = body.get("script", ""), body.get("src")
                if not self._ok_path(q, script) or not Path(script).is_file() or (src and (
                        not self._ok_path(q, src) or Path(src).resolve().parent != SL.prepared_dir(script).resolve())):
                    return self._send(403, {"error": "forbidden"})
                try:
                    f = SL.set_prepared_image(script, int(body.get("n")), src)
                except (SL.SlideError, TypeError, ValueError) as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, "path": str(f) if f else None,
                                        "mtime": f.stat().st_mtime if f else None})
            if path == "/api/slidePreview":            # 画像の差し替え：今の内容のスライドの下書き（drop なら消す）
                p = body.get("slidesJson", "")
                if not self._ok_path(q, p) or not Path(p).is_file():
                    return self._send(403, {"error": "forbidden"})
                if body.get("drop"):
                    (Path(p).parent / SL.PREVIEW_HTML).unlink(missing_ok=True)
                    return self._send(200, {"ok": True})
                try:
                    html, order = SL.preview_html(p)
                except SL.SlideError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"html": str(html), "order": order})
            if path == "/api/ttsSettings":             # 音声の設定を保存（mmxp を渡すとそこから読み込む）
                if body.get("mmxp"):
                    if not self._ok_path(q, body["mmxp"]):
                        return self._send(403, {"error": "forbidden"})
                    return self._send(200, TT.save_settings(TT.settings_from_mmxp(body["mmxp"])))
                new = dict(body.get("settings") or {})
                if not self._local_admin(q):
                    new.pop("vvUrl", None)        # VOICEVOX の接続先は、サーバーの PC の管理者だけ（サーバーに任意の宛先へ通信させない）
                return self._send(200, TT.save_settings(new))
            if path == "/api/telopSave":               # 字幕調整：直したテロップを保存
                if not body.get("srt") or self._bad_paths(q, body):
                    return self._send(403, {"error": "このファイルは扱えません"})
                info = done_info(Path(body["srt"]).parent.parent)   # 完成した動画（完成\の上が動画フォルダ）は変えない
                if info:
                    return self._send(423, {"error": done_message(info)})
                busy = busy_writer(Path(body.get("srt", "")).parent.parent, FINISH_SRT_WRITERS)
                if busy:
                    return self._send(409, {"error": busy})
                return self._send(200, telop_save(body))
            if path == "/api/telopStyle":              # 字幕調整：テロップの見た目（全部の動画で共通／この動画だけ）
                scope = body.get("scope") or "global"
                if scope in ("video", "dropVideo"):
                    if not self._ok_path(q, body.get("dir", "")):
                        return self._send(403, {"error": "forbidden"})
                    fd = Path(body["dir"]) / FINISH_DIR
                    style = FN.save_video_style(fd, None if scope == "dropVideo" else (body.get("style") or {}))
                    return self._send(200, {"style": style, "videoStyle": scope == "video", "globalStyle": FN.global_style(fd)})
                # 全部の動画で共通：字幕の帯がある動画から保存したら、帯の画面の共通の見た目にする
                band = False
                if body.get("dir") and self._ok_path(q, body["dir"]):
                    band = bool(FN.screen_of(Path(body["dir"]) / FINISH_DIR))
                return self._send(200, {"style": FN.save_telop_style(body.get("style") or {}, band=band), "videoStyle": False})
            if path == "/api/telopNames":              # 字幕調整：帯の字幕に話す人の名前を出すか（この動画だけ）
                if not self._ok_path(q, body.get("dir", "")):
                    return self._send(403, {"error": "forbidden"})
                fd = Path(body["dir"]) / FINISH_DIR
                if not FN.set_screen_names(fd, bool(body.get("names"))):
                    return self._send(400, {"error": "字幕の帯の無い動画です"})
                return self._send(200, {"screen": FN.screen_of(fd)})
            if path == "/api/bgmPlan":
                return self._send(200, bgm_plan(body))
            if path == "/api/run":
                fn = runners.get(body.get("kind"))
                if not fn:
                    return self._send(400, {"error": "不明な作業"})
                if self._role(q) != "admin" and PART_OF_JOB.get(body["kind"]) and not body.get("project"):
                    # 担当を確かめられない依頼は断る（スタジオの画面はいつも開いている動画を付けて送る）
                    return self._send(400, {"error": "どの動画の作業か分かりません。画面を読み直してから、もう一度押してください。"})
                block = part_owner_block(body.get("project"), body["kind"], self._user(q), self._role(q) == "admin")
                if block:
                    return self._send(409, {"error": block, "partOwner": True})
                try:
                    job = start_job(body["kind"], lambda j: fn(j, body), body.get("project"), self._user(q))
                except ValueError as e:
                    return self._send(409, {"error": str(e)})
                auto_take_part(body.get("project"), PART_OF_JOB.get(body["kind"]), self._user(q))
                return self._send(200, {"id": job.id})
            if path == "/api/mkdir":                   # 新しい動画フォルダを作る（ファイルの管理は管理者だけ）
                if self._role(q) != "admin":
                    return self._send(403, {"error": "フォルダを作れるのは管理者だけです"})
                parent, name = Path(body.get("dir", "")), re.sub(r'[\\/:*?"<>|]', "_", str(body.get("name", ""))).strip()
                if not name or not in_root(parent) or not parent.is_dir():
                    return self._send(400, {"error": "フォルダを作れません"})
                (parent / name).mkdir(exist_ok=True)
                return self._send(200, {"path": str(parent / name)})
            if path == "/api/review":
                job = JOBS.get(body.get("id"))
                if not job or job.status != "review" or job.review is None or not self._owns(q, job):
                    return self._send(400, {"error": "確認中の作業がありません"})
                if body.get("action") != "done" and job.review_done.is_set():
                    # 「この内容で続ける」を押したあと（続きを始める途中）は、作り直し・切り替えを受け付けない
                    # （待たれない作り直しが残る・review が消えたあとで 500 になる、を防ぐ）
                    return self._send(409, {"error": "もう続きに進んでいます。作り直しは、できたスライドの「作り直す」から頼んでください"})
                review_action(job, body.get("action"), int(body.get("n") or 0), body.get("scene"))
                return self._send(200, job.to_json(len(job.logs)))
            if path == "/api/open":
                if self._remote():
                    return self._send(400, {"error": "離れた場所からは、サーバーの PC でフォルダを開けません（ファイルはダウンロードしてください）。"})
                p = body.get("path")
                if not p or not self._ok_path(q, p):
                    return self._send(403, {"error": "forbidden"})
                os.startfile(p if Path(p).is_dir() else str(Path(p).parent))
                return self._send(200, {"ok": True})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


def watchdog(server):
    """窓を閉じた合図のあと90秒、どの窓からも応答が無く、実行中の作業がなければ終了する。
    合図が届かなかったとき（強制終了など）のために、応答が30分途絶えても終了する。"""
    while True:
        time.sleep(10)
        busy = bool(active_jobs())
        now = time.time()
        closed = LAST_BYE[0] and LAST_BYE[0] >= LAST_PING[0] and now - LAST_BYE[0] > BYE_GRACE
        silent = LAST_PING[0] and now - LAST_PING[0] > HEARTBEAT_TIMEOUT
        if (closed or silent) and not busy:
            server.shutdown()
            return


def open_window(url):
    try:
        import check_layout
        for exe in check_layout.EDGE_CANDIDATES:
            if os.path.exists(exe):
                subprocess.Popen([exe, f"--app={url}", "--window-size=1500,960"])
                return
    except Exception:
        pass
    webbrowser.open(url)


class StudioServer(ThreadingHTTPServer):
    # Windows では再利用を許すと同じポートに2つ目のサーバーが重なって起動してしまう
    # （古いスタジオと新しいスタジオに要求が振り分けられ「トークンが違います」になる）
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


SESSION = BASE / ".studio_session.json"     # 起動中のスタジオ（2回目の起動ではそれを開く）


def code_version():
    """プログラム（*.py）の更新日時。起動中のスタジオが古いプログラムのままか見分けるため。"""
    return max(int(f.stat().st_mtime) for f in BASE.glob("*.py"))


def _post(ses, path, timeout=2):
    req = urllib.request.Request(f"http://127.0.0.1:{ses['port']}{path}", data=b"{}", method="POST",
                                 headers={"X-Token": ses["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8") or "{}")


def running_session():
    """すでに動いているスタジオがあれば、その記録（port/token/pid/version）。"""
    try:
        ses = json.loads(SESSION.read_text(encoding="utf-8"))
        status, _ = _post(ses, "/api/ping")
        if status == 200:
            return ses
    except Exception:
        pass
    return None


def stop_old(ses):
    """古いプログラムのまま動いているスタジオを止める。作業中なら止めない（False を返す）。"""
    try:
        _post(ses, "/api/shutdown")
    except urllib.error.HTTPError as e:
        if e.code == 409:                      # 作業中（生成・書き出し中）
            return False
        try:                                   # 止める口が無い古いスタジオ：記録したプロセスを終わらせる
            os.kill(int(ses["pid"]), 15)
        except Exception:
            return False
    except Exception:
        pass
    for _ in range(50):                        # ポートが空くのを待つ
        try:
            _post(ses, "/api/ping", timeout=0.5)
        except Exception:
            return True
        time.sleep(0.2)
    return False


def lower_priority():
    """サーバーの PC の持ち主の作業を優先するため、スタジオ（と、そこから動かす Edge・ffmpeg）の優先度を下げる。"""
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    except Exception:
        pass


def find_cloudflared():
    for c in (shutil.which("cloudflared"), r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
              r"C:\Program Files\cloudflared\cloudflared.exe",
              str(Path.home() / "AppData/Local/Microsoft/WinGet/Links/cloudflared.exe")):
        if c and Path(c).exists():
            return c
    return None


def _end_with_me(proc):
    """Windows：スタジオが終わったら（黒い窓を×で閉じても）、この子のプログラムも一緒に終わるようにする。
    閉じても cloudflared だけが残ると、前のアドレスのまま今のサーバーにつながり続ける（配り直す前のアドレスが使えてしまう）。
    ジョブ（KILL_ON_JOB_CLOSE）にまとめ、ジョブの持ち手をこのプログラムが終わるまで持っておく"""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        job = TUNNEL.get("job") or k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error())
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000            # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # 9 = ExtendedLimitInformation
            raise OSError(ctypes.get_last_error())
        if not k32.AssignProcessToJobObject(job, int(proc._handle)):
            raise OSError(ctypes.get_last_error())
        TUNNEL["job"] = job
    except Exception as e:
        print(f"（cloudflared をスタジオとまとめられませんでした。止めるときはタスク マネージャーで止めてください：{e}）")


def start_quick_tunnel(port):
    """クイックトンネル（ドメイン不要・お試し用）を立ち上げ、共有用アドレス（https://…trycloudflare.com）を拾う。"""
    exe = find_cloudflared()
    if not exe:
        print("cloudflared が見つかりません（トンネル無しで起動します）。")
        return
    proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    TUNNEL["proc"] = proc
    _end_with_me(proc)

    def read():
        had_url, last_err = False, ""
        for line in proc.stdout:
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if m and not TUNNEL["url"]:
                TUNNEL["url"] = m.group(0)
                had_url = True
                TUNNEL["restarts"] = 0          # つながった：起動し直しの回数を数え直す（長く使った後に何回か落ちても、あきらめない）
                print(f"トンネルのアドレス：{TUNNEL['url']}（メンバーのアドレスは管理者の画面の「メンバー」で）")
            elif re.search(r"\b(ERR|failed)\b", line):
                last_err = line.strip()[-160:]
        # cloudflared が終わった：古いアドレスを出し続けない（メンバーの画面には「トンネルが動いていない」と出る）。
        # 起動し直すとアドレスが変わるので、メンバーには新しいアドレスを渡し直してもらう
        if TUNNEL["proc"] is proc and not TUNNEL.get("stopping"):
            TUNNEL["url"] = None
            code = proc.wait()
            # 429：Cloudflare が「短い間にクイックトンネルを作りすぎ」と断っている。すぐ作り直すと、また断られるので間を空ける
            busy = "429" in last_err
            wait = 90 if busy else 20
            if not had_url:
                why = ("Cloudflare が、短い間にトンネルを作りすぎたとして断っています（429）" if busy
                       else f"理由：{last_err}" if last_err else f"終了コード {code}")
                print(f"⚠ トンネルを作れませんでした（{why}）。{wait}秒後にもう一度試します。")
            else:
                print(f"⚠ トンネル（cloudflared）が止まりました（終了コード {code}{'・' + last_err if last_err else ''}）。"
                      f"{wait}秒後に起動し直します。アドレスが変わるので、メンバーには「メンバー」の画面から新しいアドレスを渡し直してください。")
            restarts = TUNNEL.get("restarts", 0)
            if restarts < (10 if busy else 5):
                TUNNEL["restarts"] = restarts + 1
                time.sleep(wait)
                start_quick_tunnel(port)
            else:
                print("⚠ トンネルを何度起動し直しても止まるので、あきらめました。しばらく待ってから、サーバーを起動し直してください。")
    threading.Thread(target=read, daemon=True).start()


def main():
    if SERVER_MODE:
        return main_server()
    if "--no-open" not in sys.argv and not os.environ.get("STUDIO_PORT"):
        ses = running_session()
        if ses:
            url = f"http://127.0.0.1:{ses['port']}/?t={ses['token']}"
            if ses.get("version") == code_version():
                print(f"紙芝居スタジオ（モディファイア版）はもう起動しています：{url}")
                open_window(url)
                return
            print("プログラムが更新されているので、起動中のスタジオを止めて起動し直します …")
            if not stop_old(ses):
                print("作業中のため、起動中のスタジオをそのまま開きます（作業が終わってから開き直してください）")
                open_window(url)
                return
    port = PORT
    for p in range(PORT, PORT + 20):
        try:
            server = StudioServer(("127.0.0.1", p), Handler)
            port = p
            break
        except OSError:
            continue
    else:
        sys.exit("使えるポートがありません")
    url = f"http://127.0.0.1:{port}/?t={TOKEN}"
    print(f"紙芝居スタジオ（モディファイア版）：{url}")
    SERVER[0] = server
    threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    if "--no-open" not in sys.argv:
        open_window(url)
    own_session = "--no-open" not in sys.argv
    if own_session:
        RL.start("local")
        SESSION.write_text(json.dumps({"port": port, "token": TOKEN, "pid": os.getpid(),
                                       "version": code_version()}), encoding="utf-8")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if own_session and json.loads(SESSION.read_text(encoding="utf-8")).get("pid") == os.getpid():
                SESSION.unlink()
        except Exception:
            pass


def main_server():
    """みんなで使うサーバーとして起動する（窓を開かず、閉じても止まらない。トンネルも立ち上げる）。"""
    lower_priority()
    try:
        server = StudioServer(("127.0.0.1", PORT), Handler)    # この PC の中だけで待ち受ける（外からはトンネル経由）
    except OSError:
        sys.exit(f"ポート {PORT} が使われています。普段のスタジオを閉じてから起動してください。")
    SERVER[0] = server
    print(f"動きの記録：{RL.start('server')}（あとから詰まった所を確かめるとき用。合言葉は伏せてあります）")
    if running_session():
        # 段階・担当の記録・作業・settings.json のロックはプログラムごとなので、2つ同時に動かすと守り合えない
        print("⚠ この PC で、いつものスタジオ（start_studio.bat）も動いています。同じ動画を両方から触ると、"
              "担当・作業・設定の記録が上書きし合います。いつものスタジオは閉じてください。")
    print(f"紙芝居スタジオ（サーバーモード）：http://127.0.0.1:{PORT}/?t={TOKEN}  ← この PC の管理者用")
    if "--no-tunnel" not in sys.argv:
        start_quick_tunnel(PORT)
    if "--no-open" not in sys.argv:          # 管理者の画面（共有用アドレスのコピーはここから）。閉じてもサーバーは止まらない
        open_window(f"http://127.0.0.1:{PORT}/?t={TOKEN}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        TUNNEL["stopping"] = True                 # 止めるときは、トンネルを起動し直さない
        if TUNNEL["proc"]:
            TUNNEL["proc"].terminate()


if __name__ == "__main__":
    main()
