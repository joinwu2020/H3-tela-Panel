# -*- coding: utf-8 -*-
"""See what is inside a RefMod (.safetensors made by `tela refmod`).

Every picture / clip in it is a MiniMax-H3 video latent [1, 24, T, H, W] at 1/16 size. Two ways to look at it:
  quick_frames()  linear latent -> RGB projection on the CPU (the same matrix tela uses for its live preview): instant, soft
  write_latent()  save one member as tela_av_latent_v1 so that `tela decode` turns it back into a full picture / clip
"""
from __future__ import annotations

import json
import subprocess
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageTk

LATENT_RGB = np.array([
    [-1.835213, -3.177103, 52.738117, 19.085371, 12.508756, 15.373006, 3.237653, 4.915442,
     0.801089, 27.720369, -8.543862, -5.024215, 1.531772, -1.66591, -0.918495, 0.659245,
     -1.217809, -6.498866, -2.112811, 8.887897, -0.429358, -2.619431, -1.846158, -0.011538],
    [-18.840019, 7.827467, 38.744621, 4.201261, 20.023781, 12.462806, 1.4903, 4.719649,
     -0.10799, 16.038593, -6.264716, -1.815752, 0.693487, 0.059705, 0.736981, -0.545434,
     -0.192732, -4.962089, -1.655858, 5.800905, -0.073903, -4.41137, 0.367511, 0.352521],
    [-19.955292, -1.122087, 28.098228, -25.810837, -1.179084, -0.111628, -0.177404, -0.554823,
     -0.187241, 12.384982, -0.355648, 3.636992, 3.052049, -0.943235, 1.910877, -1.737679,
     0.45549, -1.625906, -2.284287, 4.641186, 1.770336, -4.545582, 1.884891, 0.421952]], dtype=np.float32)
LATENT_BIAS = np.array([145.880188, 138.969955, 130.37619], dtype=np.float32)


def _header(path: str) -> tuple[dict[str, Any], int]:
    with open(path, "rb") as fh:
        n = int.from_bytes(fh.read(8), "little")
        if not 2 <= n <= 100 * 2**20:
            raise ValueError("not a safetensors file")
        return json.loads(fh.read(n)), n + 8


def members(path: str) -> list[dict[str, Any]]:
    """[{tensor, kind image|video|audio, name, concept, description, t, h, w}] in file order."""
    head, _ = _header(path)
    md = head.get("__metadata__") or {}
    raw = md.get("refmod_meta") or md.get("audio_refmod_meta")
    side = Path(path).with_suffix(".json")
    if not raw and side.is_file():
        raw = side.read_text(encoding="utf-8")
    meta = json.loads(raw) if raw else {}
    bundle = meta.get("members") if meta.get("kind") == "bundle" else None
    out = []
    names = [f"ref_{i}" for i in range(len(bundle))] if bundle else [k for k in head if k != "__metadata__"]
    for i, key in enumerate(names):
        if key not in head:
            continue
        sh, m = head[key]["shape"], (bundle[i] if bundle else meta)
        it = {"tensor": key, "name": str(m.get("name") or key), "concept": str(m.get("concept_type") or ""),
              "description": str(m.get("description") or ""), "t": 1, "h": 0, "w": 0}
        if len(sh) == 5 and sh[1] == 24:
            it.update(kind="image" if sh[2] == 1 else "video", t=sh[2], h=sh[3], w=sh[4])
        elif len(sh) == 4:
            it.update(kind="audio", t=sh[3])
        else:
            continue
        out.append(it)
    if not out:
        raise ValueError("no RefMod latent in this file")
    return out


