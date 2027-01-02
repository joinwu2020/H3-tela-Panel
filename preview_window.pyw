# -*- coding: utf-8 -*-
"""H3 Panel live preview window (own process).

Started by H3 Panel when a `tela render --preview on` job begins. It only reads data/preview/current.json
(written by the panel) a few times per second and draws the low-resolution frame tela sends while sampling,
so you can see early whether the video is going the right way. Upscale jobs show a before / after picture instead. Closing it never affects the panel or the job.
It closes by itself when the panel is gone (closed, crashed or ended), so windows never pile up.
"""
import json
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from h3panel.hud import hud_text, segments  # noqa: E402

FILE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "preview" / "current.json"


class Panel:
    """The panel process that opened this window (second argument); without it the window simply stays open."""

    def __init__(self, pid: int) -> None:
        self.pid, self.handle = pid, None
        if pid and os.name == "nt":
            import ctypes
            from ctypes import wintypes
            self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.k32.OpenProcess.restype = wintypes.HANDLE
            self.k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            self.handle = self.k32.OpenProcess(0x00100000, False, pid)      # SYNCHRONIZE

    def gone(self) -> bool:
        if not self.pid:
            return False
        if os.name == "nt":
            return not self.handle or self.k32.WaitForSingleObject(self.handle, 0) == 0
        return os.getppid() != self.pid


