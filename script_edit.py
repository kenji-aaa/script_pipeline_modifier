#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
完成台本の確認・修正（スタジオの「1 台本作成」）
──────────────────────────────────────
- スライドごとに分けて見せる・手で直して保存する（保存の前に構成を確かめ、前の版は「台本の履歴」に残す）
- AI に指示して、指定したスライドだけを直してもらう（形は変えない。採用は人が選ぶ）
"""

import datetime
import json
import re
from pathlib import Path

import llm
import pipeline as P
import slides as SL

HISTORY_DIR = "台本の履歴"
CHARS_PER_SEC = 7.0      # 読み上げの目安（日本語ナレーション。1秒あたりの文字数）

REVISE_SYSTEM = """あなたは研修動画のナレーション台本の編集者です。依頼された指示に従って、指定されたスライドの台本だけを直します。

# 守る形（音声合成とスライド生成が台本の形に頼っているため、崩さない）
- スライドの数・番号は変えない。指定されていないスライドは返さない
- ナレーションは1文ずつ「。」で終える（音声は「。」で区切って読む）。箇条書き・見出し・記号・マークダウンは使わない
- 章扉（1行目が「第N章」または「まとめ」、2行目が章の名前）とタイトル（1行目が題名、2行目が副題）は、この行の形のまま直す
- 対話のスライドは、1行目の「[対話]」と、各行の「話者：セリフ」の形を保つ。話者の名前は変えない。行の順番の入れ替えは指示があるときだけ
- 指示に関係のない部分は変えない。内容の意味・事実は変えない。研修として正確で、やさしい言葉づかいにする

