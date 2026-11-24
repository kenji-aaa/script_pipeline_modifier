"""対話の話者名と、その場面の役（「本人（店長）」の括弧の中）を読み分ける。

話者名（ナレーター／支援者／本人）は、声と立ち絵を決める鍵なので変えない。
場面の役（店長・店員・先輩 など）は、話者名のあとの括弧に書く：「本人（店長）：セリフ」。
声・立ち絵は鍵で、名札（SkitScope）・スライドの話者の札には役を出す。
"""
import re

_ROLE = re.compile(r"^(.+?)\s*[（(]\s*([^（）()]{1,10}?)\s*[）)]$")


def split_speaker(sp):
    """「本人（店長）」→ ("本人", "店長")。役が無ければ ("本人", None)。"""
    sp = (sp or "").strip()
    m = _ROLE.match(sp)
    return (m.group(1).strip(), m.group(2).strip()) if m else (sp, None)


def roles_of(lines):
    """[(話者名そのまま, …)] から {鍵: 役}（役が書いてある話者だけ）。"""
    out = {}
    for sp in lines:
        key, role = split_speaker(sp)
        if role and key not in out:
            out[key] = role
    return out