def load_latent(path: str, tensor: str) -> np.ndarray:
    """float32 [24, T, H, W]"""
    head, base = _header(path)
    info = head[tensor]
    a, b = info["data_offsets"]
    with open(path, "rb") as fh:
        fh.seek(base + a)
        buf = fh.read(b - a)
    dt = info["dtype"]
    if dt == "BF16":
        x = (np.frombuffer(buf, "<u2").astype(np.uint32) << 16).view(np.float32)
    elif dt in ("F16", "F32"):
        x = np.frombuffer(buf, "<f2" if dt == "F16" else "<f4").astype(np.float32)
    else:
        raise ValueError(f"unsupported dtype {dt}")
    return x.reshape(info["shape"])[0]


def quick_frames(path: str, tensor: str, limit: int = 48) -> list[Image.Image]:
    z = load_latent(path, tensor)
    idx = np.unique(np.linspace(0, z.shape[1] - 1, min(limit, z.shape[1])).round().astype(int))
    rgb = np.einsum("rc,cthw->thwr", LATENT_RGB, z[:, idx]) + LATENT_BIAS
    return [Image.fromarray(f) for f in (np.clip(rgb, 0, 255) + 0.5).astype(np.uint8)]


def write_latent(path: str, tensor: str, out: str) -> int:
    """One member -> tela_av_latent_v1 file for `tela decode`; returns the number of latent frames written."""
    z = load_latent(path, tensor)
    t = z.shape[1]
    if t > 1:
        t = max(2, (t - 2) // 5 * 5 + 2)                       # tela decodes 1 or 5k+2 latent frames
        z = z[:, :t]
    data = np.ascontiguousarray(z, dtype="<f4").tobytes()
    head = json.dumps({"__metadata__": {"format": "tela_av_latent_v1", "family": "h3"},
                       "video": {"dtype": "F32", "shape": list(z.shape), "data_offsets": [0, len(data)]}}).encode()
    head += b" " * (-len(head) % 8)
    with open(out, "wb") as fh:
        fh.write(len(head).to_bytes(8, "little") + head + data)
    return t


def media_frames(path: str, ffmpeg: str, box: int = 640, limit: int = 48, seconds: float = 0) -> list[Image.Image]:
    """Small frames of a picture (Pillow) or a clip (ffmpeg, at most `limit` spread over its length)."""
    if Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((box, box), Image.LANCZOS)
            return [im]
    fps = min(8.0, limit / seconds) if seconds > 0 else 4.0
    r = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-an", "-vf",
                        f"fps={fps:.4f},scale='min({box},iw)':'min({box},ih)':force_original_aspect_ratio=decrease:"
                        "force_divisible_by=2", "-frames:v", str(limit), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "-"],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    import io
    parts = r.stdout.split(b"\xff\xd8\xff")[1:]
    return [Image.open(io.BytesIO(b"\xff\xd8\xff" + p)).convert("RGB") for p in parts]


