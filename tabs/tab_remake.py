# -*- coding: utf-8 -*-
"""Viggle Remake: replace the person in a video (swap) or edit a video (edit). Fields: h3panel.core.MODES["remake"].

edit is keyframe-guided (tela needs at least one picture): grab a frame of the guide here, edit that frame in the
Image tab, then add the edited picture back with --pins <that frame>."""
import subprocess
import time
from pathlib import Path
from tkinter import messagebox, ttk

from h3panel import core
from h3panel.widgets import ModeForm

ORDER = 45
TITLE_KEY = "tab_remake"


def build(parent, app):
    t = app.t
    bar = ttk.Frame(parent, padding=(8, 6, 8, 0))
    bar.pack(fill="x")
    form = ModeForm(parent, app, "remake")
    form.pack(fill="both", expand=True)
    ttk.Label(bar, text=t("rm_edit_flow"), foreground="#666", wraplength=820, justify="left").pack(side="left")

    def grab(send_to_image: bool):
        guide = form.widgets["guide"].get()
        if not guide or not Path(guide).is_file():
            return messagebox.showerror(t("tab_remake"), t("err_remake_guide"), parent=form)
        ff = core._ff_tool("ffmpeg", app.settings)
        if not ff:
            return messagebox.showerror(t("tab_remake"), "ffmpeg not found", parent=form)
        try:
            start = float(form.widgets["start"].get() or 0)
        except ValueError:
            start = 0.0
        d = core.DATA / "frames"
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"{Path(guide).stem[:40]}_f0_{time.strftime('%H%M%S')}.png"
        r = subprocess.run([ff, "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", guide, "-frames:v", "1", str(out)],
                           capture_output=True, text=True, creationflags=core.NOWIN)
        if r.returncode != 0 or not out.is_file():
            return messagebox.showerror(t("tab_remake"), r.stderr[-800:] or "ffmpeg failed", parent=form)
        if send_to_image:                       # edit this frame in the Image tab (H3-Image with <Picture 1>)
            img = next((x for x in app.tabs if getattr(x, "mode", None) == "img"), None)
            if img is not None:
                img.widgets["pics"].set([str(out)])
                app.nb.select(app.tabs.index(img))
                app.status(t("rm_frame_to_image", name=out.name))
                return
        form.widgets["pics"].set(form.widgets["pics"].get() + [str(out)])
        app.status(t("rm_frame_added", name=out.name))

    ttk.Button(bar, text=t("rm_grab_to_image"), command=lambda: grab(True)).pack(side="right")
    ttk.Button(bar, text=t("rm_grab_here"), command=lambda: grab(False)).pack(side="right", padx=6)
    return form
