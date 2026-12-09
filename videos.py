#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
スライドの画像を1コマ目にして、短い動画を作る（Google Veo / Gemini API）
──────────────────────────────────────────────────────────────
OpenAI の動画 API（Sora）は 2026-09-24 に終了したため、Gemini API の Veo を使う。
  POST {BASE}/models/{model}:predictLongRunning → 操作名
  GET  {BASE}/{操作名} を done になるまで待つ
  response.generateVideoResponse.generatedSamples[0].video.uri を x-goog-api-key 付きでダウンロード
動画は 8 秒（Veo の1本の長さ）。音声は必ず付くが、仕上げでは使わない（ナレーションを流す）。
同じ指示（画像・場面・モデル）の動画はキャッシュから再利用する（費用を二重にかけない）。
生成された動画は Google 側に2日しか残らないので、すぐにダウンロードして保存する。
"""

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import costs
import llm

BASE = Path(__file__).resolve().parent
CACHE_DIR = BASE / "cache" / "videos"

# 1秒あたりの料金（USD・2026-10 の Gemini API 料金ページ）
MODELS = {
    "veo-3.1-lite-generate-preview": {"label": "Veo 3.1 Lite（安い）", "720p": 0.05, "1080p": 0.08},
    "veo-3.1-fast-generate-preview": {"label": "Veo 3.1 Fast", "720p": 0.10, "1080p": 0.12},
    "veo-3.1-generate-preview": {"label": "Veo 3.1（高画質）", "720p": 0.40, "1080p": 0.40},
}
DEFAULT_MODEL = "veo-3.1-lite-generate-preview"
DEFAULT_RESOLUTION = "720p"
SECONDS = 8
POLL_SEC = 10
MAX_WAIT_SEC = 15 * 60
# 画像の比率 → Veo の比率（Veo は 16:9 と 9:16 だけ。はめ込むときに枠に合わせて切り抜く）
VEO_ASPECT = {"wide": "16:9", "square": "16:9", "tall": "9:16"}


class VideoError(Exception):
    pass


def settings():
    st = llm.load_settings()
    model = st.get("video_model") or DEFAULT_MODEL
    res = st.get("video_resolution") or DEFAULT_RESOLUTION
    return (model if model in MODELS else DEFAULT_MODEL), (res if res in ("720p", "1080p") else DEFAULT_RESOLUTION)


def cost(model=None, resolution=None, count=1):
    """動画 count 本の費用の目安（USD）。"""
    m, r = settings()
    model, resolution = model or m, resolution or r
    return round(MODELS.get(model, MODELS[DEFAULT_MODEL])[resolution] * SECONDS * count, 2)


def build_prompt(scene, motion, style="", narration=""):
    """動画の指示。1コマ目の画像に合わせて、人物と場所は変えずに動かす。
    narration：このスライドで流れる台本（ナレーション）。動きはこの内容をそのまま映像にする。"""
    parts = [
        "Animate this still image into a short, natural clip. Keep the people, their clothes and the setting "
        "exactly as in the image.",
        f"Scene: {scene}",
    ]
    if narration:
        parts.append("This clip plays while the narrator says the following (Japanese). The movement must show "
                     "exactly what is being said here: the same actions, posture, situation and mood, in the same "
                     "order. If an action, exercise or procedure is explained, the person performs that exact "
                     "movement correctly and slowly. Do not add actions that are not in the narration.\n"
                     f"Narration: {narration}")
    if motion:
        parts.append(f"Motion (8 seconds): {motion}")
    parts.append("Gentle, realistic movement with warm, natural facial expressions. Keep the camera steady "
                 "(at most a very slow push-in). No text, captions, subtitles, logos or signs. Quiet ambient sound.")
    if style:
        parts.append(f"Visual style (same as the image): {style}")
    return "\n".join(parts)


def _request(url, key, body=None, timeout=120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "ignore")
        if e.code in (401, 403) or (e.code == 400 and "API key" in msg):
            raise VideoError("Gemini のAPIキーが使えません（設定の Gemini のキーファイルを確認してください）。")
        if e.code == 429:
            raise VideoError("Gemini の利用上限に達しました。しばらくしてから作り直してください。\n" + msg[:300])
        raise VideoError(f"Veo の呼び出しに失敗しました（{e.code}）。\n{msg[:500]}")
    except urllib.error.URLError as e:
        raise VideoError(f"Veo に接続できません：{e.reason}")


def _download(uri, key, dst):
    req = urllib.request.Request(uri, headers={"x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:   # urllib はリダイレクトをたどる
            tmp = Path(dst).with_name(Path(dst).name + ".part")
            tmp.write_bytes(r.read())
            os.replace(tmp, dst)       # 落としきってから置き換える（途中で切れた動画をキャッシュに残さない）
    except urllib.error.URLError as e:
        raise VideoError(f"できた動画をダウンロードできません：{e}")


def generate(image_path, prompt, aspect, dst, log=print, use_cache=True, model=None, resolution=None):
    """画像（1コマ目）と指示から8秒の動画を作り dst（.mp4）に保存する。戻り値：(パス, キャッシュを使ったか)"""
    m, r = settings()
    model, resolution = model or m, resolution or r
    img = Path(image_path).read_bytes()
    key_src = f"{model}\n{resolution}\n{aspect}\n{prompt}\n".encode("utf-8") + hashlib.sha256(img).digest()
    ck = hashlib.sha256(key_src).hexdigest()[:24]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / f"{ck}.mp4"
    if not (use_cache and cached.exists()):
        # Veo 3.1 の Preview は Gemini API で 2026-10-22 に提供が終わった（後継は Gemini Omni Flash。まだつないでいない）。
        # 作り置きに無い動画は作れないので、分かる言葉で止める（作り置きがあれば今までどおり使う）
        raise VideoError("動画を作る AI（Google Veo）は、2026年10月22日で提供が終わったため、新しい動画は作れません。"
                         "このスライドは画像のスライドにしてください（前に作った動画は、そのまま使えます）。")
    if use_cache and cached.exists():
        Path(dst).write_bytes(cached.read_bytes())
        return Path(dst), True

    key = llm.get_api_key("gemini")
    mime = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
    # 画像は bytesBase64Encoded（inlineData は Veo では使えない）、長さは数値で渡す（2026-10-12 実際の応答で確認）
    body = {
        "instances": [{"prompt": prompt,
                       "image": {"bytesBase64Encoded": base64.b64encode(img).decode("ascii"), "mimeType": mime}}],
        "parameters": {"aspectRatio": VEO_ASPECT.get(aspect, "16:9"), "resolution": resolution,
                       "durationSeconds": SECONDS, "personGeneration": "allow_adult"},
    }
    usd = cost(model, resolution)
    log(f"    [API] Gemini / {model} / {SECONDS}秒 {resolution} / 約${usd:.2f}")
    api_base = llm.gemini_native_base()        # 中継役を使うときはそちら（動画のダウンロード先も中継役が書き換えて返す）
    op = _request(f"{api_base}/models/{model}:predictLongRunning", key, body)
    name = op.get("name")
    if not name:
        raise VideoError("Veo から作業の番号が返ってきませんでした。\n" + json.dumps(op, ensure_ascii=False)[:300])
    t0 = time.time()
    while not op.get("done"):
        if time.time() - t0 > MAX_WAIT_SEC:
            raise VideoError("動画が15分たってもできませんでした。時間をおいて作り直してください。")
        time.sleep(POLL_SEC)
        op = _request(f"{api_base}/{name}", key)
    if op.get("error"):
        raise VideoError("Veo で動画を作れませんでした：" + str(op["error"].get("message", op["error"]))[:400])
    resp = op.get("response", {}).get("generateVideoResponse", {})
    samples = resp.get("generatedSamples") or []
    if not samples:
        why = resp.get("raiMediaFilteredReasons") or resp
        raise VideoError("動画が作られませんでした（安全フィルターで止められた可能性）：" + str(why)[:300])
    _download(samples[0]["video"]["uri"], key, cached)
    (CACHE_DIR / f"{ck}.json").write_text(json.dumps({"model": model, "resolution": resolution, "aspect": aspect,
                                                      "prompt": prompt, "image": str(image_path)},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    Path(dst).write_bytes(cached.read_bytes())
    costs.video(model, SECONDS, resolution, usd)
    log(f"    動画ができました（{time.time() - t0:.0f}秒）")
    return Path(dst), False
