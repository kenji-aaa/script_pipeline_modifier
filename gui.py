#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
研修動画 台本生成パイプライン — GUI版
────────────────────────────────────────────
ダブルクリックで起動。ファイルを選んで「実行」を押すだけ。
tkinter（Python標準）だけで動くので追加インストール不要。

起動方法:
  ・start_gui.bat をダブルクリック
  ・または  python gui.py
"""

import os
import queue
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

import llm
import pipeline as P
import render
import images as IM
import slides as SL


class App:
    def __init__(self, root):
        self.root = root
        root.title("研修動画 台本・スライド生成ツール")
        root.geometry("860x800")
        self.files = []
        self.last_html = None
        self.logq = queue.Queue()
        self.running = False
        self._build()
        self._poll_log()

    def _build(self):
        pad = {"padx": 10, "pady": 4}
        st = llm.load_settings()
        frm = ttk.Frame(self.root)
        frm.pack(fill="x", **pad)

        # 接続先（Gemini / OpenAI / カスタム）
        ttk.Label(frm, text="API").grid(row=0, column=0, sticky="w")
        self.conn_name = llm.current_connection_name()
        self.conn_var = tk.StringVar(value=llm.PRESETS[self.conn_name]["label"])
        row0 = ttk.Frame(frm)
        row0.grid(row=0, column=1, columnspan=2, sticky="we", padx=6)
        cb = ttk.Combobox(row0, textvariable=self.conn_var, state="readonly", width=12,
                          values=[p["label"] for p in llm.PRESETS.values()])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", self.on_conn_change)
        ttk.Label(row0, text="接続先URL").pack(side="left", padx=(14, 4))
        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(row0, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<FocusOut>", self.on_url_change)

        # APIキーのファイル（接続先ごとに別ファイル）
        ttk.Label(frm, text="APIキーのファイル").grid(row=1, column=0, sticky="w", pady=6)
        self.keyfile_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.keyfile_var, state="readonly", width=60)\
            .grid(row=1, column=1, sticky="we", padx=6)
        ttk.Button(frm, text="参照", command=self.on_pick_keyfile).grid(row=1, column=2, sticky="w")

        # モデル
        ttk.Label(frm, text="モデル").grid(row=2, column=0, sticky="w")
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(frm, textvariable=self.model_var, width=40)
        self.model_box.grid(row=2, column=1, sticky="w", padx=6)
        self.model_box.bind("<<ComboboxSelected>>", self.on_model_change)
        self.model_box.bind("<FocusOut>", self.on_model_change)
        ttk.Button(frm, text="使えるモデルを確認", command=self.on_list_models)\
            .grid(row=2, column=2, sticky="w")

        # テーマ
        ttk.Label(frm, text="スライドのテーマ").grid(row=3, column=0, sticky="w", pady=6)
        self.themes = render.list_themes()
        cur = st.get("theme") if st.get("theme") in self.themes else render.DEFAULT_THEME
        self.theme_var = tk.StringVar(value=self.themes.get(cur, cur))
        tb = ttk.Combobox(frm, textvariable=self.theme_var, state="readonly", width=20,
                          values=list(self.themes.values()))
        tb.grid(row=3, column=1, sticky="w", padx=6)
        tb.bind("<<ComboboxSelected>>", self.on_theme_change)
        # 画像（仕様書 7.2）
        ttk.Label(frm, text="画像").grid(row=4, column=0, sticky="w")
        row4 = ttk.Frame(frm)
        row4.grid(row=4, column=1, columnspan=2, sticky="we", padx=6)
        self.tastes = {"theme": "テーマの既定"}
        self.tastes.update({k: v["label"] for k, v in IM.TASTES.items()})
        self.tastes[IM.NO_IMAGE] = "画像なし"
        cur_t = st.get("image_taste", "theme")
        self.taste_var = tk.StringVar(value=self.tastes.get(cur_t, "テーマの既定"))
        self.taste_box = ttk.Combobox(row4, textvariable=self.taste_var, state="readonly", width=12,
                                      values=list(self.tastes.values()))
        self.taste_box.pack(side="left")
        self.taste_box.bind("<<ComboboxSelected>>", lambda e: self._save_opts())
        ttk.Button(row4, text="テイストを編集…", command=self.open_taste_editor).pack(side="left", padx=(6, 0))
        ttk.Label(row4, text="上限").pack(side="left", padx=(12, 4))
        self.max_var = tk.IntVar(value=int(st.get("max_images", SL.DEFAULT_MAX_IMAGES)))
        ttk.Spinbox(row4, from_=0, to=10, width=4, textvariable=self.max_var,
                    command=self._save_opts).pack(side="left")
        ttk.Label(row4, text="枚").pack(side="left", padx=(2, 12))
        self.review_var = tk.BooleanVar(value=st.get("review_images", True))
        ttk.Checkbutton(row4, text="生成後に画像を確認する", variable=self.review_var,
                        command=self._save_opts).pack(side="left")

        ttk.Label(frm, text="画像のAPI").grid(row=5, column=0, sticky="w", pady=6)
        row5 = ttk.Frame(frm)
        row5.grid(row=5, column=1, columnspan=2, sticky="we", padx=6)
        self.img_conn_name = llm.current_connection_name("image")
        self.img_conn_var = tk.StringVar(value=llm.PRESETS[self.img_conn_name]["label"])
        icb = ttk.Combobox(row5, textvariable=self.img_conn_var, state="readonly", width=12,
                           values=[p["label"] for p in llm.PRESETS.values()])
        icb.pack(side="left")
        icb.bind("<<ComboboxSelected>>", self.on_img_conn_change)
        ttk.Label(row5, text="モデル").pack(side="left", padx=(12, 4))
        self.img_model_var = tk.StringVar()
        self.img_model_box = ttk.Combobox(row5, textvariable=self.img_model_var, width=30)
        self.img_model_box.pack(side="left")
        self.img_model_box.bind("<<ComboboxSelected>>", self.on_img_model_change)
        self.img_model_box.bind("<FocusOut>", self.on_img_model_change)
        ttk.Label(row5, text="（キーはAPIごとのキーファイルを使う）").pack(side="left", padx=8)
        self._apply_img_conn()
        frm.columnconfigure(1, weight=1)

        # 実行内容
        opt = ttk.Frame(self.root)
        opt.pack(fill="x", **pad)
        self.slides_var = tk.BooleanVar(value=st.get("make_slides", True))
        ttk.Checkbutton(opt, text="完成台本の後にスライドも作る（08）", variable=self.slides_var,
                        command=self._save_opts).pack(side="left")
        self.telop_var = tk.BooleanVar(value=st.get("telop_safe", True))
        ttk.Checkbutton(opt, text="テロップ用に下を空ける", variable=self.telop_var,
                        command=self._save_opts).pack(side="left", padx=(16, 0))
        self.only_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="選んだファイルを完成台本として、スライドだけ作る",
                        variable=self.only_var).pack(side="left", padx=16)

        # ファイル選択
        fsel = ttk.Frame(self.root)
        fsel.pack(fill="x", **pad)
        ttk.Button(fsel, text="ファイルを選ぶ（.docx / .txt 複数可）",
                   command=self.on_pick).pack(side="left")
        self.file_label = ttk.Label(fsel, text="未選択")
        self.file_label.pack(side="left", padx=10)

        # 実行ボタン
        run = ttk.Frame(self.root)
        run.pack(fill="x", **pad)
        self.run_btn = ttk.Button(run, text="▶ 実行", command=self.on_run)
        self.run_btn.pack(side="left")
        ttk.Button(run, text="出力フォルダを開く", command=self.on_open_output).pack(side="left", padx=6)
        ttk.Button(run, text="HTMLを開く", command=self.on_open_html).pack(side="left", padx=6)
        ttk.Button(run, text="slides.json からHTMLを作り直す",
                   command=self.on_rebuild).pack(side="left", padx=6)
        self.status = ttk.Label(run, text="待機中")
        self.status.pack(side="left", padx=10)

        # ログ表示
        ttk.Label(self.root, text="進捗ログ").pack(anchor="w", padx=10)
        self.logbox = scrolledtext.ScrolledText(self.root, height=24, wrap="word")
        self.logbox.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self._apply_conn()

    # ---- 設定 ----
    def _apply_conn(self):
        """選択中の接続先に合わせて、base_url・キーファイル・モデル候補を切り替える。"""
        p = llm.PRESETS[self.conn_name]
        self.url_var.set(llm.get_base_url(self.conn_name))
        self.url_entry.config(state="normal" if self.conn_name == "custom" else "readonly")
        self.keyfile_var.set(str(llm.get_key_file(self.conn_name)))
        self.model_box.config(values=p["models"])
        self.model_var.set(llm.get_model(self.conn_name))

    def on_conn_change(self, _e=None):
        label = self.conn_var.get()
        self.conn_name = next(k for k, p in llm.PRESETS.items() if p["label"] == label)
        llm.set_current_connection(self.conn_name)
        self._apply_conn()

    def on_url_change(self, _e=None):
        if self.conn_name == "custom":
            llm.update_connection("custom", base_url=self.url_var.get().strip())

    def on_model_change(self, _e=None):
        llm.update_connection(self.conn_name, model=self.model_var.get().strip())

    def on_theme_change(self, _e=None):
        name = next(k for k, v in self.themes.items() if v == self.theme_var.get())
        data = llm.load_settings()
        data["theme"] = name
        llm.save_settings(data)

    def _theme(self):
        return next((k for k, v in self.themes.items() if v == self.theme_var.get()), None)

    def _save_opts(self):
        data = llm.load_settings()
        data["make_slides"] = bool(self.slides_var.get())
        if hasattr(self, "telop_var"):
            data["telop_safe"] = bool(self.telop_var.get())
        if hasattr(self, "taste_var"):
            data["image_taste"] = self._taste()
            try:
                data["max_images"] = int(self.max_var.get())
            except (tk.TclError, ValueError):
                pass
            data["review_images"] = bool(self.review_var.get())
        llm.save_settings(data)

    def open_taste_editor(self):
        import taste_editor
        taste_editor.TasteEditor(self.root, on_close=self._refresh_tastes, log=self.log)

    def _refresh_tastes(self):
        """テイストの編集後に、選択肢を読み直す（消えたテイストを選んでいたら「テーマの既定」に戻す）。"""
        cur = self._taste()
        IM.reload_tastes()
        self.tastes = {"theme": "テーマの既定"}
        self.tastes.update({k: v["label"] for k, v in IM.TASTES.items()})
        self.tastes[IM.NO_IMAGE] = "画像なし"
        self.taste_box.config(values=list(self.tastes.values()))
        self.taste_var.set(self.tastes.get(cur, "テーマの既定"))
        self._save_opts()

    def _taste(self):
        return next((k for k, v in self.tastes.items() if v == self.taste_var.get()), "theme")

    def _apply_img_conn(self):
        self.img_model_box.config(values=llm.IMAGE_MODELS[self.img_conn_name])
        self.img_model_var.set(llm.get_model(self.img_conn_name, "image"))

    def on_img_conn_change(self, _e=None):
        label = self.img_conn_var.get()
        self.img_conn_name = next(k for k, p in llm.PRESETS.items() if p["label"] == label)
        llm.set_current_connection(self.img_conn_name, "image")
        self._apply_img_conn()

    def on_img_model_change(self, _e=None):
        llm.update_connection(self.img_conn_name, image_model=self.img_model_var.get().strip())

    def _image_connection(self, theme):
        """画像を使う設定なら画像用の接続を作る。使わないなら None。キーが読めなければ例外。"""
        self._save_opts()
        self.on_img_model_change()
        taste, max_images = SL.image_settings(theme or render.DEFAULT_THEME, self._taste(),
                                              int(self.max_var.get()))
        if taste == IM.NO_IMAGE or max_images <= 0:
            return None
        return llm.Connection(self.img_conn_name, model=self.img_model_var.get(), role="image")

    # ---- 画像の確認画面（仕様書 2章の5・7.2） ----
    def review_images(self, out, data, regenerate):
        """作業スレッドから呼ばれる。確認画面を開き、閉じるまで待つ。"""
        done = threading.Event()
        self.root.after(0, lambda: ImageReview(self.root, out, data, regenerate, done, self.log))
        done.wait()

    def _connection(self):
        """入力中の設定で接続を作る。キーが読めなければ警告して None。"""
        self.on_url_change()
        self.on_model_change()
        try:
            return llm.Connection(self.conn_name, model=self.model_var.get())
        except llm.LLMError as e:
            messagebox.showwarning("API", str(e))
            return None

    # ---- ログ ----
    def log(self, msg):
        self.logq.put(msg)

    def _poll_log(self):
        try:
            while True:
                msg = self.logq.get_nowait()
                self.logbox.insert("end", msg + "\n")
                self.logbox.see("end")
                if msg.startswith("✅ スライド: "):
                    self.last_html = msg.split(": ", 1)[1].strip()
        except queue.Empty:
            pass
        self.root.after(120, self._poll_log)

    # ---- 操作 ----
    def on_pick(self):
        paths = filedialog.askopenfilenames(
            title="トランスクリプト（または完成台本）を選択",
            initialdir=str(P.INPUT if P.INPUT.exists() else P.BASE),
            filetypes=[("台本の元", "*.docx *.txt"), ("すべて", "*.*")],
        )
        if paths:
            self.files = list(paths)
            self.file_label.config(text=f"{len(self.files)}件 選択中")

    def on_pick_keyfile(self):
        path = filedialog.askopenfilename(
            title="APIキーを保存したファイルを選択",
            filetypes=[("テキスト", "*.txt"), ("すべて", "*.*")],
        )
        if path:
            llm.update_connection(self.conn_name, key_file=path)
            self.keyfile_var.set(path)

    def on_list_models(self):
        conn = self._connection()
        if not conn:
            return

        def work():
            try:
                names = llm.fetch_models(conn)
                self.log(f"=== {conn.label} で使えるモデル ===")
                for n in names:
                    self.log(f"  {n}")
                # 取得した一覧をモデル欄の候補にも入れる
                self.root.after(0, lambda: self.model_box.config(values=names))
            except Exception as e:
                self.log(f"モデル取得エラー: {e}")

        threading.Thread(target=work, daemon=True).start()

    def on_open_output(self):
        if not self.files:
            messagebox.showinfo("出力フォルダ",
                                "出力先は入力ファイルと同じフォルダです。先にファイルを選んでください。")
            return
        os.startfile(os.path.dirname(self.files[0]))  # Windows

    def on_open_html(self):
        path = self.last_html
        if not path or not os.path.exists(path):
            path = filedialog.askopenfilename(title="training_animated.html を選択",
                                              filetypes=[("HTML", "*.html")])
        if path:
            webbrowser.open(f"file:///{os.path.abspath(path).replace(os.sep, '/')}")

    def on_rebuild(self):
        """slides.json を手で直したあと、AIを呼ばずにHTMLだけ作り直す。"""
        path = filedialog.askopenfilename(title="slides.json を選択",
                                          filetypes=[("slides.json", "*.json")])
        if not path:
            return
        try:
            SL.rebuild_html(path, theme=self._theme(), log=self.log, telop=bool(self.telop_var.get()))
        except (SL.SlideError, ValueError, KeyError) as e:
            self.log(f"❌ 作り直しに失敗: {e}")
            messagebox.showwarning("作り直し", str(e))

    def on_run(self):
        if self.running:
            return
        if not self.files:
            messagebox.showwarning("ファイル", "ファイルを選んでください。")
            return
        conn = self._connection()
        if not conn:
            return
        only = bool(self.only_var.get())
        make_slides = only or bool(self.slides_var.get())
        theme = self._theme()
        img_conn = None
        if make_slides:
            try:
                img_conn = self._image_connection(theme)
            except llm.LLMError as e:
                messagebox.showwarning("画像のAPI", str(e))
                return
        taste = self._taste()
        max_images = int(self.max_var.get())
        review = self.review_images if self.review_var.get() else None

        self.running = True
        self.run_btn.config(state="disabled")
        self.status.config(text="実行中 …")
        self.logbox.delete("1.0", "end")
        files = list(self.files)

        def work():
            ok = 0
            for i, f in enumerate(files, 1):
                self.log(f"\n──── {i}/{len(files)}本目: {os.path.basename(f)} ────")
                try:
                    final = P.resolve_input(f) if only else P.run_pipeline(f, conn, log=self.log)
                    if make_slides:
                        SL.generate(final, conn, theme=theme, log=self.log, image_conn=img_conn,
                                    taste=taste, max_images=max_images, review=review)
                    ok += 1
                except (P.PipelineError, SL.SlideError, llm.LLMError) as e:
                    self.log(f"❌ 失敗: {e}")
                except Exception as e:
                    self.log(f"❌ 想定外エラー: {e}")
            self.log(f"\n=== 完了: 成功 {ok}/{len(files)}本 ===")
            self.root.after(0, self._done)

        threading.Thread(target=work, daemon=True).start()

    def _done(self):
        self.running = False
        self.run_btn.config(state="normal")
        self.status.config(text="完了")


class ImageReview:
    """生成した画像をスライド番号つきで一覧表示し、1枚ずつ「作り直す」「アイコンにする」を選ぶ。"""

    def __init__(self, root, out, data, regenerate, done, log):
        self.out, self.data, self.regenerate, self.done, self.log = out, data, regenerate, done, log
        self.win = tk.Toplevel(root)
        self.win.title("画像の確認")
        self.win.geometry("900x700")
        self.win.transient(root)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self.finish)
        ttk.Label(self.win, text="気になる画像は「作り直す」か「アイコンにする」を選んでください。"
                                 "終わったら「この内容で続ける」。").pack(anchor="w", padx=12, pady=8)
        cast = data.get("cast")
        if cast:
            ttk.Label(self.win, text=f"登場人物：{cast}", wraplength=860).pack(anchor="w", padx=12)
        canvas = tk.Canvas(self.win, highlightthickness=0)
        sb = ttk.Scrollbar(self.win, orient="vertical", command=canvas.yview)
        self.inner = ttk.Frame(canvas)
        self.inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(12, 0), pady=8)
        sb.pack(side="left", fill="y", pady=8)
        ttk.Button(self.win, text="この内容で続ける", command=self.finish).place(relx=1.0, rely=1.0, x=-16, y=-12,
                                                                          anchor="se")
        self.rows = {}
        self.photos = {}
        for sl in data["slides"]:
            if isinstance(sl.get("image"), dict):
                self._row(sl)

    def _thumb(self, sl):
        img = sl["image"]
        f = self.out / img.get("file", "") if img.get("file") else None
        if img.get("mode") == "icon" or not f or not f.exists():
            return None
        t = self.out / "images" / "_thumbs" / (Path(img["file"]).stem + ".png")
        t.parent.mkdir(parents=True, exist_ok=True)
        try:
            IM.make_thumb(f, t)
            return tk.PhotoImage(file=str(t))
        except Exception:
            return None

    def _row(self, sl):
        n = sl["n"]
        fr = self.rows.get(n)
        if fr is None:
            fr = ttk.Frame(self.inner, padding=8)
            fr.pack(fill="x", anchor="w")
            self.rows[n] = fr
        for w in fr.winfo_children():
            w.destroy()
        img = sl["image"]
        photo = self._thumb(sl)
        self.photos[n] = photo
        if photo:
            tk.Label(fr, image=photo).grid(row=0, column=0, rowspan=3, sticky="nw")
        else:
            tk.Label(fr, text=f"（アイコン：{img.get('icon') or 'users'}）", width=40, height=10,
                     bg="#e3f4f1").grid(row=0, column=0, rowspan=3, sticky="nw")
        ttk.Label(fr, text=f"スライド{n}（{sl['type']}・{img.get('aspect')}）",
                  font=("", 11, "bold")).grid(row=0, column=1, sticky="w", padx=12)
        ttk.Label(fr, text=img.get("scene", ""), wraplength=440).grid(row=1, column=1, sticky="w", padx=12)
        bf = ttk.Frame(fr)
        bf.grid(row=2, column=1, sticky="w", padx=12, pady=6)
        ttk.Button(bf, text="作り直す", command=lambda: self.redo(sl)).pack(side="left")
        if img.get("mode") == "icon":
            if img.get("file"):
                ttk.Button(bf, text="画像に戻す", command=lambda: self.set_mode(sl, "image")).pack(side="left", padx=6)
        else:
            ttk.Button(bf, text="アイコンにする", command=lambda: self.set_mode(sl, "icon")).pack(side="left", padx=6)

    def set_mode(self, sl, mode):
        sl["image"]["mode"] = mode
        self.log(f"    スライド{sl['n']}：{'アイコン' if mode == 'icon' else '画像'}に切り替えた")
        self._row(sl)

    def redo(self, sl):
        fr = self.rows[sl["n"]]
        for w in fr.winfo_children():
            if isinstance(w, ttk.Frame):
                for b in w.winfo_children():
                    b.configure(state="disabled")
        ttk.Label(fr, text="作り直し中 …").grid(row=3, column=1, sticky="w", padx=12)

        done = threading.Event()

        def work():
            self.regenerate(sl)
            done.set()

        def poll():
            # 作業スレッドから画面を触らず、画面側で終わったかを見に行く
            if done.is_set():
                self._row(sl)
            else:
                self.win.after(200, poll)
        threading.Thread(target=work, daemon=True).start()
        self.win.after(200, poll)

    def finish(self):
        self.win.grab_release()
        self.win.destroy()
        self.done.set()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