def _lang() -> dict:
    try:
        s = json.loads((ROOT / "data" / "settings.json").read_text(encoding="utf-8"))
        loc = json.loads((ROOT / "locales" / f"{s.get('language') or 'zh-TW'}.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        loc = {}
    base = {"pv_title": "tela preview", "pv_wait": "Waiting for tela preview…", "pv_running": "Rendering",
            "pv_done": "Done", "pv_failed": "Failed", "pv_open": "Open output", "pv_top": "Always on top",
            "pv_zoom": "Size", "pv_stop": "Stop", "pv_stop_ask": "Stop the tela job that is running now?",
            "pv_stopping": "Stopping…", "pv_old": "Classic view", "pv_first": "The picture comes after the first step",
            "pv_prep": "Reading the text encoder and the prompts, then the model loads", "pv_cancelled": "Stopped"}
    return {k: loc.get(k, v) for k, v in base.items()}


class Preview:
    def __init__(self) -> None:
        self.t = _lang()
        self.root = tk.Tk()
        self.root.title(self.t["pv_title"])
        self.geo_file = FILE.parent / "window.json"
        try:
            g = json.loads(self.geo_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            g = {}
        self.root.geometry(g.get("geometry") or "700x440")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.configure(bg="#0b0f17")
        bar = ttk.Frame(self.root, padding=4)
        bar.pack(fill="x")
        self.info = ttk.Label(bar, text=self.t["pv_wait"])
        self.top = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text=self.t["pv_top"], variable=self.top,
                        command=lambda: self.root.attributes("-topmost", self.top.get())).pack(side="right")
        self.old = tk.BooleanVar(value=bool(g.get("old")))      # the small picture made of characters, as before tela 0.6.4
        ttk.Checkbutton(bar, text=self.t["pv_old"], variable=self.old, command=self.switch).pack(side="right", padx=(0, 6))
        self.zoom = tk.IntVar(value=int(g.get("zoom") or 9))
        ttk.Spinbox(bar, from_=3, to=14, width=3, textvariable=self.zoom, command=self.zoomed).pack(side="right")
        ttk.Label(bar, text=self.t["pv_zoom"]).pack(side="right", padx=(8, 2))
        self.open_btn = ttk.Button(bar, text=self.t["pv_open"], command=self.open_out, state="disabled")
        self.open_btn.pack(side="right", padx=6)
        self.stop_btn = ttk.Button(bar, text="■ " + self.t["pv_stop"], command=self.stop, state="disabled")
        self.stop_btn.pack(side="right")
        self.info.pack(side="left", fill="x", expand=True)          # last: a long file name must not push the buttons out
        self.body = tk.Frame(self.root, bg="#0b0f17", width=100, height=100)
        self.body.pack(fill="both", expand=True)
        self.body.bind("<Configure>", lambda _e: self.arrange())
        self.txt = tk.Text(self.body, bg="#0b0f17", fg="#cbd5e1", bd=0, highlightthickness=0, wrap="none",
                           font=("Consolas", 6), state="disabled", cursor="arrow")
        self.pic = tk.Label(self.body, bg="#0b0f17", fg="#64748b", bd=0)      # upscale jobs: a real picture, fitted to the window
        self.pic.bind("<Configure>", lambda _e: self.fit_pic())
        self.pic_key, self.photo = None, None
        self.sized = ("", [])
        self.clip_key, self.frames, self.at = None, [], 0       # tela 0.6.4: the film so far, played in a loop
        self.root.attributes("-topmost", True)
        self.tags: set[str] = set()
        self.stopping = ""
        self.mtime = 0.0
        self.data: dict = {}
        self.panel = Panel(int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 0)
        self.root.after(200, self.poll)
        self.root.after(200, self.play)

    TEXT_W, TEXT_H = 430, 134                          # room for the status texts of tela

    def live(self) -> bool:
        return bool(self.data.get("live")) and not self.old.get()

    def switch(self) -> None:
        self.clip_key = None
        self.redraw()

    def shape(self) -> float:
        """Width / height of the film that is being made."""
        d, clip = self.data, self.data.get("clip") or {}
        w, h = clip.get("size") or (clip and self.sized[0] == d.get("id") and self.sized[1]) or d.get("aspect") or (9, 16)
        return w / h

    def arrange(self) -> None:
        """One layout for a job from beginning to end. Upright film: picture left, texts right; wide film: picture above,
        texts below. The picture is as large as the window allows."""
        d, w, h = self.data, self.body.winfo_width(), self.body.winfo_height()
        if self.live():
            a = self.shape()
            if a <= 1:
                pw = max(40, min(int(h * a), w - min(self.TEXT_W, w // 2)))
                self.pic.place(x=0, y=0, width=pw, height=h)
                self.txt.place(x=pw + 12, y=8, width=max(10, w - pw - 12), height=h - 8)
            else:
                th = min(self.TEXT_H, h // 2)
                self.pic.place(x=0, y=0, width=w, height=h - th)
                self.txt.place(x=8, y=h - th + 6, width=w - 8, height=th - 6)
        elif d.get("image"):
            th = 20 * max(1, len(d.get("rows") or []))
            self.txt.place(x=0, y=0, width=w, height=th)
            self.pic.place(x=0, y=th, width=w, height=h - th)
        else:                                          # tela 0.6.3 and older: picture and texts are one block of characters
            self.pic.place_forget()
            self.txt.place(x=0, y=0, width=w, height=h)

    def lines(self) -> list:
        """The texts of tela. The model name after "loading" gets its own line, which keeps the block narrow; until the
        model loads, a line says what the wait is for."""
        rows = self.data.get("rows") or []
        if not self.live():
            return rows
        rows = hud_text(rows)
        out, loads = [], False
        for r in rows:
            if re.search(r"\d+/\d+", r) and "blocks" in r:
                loads = True
                head, dot, name = r.rpartition("·")
                if dot and not re.search(r"\d\s*s\s*$", re.sub(r"\x1b\[[0-9;]*m", "", name)):
                    out += [head.rstrip(), "  " + name.strip()]
                    continue
            out.append(r)
        return out + ([] if loads or self.data.get("clip") or self.data.get("state") != "running" else ["", self.t["pv_prep"]])

    def zoomed(self) -> None:
        """Size: larger characters, or with a real picture a window that fits a larger picture."""
        d = self.data
        if self.live() or d.get("image"):
            z = max(3, min(14, int(self.zoom.get())))
            a = self.shape() if self.live() else 16 / 9
            bar = self.root.winfo_height() - self.body.winfo_height()
            w, h = (int(z * 50 * a) + self.TEXT_W, z * 50) if a <= 1 else (z * 80, int(z * 80 / a) + self.TEXT_H)
            self.root.geometry(f"{max(w, 460)}x{h + bar}")
        else:
            self.redraw()

    def play(self) -> None:
        """Next frame of the film so far. It stands still when the job is over."""
        clip = self.data.get("clip") if self.live() else None
        if clip and self.sized[0] == self.data.get("id"):
            clip.setdefault("size", self.sized[1])
        if clip and self.pic.winfo_manager():
            self.load_clip(clip)
            if self.frames and self.data.get("state") == "running":
                self.at = (self.at + 1) % len(self.frames)
                self.pic.configure(image=self.frames[self.at])
        self.root.after(int(1000 / max(2.0, min(24.0, float((clip or {}).get("fps") or 6)))), self.play)

    def load_clip(self, clip: dict) -> None:
        w, h = self.pic.winfo_width(), self.pic.winfo_height()
        key = (self.data.get("id"), clip["v"], w, h)
        if key == self.clip_key or w < 20 or h < 20:
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(clip["sheet"]) as im:
                sheet = im.convert("RGB")
            fw, fh = sheet.width // clip["cols"], sheet.height // clip["rows"]
            k = min(w / fw, h / fh)
            size = (max(1, int(fw * k)), max(1, int(fh * k)))
            self.frames = [ImageTk.PhotoImage(sheet.crop((x * fw, y * fh, x * fw + fw, y * fh + fh)).resize(size, Image.BILINEAR))
                           for x, y in ((i % clip["cols"], i // clip["cols"]) for i in range(clip["n"]))]
            self.clip_key = key
            self.at = min(self.at, len(self.frames) - 1)
            self.pic.configure(image=self.frames[self.at])     # the pictures before are gone: also while it stands still
            if clip.get("size") != [fw, fh]:
                clip["size"] = [fw, fh]
                self.sized = (self.data.get("id"), [fw, fh])
                self.arrange()
        except (OSError, ImportError, tk.TclError):            # being written: the next round gets it
            pass

    def poll(self) -> None:
        if self.panel.gone():
            return self.close()
        try:
            m = FILE.stat().st_mtime
            if m != self.mtime:
                self.mtime = m
                self.data = json.loads(FILE.read_text(encoding="utf-8"))
                self.redraw()
            elif self.data.get("started") and self.data.get("state") == "running":
                self.head()
        except (OSError, ValueError):
            pass
        self.root.after(300, self.poll)

    def head(self) -> None:
        d, state = self.data, self.data.get("state", "")
        if self.stopping and self.stopping == d.get("id") and state == "running":
            return
        run = ""
        if d.get("started") and state == "running":
            sec = max(0, int(time.time() - d["started"]))
            run = f" {sec // 60}:{sec % 60:02d}"
        mark, colour = {"done": ("✓ ", "#15803d"), "failed": ("✕ ", "#b91c1c"), "cancelled": ("■ ", "#b91c1c")}.get(state, ("", ""))
        self.info.configure(text=f"{mark}{self.t.get('pv_' + state, state)}{run} · {d.get('title', '')}" if d else self.t["pv_wait"], foreground=colour)

    def fit_pic(self, force: bool = False) -> None:
        """Shrink (never enlarge) the picture to the space in the window."""
        path = None if self.data.get("clip") else self.data.get("image")
        w, h = self.pic.winfo_width(), self.pic.winfo_height()
        if not path or w < 20 or h < 20 or (not force and self.pic_key == (path, w, h)):
            return
        self.pic_key = (path, w, h)
        try:
            try:
                from PIL import Image, ImageTk
                im = Image.open(path).convert("RGB")
                im.thumbnail((w, h), Image.LANCZOS)
                self.photo = ImageTk.PhotoImage(im)
            except ImportError:
                im = tk.PhotoImage(file=path)
                k = max(-(-im.width() // w), -(-im.height() // h), 1)
                self.photo = im.subsample(k) if k > 1 else im
            self.pic.configure(image=self.photo)
        except (OSError, tk.TclError):
            pass

    def redraw(self) -> None:
        d = self.data
        state = d.get("state", "")
        self.head()
        self.arrange()
        if self.live() and not d.get("clip"):
            self.frames, self.clip_key = [], None
            self.pic.configure(image="", text=self.t["pv_first"], bg="#111827", wraplength=max(60, self.pic.winfo_width() - 16))
        elif d.get("image"):
            self.pic.configure(bg="#0b0f17")
            self.fit_pic(force=True)
        self.open_btn.configure(state="normal" if state == "done" and d.get("out") else "disabled")
        if state != "running":
            self.stopping = ""
        self.stop_btn.configure(state="normal" if state == "running" and self.stopping != d.get("id") else "disabled")
        try:
            size = max(3, min(14, int(self.zoom.get())))
        except (tk.TclError, ValueError):
            size = 6
        if d.get("image") or self.live():
            size = 10                                  # status line, not a picture made of characters
        self.txt.configure(font=("Consolas", size), state="normal")
        self.txt.delete("1.0", "end")
        for row in self.lines():
            for text, fg, bg in segments(row):
                tag = f"c{fg[1:] or 'x'}_{bg[1:] or 'x'}"
                if tag not in self.tags:
                    self.txt.tag_configure(tag, foreground=fg or "#cbd5e1", background=bg or "#0b0f17")
                    self.tags.add(tag)
                self.txt.insert("end", text, tag)
            self.txt.insert("end", "\n")
        self.txt.configure(state="disabled")

    def stop(self) -> None:
        """Kill the running tela.exe now; stop.json tells the panel to mark the job as stopped."""
        jid = str(self.data.get("id") or "")
        if self.data.get("state") != "running":
            return
        pid = int(self.data.get("pid") or 0)
        if pid:                                    # kill tela.exe (and its children) right away
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               creationflags=0x08000000)
            else:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
        try:
            (FILE.parent / "stop.json").write_text(json.dumps({"id": jid}), encoding="utf-8")
        except OSError:
            return
        self.stopping = jid
        self.stop_btn.configure(state="disabled")
        self.info.configure(text=f"{self.t['pv_stopping']} · {self.data.get('title', '')}")

    def close(self) -> None:
        """Remember size, position and text size for the next time."""
        try:
            self.geo_file.write_text(json.dumps({"geometry": self.root.geometry(), "zoom": int(self.zoom.get()), "old": bool(self.old.get())}),
                                     encoding="utf-8")
        except (OSError, tk.TclError, ValueError):
            pass
        self.root.destroy()

    def open_out(self) -> None:
        p = self.data.get("out", "")
        if p and Path(p).exists():
            if os.name == "nt":
                os.startfile(p)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", p])


if __name__ == "__main__":
    Preview().root.mainloop()
