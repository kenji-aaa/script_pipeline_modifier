"""音声の読みのチェック：できた音声を Gemini に聞かせ、台本の意味として正しい読み方と違う所を挙げてもらう。

Whisper は「いちにち」も「ついたち」も「一日」と書くので、読み違いが分からない。Gemini は音をそのまま聞けるので、
読み方が複数ある語（一日・今日・十分・方 など）を、文脈で正しい読みと聞こえた読みをひらがなで比べられる。
アクセント・抑揚は見ない。見逃しもありうるので「人が聞き直す所を絞り込む」道具。
結果は TTS のプロジェクトのフォルダの 読みのチェック.json（スライドごと。音声を作り直したら古い結果として扱う）。
"""

import base64
import json
from fsutil import write_text_atomic
import time
import urllib.error
import urllib.request
from pathlib import Path

import costs
import llm

CHECK_FILE = "読みのチェック.json"
MODEL = "gemini-flash-latest"
AUDIO_USD_PER_M = 1.00          # Gemini Flash の音声の入力（100万トークンあたり。音声は1秒＝32トークン）
OUT_USD_PER_M = 2.50
AMBIGUOUS = ("一日（いちにち／ついたち）、今日（きょう／こんにち）、明日（あした／あす／みょうにち）、昨日（きのう／さくじつ）、"
             "一人（ひとり／いちにん）、二人（ふたり／ににん）、十分（じゅうぶん／じっぷん）、上手（じょうず／うわて／かみて）、"
             "下手（へた／したて／しもて）、方（かた／ほう）、何（なに／なん）、人気（にんき／ひとけ）、市場（いちば／しじょう）、"
             "生物（せいぶつ／なまもの）、大事（だいじ／おおごと）、目下（もっか／めした）、最中（さいちゅう／もなか）、"
             "一行（いっこう／いちぎょう）、見物（けんぶつ／みもの）、分別（ふんべつ／ぶんべつ）、寒気（さむけ／かんき）、"
             "心中（しんじゅう／しんちゅう）、大家（おおや／たいか）、行方（ゆくえ／ぎょうほう）、工夫（くふう／こうふ）、"
             "正体（しょうたい／せいたい）、末（すえ／まつ）、後（あと／ご／のち）、間（あいだ／ま／かん）、"
             "数字・単位・英字（例：1on1、3つ、10分、PDCA）")

PROMPT = """これは研修動画のナレーションを音声合成で読み上げた音声です。下に、台本（画面に出す文字）と、音声合成に渡した読み上げ用の文章を示します。
音声をよく聞き、台本の意味として正しい読み方と違う読み方をしている箇所だけを挙げてください。

- 読み方が複数ある語は必ず確認する：{ambiguous}。台本の文脈で正しい読みと、音声で実際に聞こえた読みを、ひらがなで比べる。
- 読み上げ用の文章でひらがなに直してある所は、その読みが正しい読み。
- 漢字とかなの書き方、句読点、間の長さ、声の調子、アクセントは問題にしない。読み飛ばし・言い間違い・余計な言葉は挙げる。
- 聞き取りに自信がないものは note に「自信なし」と書く。問題が無ければ issues は空にする。

台本：
{script}

読み上げ用の文章：
{say}
"""

SCHEMA = {"type": "OBJECT", "properties": {"issues": {"type": "ARRAY", "items": {
    "type": "OBJECT", "required": ["word", "expected", "heard"],
    "properties": {"word": {"type": "STRING", "description": "台本の語（表記のまま）"},
                   "expected": {"type": "STRING", "description": "文脈で正しい読み（ひらがな）"},
                   "heard": {"type": "STRING", "description": "実際に聞こえた読み（ひらがな）"},
                   "sentence": {"type": "STRING", "description": "その語を含む台本の文"},
                   "note": {"type": "STRING"}}}}}, "required": ["issues"]}


# 対話のスライドだけに足す説明（対話はセリフごとに話者の声で作ってつなぐので、行ごとの抜け・重複がありうる）
DIALOGUE_NOTE = """
この音声は、複数の話者の会話を、セリフ1行ずつ別の声で読み上げてつないだものです。
- 台本と読み上げ用の文章は、1行が1人分のセリフで、上から順に読まれています。
- 声が変わること、行と行の間が空くことは問題にしない。
- セリフが1行まるごと抜けている、行の順番が入れ替わっている、同じ行が2回読まれている場合も挙げる
  （word にその行の書き出し、expected に「あるべき」、heard に「抜け」「順番違い」「重複」のどれかを書く）。
- ただし、台本に同じセリフが2回書かれている場合は、2回読まれていて正しい。
"""


class CheckError(Exception):
    pass


def check_audio(audio_path, script_text, say_text, log=print, kind="narration"):
    """1枚分の音声を Gemini に聞かせて、読みの違いを返す。[{word, expected, heard, sentence, note}]
    kind="dialogue" なら、会話の音声としての説明（行ごとの抜け・重複も見る）を足す。"""
    data = base64.b64encode(Path(audio_path).read_bytes()).decode("ascii")
    prompt = PROMPT.format(ambiguous=AMBIGUOUS, script=script_text, say=say_text)
    if kind == "dialogue":
        prompt += DIALOGUE_NOTE
    body = {"contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": "audio/mpeg", "data": data}},
                {"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": SCHEMA}}
    key = llm.get_api_key("gemini")
    req = urllib.request.Request(f"{llm.gemini_native_base()}/models/{MODEL}:generateContent",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                payload = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")
            if e.code in (429, 500, 503) and attempt < 3:
                time.sleep(5 * (attempt + 1))
                continue
            if e.code in (401, 403):
                raise CheckError("Gemini のAPIキーが使えません（設定の Gemini のキーファイルを確認してください）。")
            raise CheckError(f"Gemini の呼び出しに失敗しました（{e.code}）：{msg[:300]}")
        except urllib.error.URLError as e:
            raise CheckError(f"Gemini に接続できません：{e.reason}")
    u = payload.get("usageMetadata") or {}
    try:
        usd = (u.get("promptTokenCount", 0) * AUDIO_USD_PER_M + u.get("candidatesTokenCount", 0) * OUT_USD_PER_M) / 1e6
        costs.record("text", MODEL + "（読みのチェック）", usd, {"in": u.get("promptTokenCount"), "out": u.get("candidatesTokenCount")})
    except Exception:
        pass
    try:
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text).get("issues") or []
    except (KeyError, IndexError, ValueError):
        raise CheckError("Gemini の答えを読めませんでした：" + json.dumps(payload, ensure_ascii=False)[:300])


def load(project_dir):
    f = Path(project_dir) / CHECK_FILE
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(project_dir, data):
    write_text_atomic(Path(project_dir) / CHECK_FILE, json.dumps(data, ensure_ascii=False, indent=1))
