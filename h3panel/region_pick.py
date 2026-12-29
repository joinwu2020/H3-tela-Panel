# -*- coding: utf-8 -*-
"""Pick a part of a picture by dragging a rectangle."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from PIL import Image, ImageOps, ImageTk


class RegionPicker(tk.Toplevel):
    """on_done(path, (x0, y0, x1, y1) in 0..1, redraw)"""

    def __init__(self, master, t: Callable, title: str, sources: list[tuple[str, str]], on_done: Callable) -> None:
        super().__init__(master)
        self.t, self.sources, self.on_done = t, sources, on_done
        self.title(title)
        self.transient(master.winfo_toplevel())
        self.box, self._down, self._img, self._size = None, None, None, (1, 1)
        self.place_at = (0, 0, 1, 1)
        w, h = min(1000, self.winfo_screenwidth() - 80), min(820, self.winfo_screenheight() - 140)
        self.geometry(f"{w}x{h}")
        self.minsize(520, 420)
        bar = ttk.Frame(self, padding=(8, 6))                  # bars first: a small window never pushes them out
        bar.pack(side="top", fill="x")
        ttk.Label(bar, text=self.t("rp_source")).pack(side="left")
        self.src = ttk.Combobox(bar, state="readonly", width=30, values=[n for n, _ in sources])
        self.src.current(0)
        self.src.bind("<<ComboboxSelected>>", lambda _e: self.load())
        self.src.pack(side="left", padx=6)
        ttk.Label(bar, text=self.t("rp_help"), foreground="#666").pack(side="left", padx=6)
        end = ttk.Frame(self, padding=(8, 6))
        end.pack(side="bottom", fill="x")
        self.info = ttk.Label(end, text="")
        self.info.pack(side="left")
        ttk.Button(end, text=self.t("rp_cancel"), command=self.destroy).pack(side="right")
        self.b_crop = ttk.Button(end, text=self.t("rp_crop"), command=lambda: self.done(False))
        self.b_crop.pack(side="right", padx=6)
        self.b_draw = ttk.Button(end, text=self.t("rp_draw"), command=lambda: self.done(True))
        self.b_draw.pack(side="right")
        self.cv = tk.Canvas(self, background="#181b20", highlightthickness=0, cursor="crosshair")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda _e: self.draw())
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.load()

    def load(self) -> None:
        with Image.open(self.sources[self.src.current()][1]) as im:
            im = ImageOps.exif_transpose(im)
            self._size = im.size
            im = im.convert("RGB")
            im.thumbnail((1600, 1600), Image.LANCZOS)
        self.pic, self.box = im, None
        self.draw()

    # ---- selection
    def _rel(self, e) -> tuple[float, float]:
        x, y, w, h = self.place_at
        return min(1.0, max(0.0, (e.x - x) / w)), min(1.0, max(0.0, (e.y - y) / h))

    def _press(self, e) -> None:
        self._down = (e.x, e.y, *self._rel(e))

    def _drag(self, e) -> None:
        if self._down and abs(e.x - self._down[0]) + abs(e.y - self._down[1]) > 8:
            (x0, y0), (x1, y1) = self._down[2:], self._rel(e)
            self.box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            self.draw()

    # ---- picture
    def draw(self) -> None:
        W, H = self.cv.winfo_width(), self.cv.winfo_height()
        if W < 20 or H < 20:
            return
        k = min((W - 16) / self.pic.width, (H - 16) / self.pic.height)
        w, h = max(1, int(self.pic.width * k)), max(1, int(self.pic.height * k))
        x, y = (W - w) // 2, (H - h) // 2
        self.place_at = (x, y, w, h)
        self._img = ImageTk.PhotoImage(self.pic.resize((w, h)), master=self)
        c = self.cv
        c.delete("all")
        c.create_image(x, y, image=self._img, anchor="nw")
        if self.box:
            a, b, d, e = self.box
            c.create_rectangle(x + a * w, y + b * h, x + d * w, y + e * h, outline="#ff4d4d", width=3)
        px = self.pixels()
        ok = bool(px) and min(px) >= 32
        self.info.configure(text=self.t("rp_info", w=px[0], h=px[1]) if px
                            else self.t("rp_none"), foreground="#c00" if px and not ok else "#06c")
        for b in (self.b_crop, self.b_draw):
            b.configure(state="normal" if ok else "disabled")

    def pixels(self) -> tuple[int, int] | None:
        if not self.box:
            return None
        a, b, d, e = self.box
        return round((d - a) * self._size[0]), round((e - b) * self._size[1])

    def done(self, redraw: bool) -> None:
        path, box = self.sources[self.src.current()][1], self.box
        self.destroy()
        self.on_done(path, box, redraw)
