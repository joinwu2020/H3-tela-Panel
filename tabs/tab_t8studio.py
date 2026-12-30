# -*- coding: utf-8 -*-
"""T8 提示詞：T8 節點設定（只走 API）＋ MiniMax H3 / H3 Image 兩個子分頁，獨立調整提示詞參數。
T8 Prompt Studio（Gradio）的 Tk 版。本地模型交給 llama_on_demand 外掛（OpenAI 相容 API）。"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from h3panel import t8_studio as st
from h3panel.widgets import FileField, FileList, FilterCombo

ORDER = 49
TITLE_KEY = "tab_t8studio"
SCROLL = False          # every sub-tab scrolls by itself


# ================================================================ node definitions
# field: (key, label, type, options/default, advanced?)   type: text multi combo int float check image images

def _h3_fields(m):
    h3 = m["h3"]
    fn = h3.MiniMaxH3PromptEnhancer.execute
    df = getattr(h3, "enhance_prompt", fn)
    tasks = st.opt(h3, "TASK_TYPE_LABELS", ["Ref2VA"])
    none_tpl, tpls = st.templates()
    vs, sb = st.load("visual_styles"), st.load("storyboard_director")
    styles = list(vs.style_options()) if vs else []
    f = [
        ("case_template", "T8 案例模板", "template", [none_tpl, *[t["label"] for t in tpls]], False),
        ("prompt", "視頻創意 / 提示詞", "multi", 4, False),
        ("task", "生成類型", "combo", tasks, next((t for t in tasks if str(t).startswith("T2VA")), tasks[0])),
        ("first", "首幀", "image", None, False),
        ("last", "尾幀", "image", None, False),
        ("pics", "參考圖（≤ 9 張）", "images", None, False),
        ("duration", "目標時長（秒）", "int", st.default(df, "duration_seconds", fallback=5), False),
        ("long", "長片 || 分段", "check", False, False),
        ("window", "分窗幀數", "combo", ["362", "294", "192", "141", "124"], "362"),
        ("shots", "鏡頭數量", "combo", st.opt(h3, "SHOT_COUNT_OPTIONS", ["AUTO"]), None),
        ("rewrite", "改寫模式", "combo", st.opt(h3, "REWRITE_MODES", ["strict", "balanced", "creative"]),
         st.default(df, "rewrite_mode", fallback="balanced")),
        ("lang", "輸出語言", "combo", st.opt(h3, "OUTPUT_LANGUAGES", ["中文", "English"]), "English"),
        ("words", "目標長度（0 = 自動）", "int", 0, True),
        ("preset", "MiniMax 官方場景 Skill", "combo", st.opt(h3, "CREATIVE_PRESET_OPTIONS", ["AUTO"]), True),
        ("director", "定向創作 Skill", "combo", st.opt(h3, "DIRECTOR_OPTIONS", ["关闭 / Off"]), True),
        ("quality", "輸出質量流程", "combo", st.opt(h3, "QUALITY_OPTIONS", ["关闭 / Off"]), True),
        ("creation", "動作編排", "combo", st.opt(h3, "CREATION_OPTIONS", ["原有编排 / Original"]), True),
        ("profile", "H3 核心 Skill 協議", "combo", st.opt(h3, "OFFICIAL_SKILL_PROFILES", ["现有兼容"]), True),
        ("pmode", "提示詞模式", "combo", st.opt(h3, "PROMPT_MODES", ["官方增强", "参考模板融合"]), True),
        ("ref_template", "參考模板", "multi", 2, True),
        ("ref_ctx", "參考素材補充", "multi", 2, True),
        ("constraints", "硬性要求", "multi", 2, True),
        ("vurls", "參考影片 URL", "multi", 2, True),
        ("seed", "seed", "int", 0, True),
    ]
    if styles:
        f += [("color", "色彩風格", "combo", styles, True), ("color_scope", "色彩範圍", "combo", list(vs.SCOPES), True),
              ("creator", "創作者風格", "combo", styles, True)]
    if sb:
        f.append(("storyboard", "分鏡導演", "combo", list(sb.STORYBOARD_OPTIONS), True))
    # node defaults for the combos
    out = []
    for k, lab, typ, o, adv in f:
        if typ == "combo" and adv is True:
            name = {"preset": "creative_preset", "quality": "quality_mode", "creation": "creation_mode",
                    "profile": "official_skill_profile", "pmode": "prompt_mode"}.get(k)
            d = st.default(fn, name, o) if name else (vs.NONE if styles and k in ("color", "creator") else o[0])
            out.append((k, lab, typ, o, True, d))
        elif typ == "combo":
            d = adv if adv not in (None, False, True) else (st.default(fn, "shot_count", o) if k == "shots" else o[0])
            out.append((k, lab, typ, o, False, d))
        else:
            out.append((k, lab, typ, o, adv, o if typ in ("int", "check") else None))
    return out


def _h3_run(m, prov, v, s):
    h3 = m["h3"]
    kw = dict(prompt=v["prompt"], task_type=v["task"], duration_seconds=int(v["duration"] or 5),
              shot_count=v["shots"], rewrite_mode=v["rewrite"], description_word_target=int(v["words"] or 0),
              output_language=v["lang"], official_skill_profile=v["profile"], prompt_mode=v["pmode"],
              reference_template=v["ref_template"], case_template=v["case_template"] or st.templates()[0],
              creative_preset=v["preset"], director_skill=v["director"], quality_mode=v["quality"],
              creation_mode=v["creation"], first_frame=st.image(v["first"]), last_frame=st.image(v["last"]),
              reference_images=st.gallery(v["pics"], 9), reference_context=v["ref_ctx"],
              constraints=v["constraints"], openai_video_urls=v["vurls"], seed=int(v["seed"] or 0))
    vs, sb = st.load("visual_styles"), st.load("storyboard_director")
    if vs and v.get("color") and v["color"] != vs.NONE:
        kw["color_style_config"] = vs.build_style_config("color", vs.ON, v["color"], v.get("color_scope") or vs.SCOPES[0])
    if vs and v.get("creator") and v["creator"] != vs.NONE:
        kw["creator_style_config"] = vs.build_style_config("creator", vs.ON, v["creator"])
    if sb and v.get("storyboard") and v["storyboard"] != sb.STORYBOARD_OFF:
        kw["storyboard_director_config"] = sb.build_storyboard_director_config(v["storyboard"])
    from h3panel import core
    win = int(v.get("window") or 362)
    if v.get("long") and core.frames_for(float(v["duration"] or 5)) > win:
        text = st.tb._t8_long(h3, kw, prov, {"seconds": v["duration"], "window": win}, v["prompt"], int(v["seed"] or 0))
        return [text]
    out = st.call(h3.MiniMaxH3PromptEnhancer.execute, **kw, **prov)
    return [str(x) for x in tuple(out)[:1]]


def _h3i_fields(m):
    c = m["h3i_c"]
    fn = m["h3i"].MiniMaxH3ImagePromptEnhancer.execute
    return [
        ("prompt", "創作 / 編輯需求", "multi", 4, False, None),
        ("task", "任務", "combo", list(c.TASKS), False, list(c.TASKS)[0]),
        ("ratio", "畫幅比例", "combo", ["auto", *c.T2I_RATIOS], False, "auto"),
        ("pics", "參考圖（編輯用，≤ 16）", "images", None, False, None),
        ("custom_ratio", "自訂比例 W:H", "text", "", True, ""),
        ("width", "寬（0 = 不用）", "int", 0, True, 0),
        ("height", "高（0 = 不用）", "int", 0, True, 0),
        ("words", "目標詞數（0 自動）", "int", 0, True, 0),
        ("locked", "逐字鎖定畫面文案", "multi", 2, True, None),
        ("corr", "最多追加糾正次數", "combo", ["1", "0"], True, "1"),
        ("seed", "seed", "int", 0, True, 0),
        ("tokens", "生成 Token（含思考）", "int", st.default(fn, "llm_max_tokens", fallback=16384), True,
         st.default(fn, "llm_max_tokens", fallback=16384)),
    ]


def _h3i_run(m, prov, v, s):
    h3i, c = m["h3i"], m["h3i_c"]
    out = st.call(h3i.MiniMaxH3ImagePromptEnhancer.execute, prompt=v["prompt"], task_type=v["task"],
                  aspect_ratio=(v["custom_ratio"] or "").strip() or v["ratio"], target_words=int(v["words"] or 0),
                  reference_images=st.gallery(v["pics"], 16) if v["task"] == c.EDIT else None,
                  locked_text=v["locked"], max_corrections=int(v["corr"]), seed=int(v["seed"] or 0),
                  width=int(v["width"] or 0), height=int(v["height"] or 0), llm_max_tokens=int(v["tokens"]), **prov)
    return [str(x) for x in tuple(out)[:4]]


NODES = [
    # name, needed module, fields, run, output labels, send-to tab mode
    ("MiniMax H3", "nodes", _h3_fields, _h3_run, ["enhanced_prompt"], "t2v"),
    ("H3 Image", "h3_image", _h3i_fields, _h3i_run, ["expanded_prompt", "aspect_ratio", "official_json", "report_json"], "img"),
]


# ================================================================ UI

class NodePage(ttk.Frame):
    """One node: scrolling form on the left, outputs + full request on the right."""

    def __init__(self, master, app, node) -> None:
        super().__init__(master)
        self.app, self.node = app, node
        self.name, _, self.fields_fn, self.run_fn, self.out_labels, self.send_mode = node
        self.vars: dict[str, object] = {}
        self.texts: dict[str, tk.Text] = {}
        self.files: dict[str, object] = {}
        self.busy = False
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left, right = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(left, weight=1)
        pw.add(right, weight=1)
        self._pw = pw
        pw.bind("<Configure>", self._sash_once, add="+")
        from h3panel.widgets import ScrollFrame
        sf = ScrollFrame(left)
        sf.pack(fill="both", expand=True)
        self.form = sf.inner
        self.form.columnconfigure(1, weight=1)
        bar = ttk.Frame(left, padding=(0, 6, 0, 0))
        bar.pack(fill="x")
        self.run_btn = ttk.Button(bar, text="▶ 運行優化", style="Accent.TButton", command=lambda: self.go(False))
        self.run_btn.pack(side="left")
        ttk.Button(bar, text="👁 預覽請求（不送出）", command=lambda: self.go(True)).pack(side="left", padx=6)
        self.msg = ttk.Label(left, text="", foreground="#666", wraplength=420, justify="left")
        self.msg.pack(fill="x", pady=(2, 0))
        self._outputs(right)
        self._build_form()

    def _sash_once(self, e) -> None:
        """Start the form at about 45 % of the width (once); the user can drag the divider afterwards."""
        if getattr(self, "_sashed", False) or e.width < 200:
            return
        self._sashed = True
        self._pw.after_idle(lambda: self._pw.sashpos(0, max(430, int(e.width * 0.45))))

    # ---- outputs
    def _outputs(self, parent) -> None:
        self.out_nb = ttk.Notebook(parent)
        self.out_nb.pack(fill="both", expand=True)
        self.outs = []
        for lab in [*self.out_labels, "送進 LLM 的完整內容"]:
            f = ttk.Frame(self.out_nb)
            txt = tk.Text(f, wrap="word", undo=True, font=("Microsoft JhengHei UI", 10))
            sb = ttk.Scrollbar(f, command=txt.yview)
            txt.configure(yscrollcommand=sb.set)
            txt.pack(side="left", fill="both", expand=True)
            sb.pack(side="left", fill="y")
            self.out_nb.add(f, text=lab)
            self.outs.append(txt)
        ob = ttk.Frame(parent, padding=(0, 6, 0, 0))
        ob.pack(fill="x")
        ttk.Button(ob, text="複製目前頁", command=self.copy).pack(side="left")
        if self.send_mode:
            self.send_to = tk.StringVar(value=self.send_mode)
            modes = ["t2v", "fl", "ref", "remake"] if self.send_mode != "img" else ["img"]
            ttk.Label(ob, text="　送到分頁").pack(side="left")
            ttk.Combobox(ob, textvariable=self.send_to, values=modes, width=8, state="readonly").pack(side="left", padx=4)
            ttk.Button(ob, text="→ 套用到提示詞框", command=self.send).pack(side="left")

    def copy(self) -> None:
        txt = self.outs[self.out_nb.index("current")]
        self.clipboard_clear()
        self.clipboard_append(txt.get("1.0", "end-1c"))
        self.msg.configure(text="已複製")

    def send(self) -> None:
        text = self.outs[0].get("1.0", "end-1c").strip()
        mode = self.send_to.get()
        for i, tab in enumerate(self.app.tabs):
            if getattr(tab, "mode", None) == mode and hasattr(tab, "prompt"):
                tab.prompt.delete("1.0", "end")
                tab.prompt.insert("1.0", text)
                self.app.nb.select(i)
                return
        self.msg.configure(text=f"找不到分頁 {mode}")

    # ---- form
    def _build_form(self) -> None:
        try:
            m = st.mods(dict(self.app.settings))
            fields = self.fields_fn(m)
        except Exception as e:  # noqa: BLE001
            ttk.Label(self.form, text=f"這個節點無法載入：{type(e).__name__}: {e}", foreground="#c00",
                      wraplength=520, justify="left").grid(row=0, column=0, columnspan=2, sticky="w")
            self.run_btn.configure(state="disabled")
            return
        saved = (self.app.settings.get("t8studio_forms") or {}).get(self.name, {})
        r, adv = 0, None
        for key, lab, typ, o, is_adv, d in fields:
            parent = self.form
            if is_adv and adv is None:
                self.adv_open = tk.BooleanVar(value=False)
                btn = ttk.Button(self.form, text="▸ 進階設定", style="Toolbutton")
                btn.grid(row=r, column=0, columnspan=2, sticky="w", pady=(6, 2))
                adv = ttk.Frame(self.form)
                adv.columnconfigure(1, weight=1)
                adv_row = r + 1

                def toggle(b=btn, a=adv, row=adv_row):
                    self.adv_open.set(not self.adv_open.get())
                    (a.grid(row=row, column=0, columnspan=2, sticky="ew") if self.adv_open.get() else a.grid_remove())
                    b.configure(text=("▾ " if self.adv_open.get() else "▸ ") + "進階設定")
                btn.configure(command=toggle)
                r += 2
                ar = 0
            if is_adv:
                parent, row = adv, ar
                ar += 1
            else:
                row = r
                r += 1
            ttk.Label(parent, text=lab, wraplength=150, justify="left").grid(row=row, column=0, sticky="nw",
                                                                             padx=(0, 8), pady=3)
            val = saved.get(key, d)
            if typ in ("combo", "template"):
                var = tk.StringVar(value=val if val in o else (d if d in o else (o[0] if o else "")))
                cb = FilterCombo(parent, textvariable=var, values=o)
                cb.grid(row=row, column=1, sticky="ew", pady=3)
                self.vars[key] = var
                if typ == "template":
                    cb.bind("<<ComboboxSelected>>", lambda e: self._tpl_info(), add="+")
                    self.tpl_info = ttk.Label(parent, text="", foreground="#666", wraplength=380, justify="left")
                    row2 = row + 1 if not is_adv else ar
                    self.tpl_info.grid(row=row2, column=1, sticky="w")
                    ub = ttk.Frame(parent)
                    ub.grid(row=row2 + 1, column=1, sticky="w")
                    ttk.Button(ub, text="↙ 推薦輸入套用到提示詞", command=self._tpl_use).pack(side="left")
                    if is_adv:
                        ar += 2
                    else:
                        r += 2
            elif typ == "multi":
                t = tk.Text(parent, height=int(o or 3), wrap="word", undo=True, font=("Microsoft JhengHei UI", 10))
                t.grid(row=row, column=1, sticky="ew", pady=3)
                t.insert("1.0", saved.get(key, "") or "")
                self.texts[key] = t
            elif typ == "check":
                var = tk.BooleanVar(value=bool(val))
                ttk.Checkbutton(parent, variable=var).grid(row=row, column=1, sticky="w")
                self.vars[key] = var
            elif typ in ("int", "float"):
                var = tk.StringVar(value=str(val if val is not None else 0))
                ttk.Spinbox(parent, textvariable=var, from_=-1, to=10 ** 9, width=12,
                            increment=1 if typ == "int" else 0.1).grid(row=row, column=1, sticky="w", pady=3)
                self.vars[key] = var
            elif typ == "image":
                w = FileField(parent, "image", self.app.t)
                w.grid(row=row, column=1, sticky="ew", pady=3)
                self.files[key] = w
            elif typ == "images":
                w = FileList(parent, "image", self.app.t)
                w.grid(row=row, column=1, sticky="ew", pady=3)
                self.files[key] = w
            else:
                var = tk.StringVar(value=str(val or ""))
                ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", pady=3)
                self.vars[key] = var
        if "case_template" in self.vars:
            self._tpl_info()

    def _tpl_info(self) -> None:
        info, rec, _ = st.template_info(self.vars["case_template"].get(), self._prompt_text())
        self.tpl_info.configure(text=info[:600])
        self._tpl_rec = rec

    def _tpl_use(self) -> None:
        rec = getattr(self, "_tpl_rec", "")
        if rec and "prompt" in self.texts:
            self.texts["prompt"].delete("1.0", "end")
            self.texts["prompt"].insert("1.0", rec)

    def _prompt_text(self) -> str:
        t = self.texts.get("prompt") or self.texts.get("idea") or self.texts.get("music_idea")
        return t.get("1.0", "end-1c") if t else ""

    def values(self) -> dict:
        v = {k: var.get() for k, var in self.vars.items()}
        v.update({k: t.get("1.0", "end-1c").strip() for k, t in self.texts.items()})
        v.update({k: w.get() for k, w in self.files.items()})
        return v

    # ---- run
    def go(self, dry: bool) -> None:
        if self.busy:
            return
        v = self.values()
        forms = dict(self.app.settings.get("t8studio_forms") or {})
        forms[self.name] = {k: x for k, x in v.items() if k not in self.files}
        self.app.settings["t8studio_forms"] = forms
        self.app.settings.save()
        s = dict(self.app.settings)
        self.busy = True
        self.run_btn.configure(state="disabled")
        self.msg.configure(text="預覽中…" if dry else "生成中…（可切換到其他分頁）", foreground="#06c")

        def work():
            try:
                res, req = st.run(s, lambda m, prov: self.run_fn(m, prov, v, s), dry=dry)
                err = ""
            except Exception as e:  # noqa: BLE001
                res, req, err = None, "", (self.app.t(str(e)) if str(e).startswith("t8_") else f"{type(e).__name__}: {e}")
            box.append((res, req, err))
        box: list = []                                  # worker → Tk thread (polled, never touched by the worker)
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if box:
                self._done(*box[0], dry)
            else:
                self.after(150, poll)
        self.after(150, poll)

    def _done(self, res, req, err, dry) -> None:
        self.busy = False
        self.run_btn.configure(state="normal")
        last = self.outs[-1]
        last.delete("1.0", "end")
        last.insert("1.0", req or "")
        if err:
            self.msg.configure(text="失敗", foreground="#c00")
            messagebox.showerror(self.name, err, parent=self)
            return
        if dry:
            self.out_nb.select(len(self.outs) - 1)
            self.msg.configure(text="已預覽（沒有送出）", foreground="#080")
            return
        for txt, val in zip(self.outs, res or []):
            txt.delete("1.0", "end")
            txt.insert("1.0", val)
        self.out_nb.select(0)
        self.msg.configure(text="完成", foreground="#080")


T8_FIELDS = [   # (key, type, options) — labels / hints come from the locale (s_<key>, s_<key>_hint)
    ("t8_node_dir", "dir", None), ("t8_engine", "combo", ["auto", "official", "t8"]),
    ("t8_language", "combo", ["中文", "English"]),
    ("t8_rewrite", "combo", ["strict", "balanced", "creative"]),
]


class T8Settings(ttk.Frame):
    """T8 node folder + OpenAI-compatible API (llama_on_demand for local GGUF). Used by every 優化提示詞 button."""

    def __init__(self, master, app, on_saved) -> None:
        super().__init__(master, padding=(10, 6))
        self.app, self.t, self.on_saved = app, app.t, on_saved
        self.vars: dict[str, tk.StringVar] = {}
        self.columnconfigure(1, weight=1, minsize=320)
        for r, (key, typ, o) in enumerate(T8_FIELDS):
            ttk.Label(self, text=self.t("s_" + key)).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
            var = tk.StringVar(value=str(app.settings.get(key, "") or ""))
            self.vars[key] = var
            if typ == "combo":
                ttk.Combobox(self, textvariable=var, values=o, width=12, state="readonly").grid(row=r, column=1, sticky="w")
            else:
                ttk.Entry(self, textvariable=var, show="•" if typ == "password" else "").grid(row=r, column=1, sticky="ew")
            if typ == "dir":
                ttk.Button(self, text="…", width=3, command=lambda v=var: v.set(filedialog.askdirectory() or v.get())
                           ).grid(row=r, column=2, padx=4)
            ttk.Label(self, text=self.t("s_" + key + "_hint"), foreground="#888", wraplength=520,
                      justify="left").grid(row=r, column=3, sticky="w", padx=6, pady=2)
        r = len(T8_FIELDS)
        ttk.Label(self, text=self.t("t8_note"), foreground="#666", wraplength=900, justify="left").grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(8, 0))
        bar = ttk.Frame(self)
        bar.grid(row=r + 1, column=0, columnspan=4, sticky="w", pady=(10, 0))
        ttk.Button(bar, text=self.t("apply"), style="Accent.TButton", command=self.apply).pack(side="left")
        ttk.Button(bar, text=self.t("t8_test"), command=self.test).pack(side="left", padx=6)
        self.msg = ttk.Label(bar, text="")
        self.msg.pack(side="left", padx=6)

    def apply(self) -> None:
        s = self.app.settings
        for k, var in self.vars.items():
            s[k] = var.get().strip().strip('"')
        if not s.get("t8_node_dir"):
            from h3panel import t8_bridge
            s["t8_node_dir"] = t8_bridge.find_node_dir(s)
            self.vars["t8_node_dir"].set(s["t8_node_dir"])
        s.save()
        self.msg.configure(text=self.t("applied"), foreground="#080")
        self.after(10, self.on_saved)

    def use_lod(self) -> None:
        from h3panel import t8_bridge
        cfg = t8_bridge.lod_config()
        self.vars["t8_api_base"].set(t8_bridge.lod_base(cfg) + "/v1")
        self.vars["t8_api_model"].set(cfg.get("default_model") or "")
        self.vars["t8_api_key"].set(cfg.get("api_key") or "")
        self.apply()

    def open_lod(self) -> None:
        import webbrowser
        from h3panel import t8_bridge
        port = t8_bridge.lod_config().get("listen_port", 1235)
        t8_bridge.lod_ensure(t8_bridge.lod_base() + "/v1", wait=8)
        webbrowser.open(f"http://127.0.0.1:{port}/")

    def test(self) -> None:
        from h3panel import t8_bridge
        self.msg.configure(text=self.t("enhancing"), foreground="#06c")
        box: list = []

        def work():
            try:
                box.append(t8_bridge.node_info(dict(self.app.settings)))
            except Exception as e:  # noqa: BLE001
                box.append(f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not box:
                return self.after(150, poll)
            info = box[0]
            self.msg.configure(text="")
            self.app.show_text("T8", self.t(info) if info in self.t.base else info)
        self.after(150, poll)


class T8StudioTab(ttk.Frame):
    def __init__(self, master, app) -> None:
        super().__init__(master)
        self.app = app
        self.t = app.t
        top = ttk.Frame(self, padding=(4, 4))
        top.pack(fill="x")
        self.cfg_btn = ttk.Button(top, style="Toolbutton", command=self._toggle_cfg)
        self.cfg_btn.pack(side="left")
        self.info = ttk.Label(top, text="", foreground="#666")
        self.info.pack(side="left", padx=8)
        ttk.Button(top, text="↻ 重新載入", command=self.rebuild).pack(side="right")
        ttk.Button(top, text="API 設定…", command=self.goto_settings).pack(side="right", padx=6)
        self.settings_page = T8Settings(self, self.app, self.rebuild)
        self.cfg_open = tk.BooleanVar(value=not self.app.settings.get("t8_node_dir"))
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self._toggle_cfg(init=True)
        self.built = False
        self.bind("<Map>", lambda e: self._lazy(), add="+")

    def _toggle_cfg(self, init: bool = False) -> None:
        if not init:
            self.cfg_open.set(not self.cfg_open.get())
        if self.cfg_open.get():
            self.settings_page.pack(fill="x", before=self.nb)
        else:
            self.settings_page.pack_forget()
        self.cfg_btn.configure(text=("▾ " if self.cfg_open.get() else "▸ ") + self.t("sec_t8"))

    def on_api_changed(self) -> None:
        s = self.app.settings
        from h3panel import core
        self.info.configure(text=f"API：{core.api_active(s)}　{s.get('t8_api_base') or '-'}　"
                                 f"模型：{s.get('t8_api_model') or 'AUTO'}　（切換：視窗最下方）")

    def goto_settings(self) -> None:
        for i, tab in enumerate(self.app.tabs):
            if type(tab).__name__ == "SettingsTab":
                self.app.nb.select(i)

    def _lazy(self) -> None:
        if not self.built:
            self.built = True
            self.after(50, self.rebuild)

    def rebuild(self) -> None:
        for t in self.nb.tabs():
            self.nametowidget(t).destroy()
        s = dict(self.app.settings)
        self.on_api_changed()
        try:
            st.mods(s)
        except Exception as e:  # noqa: BLE001
            msg = ttk.Frame(self.nb)
            ttk.Label(msg, text=(self.t(str(e)) if str(e).startswith("t8_") else str(e)), foreground="#c00",
                      wraplength=900, justify="left").pack(anchor="nw", padx=12, pady=12)
            self.nb.add(msg, text="T8 節點")
            self.cfg_open.set(False)
            self._toggle_cfg()
            return
        for node in NODES:
            if node[1] != "nodes" and st.load(node[1]) is None:
                continue                                    # this node version has no such sub-node
            self.nb.add(NodePage(self.nb, self.app, node), text=node[0])


def build(parent, app):
    tab = T8StudioTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
