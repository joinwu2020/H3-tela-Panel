# -*- coding: utf-8 -*-
"""Tools: launch any .py / .pyw / .bat placed in the plugins/ folder (your other scripts)."""
import os
import subprocess
import sys
from tkinter import ttk

from h3panel import core

ORDER = 70
TITLE_KEY = "tab_tools"


class ToolsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        ttk.Label(self, text=self.t("tools_hint", path=str(core.PLUGINS)), foreground="#666").pack(anchor="w")
        self.box = ttk.Frame(self)
        self.box.pack(fill="both", expand=True, pady=8)
        ttk.Button(self, text=self.t("refresh"), command=self.render).pack(anchor="w")
        self.render()

    def render(self):
        for w in self.box.winfo_children():
            w.destroy()
        items = core.plugins()
        if not items:
            ttk.Label(self.box, text=self.t("tools_empty")).pack(anchor="w")
        for p in items:
            row = ttk.Frame(self.box)
            row.pack(fill="x", pady=2)
            ttk.Button(row, text=self.t("run"), width=8, command=lambda p=p: self.run(p)).pack(side="left")
            ttk.Label(row, text=p.name).pack(side="left", padx=8)

    def run(self, p):
        if p.suffix.lower() == ".bat":
            subprocess.Popen(["cmd", "/c", "start", "", str(p)], cwd=str(p.parent))
            return
        exe = sys.executable
        if p.suffix.lower() == ".pyw" and os.name == "nt":
            exe = exe.replace("python.exe", "pythonw.exe")
        subprocess.Popen([exe, str(p)], cwd=str(p.parent))


def build(parent, app):
    tab = ToolsTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab
