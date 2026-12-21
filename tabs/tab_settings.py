# -*- coding: utf-8 -*-
"""Settings. 套用 writes data/settings.json at once; every job builds a fresh tela command, so the next job uses it."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from h3panel import core, widgets

ORDER = 60
TITLE_KEY = "tab_settings"

# (key, type, options)
SECTIONS = [
    ("sec_tela", [
        ("tela_exe", "file"), ("models_dir", "dir"), ("output_dir", "dir"), ("input_dir", "dir"),
        ("text_encoder", "text"), ("vram_budget", "combo", ["auto", "16gb", "20gb", "24gb", "28gb"]),
        ("spark", "combo", ["on", "off"]), ("crf", "int"), ("extra_args", "text"),
        ("engine", "combo", ["serve", "render"]), ("preview", "combo", ["on", "auto", "vae", "linear", "off"]), ("preview_fps", "combo", ["", "6", "12", "24", "full"]),
        ("vae_dec", "combo", ["int8", "fp16", "int8:bf16", "int4"]), ("text_quant", "combo", ["auto", "int8", "w4a8", "w4a16", "nvfp4a8", "bf16"]),
        ("refiner_residency", "combo", ["auto", "host"]), ("spark_reblock", "combo", ["auto", "on", "off"]), ("spectral", "combo", ["off", "on", "speed"]), ("video_codec", "combo", ["libx264", "h264_nvenc", "auto"]), ("video_preset", "combo", ["", "p1", "p2", "p3", "p4", "p5", "p6", "p7", "veryfast", "medium", "slow"]), ("cuda_graph", "combo", ["off", "auto", "on"]), ("metadata", "combo", ["embed", "sidecar", "none"]), ("serve_idle_min", "int"), ("tela_port", "port"),
    ]),
]
FIELDS = [f for _, fs in SECTIONS for f in fs]
INTS = ("crf", "serve_idle_min", "tela_port")


class SettingsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app, self.t = app, app.t
        self.vars: dict[str, tk.StringVar] = {}
        # scrollable body
        canvas = tk.Canvas(self, highlightthickness=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        body = ttk.Frame(canvas, padding=12)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")
                        if str(e.widget).startswith(str(self)) else None)

        for sec, fields in SECTIONS:
            box = ttk.LabelFrame(body, text=self.t(sec), padding=10)
            box.pack(fill="x", pady=(0, 10))
            box.columnconfigure(1, weight=1, minsize=300)
            for r, f in enumerate(fields):
                self._row(box, r, f)

        lang = ttk.LabelFrame(body, text=self.t("s_language"), padding=10)
        lang.pack(fill="x")
        self.lang = tk.StringVar(value=app.settings.get("language", "zh-TW"))
        ttk.Combobox(lang, textvariable=self.lang, values=core.I18n.languages(), state="readonly", width=10).pack(side="left")
        ttk.Label(lang, text=self.t("s_language_hint"), foreground="#888").pack(side="left", padx=8)

        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(14, 0))
        ttk.Button(bar, text=self.t("apply"), style="Accent.TButton", command=self.apply).pack(side="left")
        ttk.Button(bar, text=self.t("check_env"), command=self.check).pack(side="left", padx=8)
        self.msg = ttk.Label(bar, text="")
        self.msg.pack(side="left", padx=8)

    def _row(self, box, r, f):
        key, typ = f[0], f[1]
        ttk.Label(box, text=self.t("s_" + key)).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
        var = tk.StringVar(value=str(self.app.settings.get(key, "")))
        self.vars[key] = var
        if typ == "combo":
            ttk.Combobox(box, textvariable=var, values=f[2], width=12).grid(row=r, column=1, sticky="w")
        elif typ in ("int", "port"):
            lo, hi = (1024, 65535) if typ == "port" else (0, 999)
            ttk.Spinbox(box, textvariable=var, from_=lo, to=hi, width=8).grid(row=r, column=1, sticky="w")
        elif key == "text_encoder":                  # same type-to-filter picker as the other model fields
            from h3panel.widgets import FilterCombo
            cb = FilterCombo(box, textvariable=var, free_text=True)
            cb.bind("<FocusIn>", lambda e, c=cb: c.set_all(sorted(
                p.name for p in (core.models_dir(self.app.settings) / "text_encoders").glob("*.safetensors"))), add="+")
            cb.grid(row=r, column=1, sticky="ew")
        else:
            e = ttk.Entry(box, textvariable=var, show="•" if typ == "password" else "")
            e.grid(row=r, column=1, sticky="ew")
            widgets.enable_drop(e, lambda ps, v=var: v.set(ps[0]) if ps else None)
            if typ in ("file", "dir"):
                ttk.Button(box, text="…", width=3, command=lambda v=var, k=typ: self.browse(v, k)).grid(row=r, column=2, padx=4)
        ttk.Label(box, text=self.t("s_" + key + "_hint"), foreground="#888", wraplength=560,
                  justify="left").grid(row=r, column=3, sticky="w", padx=6, pady=2)


    def browse(self, var, kind):
        p = filedialog.askdirectory() if kind == "dir" else filedialog.askopenfilename(filetypes=[("exe", "*.exe"), ("*", "*.*")])
        if p:
            var.set(p)


    def apply(self):
        s = self.app.settings
        for k, var in self.vars.items():
            val = var.get().strip().strip('"')
            s[k] = int(val) if k in INTS and val.isdigit() else val
        lang_changed = s.get("language") != self.lang.get()
        s["language"] = self.lang.get()
        if not s.get("models_dir"):
            core.models_dir(s)                     # empty = auto-detect again
            self.vars["models_dir"].set(s.get("models_dir", ""))
        s.save()
        self.app.refresh_title()          # tela.exe may have changed → re-read its version
        widgets.INITIAL_DIR["path"] = s.get("input_dir") or ""
        ok = core.load_json(core.SETTINGS_FILE, {}) == dict(s)        # read back: what you see is what will be used
        if ok and self.app.queue.serve.alive() and not self.app.queue.current:
            self.app.queue.release()          # loaded with old settings: unload, next job starts fresh
        self.msg.configure(text=self.t("applied") if ok else self.t("apply_failed"), foreground="#080" if ok else "#c00")
        for tab in self.app.tabs:
            if hasattr(tab, "refresh_models"):
                tab.refresh_models(True)
        if lang_changed:
            messagebox.showinfo(self.t("app_title"), self.t("restart_for_language"))

    def check(self):
        s = self.app.settings
        exe = core.tela_exe(s)
        m = core.scan_models(s, refresh=True)
        self.vars["models_dir"].set(s.get("models_dir", ""))
        lines = [f"tela: {exe}", f"models: {core.models_dir(s)}",
                 self.t("found_models", ck=len(m["checkpoints"]), lo=len(m["loras"])),
                 f"tkinterdnd2: {'OK' if widgets.HAS_DND else self.t('no_dnd')}"]
        try:
            lines += ["", "tela doctor:", core.run_tela([exe, "doctor"])[-3000:]]
        except Exception as e:  # noqa: BLE001
            lines += ["", f"tela doctor: {e}"]
        self.app.show_text(self.t("check_env"), "\n".join(lines))



def build(parent, app):
    tab = SettingsTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