# 返す内容（JSON で返す）
- slides：直したスライドごとに、番号（n）と、スライドの本文（「スライドN」の行は含めない）
- note：何をどう直したかを日本語で1〜2文"""


def _schema():
    """構造化出力のスキーマ（中身だけ。名前などの包みは llm.chat が付ける）。"""
    return {
        "type": "object", "additionalProperties": False, "required": ["slides", "note"],
        "properties": {
            "slides": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["n", "text"],
                "properties": {"n": {"type": "integer"}, "text": {"type": "string"}}}},
            "note": {"type": "string"}}}


def _kind(info):
    return info["fixed"] or "content"


def _speak_chars(text, kind):
    if kind == "dialogue":
        body = "\n".join(re.sub(r"^[^：:]{1,12}[：:]", "", l) for l in text.splitlines()[1:])
    else:
        body = text
    return len(re.sub(r"\s", "", body))


def load(path):
    """台本をスライドごとに分ける。[{n, kind, text, sentences, chars, seconds}]"""
    text = P.read_input(path)
    order, blocks = P.split_slides(text)
    parsed = {p["n"]: p for p in SL.parse_script(text)}
    out = []
    for n in order:
        body = "\n".join(blocks[n].split("\n")[1:]).strip()
        info = parsed.get(n, {"fixed": None, "sentences": []})
        kind = _kind(info)
        chars = _speak_chars(body, kind)
        out.append({"n": n, "kind": kind, "text": body, "sentences": len(info.get("sentences", [])),
                    "chars": chars, "seconds": round(chars / CHARS_PER_SEC) if kind in ("content", "dialogue") else 0})
    return {"path": str(path), "slides": out}


def assemble(slides):
    """[{n, text}] → 台本の文字列（「スライドN」＋本文、スライドの間は空行）。"""
    parts = []
    for s in sorted(slides, key=lambda x: int(x["n"])):
        body = str(s["text"]).strip("\n").replace("\r\n", "\n")
        parts.append(f"スライド{int(s['n'])}\n{body}")
    return "\n\n".join(parts) + "\n"


def check(text, before=None):
    """保存の前のチェック。戻り値：(エラーの一覧, 注意の一覧)"""
    errors, warnings = [], []
    try:
        parsed = SL.parse_script(text)
    except Exception as e:
        return [str(e)], []
    kinds = [(p["n"], _kind(p)) for p in parsed]
    if before is not None:
        old = [(p["n"], _kind(p)) for p in SL.parse_script(before)]
        if [n for n, _ in old] != [n for n, _ in kinds]:
            warnings.append(f"スライドの数・番号が変わりました（{len(old)}枚 → {len(kinds)}枚）")
        for (n, a), (_, b) in zip(old, kinds):
            if a != b:
                warnings.append(f"スライド{n}の種類が変わりました（{a} → {b}）")
    for p in parsed:
        if p["fixed"] is None and not p["sentences"]:
            errors.append(f"スライド{p['n']}：本文がありません")
        if p["fixed"] == "dialogue" and not p.get("speakers"):
            errors.append(f"スライド{p['n']}：対話の行（話者：セリフ）がありません")
        if p["fixed"] is None:
            body = " ".join(p["lines"])
            if body and not body.rstrip().endswith(("。", "！", "？", "」")):
                warnings.append(f"スライド{p['n']}：最後の文が「。」で終わっていません（音声の区切りがずれることがあります）")
    return errors, warnings


def save(path, slides):
    """手で直した台本を保存する。前の版は「台本の履歴」に残す。戻り値：{saved, backup, warnings}"""
    path = Path(path)
    before = P.read_input(path)
    text = assemble(slides)
    errors, warnings = check(text, before)
    if errors:
        raise ValueError("保存できません：\n" + "\n".join(errors))
    # 中身が同じなら書かない（読み込みのときの文字の整え方の違いで「違う」と見えても、書くバイト列が同じなら同じ）。
    # 書くと更新時刻が新しくなり、スライド・音声が「台本が変わった」と見なされてしまう
    same = lambda b: b.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")   # Windows は書くとき改行を \r\n にする
    if text.strip() == before.strip() or same(path.read_bytes()) == same(text.encode("utf-8")):
        return {"saved": False, "backup": None, "warnings": warnings}
    hist = path.parent / HISTORY_DIR
    hist.mkdir(exist_ok=True)
    backup = hist / f"{path.stem}_{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"
    backup.write_bytes(path.read_bytes())   # そのままの形で残す（改行を変えない）
    path.write_text(text, encoding="utf-8")
    return {"saved": True, "backup": str(backup), "warnings": warnings}


def drop_dialogue(path):
    """完成台本から対話の場面を外す（番号は振り直す）。前の版は「台本の履歴」に残す。戻り値：{dropped, backup}"""
    path = Path(path)
    before = P.read_input(path)
    text, dropped = P.drop_dialogue(before)
    if not dropped:
        return {"dropped": 0, "backup": None}
    hist = path.parent / HISTORY_DIR
    hist.mkdir(exist_ok=True)
    backup = hist / f"{path.stem}_{datetime.datetime.now():%Y%m%d-%H%M%S}_対話を外す前.txt"
    backup.write_bytes(path.read_bytes())   # そのままの形で残す（改行を変えない）
    path.write_text(text, encoding="utf-8")
    return {"dropped": dropped, "backup": str(backup)}


def revise(slides, instruction, targets, conn, log=print):
    """AI に指示して、targets（スライド番号。空なら全部）を直してもらう。
    戻り値：{changes: [{n, before, after}], note}（採用は人が選ぶ。ここでは保存しない）"""
    allx = {int(s["n"]): s for s in slides}
    nums = sorted(int(n) for n in targets) if targets else sorted(allx)
    script = assemble(slides)
    user = (f"# 指示\n{instruction.strip()}\n\n# 直すスライド\n{'・'.join(map(str, nums))}\n\n"
            f"# 台本の全体（前後の流れの参考。直すのは上のスライドだけ）\n{script}")
    log(f"[台本修正] AI に指示：{instruction.strip()}（スライド{'・'.join(map(str, nums))}）")
    raw = llm.chat(conn, REVISE_SYSTEM, user, temperature=0.4, json_schema=_schema(), log=log)
    m = re.search(r"\{.*\}", raw, re.S)
    data = json.loads(m.group(0) if m else raw)
    changes = []
    for s in data.get("slides", []):
        n = int(s.get("n", -1))
        if n not in nums or n not in allx:
            continue
        after = P.sanitize(str(s.get("text", ""))).strip() if hasattr(P, "sanitize") else str(s.get("text", "")).strip()
        after = re.sub(r"^スライド\s*\d+\s*\n", "", after).strip()
        if after and after != allx[n]["text"].strip():
            changes.append({"n": n, "before": allx[n]["text"], "after": after})
    # 直した結果の形を確かめる（崩れていたら注意を付ける）
    trial = [dict(s, text=next((c["after"] for c in changes if c["n"] == int(s["n"])), s["text"])) for s in slides]
    errors, warnings = check(assemble(trial), script)
    log(f"    → {len(changes)}枚を直す案" + (f"（注意：{'／'.join(errors + warnings)}）" if errors or warnings else ""))
    return {"changes": changes, "note": data.get("note", ""), "warnings": errors + warnings}
