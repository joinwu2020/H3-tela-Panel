# -*- coding: utf-8 -*-
"""RefMod compiler: `tela refmod` bakes pictures / a clip / a voice into a reusable latent (.safetensors in
models/refmods). Use the result in the Multi-ref and Viggle tabs (RefMod field). Same flags as Tela-H3-Studio v0.4.8."""
import re
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from h3panel import core
from h3panel.widgets import FileList, open_path

ORDER = 47
TITLE_KEY = "tab_refmod"


class RefModTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        self.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(self, text=self.t("rm_hint"), foreground="#666", wraplength=900, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
        r += 1
        ttk.Label(self, text=self.t("rm_items")).grid(row=r, column=0, sticky="nw", padx=(0, 8))
        self.items = FileList(self, "media", self.t)
        self.items.grid(row=r, column=1, sticky="ew", pady=3)
        r += 1
        self.name = tk.StringVar()
        self.concept = tk.StringVar(value="character")
        self.desc = tk.StringVar()
        self.dtype = tk.StringVar(value="bf16")
        for key, w in (("rm_name", ttk.Entry(self, textvariable=self.name, width=30)),
                       ("rm_concept", ttk.Combobox(self, textvariable=self.concept, state="readonly", width=14,
                                                  values=["character", "object", "scene", "motion", "audio"])),
                       ("rm_desc", ttk.Entry(self, textvariable=self.desc)),
                       ("rm_dtype", ttk.Combobox(self, textvariable=self.dtype, state="readonly", width=8,
                                                values=["bf16", "f16", "f32"]))):
            ttk.Label(self, text=self.t(key)).grid(row=r, column=0, sticky="w", padx=(0, 8))
            w.grid(row=r, column=1, sticky="ew" if key == "rm_desc" else "w", pady=3)
            r += 1
        bar = ttk.Frame(self)
        bar.grid(row=r, column=1, sticky="w", pady=6)
        self.btn = ttk.Button(bar, text=self.t("rm_build"), command=self.build)
        self.btn.pack(side="left")
        ttk.Button(bar, text=self.t("rm_open_dir"), command=lambda: open_path(str(self.rdir()))).pack(side="left", padx=6)
        self.msg = ttk.Label(bar, text="", foreground="#06c")
        self.msg.pack(side="left", padx=8)
        r += 1
        self.log = tk.Text(self, height=12, bg="#111", fg="#ddd", font=("Consolas", 9))
        self.log.grid(row=r, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        self.rowconfigure(r, weight=1)

    def rdir(self) -> Path:
        d = core.models_dir(self.app.settings) / "refmods"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def build(self):
        items = self.items.get()
        name = re.sub(r"[^\w.-]+", "_", self.name.get().strip()).strip("._")
        if not items or not name:
            self.msg.configure(text=self.t("rm_need"), foreground="#c00")
            return
        s = self.app.settings
        cmd = [core.tela_exe(s), "refmod", "--models", core.ascii_path(str(core.models_dir(s)), s)]
        if s.get("text_encoder"):
            cmd += ["--text-encoder", s["text_encoder"]]
        for it in items:
            p = core.ascii_path(it, s)
            ext = Path(it).suffix.lower()
            cmd += ["--ref", p if ext in core.EXT["video"] + core.EXT["audio"] else p + ":1mp"]
        cmd += ["--concept", self.concept.get()]
        if self.desc.get().strip():
            cmd += ["--description", self.desc.get().strip()]
        cmd += ["--dtype", self.dtype.get(), "--name", name, "-o", name]
        self.btn.configure(state="disabled")
        self.msg.configure(text=self.t("rm_running"), foreground="#06c")
        self.log.delete("1.0", "end")
        self.log.insert("end", " ".join(cmd) + "\n\n")

        def work():
            exe = Path(cmd[0])
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=core.TELA_FLAGS, env=core.tela_env(),
                                     cwd=str(exe.parent) if exe.is_file() else None)
                core._read_lines(p.stdout, lambda ln: self.app.call_soon(lambda ln=ln: self.log.insert("end", ln + "\n")))
                rc = p.wait()
            except Exception as e:  # noqa: BLE001
                rc, err = -1, str(e)
                self.app.call_soon(lambda: self.log.insert("end", err + "\n"))
            ok = rc == 0
            self.app.call_soon(lambda: (self.btn.configure(state="normal"),
                                        self.msg.configure(text=self.t("rm_ok" if ok else "rm_fail"),
                                                           foreground="#080" if ok else "#c00")))

        threading.Thread(target=work, daemon=True).start()


def build(parent, app):
    tab = RefModTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
