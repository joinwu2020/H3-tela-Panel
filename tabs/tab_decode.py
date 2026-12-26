# -*- coding: utf-8 -*-
"""Latent join tab (tela >= 0.6.0): `tela decode a.safetensors b.safetensors ... -o out.mp4`.

Segments come from the generation tabs with "keep latent" ticked. The frames a segment took over from the previous
one (--extend) are found and removed by tela, then everything is decoded once: no re-encode between segments."""
import tkinter as tk
from tkinter import messagebox, ttk

from h3panel import core
from h3panel.widgets import FileList

ORDER = 49
TITLE_KEY = "tab_decode"


class DecodeTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        self.columnconfigure(1, weight=1)
        self.overlap = tk.StringVar(value="auto")
        self.latent = tk.BooleanVar(value=False)
        ttk.Label(self, text=self.t("dec_hint"), foreground="#666", wraplength=1000, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(self, text=self.t("dec_files")).grid(row=1, column=0, sticky="nw", padx=(0, 8))
        self.files = FileList(self, "latent", self.t, on_change=self.refresh)
        self.files.grid(row=1, column=1, sticky="nsew", pady=3)
        self.rowconfigure(1, weight=1, minsize=160)
        self.seg_info = ttk.Label(self, text="", foreground="#06c", justify="left")
        self.seg_info.grid(row=2, column=1, sticky="w")
        ttk.Label(self, text=self.t("dec_overlap")).grid(row=3, column=0, sticky="w", padx=(0, 8))
        f = ttk.Frame(self)
        f.grid(row=3, column=1, sticky="w", pady=3)
        ttk.Combobox(f, textvariable=self.overlap, values=["auto", "5", "22", "39", "56", "90", "141"], width=8).pack(side="left")
        ttk.Label(f, text=self.t("dec_overlap_hint"), foreground="#888").pack(side="left", padx=6)
        ttk.Checkbutton(self, text=self.t("dec_latent"), variable=self.latent).grid(row=4, column=1, sticky="w", pady=3)

    def refresh(self):
        if not hasattr(self, "seg_info"):                 # the list calls this once while it is being built
            return
        lines = []
        for p in self.files.get():
            i = core.latent_info(p)
            lines.append(core.Path(p).name + "  " + (f"{i['w']}x{i['h']} · {i['frames']}f · {i['frames'] / core.FPS:.1f}s"
                                                    + ("" if i["audio"] else " · " + self.t("dec_silent"))
                                                    if i else self.t("dec_bad")))
        self.seg_info.configure(text="\n".join(lines))

    def show_cmd(self):
        s = self.app.settings
        segs = [core.ascii_path(p, s) for p in self.files.get()] or ["<seg1.safetensors>", "<seg2.safetensors>"]
        if self.overlap.get() != "auto":
            segs = segs[:1] + [x + ":overlap=" + self.overlap.get() for x in segs[1:]]
        out = core.output_dir(s) / ("join.safetensors" if self.latent.get() else "join.mp4")
        self.app.show_text(self.t("show_cmd"), core.command_preview(core.decode_command(segs, str(out), s)))

    def submit(self):
        try:
            self.app.queue.submit_decode(self.files.get(), self.overlap.get(), self.latent.get())
        except core.JobError as e:
            messagebox.showerror(self.t("tab_decode"), core.error_text(self.t, e), parent=self)
            return
        self.app.status(self.t("dec_queued"))


def build(parent, app):
    tab = DecodeTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