class Gallery(ttk.Frame):
    """Tiles that always fit the space: as large as possible, scroll bar only when they would get too small.
    Clips play in a loop. Double click opens the file behind a tile."""
    MIN, GAP, CAP = 130, 8, 20

    def __init__(self, master, on_open: Callable[[dict], None], bg: str = "#181b20",
                 on_click=None, on_menu=None) -> None:
        super().__init__(master)
        self.on_open, self.items, self.view = on_open, [], []
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0, width=420, height=260)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=self.sb.set)
        self.cv.pack(side="left", fill="both", expand=True)
        self.note, self._job, self.tick = "", None, 0
        self.cv.bind("<Configure>", lambda _e: self._later())
        self.cv.bind("<Double-Button-1>", self._open)
        if on_click:                                           # delayed, so that a double click only opens
            self.cv.bind("<Button-1>", lambda e: self._click(e, on_click))
        if on_menu:
            self.cv.bind("<Button-3>", lambda e: (it := self._at(e)) and on_menu(it, e.x_root, e.y_root))
        self._clk = None
        for ev, d in (("<MouseWheel>", 0), ("<Button-4>", -2), ("<Button-5>", 2)):
            self.cv.bind(ev, lambda e, d=d: self.sb.winfo_ismapped() and self.cv.yview_scroll(
                d or (-2 if e.delta > 0 else 2), "units"))
        self.after(140, self._play)

    def show(self, items: list[dict], note: str = "") -> None:
        """items: [{caption, frames: [PIL], path?}]; note = text when there is nothing to draw."""
        self.items, self.note = items, note
        self._later()

    def _later(self) -> None:
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(60, self._layout)

    def _layout(self) -> None:
        self._job = None
        w, h, n = self.cv.winfo_width(), self.cv.winfo_height(), len(self.items)
        self.cv.delete("all")
        self.view = []
        if w < 40 or h < 40:
            return
        if not n:
            self.sb.pack_forget()
            self.cv.create_text(w // 2, h // 2, text=self.note, fill="#8b93a1", width=w - 30, justify="center")
            return
        best, cols = 0, 1                                      # largest square tile with which everything is visible
        for c in range(1, n + 1):
            rows = -(-n // c)
            s = min((w - self.GAP) // c - self.GAP, (h - self.GAP) // rows - self.GAP - self.CAP)
            if n == 1:
                s = min(w, h - self.CAP) - 2 * self.GAP
            if s > best:
                best, cols = s, c
        if best < self.MIN:
            w -= 18
            cols = max(1, (w - self.GAP) // (self.MIN + self.GAP))
            best = max(40, (w - self.GAP) // cols - self.GAP)
        cw = (w - self.GAP) // cols
        for i, it in enumerate(self.items):
            x, y = self.GAP + (i % cols) * cw, self.GAP + (i // cols) * (best + self.CAP + self.GAP)
            bw = cw - self.GAP
            pics = []
            for f in it.get("frames") or []:
                k = min(bw / f.width, best / f.height)
                pics.append(ImageTk.PhotoImage(f.resize((max(1, int(f.width * k)), max(1, int(f.height * k))),
                                                        Image.BICUBIC if k > 1 else Image.LANCZOS)))
            if pics:
                iid = self.cv.create_image(x + bw // 2, y + best // 2, image=pics[0])
                self.view.append((iid, pics))
            else:
                self.cv.create_text(x + bw // 2, y + best // 2, text=it.get("text") or "—", fill="#8b93a1", width=bw)
            self.cv.create_text(x + bw // 2, y + best + self.CAP // 2, text=it["caption"], fill="#d7dce3", width=0)
            if it.get("off"):                                  # left out by the user
                self.cv.create_rectangle(x, y, x + bw, y + best, fill="#181b20", stipple="gray50", outline="")
                self.cv.create_line(x, y, x + bw, y + best, fill="#e05050", width=4)
                self.cv.create_line(x + bw, y, x, y + best, fill="#e05050", width=4)
            it["_box"] = (x, y, x + bw, y + best + self.CAP)
        full = self.GAP + -(-n // cols) * (best + self.CAP + self.GAP)
        self.cv.configure(scrollregion=(0, 0, w, max(full, h)))
        if full > h:
            self.sb.pack(side="right", fill="y", before=self.cv)
        else:
            self.sb.pack_forget()
            self.cv.yview_moveto(0)

    def _play(self) -> None:
        if self.winfo_viewable():
            self.tick += 1
            for iid, pics in self.view:
                if len(pics) > 1:
                    self.cv.itemconfigure(iid, image=pics[self.tick % len(pics)])
        self.after(140, self._play)

    def _at(self, e) -> dict | None:
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        for it in self.items:
            a, b, c, d = it.get("_box") or (0, 0, 0, 0)
            if a <= x <= c and b <= y <= d:
                return it
        return None

    def _click(self, e, fn) -> None:
        it = self._at(e)
        if it and not self._clk:
            self._clk = self.after(260, lambda: (setattr(self, "_clk", None), fn(it)))

    def _open(self, e) -> None:
        if self._clk:
            self.after_cancel(self._clk)
            self._clk = None
        it = self._at(e)
        if it:
            self.on_open(it)
