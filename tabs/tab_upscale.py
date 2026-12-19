# -*- coding: utf-8 -*-
"""Upscale tab (tela ≥ 0.5.19): standalone 2D / 3D upscaling of existing videos or images.

    tela render -i clip.mp4 --upscaler relayvsr:x2[:detail=…][:interval=…] [--vram-budget 3gb] -o clip_2x.mp4
    tela render -i clip.mp4 --upscaler seedvr2[-7b]:x2[:quant=bf16][:color-fix=…] -o …

Original FPS and audio are kept. One queue job per file. Chained upscale after generation is the "放大"
option inside each generation tab's settings."""
import tkinter as tk
from tkinter import messagebox, ttk

from h3panel import core
from h3panel.widgets import FileList

ORDER = 48
TITLE_KEY = "tab_upscale"

MODELS = ["relayvsr", "seedvr2", "seedvr2-7b"]


class UpscaleTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        self.columnconfigure(1, weight=1)
        st = dict(app.settings.get("upscale_form") or {})
        self.v = {k: tk.StringVar(value=str(st.get(k, d))) for k, d in (
            ("model", "relayvsr"), ("scale", "x2"), ("detail", "1.0"), ("interval", "15"), ("quant", "auto"),
            ("color_fix", "lab"), ("vram", "auto"))}
        r = 0
        ttk.Label(self, text=self.t("up_hint"), foreground="#666", wraplength=1000, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
        r += 1
        ttk.Label(self, text=self.t("up_files")).grid(row=r, column=0, sticky="nw", padx=(0, 8))
        self.files = FileList(self, "upmedia", self.t)
        self.files.grid(row=r, column=1, columnspan=2, sticky="nsew", pady=3)
        self.rowconfigure(r, weight=1)
        r += 1
        self.rows = {}

        def row(key, widget, hint_key=None):
            nonlocal r
            lab = ttk.Label(self, text=self.t("up_" + key))
            lab.grid(row=r, column=0, sticky="w", padx=(0, 8))
            widget.grid(row=r, column=1, sticky="w", pady=3)
            hint = ttk.Label(self, text=self.t(hint_key) if hint_key else "", foreground="#888")
            hint.grid(row=r, column=2, sticky="w", padx=6)
            self.rows[key] = (lab, widget, hint)
            r += 1

        cb = lambda key, vals, w=14: ttk.Combobox(self, textvariable=self.v[key], values=vals,  # noqa: E731
                                                   state="readonly", width=w)
        from h3panel.widgets import FilterCombo
        row("model", FilterCombo(self, textvariable=self.v["model"], values=MODELS, width=14), "up_model_hint")
        row("scale", cb("scale", ["x2", "x4", "x1"], 6), "up_scale_hint")
        row("detail", ttk.Spinbox(self, textvariable=self.v["detail"], from_=0, to=1, increment=0.05, width=8),
            "up_detail_hint")
        row("interval", ttk.Spinbox(self, textvariable=self.v["interval"], from_=1, to=120, width=8), "up_interval_hint")
        row("quant", cb("quant", ["auto", "bf16"], 8), "up_quant_hint")
        row("color_fix", cb("color_fix", ["lab", "wavelet", "adain", "off"], 10), "up_color_fix_hint")
        row("vram", cb("vram", ["auto", "3gb", "6gb", "8gb", "12gb", "16gb"], 8), "up_vram_hint")
        self.cmd = ttk.Label(self, text="", foreground="#06c", font=("Consolas", 9))
        self.cmd.grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
        r += 1
        bf = ttk.Frame(self)
        bf.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        ttk.Button(bf, text=self.t("submit"), command=self.submit, style="Accent.TButton").pack(side="right")
        from h3panel.widgets import stop_button
        stop_button(bf, self.app).pack(side="right", padx=(0, 6))
        for var in self.v.values():
            var.trace_add("write", lambda *_: self.refresh())
        self.refresh()

    def spec(self) -> tuple[str, list[str]]:
        m = self.v["model"].get()
        parts = [m, self.v["scale"].get()]
        if m == "relayvsr":
            try:
                d = max(0.0, min(1.0, float(self.v["detail"].get())))
            except ValueError:
                d = 1.0
            if abs(d - 1) > 1e-6:
                parts.append(f"detail={d:g}")
            if self.v["interval"].get().strip() not in ("", "15"):
                parts.append(f"interval={int(float(self.v['interval'].get()))}")
        else:
            if self.v["quant"].get() == "bf16":
                parts.append("quant=bf16")
            if self.v["color_fix"].get() != "lab":
                parts.append(f"color-fix={self.v['color_fix'].get()}")
        extra = [] if self.v["vram"].get() == "auto" else ["--vram-budget", self.v["vram"].get()]
        return ":".join(parts), extra

    def refresh(self):
        relay = self.v["model"].get() == "relayvsr"
        for key, show in (("detail", relay), ("interval", relay), ("quant", not relay), ("color_fix", not relay)):
            for w in self.rows[key]:
                (w.grid if show else w.grid_remove)()
        try:
            spec, extra = self.spec()
            self.cmd.configure(text="tela render -i <file> --upscaler " + spec + (" " + " ".join(extra) if extra else ""))
        except ValueError:
            pass

    def submit(self):
        files = self.files.get()
        if not files:
            return messagebox.showerror(self.t("tab_upscale"), self.t("err_upscale_src"), parent=self)
        self.app.settings["upscale_form"] = {k: v.get() for k, v in self.v.items()}
        self.app.settings.save()
        spec, extra = self.spec()
        for f in files:
            try:
                self.app.queue.submit_upscale(f, spec, extra)
            except core.JobError as e:
                messagebox.showerror(self.t("tab_upscale"), self.t(str(e)), parent=self)
                return
        self.app.status(self.t("up_queued", n=len(files)))


def build(parent, app):
    tab = UpscaleTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
