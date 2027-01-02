# -*- coding: utf-8 -*-
"""H3 Panel live preview window (own process).

Started by H3 Panel when a `tela render --preview on` job begins. It only reads data/preview/current.json
(written by the panel) a few times per second and draws the low-resolution frame tela sends while sampling,
so you can see early whether the video is going the right way. Upscale jobs show a before / after picture instead. Closing it never affects the panel or the job.
It closes by itself when the panel is gone (closed, crashed or ended), so windows never pile up.
"""
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from h3panel.hud import segments  # noqa: E402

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
            "pv_stopping": "Stopping…", "pv_cancelled": "Stopped"}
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
        self.zoom = tk.IntVar(value=int(g.get("zoom") or 9))
        ttk.Spinbox(bar, from_=3, to=14, width=3, textvariable=self.zoom, command=self.redraw).pack(side="right")
        ttk.Label(bar, text=self.t["pv_zoom"]).pack(side="right", padx=(8, 2))
        self.open_btn = ttk.Button(bar, text=self.t["pv_open"], command=self.open_out, state="disabled")
        self.open_btn.pack(side="right", padx=6)
        self.stop_btn = ttk.Button(bar, text="■ " + self.t["pv_stop"], command=self.stop, state="disabled")
        self.stop_btn.pack(side="right")
        self.info.pack(side="left", fill="x", expand=True)          # last: a long file name must not push the buttons out
        self.txt = tk.Text(self.root, bg="#0b0f17", fg="#cbd5e1", bd=0, highlightthickness=0, wrap="none",
                           font=("Consolas", 6), state="disabled", cursor="arrow")
        self.txt.pack(fill="both", expand=True)
        self.pic = tk.Label(self.root, bg="#0b0f17", bd=0)      # upscale jobs: a real picture, fitted to the window
        self.pic.bind("<Configure>", lambda _e: self.fit_pic())
        self.pic_key, self.photo = None, None
        self.clip_key, self.frames, self.at = None, [], 0       # tela 0.6.4: the film so far, played in a loop
        self.root.attributes("-topmost", True)
        self.tags: set[str] = set()
        self.stopping = ""
        self.mtime = 0.0
        self.data: dict = {}
        self.panel = Panel(int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 0)
        self.root.after(200, self.poll)
        self.root.after(200, self.play)

    def play(self) -> None:
        """Next frame of the film so far."""
        clip = self.data.get("clip")
        if clip and self.pic.winfo_manager():
            self.load_clip(clip)
            if self.frames:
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
        self.info.configure(text=f"{self.t.get('pv_' + state, state)}{run} · {d.get('title', '')}" if d else self.t["pv_wait"])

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
        if d.get("image") or d.get("clip"):
            self.txt.pack_configure(fill="x", expand=False)
            self.txt.configure(height=len(d.get("rows") or []) or 1)
            self.pic.pack(fill="both", expand=True)
            self.fit_pic(force=True)
        elif self.pic.winfo_manager():
            self.pic.pack_forget()
            self.txt.pack_configure(fill="both", expand=True)
        self.open_btn.configure(state="normal" if state == "done" and d.get("out") else "disabled")
        if state != "running":
            self.stopping = ""
        self.stop_btn.configure(state="normal" if state == "running" and self.stopping != d.get("id") else "disabled")
        try:
            size = max(3, min(14, int(self.zoom.get())))
        except (tk.TclError, ValueError):
            size = 6
        if d.get("image") or d.get("clip"):
            size = 11                                  # status line, not a picture made of characters
        self.txt.configure(font=("Consolas", size), state="normal")
        self.txt.delete("1.0", "end")
        for row in d.get("rows") or []:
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
            self.geo_file.write_text(json.dumps({"geometry": self.root.geometry(), "zoom": int(self.zoom.get())}),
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
