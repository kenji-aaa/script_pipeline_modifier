#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
画像テイストの編集画面
────────────────────────────────────────────
テイスト（画像の画風）の一覧・追加・複製・削除と、画風の指示の編集。
同じ場面でテイストごとに試し生成し、並べて見比べられる。保存先は tastes.json。

メイン画面（gui.py）の「テイストを編集…」から開く。単体でも起動できる：
  python taste_editor.py
"""

import copy
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

import images as IM
import llm
import render

SAMPLE_DIR = IM.BASE / "cache" / "taste_samples"
DEFAULT_SCENE = "オフィスの打ち合わせスペースで、先輩と後輩が机を挟んで穏やかに話している"
DEFAULT_CAST = "先輩：30代女性、紺のカーディガン／後輩：20代男性、白いシャツ"
PREVIEW_W = {"wide": 520, "square": 300}   # 高さ300px前後に収める
COMPARE_W = {"wide": 220, "square": 124}    # 高さ124px前後にそろえる
# 1枚あたりの目安（公式の料金表より、2026-10 時点）
PRICE_HINT = {"gpt-image-2.6-flare": "約$0.035", "gpt-image-2.6-sunburst": "約$0.04", "gpt-image-2.5-flare": "約$0.04",
              "gpt-image-2.5-sunburst": "約$0.04", "gemini-nano-banana-2.1": "約$0.034",
              "gemini-3.1-flash-image": "約$0.067", "gemini-3.1-flash-lite-image": "約$0.034",
              "gemini-3-pro-image": "約$0.134"}


class TasteEditor:
    def __init__(self, root, on_close=None, log=print):
        self.on_close = on_close
        self.log = log
        self.tastes = copy.deepcopy(IM.reload_tastes())   # 編集中の写し（保存で tastes.json へ）
        self.dirty = False
        self.current = None
        self.photos = {}
        self.busy = False

        self.win = tk.Toplevel(root) if root else tk.Tk()
        self.win.title("画像テイストの編集")
        self.win.geometry("1180x820")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self._fill_list()
        if self.tastes:
            self.listbox.selection_set(0)
            self._select(list(self.tastes)[0])
        self._refresh_compare()

    # ---- 画面 ----
    def _build(self):
        main = ttk.Frame(self.win, padding=10)
        main.pack(fill="both", expand=True)

        left = ttk.Frame(main)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="テイスト").pack(anchor="w")
        self.listbox = tk.Listbox(left, width=22, height=14, exportselection=False)
        self.listbox.pack(fill="y")
        self.listbox.bind("<<ListboxSelect>>", self._on_list)
        lb = ttk.Frame(left)
        lb.pack(fill="x", pady=6)
        ttk.Button(lb, text="追加", width=6, command=self.add).pack(side="left")
        ttk.Button(lb, text="複製", width=6, command=self.duplicate).pack(side="left", padx=4)
        ttk.Button(lb, text="削除", width=6, command=self.delete).pack(side="left")
        ttk.Button(left, text="保存", command=self.save).pack(fill="x", pady=(16, 4))
        self.status = ttk.Label(left, text="", foreground="#a05a00", wraplength=180)
        self.status.pack(anchor="w")

        right = ttk.Frame(main, padding=(16, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)

        f1 = ttk.Frame(right)
        f1.pack(fill="x")
        ttk.Label(f1, text="表示名").pack(side="left")
        self.label_var = tk.StringVar()
        e = ttk.Entry(f1, textvariable=self.label_var, width=24)
        e.pack(side="left", padx=8)
        e.bind("<KeyRelease>", lambda _e: self._commit())
        self.id_label = ttk.Label(f1, text="", foreground="#777")
        self.id_label.pack(side="left", padx=8)
        self.palette_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(f1, text="テーマの色に合わせる（外すと自然な色。実写向け）", variable=self.palette_var,
                        command=self._commit).pack(side="left", padx=16)

        ttk.Label(right, text="画風の指示（英語でも日本語でも可。場面・登場人物・共通の制約はプログラムが後ろに足す）").pack(anchor="w", pady=(10, 2))
        self.style_text = tk.Text(right, height=5, wrap="word", font=("Yu Gothic UI", 10))
        self.style_text.pack(fill="x")
        self.style_text.bind("<KeyRelease>", lambda _e: self._commit())

        test = ttk.LabelFrame(right, text="試し生成（同じ場面でテイストを見比べる）", padding=8)
        test.pack(fill="x", pady=10)
        g = ttk.Frame(test)
        g.pack(fill="x")
        ttk.Label(g, text="場面").grid(row=0, column=0, sticky="w")
        self.scene_var = tk.StringVar(value=DEFAULT_SCENE)
        ttk.Entry(g, textvariable=self.scene_var, width=80).grid(row=0, column=1, columnspan=3, sticky="we", padx=6)
        ttk.Label(g, text="登場人物").grid(row=1, column=0, sticky="w", pady=4)
        self.cast_var = tk.StringVar(value=DEFAULT_CAST)
        ttk.Entry(g, textvariable=self.cast_var, width=80).grid(row=1, column=1, columnspan=3, sticky="we", padx=6)
        ttk.Label(g, text="比率").grid(row=2, column=0, sticky="w")
        self.aspect_var = tk.StringVar(value="横長")
        ttk.Combobox(g, textvariable=self.aspect_var, state="readonly", width=8,
                     values=["横長", "正方形"]).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(g, text="テーマの色").grid(row=2, column=2, sticky="e")
        self.themes = render.list_themes()
        self.theme_var = tk.StringVar(value=self.themes.get(render.DEFAULT_THEME, ""))
        ttk.Combobox(g, textvariable=self.theme_var, state="readonly", width=16,
                     values=list(self.themes.values())).grid(row=2, column=3, sticky="w", padx=6)
        g.columnconfigure(1, weight=1)
        bf = ttk.Frame(test)
        bf.pack(fill="x", pady=(8, 0))
        self.try_btn = ttk.Button(bf, text="このテイストで試す", command=lambda: self.try_generate(False))
        self.try_btn.pack(side="left")
        self.redo_btn = ttk.Button(bf, text="作り直す", command=lambda: self.try_generate(True))
        self.redo_btn.pack(side="left", padx=6)
        self.conn_label = ttk.Label(bf, text="", foreground="#555")
        self.conn_label.pack(side="left", padx=10)
        self._update_conn_label()

        self.preview = tk.Label(right, text="（まだ試していません）", bg="#eef3f5", width=70, height=14)
        self.preview.pack(anchor="w")

        ttk.Label(self.win, text="見比べ（各テイストの最後の試し生成）").pack(anchor="w", padx=12)
        self.compare = ttk.Frame(self.win, padding=(12, 4, 12, 12))
        self.compare.pack(fill="x")

    def _update_conn_label(self):
        try:
            name = llm.current_connection_name("image")
            model = llm.get_model(name, "image")
            self.conn_label.config(text=f"画像のAPI：{llm.PRESETS[name]['label']} / {model}（1枚{PRICE_HINT.get(model, '料金はモデルによる')}）")
        except Exception:
            self.conn_label.config(text="")

    # ---- 一覧 ----
    def _fill_list(self):
        self.listbox.delete(0, "end")
        for k, v in self.tastes.items():
            self.listbox.insert("end", v["label"])

    def _on_list(self, _e=None):
        sel = self.listbox.curselection()
        if sel:
            self._select(list(self.tastes)[sel[0]])

    def _select(self, key):
        self.current = key
        t = self.tastes[key]
        self.label_var.set(t["label"])
        self.id_label.config(text=f"ID：{key}")
        self.style_text.delete("1.0", "end")
        self.style_text.insert("1.0", t["style"])
        self.palette_var.set(t.get("usePalette", True) is not False)
        self._show_preview()

    def _commit(self):
        """入力中の表示名・画風の指示を、編集中の写しに反映する。"""
        if not self.current:
            return
        t = self.tastes[self.current]
        label = self.label_var.get().strip()
        style = self.style_text.get("1.0", "end").strip()
        pal = bool(self.palette_var.get())
        if (label, style, pal) != (t["label"], t["style"], t.get("usePalette", True) is not False):
            t["label"], t["style"] = label, style
            if pal:
                t.pop("usePalette", None)
            else:
                t["usePalette"] = False
            self._mark_dirty()
            idx = list(self.tastes).index(self.current)
            self.listbox.delete(idx)
            self.listbox.insert(idx, label or "（名前なし）")
            self.listbox.selection_set(idx)

    def _mark_dirty(self):
        self.dirty = True
        self.status.config(text="未保存の変更があります")

    def _new_id(self):
        n = 1
        while f"custom{n}" in self.tastes:
            n += 1
        return f"custom{n}"

    def add(self):
        key = self._new_id()
        self.tastes[key] = {"label": "新しいテイスト", "style": "（ここに画風の指示を書く）"}
        self._after_change(key)

    def duplicate(self):
        if not self.current:
            return
        key = self._new_id()
        src = self.tastes[self.current]
        self.tastes[key] = dict(src, label=src["label"] + "（コピー）")
        self._after_change(key)

    def delete(self):
        if not self.current or len(self.tastes) <= 1:
            messagebox.showinfo("削除", "テイストは1つ以上必要です。", parent=self.win)
            return
        used = [n for n in self.themes if render.load_theme(n).get("imageTaste") == self.current]
        msg = f"「{self.tastes[self.current]['label']}」を削除しますか？"
        if used:
            msg += f"\nテーマ（{'、'.join(self.themes[n] for n in used)}）の既定のテイストに使われています。" \
                   "削除すると、そのテーマの既定は画像なしになります。"
        if not messagebox.askyesno("削除", msg, parent=self.win):
            return
        del self.tastes[self.current]
        self._after_change(list(self.tastes)[0])

    def _after_change(self, select_key):
        self._mark_dirty()
        self._fill_list()
        idx = list(self.tastes).index(select_key)
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(idx)
        self._select(select_key)
        self._refresh_compare()

    def save(self):
        self._commit()
        bad = [k for k, v in self.tastes.items() if not v["label"] or not v["style"] or v["style"].startswith("（ここに")]
        if bad:
            messagebox.showwarning("保存", "表示名と画風の指示が空のテイストがあります："
                                   + "、".join(self.tastes[k]["label"] or k for k in bad), parent=self.win)
            return
        IM.save_tastes(self.tastes)
        self.dirty = False
        self.status.config(text="保存しました（tastes.json）")
        self.log("    画像テイストを保存しました（tastes.json）")

    # ---- 試し生成 ----
    def _sample_paths(self, key):
        return SAMPLE_DIR / f"{key}.jpg", SAMPLE_DIR / f"{key}_preview.png", SAMPLE_DIR / f"{key}_small.png"

    def _palette(self):
        name = next((k for k, v in self.themes.items() if v == self.theme_var.get()), render.DEFAULT_THEME)
        c = render.load_theme(name)["colors"]
        return f"{c['accent']}, {c['accent2']}, {c['bg2']}, {c['ink']}"

    def try_generate(self, redo):
        if self.busy or not self.current:
            return
        self._commit()
        key = self.current
        style = self.tastes[key]["style"].strip()
        if not style or style.startswith("（ここに"):
            messagebox.showwarning("試し生成", "画風の指示を書いてください。", parent=self.win)
            return
        try:
            name = llm.current_connection_name("image")
            conn = llm.Connection(name, role="image")
        except llm.LLMError as e:
            messagebox.showwarning("画像のAPI", str(e), parent=self.win)
            return
        # 編集中（未保存）の画風の指示で試せるように、一時的に差し替えて組み立てる
        saved = IM.TASTES.get(key)
        IM.TASTES[key] = dict(self.tastes[key], style=style)
        prompt = IM.build_prompt(key, self.scene_var.get().strip() or DEFAULT_SCENE,
                                 self.cast_var.get().strip(), self._palette())
        if saved is None:
            IM.TASTES.pop(key, None)
        else:
            IM.TASTES[key] = saved
        aspect = "square" if self.aspect_var.get() == "正方形" else "wide"
        jpg, prev, small = self._sample_paths(key)
        self.busy = True
        for b in (self.try_btn, self.redo_btn):
            b.config(state="disabled")
        self.preview.config(image="", text="生成中 …（20秒ほど）")

        results = queue.Queue()

        def work():
            err = None
            try:
                IM.generate(conn, prompt, aspect, jpg, log=self.log, use_cache=not redo)
                IM.make_thumb(jpg, prev, PREVIEW_W[aspect])
                IM.make_thumb(jpg, small, COMPARE_W[aspect])
            except Exception as e:
                err = e
            results.put(err)

        def poll():
            # 作業スレッドから画面を触らず、画面側で結果を受け取りに行く
            try:
                err = results.get_nowait()
            except queue.Empty:
                self.win.after(150, poll)
                return
            self._done(key, err)
        threading.Thread(target=work, daemon=True).start()
        self.win.after(150, poll)

    def _done(self, key, err):
        self.busy = False
        for b in (self.try_btn, self.redo_btn):
            b.config(state="normal")
        if err:
            self.preview.config(image="", text=f"失敗しました：{err}")
            return
        if key == self.current:
            self._show_preview()
        self._refresh_compare()

    def _show_preview(self):
        _, prev, _ = self._sample_paths(self.current)
        if prev.exists():
            ph = tk.PhotoImage(file=str(prev))
            self.photos["preview"] = ph
            self.preview.config(image=ph, text="", width=ph.width(), height=ph.height())
        else:
            self.photos.pop("preview", None)
            self.preview.config(image="", text="（まだ試していません）", width=70, height=14)

    def _refresh_compare(self):
        for w in self.compare.winfo_children():
            w.destroy()
        for key, t in self.tastes.items():
            _, _, small = self._sample_paths(key)
            box = ttk.Frame(self.compare)
            box.pack(side="left", padx=(0, 12), anchor="n")
            if small.exists():
                ph = tk.PhotoImage(file=str(small))
                self.photos[f"cmp_{key}"] = ph
                tk.Label(box, image=ph).pack()
            else:
                tk.Label(box, text="未生成", bg="#eef3f5", width=28, height=8).pack()
            ttk.Label(box, text=t["label"]).pack()

    # ---- 閉じる ----
    def close(self):
        if self.busy:
            messagebox.showinfo("画像テイストの編集", "試し生成が終わるまでお待ちください。", parent=self.win)
            return
        self._commit()
        if self.dirty:
            ans = messagebox.askyesnocancel("画像テイストの編集", "保存していない変更があります。保存しますか？",
                                            parent=self.win)
            if ans is None:
                return
            if ans:
                self.save()
                if self.dirty:
                    return
        self.win.destroy()
        if self.on_close:
            self.on_close()


def main():
    root = tk.Tk()
    root.withdraw()
    TasteEditor(root, on_close=root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
