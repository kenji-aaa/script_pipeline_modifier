#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
API接続層（スライド生成機能 仕様書 第3章）
────────────────────────────────────────────
テキスト生成は OpenAI 形式（Chat Completions）に一本化し、
接続先は base_url / api_key / model の3項目だけで切り替える。

  Gemini … GeminiのOpenAI互換の入口
  OpenAI … OpenAI本家
  カスタム … 任意の base_url（将来の Cloudflare Worker のプロキシなど）

APIキーはキーを1行書いたテキストファイルから読む（ファイルの場所は settings.json に記憶）。
環境変数は読まない（どのキーが使われているか作業者が分からなくなるため）。
標準ライブラリのみ。
"""

import json
import os
import threading

import costs
import re
import time
import urllib.request
import urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent
SETTINGS = BASE / "settings.json"
ENV_FILE = BASE / ".env.local"      # この PC だけのキー（git に入れない）。書き方は .env.local.example


def load_env_local(path=ENV_FILE):
    """.env.local の「名前=値」を環境変数に入れる（すでに環境変数があればそちらを優先）。"""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k and v:
            os.environ.setdefault(k, v)


load_env_local()

# 接続先のプリセット。GUIの「API」欄の選択肢。
PRESETS = {
    "gemini": {
        "label": "Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "default_model": "gemini-flash-latest",
        "models": [
            "gemini-flash-latest",
            "gemini-flash-lite-latest",
            "gemini-3.1-pro-preview（課金）",
            "gemini-pro-latest（課金）",
        ],
        "default_key": "api_key.txt",
        "env": "GEMINI_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-6-luna",
        "models": ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"],   # 2026-12：gpt-5-mini は 12/11 に終わる
        "default_key": "openai_key.txt",
        "env": "OPENAI_API_KEY",
    },
    "custom": {
        "label": "カスタム",
        "base_url": "",
        "default_model": "",
        "models": [],
        "default_key": "custom_key.txt",
        "env": "CUSTOM_API_KEY",
    },
}

# 画像生成のモデル候補（接続先ごと）。画像用の接続は、テキスト用とは別に選べる（仕様書 3.2）
IMAGE_MODELS = {
    "gemini": ["gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-3.1-flash-lite-image",
               "gemini-3-pro-image"],
    # 2.6 Flare：速い・ふだんの画像向け（既定）／Sunburst：細かい絵・修正向け（2026-12 の公式の案内）
    "openai": ["gpt-image-2.6-flare", "gpt-image-2.6-sunburst", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst"],
    "custom": [],
}
# 提供が終わった画像のモデル → 代わりのモデル。設定に残っていても、こちらで作る（12/9）。
# gpt-image-1-mini・1.5 は 2026-12-01、gpt-image-1 は 2026-10-23 に終わった。gpt-image-2 は 2027-02-10 に終わる
RETIRED_IMAGE_MODELS = {"gpt-image-1-mini": "gpt-image-2.6-flare", "gpt-image-1": "gpt-image-2.6-flare",
                        "gpt-image-1.5": "gpt-image-2.6-flare", "gpt-image-2": "gpt-image-2.6-flare",
                        "dall-e-3": "gpt-image-2.6-flare", "dall-e-2": "gpt-image-2.6-flare"}
# 提供が終わる文章のモデル → 代わりのモデル（OpenAI の案内どおり。gpt-5-mini・gpt-5-nano は 2026-12-11 に終わる）
RETIRED_TEXT_MODELS = {"gpt-5-mini": "gpt-6.1-terra", "gpt-5-nano": "gpt-6-luna"}
IMAGE_QUALITY = "medium"     # OpenAI の画質（low / medium / high）
IMAGE_SIZES = {"wide": "1536x1024", "square": "1024x1024", "tall": "1024x1536"}   # OpenAI の大きさ

# 推論系モデル（gpt-5 / Gemini の思考）は「考える分」も上限に含むので多めに取る
MAX_COMPLETION_TOKENS = 32768
TIMEOUT_SEC = 600

# 再試行（仕様書 3.3）
MAX_RATE_LIMIT_RETRIES = 6   # 429：サーバー指定の待ち時間に従う。無料枠は1分あたりの制限にかかりやすい
MAX_TRANSIENT_RETRIES = 2    # 500番台・タイムアウト


class LLMError(Exception):
    """作業者に見せる日本語メッセージを持つエラー。"""


# ---- 設定 -------------------------------------------------------------------

# settings.json は、メンバーの合言葉・見るフォルダ・接続先などをまとめて持つ。何か所からも書くので、
# 書くときは必ず update_settings(関数) を使う（ロックの中で 読む→直す→書く。別名に書いてから置き換える）。
# 読み損ねた（書いている途中・壊れている）ときに {} として上書きすると全部消えるので、書く側は読めなければ止める。
_SETTINGS_LOCK = threading.RLock()


def _read_settings(strict):
    for i in range(5):
        if not SETTINGS.exists():
            return {}
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            if i < 4:
                time.sleep(0.05)          # ほかのプログラムが置き換えている途中かもしれない
    if strict:
        raise LLMError("settings.json を読めませんでした（壊れているかもしれません）。消さないよう、保存をやめました。")
    return {}


def load_settings():
    return _read_settings(False)


def _write_settings(data):
    tmp = SETTINGS.with_name(SETTINGS.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for i in range(20):
        try:
            os.replace(tmp, SETTINGS)
            return
        except PermissionError:           # Windows：ほかのプログラムが読んでいる間は置き換えられない
            time.sleep(0.05)
    os.replace(tmp, SETTINGS)


def update_settings(fn):
    """settings.json を安全に直す。fn(data) が data を直す（戻り値はそのまま返す）。"""
    with _SETTINGS_LOCK:
        data = _read_settings(True)
        out = fn(data)
        _write_settings(data)
        return out


def save_settings(data):
    """丸ごと置き換える（古い呼び方。新しく書くところは update_settings を使う）。"""
    with _SETTINGS_LOCK:
        _write_settings(data)


# ---- 中継役（API 管理ツール・Cloudflare Worker） ----
# settings.json の "gateway": {"url": "https://…workers.dev", "token_file": "gateway_token.txt"} があれば、
# OpenAI と Gemini は本物のキーではなく中継役に、スタジオ用のトークンで送る（キーは中継役だけが持つ）。

def gateway():
    """中継役の設定。使っていなければ None。戻り値：{"url", "token_file"}"""
    g = load_settings().get("gateway") or {}
    url = str(g.get("url") or "").strip().rstrip("/")
    if not url or g.get("enabled") is False:
        return None
    tf = str(g.get("token_file") or "").strip()
    return {"url": url, "token_file": Path(tf) if tf else BASE / "gateway_token.txt"}


GATEWAY_PATHS = {"openai": "/openai/v1", "gemini": "/gemini/v1beta/openai"}


def gemini_native_base():
    """Gemini 本来の入口（generateContent・Veo）。中継役を使うときはそちらを通す。"""
    g = gateway()
    return f"{g['url']}/gemini/v1beta" if g else "https://generativelanguage.googleapis.com/v1beta"


def _conn_settings(name):
    """settings.json の connections.<name>。旧形式（api_key_file 等）も読む。"""
    data = load_settings()
    conn = dict(data.get("connections", {}).get(name, {}))
    legacy = {"gemini": "api_key_file", "openai": "openai_key_file"}.get(name)
    if legacy and not conn.get("key_file") and data.get(legacy):
        conn["key_file"] = data[legacy]
    return conn


def update_connection(name, **values):
    update_settings(lambda data: data.setdefault("connections", {}).setdefault(name, {}).update(values))


# 既定の接続先：テキストは OpenAI gpt-6-luna（スライド1本 約$0.003。Gemini の無料枠は1日2本程度で量産に向かない）、
# 画像は OpenAI gpt-image-2.6-flare（1枚約$0.035。前の gpt-image-1-mini は 2026-12-01 に提供が終わった）
DEFAULT_CONNECTION = {"text": "openai", "image": "openai"}


def current_connection_name(role="text"):
    st = load_settings()
    name = st.get(f"{role}_connection") or (st.get("provider") if role == "text" else None) \
        or DEFAULT_CONNECTION[role]
    return name if name in PRESETS else DEFAULT_CONNECTION[role]


def set_current_connection(name, role="text"):
    update_settings(lambda data: data.__setitem__(f"{role}_connection", name))


def key_env(name):
    """キーを入れる環境変数の名前（.env.local に書く名前）。中継役を使うときはそのトークン。"""
    g = gateway()
    return "GATEWAY_TOKEN" if g and name in GATEWAY_PATHS else PRESETS[name]["env"]


def key_source(name):
    """キーの在りか（画面の表示用）：".env.local" / "ファイル" / None"""
    if os.environ.get(key_env(name), "").strip():
        return ".env.local"
    g = gateway()
    f = g["token_file"] if g and name in GATEWAY_PATHS else get_key_file(name)
    return "ファイル" if f.exists() else None


def get_key_file(name):
    p = str(_conn_settings(name).get("key_file", "")).strip()
    return Path(p) if p else BASE / PRESETS[name]["default_key"]


def get_base_url(name):
    g = gateway()
    if g and name in GATEWAY_PATHS:
        return g["url"] + GATEWAY_PATHS[name]
    url = str(_conn_settings(name).get("base_url", "")).strip() or PRESETS[name]["base_url"]
    return url.rstrip("/")


def get_model(name, role="text"):
    if role == "image":
        m = str(_conn_settings(name).get("image_model", "")).strip()
        m = RETIRED_IMAGE_MODELS.get(m, m)          # 提供が終わったモデルは、代わりのモデルにする
        return m or (IMAGE_MODELS[name][0] if IMAGE_MODELS[name] else "")
    m = str(_conn_settings(name).get("model", "")).strip()
    return RETIRED_TEXT_MODELS.get(m, m) or PRESETS[name]["default_model"]


def _read_text_any(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def get_api_key(name):
    g = gateway()
    if name == "openai":
        # テロップの文字起こし（transcribe_srt・OpenAI の公式ライブラリ）も同じ送り先にする
        if g:
            os.environ["OPENAI_BASE_URL"] = g["url"] + GATEWAY_PATHS["openai"]
        else:
            os.environ.pop("OPENAI_BASE_URL", None)
    env = key_env(name)
    if os.environ.get(env, "").strip():          # .env.local（または環境変数）を優先する
        return os.environ[env].strip()
    f = g["token_file"] if g and name in GATEWAY_PATHS else get_key_file(name)
    label = PRESETS[name]["label"] + ("（中継役のトークン）" if g and name in GATEWAY_PATHS else "")
    if not f.exists():
        raise LLMError(
            f"{label} のAPIキーが見つかりません（.env.local の {env} にも、ファイル {f} にもありません）。\n"
            f"スタジオのフォルダの .env.local に「{env}=キー」と1行書いてください（書き方は .env.local.example）。"
        )
    for line in _read_text_any(f).splitlines():
        if line.strip():
            return line.strip()
    raise LLMError(f"{label} のAPIキーのファイルが空です: {f}")


class Connection:
    """接続先1つ分（base_url / api_key / model）。"""

    def __init__(self, name, model=None, role="text"):
        if name not in PRESETS:
            raise LLMError(f"接続先が不明です: {name}")
        self.name = name
        self.role = role
        self.label = PRESETS[name]["label"]
        self.base_url = get_base_url(name)
        if not self.base_url:
            raise LLMError("カスタム接続の base_url が設定されていません。")
        self.model = (model or get_model(name, role)).split("（")[0].strip()  # 「（課金）」注記を除去
        if not self.model:
            raise LLMError("モデルが指定されていません。")
        self.api_key = get_api_key(name)

    @property
    def key_tail(self):
        return self.api_key[-4:]

    def describe(self):
        return f"{self.label} / {self.model} / キー末尾 {self.key_tail}"


# ---- 呼び出し ---------------------------------------------------------------

def _parse_retry_delay(msg, headers):
    """429応答から推奨待機秒数を取り出す。無ければ None。"""
    m = re.search(r"retry in ([\d.]+)s", msg)
    if m:
        return float(m.group(1))
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', msg)
    if m:
        return float(m.group(1))
    ra = headers.get("Retry-After", "") if headers is not None else ""
    if ra and ra.strip().isdigit():
        return float(ra)
    return None


class _BadRequest(Exception):
    def __init__(self, msg):
        super().__init__(msg)
        self.msg = msg


def _error_message(code, msg):
    """HTTPエラーを作業者向けの日本語にする。"""
    low = msg.lower()
    if "insufficient_quota" in low or "billing" in low:
        return "APIの残高がありません。課金（クレジット）の設定を確認してください。"
    if code in (401, 403):
        return ("APIキーが正しくないか、このモデルを使う権限がありません。"
                "キーのファイルと選んだ接続先・モデルを確認してください。")
    if code == 404:
        return "モデルまたは接続先が見つかりません。モデル名と接続先を確認してください。"
    if code == 429:
        return "APIの利用回数の上限に達しました。しばらく待って再実行してください。"
    return f"APIエラー {code}"


def _post(conn, path, body, log):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{conn.base_url}/{path}", data=data,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {conn.api_key}"},
    )
    rate_tries = transient_tries = 0
    while True:
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")
            if e.code == 400:
                raise _BadRequest(msg)
            # 残高切れも429で返ることがあるが、待っても直らないので即エラー
            if "insufficient_quota" in msg:
                raise LLMError(_error_message(e.code, msg))
            if e.code == 429 and rate_tries < MAX_RATE_LIMIT_RETRIES:
                rate_tries += 1
                wait = _parse_retry_delay(msg, e.headers)
                wait = (wait + 2) if wait else 15 * rate_tries
                log(f"    [429] 利用回数の上限。{wait:.0f}秒待って再試行 {rate_tries}/{MAX_RATE_LIMIT_RETRIES}")
                time.sleep(wait)
                continue
            if e.code >= 500 and transient_tries < MAX_TRANSIENT_RETRIES:
                transient_tries += 1
                log(f"    [{e.code}] 一時的なエラー。15秒待って再試行 {transient_tries}/{MAX_TRANSIENT_RETRIES}")
                time.sleep(15)
                continue
            raise LLMError(f"{_error_message(e.code, msg)}\n（詳細: {msg[:400]}）")
        except (urllib.error.URLError, TimeoutError) as e:
            if transient_tries < MAX_TRANSIENT_RETRIES:
                transient_tries += 1
                log(f"    接続エラー。15秒待って再試行 {transient_tries}/{MAX_TRANSIENT_RETRIES}")
                time.sleep(15)
                continue
            raise LLMError(f"接続できませんでした。ネットワークを確認してください。（{e}）")


def chat(conn, system, user, temperature=None, json_schema=None, log=print):
    """Chat Completions を1回呼んで本文テキストを返す。

    json_schema を渡すと構造化出力（response_format: json_schema）を指定する。
    接続先が対応していなければ json_object に落とす（検証はプログラム側で行う）。
    """
    body = {
        "model": conn.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
    }
    if temperature is not None:
        body["temperature"] = temperature
    if json_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "output", "strict": True, "schema": json_schema},
        }

    payload = None
    for _ in range(3):
        try:
            payload = _post(conn, "chat/completions", body, log)
            break
        except _BadRequest as e:
            low = e.msg.lower()
            # 推論系モデル(gpt-5等)は temperature を指定できない → 外して再送
            if "temperature" in low and "temperature" in body:
                body.pop("temperature")
                continue
            # 構造化出力に未対応の接続先 → json_object に落とす
            if ("response_format" in low or "json_schema" in low) and \
                    body.get("response_format", {}).get("type") == "json_schema":
                log("    構造化出力（json_schema）に未対応のため、json_object で再送します。")
                body["response_format"] = {"type": "json_object"}
                # json_object は、指示文のどこかに "json" の語が要る（OpenAI の決まり）
                if not any("json" in str(m.get("content", "")).lower() for m in body["messages"]):
                    body["messages"][0]["content"] += "\n\n出力は JSON で返す。"
                continue
            # Gemini はキーの誤りを 400 で返す
            if "api key" in low or "api_key" in low:
                raise LLMError(_error_message(401, e.msg))
            raise LLMError(f"APIへの指示に誤りがあります（400）。\n（詳細: {e.msg[:600]}）")
    if payload is None:
        raise LLMError("APIへの指示に誤りがあります（400）。")

    choices = payload.get("choices") or []
    if not choices:
        raise LLMError(f"応答が空でした: {json.dumps(payload, ensure_ascii=False)[:600]}")
    choice = choices[0]
    text = (choice.get("message", {}).get("content") or "").strip()

    # 呼び出しごとに接続先・モデル・トークン数を記録（仕様書 3.3）
    u = payload.get("usage") or {}
    pt, ct, tt = u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens")
    thinking = (tt - pt - ct) if all(isinstance(x, int) for x in (pt, ct, tt)) else None
    usd = costs.text(conn.model, pt, (ct or 0) + (thinking or 0))     # 思考のトークンも出力として請求される
    log(f"    [API] {conn.describe()} / 入力 {pt} / 出力 {ct}"
        + (f"（思考 {thinking}）" if thinking else "") + f" トークン / 約${usd:.4f}")

    if choice.get("finish_reason") == "length":
        log("    ⚠ 出力がトークン上限で途切れた可能性があります。")
    if not text:
        raise LLMError(f"本文が取り出せませんでした: {json.dumps(choice, ensure_ascii=False)[:600]}")
    return text


def generate_image(conn, prompt, aspect="wide", log=print):
    """画像を1枚作り、画像のバイト列（PNG/JPEG）を返す。
    OpenAI・カスタムは Images API（OpenAI形式）。Gemini の画像モデルは互換の入口の
    images/generations に対応していない（2026-10 実測、404）ため、generateContent を個別に呼ぶ。"""
    if conn.name == "gemini":
        return _generate_image_gemini(conn, prompt, aspect, log)
    body = {"model": conn.model, "prompt": prompt, "n": 1, "size": IMAGE_SIZES[aspect],
            "quality": IMAGE_QUALITY, "output_format": "jpeg", "output_compression": 85}
    for _ in range(3):
        try:
            payload = _post(conn, "images/generations", body, log)
            break
        except _BadRequest as e:
            low = e.msg.lower()
            if "api key" in low or "api_key" in low:
                raise LLMError(_error_message(401, e.msg))
            # 接続先が対応していない引数は外して再送する
            dropped = [k for k in ("output_compression", "output_format", "quality", "aspect_ratio",
                                   "response_format") if k in body and k in low]
            if not dropped:
                if "safety" in low or "policy" in low or "moderation" in low:
                    raise LLMError("画像の指示が安全性の基準に引っかかりました。場面の説明を変えてください。")
                raise LLMError(f"画像生成の指示に誤りがあります（400）。\n（詳細: {e.msg[:600]}）")
            for k in dropped:
                body.pop(k)
    else:
        raise LLMError("画像生成の指示に誤りがあります（400）。")
    data = (payload or {}).get("data") or []
    if not data or not data[0].get("b64_json"):
        raise LLMError(f"画像が返ってきませんでした: {json.dumps(payload, ensure_ascii=False)[:400]}")
    usd = costs.image(conn.model, IMAGE_SIZES[aspect], (payload or {}).get("usage"))
    log(f"    [API] {conn.describe()} / 画像1枚（{aspect}）/ 約${usd:.3f}")
    import base64
    return base64.b64decode(data[0]["b64_json"])




def _generate_image_gemini(conn, prompt, aspect, log):
    """Gemini の画像モデル（Nano Banana 系）は OpenAI互換の入口の images/generations に
    対応していないため、Gemini 本来の generateContent で画像を出させる（仕様書 3.2 の個別実装）。"""
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": {"wide": "16:9", "square": "1:1", "tall": "2:3"}[aspect]},
        },
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{gemini_native_base()}/models/{conn.model}:generateContent", data=data,
        headers={"Content-Type": "application/json", "x-goog-api-key": conn.api_key})
    rate = transient = 0
    while True:
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")
            if e.code == 429 and rate < MAX_RATE_LIMIT_RETRIES:
                rate += 1
                wait = _parse_retry_delay(msg, e.headers)
                wait = (wait + 2) if wait else 15 * rate
                log(f"    [429] 利用回数の上限。{wait:.0f}秒待って再試行 {rate}/{MAX_RATE_LIMIT_RETRIES}")
                time.sleep(wait)
                continue
            if e.code >= 500 and transient < MAX_TRANSIENT_RETRIES:
                transient += 1
                time.sleep(15)
                continue
            low = msg.lower()
            code = 401 if e.code == 400 and "api key" in low else e.code
            raise LLMError(f"{_error_message(code, msg)}\n（詳細: {msg[:400]}）")
        except (urllib.error.URLError, TimeoutError) as e:
            if transient < MAX_TRANSIENT_RETRIES:
                transient += 1
                time.sleep(15)
                continue
            raise LLMError(f"接続できませんでした。（{e}）")
    cands = payload.get("candidates") or []
    parts = (cands[0].get("content") or {}).get("parts", []) if cands else []
    for part in parts:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and inline.get("data"):
            u = payload.get("usageMetadata") or {}
            costs.image(conn.model, aspect, u)
            log(f"    [API] {conn.describe()} / 画像1枚（{aspect}）／出力 {u.get('candidatesTokenCount')} トークン")
            import base64
            return base64.b64decode(inline["data"])
    reason = (cands[0].get("finishReason") if cands else None) or \
        (payload.get("promptFeedback") or {}).get("blockReason")
    if reason and ("SAFETY" in str(reason) or "BLOCK" in str(reason) or "PROHIBITED" in str(reason)):
        raise LLMError("画像の指示が安全性の基準に引っかかりました。場面の説明を変えてください。")
    raise LLMError(f"画像が返ってきませんでした（{reason}）: {json.dumps(payload, ensure_ascii=False)[:300]}")


# 一覧から、文章生成に使わない種類を除く目印（OpenAI）
_NON_TEXT = ("audio", "realtime", "tts", "transcribe", "image", "embedding",
             "moderation", "whisper", "dall-e", "search", "codex", "computer-use", "veo", "imagen")


def fetch_models(conn):
    """接続先で使えるモデルIDの一覧（/models）。"""
    req = urllib.request.Request(
        f"{conn.base_url}/models", headers={"Authorization": f"Bearer {conn.api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise LLMError(_error_message(e.code, e.read().decode("utf-8", "ignore")))
    except urllib.error.URLError as e:
        raise LLMError(f"接続できませんでした。（{e}）")
    ids = [m.get("id", "").replace("models/", "") for m in payload.get("data", [])]
    return sorted(i for i in ids if i and not any(w in i for w in _NON_TEXT))
