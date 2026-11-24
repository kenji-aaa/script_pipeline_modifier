"""ファイルを「途中で止まっても壊れない」書き方で書く（STATE_MACHINES.md の 6-2）。

出来上がりのファイルに直接書くと、書いている途中で止まったとき（スタジオを閉じた・PC が落ちた）、
半分だけのファイルが残る。記録の JSON なら読めなくなり、次に書くとき {} として上書きされて、ほかの記録まで消える。
同じフォルダの隠しファイルに書いてから os.replace で置き換えれば、読む側には「前のまま」か「新しいもの」しか見えない。
"""
import os
import time
from pathlib import Path


def write_text_atomic(path, text, encoding="utf-8"):
    path = Path(path)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return path
        except PermissionError:        # Windows：ほかで開いている間は置き換えられない。少し待ってやり直す
            time.sleep(0.05)
    os.replace(tmp, path)
    return path
