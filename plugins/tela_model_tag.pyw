# -*- coding: utf-8 -*-
"""Tela 影片 / 圖片模型標籤工具：讀取同名 .meta.json，把 checkpoint / LoRA 名稱燒到畫面角落，
可另外把提示詞加在畫面上 / 下（圖片）或左 / 右兩側（影片與圖片，加寬畫布、放在畫面之外）。
模型標籤也可勾選「外側」，加高畫布放在畫面之外。

需求：Python 3.9+、ffmpeg / ffprobe（在 PATH，或放在本檔同資料夾）
執行：python tela_model_tag.py
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "tela_model_tag_settings.json"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS


def is_image(p: Path) -> bool:
    return p.suffix.lower() in IMAGE_EXTS
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msjhbd.ttc", r"C:\Windows\Fonts\msjh.ttc",
    r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf",
    "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
NOWIN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def find_tool(name: str) -> str:
    for cand in (HERE / f"{name}.exe", HERE / name, HERE / "bin" / f"{name}.exe"):
        if cand.is_file():
            return str(cand)
    return shutil.which(name) or name


FFMPEG, FFPROBE = find_tool("ffmpeg"), find_tool("ffprobe")


def strip_ext(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name
    for ext in (".safetensors", ".gguf", ".ckpt", ".pt", ".bin"):
        if name.lower().endswith(ext):
            return name[: -len(ext)]
    return name


def meta_for(video: Path) -> Path | None:
    for cand in (video.with_suffix(".meta.json"), video.with_name(video.stem + ".json")):
        if cand.is_file():
            return cand
    return None


def read_meta(video: Path) -> dict:
    mp = meta_for(video)
    if not mp:
        return {}
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return {}
    p = data.get("params") or {}
    # LoRAs: H3 Panel writes the full list in "loras"; Tela Studio only has lora / lora2
    loras = []
    for it in data.get("loras") or []:
        if isinstance(it, dict) and it.get("file"):
            loras.append((it["file"], it.get("strength")))
        elif isinstance(it, (list, tuple)) and it:
            loras.append((it[0], it[1] if len(it) > 1 else None))
    if not loras:
        for name, st in ((data.get("lora") or p.get("lora"), p.get("lora_strength")),
                         (data.get("lora2") or p.get("lora2"), p.get("lora2_strength"))):
            if name:
                loras.append((name, st))
    seed = data.get("seed", p.get("seed"))
    try:
        seed = int(seed)
    except (TypeError, ValueError):
        seed = None
    # generation time: H3 Panel elapsed_s (whole job) → tela wall_ms → Tela Studio has none
    gen = data.get("elapsed_s")
    if gen is None and isinstance(data.get("result"), dict) and data["result"].get("wall_ms"):
        gen = data["result"]["wall_ms"] / 1000
    return {
        "checkpoint": data.get("checkpoint") or p.get("checkpoint") or "",
        "loras": loras,
        "seed": seed if seed is not None and seed >= 0 else None,       # -1 = random, real value unknown
        "gen_seconds": float(gen) if gen is not None else None,
        "video_seconds": data.get("seconds") or p.get("seconds"),
        "tela_version": str(data.get("tela_version") or "").strip(),
        "prompt": str(data.get("prompt") or p.get("prompt") or "").strip(),
        "options": read_options(data),
    }


def read_options(data: dict) -> str:
    """H3 Panel 的「生成設定」整理成一行；沒有作用的項目（off、空白）不列出"""
    p = data.get("params") or {}
    req = (data.get("tela") or {}).get("render_request") or {}
    job = p.get("mv_job") or data.get("drama_form") or {}
    on = lambda x: x not in (None, "", "off", "none", [], {})  # noqa: E731
    out = []
    if on(p.get("preset")):
        knots = next((o[6:] for o in req.get("options") or [] if str(o).startswith("knots=")), "")
        steps = req.get("steps") or (knots.count(",") if knots else None)
        out.append(str(p["preset"]) + (f" {steps} 步" if steps else ""))
    size = str(data.get("size") or req.get("size") or "")
    if re.fullmatch(r"\d+x\d+", size):
        out.append((f"{p['ratio']} " if re.fullmatch(r"\d+:\d+", str(p.get("ratio") or "")) else "") + size.replace("x", "×"))
    if req.get("window_frames"):
        out.append(f"分窗 {req['window_frames']}")
        if req.get("window_blend"):
            out.append(f"接縫 {req['window_blend']}")
    if on(p.get("pic_size")) and p["pic_size"] != "auto" and p.get("pics"):
        out.append(f"參考圖 {p['pic_size']}")
    if on(p.get("refmods")):
        out.append(f"RefMod {p.get('refmod_strength') or 1}")
    if on(p.get("controlnet")):
        out.append(f"ControlNet {p.get('cn_strength') or 1}")
    if on(p.get("latent_up")):
        out.append(f"二採 {p.get('latent_scale') or ''} 精修 {p.get('latent_denoise')}".replace("  ", " "))
    up = next((x for x in (data.get("final_up"), (data.get("drama_form") or {}).get("final_up"), p.get("upscaler")) if on(x)), None)
    if up:
        out.append(f"放大 {up}")
    if on(job.get("light")):
        out.append(f"燈光 {job['light']}")
    subs = job.get("drama_subs") if "drama_subs" in job else (job.get("subs") if job.get("lyric") else None)
    if on(subs):
        out.append(f"字幕 {subs}")
    return "  ·  ".join(out)


def probe(video: Path) -> tuple[int, int, float]:
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True, creationflags=NOWIN)
    d = json.loads(out.stdout or "{}")
    s = (d.get("streams") or [{}])[0]
    return int(s.get("width", 0)), int(s.get("height", 0)), float((d.get("format") or {}).get("duration", 0) or 0)


def char_w(ch: str, size: int) -> float:
    """Approximate glyph width: CJK / full-width = 1 em, others ≈ 0.56 em."""
    o = ord(ch)
    return size * (1.0 if (0x2E80 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFFEF
                          or 0x3000 <= o <= 0x303F) else 0.56)


_GLYPHS: dict = {}                       # font → (100px 字型物件, {字元: 寬度比例})


def text_measure(font: str, size: int):
    """文字寬度函式：有 Pillow 時用字型實際寬度（逐字快取），否則估算"""
    if font not in _GLYPHS:
        f = None
        try:
            from PIL import ImageFont
            if font and Path(font).is_file():
                f = ImageFont.truetype(font, 100)
        except Exception:  # noqa: BLE001
            f = None
        _GLYPHS[font] = (f, {})
    f, cache = _GLYPHS[font]

    def width(t: str) -> float:
        n = 0.0
        for c in t:
            if c not in cache:
                cache[c] = f.getlength(c) / 100 if f else char_w(c, 1)
            n += cache[c]
        return n * size
    return width


def wrap_text(text: str, size: int, max_w: int, font: str = "") -> list[str]:
    """Wrap prompt text to the picture width (real font metrics when Pillow is installed)."""
    measure = text_measure(font, size)
    out: list[str] = []
    for para in str(text).replace("\r", "").replace("\t", " ").split("\n"):
        line, used = "", 0.0
        for tok in re.findall(r"\s+|[\u2e80-\u9fff\uac00-\ud7af\uf900-\uffef]|[^\s\u2e80-\u9fff\uac00-\ud7af\uf900-\uffef]+", para):
            w = measure(tok)
            if line and used + w > max_w:
                out.append(line.rstrip())
                tok = tok.lstrip()
                line, used, w = "", 0.0, measure(tok)
            line, used = line + tok, used + w
            while used > max_w and len(line) > 1:                    # one very long latin word
                cut = len(line) - 1
                while cut > 1 and measure(line[:cut]) > max_w:
                    cut -= 1
                out.append(line[:cut])
                line = line[cut:]
                used = measure(line)
        if line.strip():
            out.append(line.rstrip())
    return [x for x in out if x]


def ff_path(p: str) -> str:
    """Escape a path for use inside an ffmpeg filter option value."""
    return p.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def run_ffmpeg(cmd: list[str], script: Path) -> str:
    """執行 ffmpeg，回傳錯誤訊息（空字串 = 成功）。濾鏡很長時改用檔案傳入：Windows 指令上限 32767 字元，
    提示詞行數一多就會整個無法執行。"""
    def go(c):
        try:
            r = subprocess.run(c, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL, creationflags=NOWIN)
        except OSError as e:
            return f"ffmpeg 無法執行：{e}"
        return "" if r.returncode == 0 else (r.stderr.strip() or f"ffmpeg 結束碼 {r.returncode}")
    i = cmd.index("-vf")
    if len(cmd[i + 1]) < 6000:
        return go(cmd)
    script.write_text(cmd[i + 1], encoding="utf-8")
    err = ""
    for opt in ("-/filter:v", "-filter_script:v"):          # 新版 / 舊版 ffmpeg 的寫法
        err = go([*cmd[:i], opt, str(script), *cmd[i + 2:]])
        if "Unrecognized option" not in err and "Option not found" not in err:
            break
    return err


class ScrollPane(ttk.Frame):
    """可捲動面板：空間足夠時內容撐滿；高度 / 寬度不足時自動出現垂直 / 水平捲軸。內容放在 .body"""

    def __init__(self, parent, padding=8):
        super().__init__(parent)
        self.cv = tk.Canvas(self, highlightthickness=0, borderwidth=0, yscrollincrement=20, xscrollincrement=20)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.hsb = ttk.Scrollbar(self, orient="horizontal", command=self.cv.xview)
        self.cv.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.cv.grid(row=0, column=0, sticky="nsew")
        self.body = ttk.Frame(self.cv, padding=padding)
        self._win = self.cv.create_window(0, 0, window=self.body, anchor="nw")
        self._job = None
        self.bind("<Configure>", self._later)
        self.body.bind("<Configure>", self._later)
        for ev in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self._wheel, add="+")
        for cls in ("TCombobox", "TSpinbox"):          # 捲動面板時不要誤改到下拉選單 / 數值
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.unbind_class(cls, ev)

    def fit_request(self):
        """以內容寬度當成面板的初始寬度（內容建立完後呼叫一次）"""
        self.body.update_idletasks()
        self.cv.configure(width=self.body.winfo_reqwidth(), height=1)

    def place_sash(self, pw, other_min):
        """開啟時讓左欄剛好放得下內容；視窗太窄就留 other_min 給右側，左欄改用水平捲軸"""
        want = self.body.winfo_reqwidth() + self.vsb.winfo_reqwidth()
        now = self.winfo_width()
        if now < want:
            pw.sashpos(0, max(now, min(want, pw.winfo_width() - other_min)))

    def _later(self, _e=None):
        if self._job is None:
            self._job = self.after_idle(self._layout)

    def _layout(self):
        self._job = None
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            return
        rw, rh = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        bw, bh = self.vsb.winfo_reqwidth(), self.hsb.winfo_reqheight()
        need_v = rh > h
        need_h = rw > w - (bw if need_v else 0)
        need_v = rh > h - (bh if need_h else 0)
        for bar, need, pos in ((self.vsb, need_v, dict(row=0, column=1, sticky="ns")),
                               (self.hsb, need_h, dict(row=1, column=0, sticky="ew"))):
            if need and not bar.winfo_manager():
                bar.grid(**pos)
            elif not need and bar.winfo_manager():
                bar.grid_remove()
        iw = max(rw, w - (bw if need_v else 0))
        ih = max(rh, h - (bh if need_h else 0))
        self.cv.itemconfigure(self._win, width=iw, height=ih)
        self.cv.configure(scrollregion=(0, 0, iw, ih))
        if not need_v:
            self.cv.yview_moveto(0)
        if not need_h:
            self.cv.xview_moveto(0)

    def _wheel(self, e):
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):                # 下拉選單的彈出清單
            return
        if w is None or not (str(w) + ".").startswith(str(self.cv) + "."):
            return
        if w.winfo_class() in ("Text", "Listbox") and w.yview() != (0.0, 1.0):
            return                                     # 文字框 / 清單自己還能捲
        up = getattr(e, "delta", 0) > 0 or getattr(e, "num", 0) == 4
        bar, view = (self.hsb, self.cv.xview_scroll) if e.state & 1 else (self.vsb, self.cv.yview_scroll)
        if bar.winfo_manager():
            view(-3 if up else 3, "units")


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Tela 影片 / 圖片模型標籤")
        self._fit_geometry("1200x900")
        self.minsize(420, 300)
        self.files: list[Path] = []
        self.folder: Path | None = None             # last loaded folder (重新整理 rescans it)
        self.dirs = {"folder": "", "files_dir": ""}  # remembered for the next start
        self.preview_img = None
        self.tmpdir = Path(tempfile.mkdtemp(prefix="tela_tag_"))
        self._preview_job = None
        self._ui: queue.Queue = queue.Queue()       # worker threads hand UI updates to the Tk thread
        self.after(100, self._pump_ui)

        self.v_font = tk.StringVar(value=next((f for f in FONT_CANDIDATES if Path(f).is_file()), ""))
        self.v_size = tk.IntVar(value=24)
        self.v_color = tk.StringVar(value="#FFFFFF")
        self.v_x = tk.IntVar(value=16)
        self.v_y = tk.IntVar(value=14)
        self.v_box = tk.BooleanVar(value=True)
        self.v_box_alpha = tk.DoubleVar(value=0.45)
        self.v_border = tk.IntVar(value=2)
        self.v_lh = tk.DoubleVar(value=1.25)
        self.v_pos = tk.StringVar(value="左上")
        self.v_outside = tk.BooleanVar(value=False)             # tag on extra canvas instead of on the picture
        self.v_strength = tk.BooleanVar(value=False)
        self.v_show_ckpt = tk.BooleanVar(value=True)
        self.v_show_lora = tk.BooleanVar(value=True)
        self.v_show_lora2 = tk.BooleanVar(value=True)          # kept for old settings files
        self.v_show_seed = tk.BooleanVar(value=True)
        self.v_show_time = tk.BooleanVar(value=True)
        self.v_show_ver = tk.BooleanVar(value=True)
        self.v_show_opts = tk.BooleanVar(value=False)
        self.v_time = tk.DoubleVar(value=1.0)
        self.v_encoder = tk.StringVar(value="libx264")
        self.v_crf = tk.IntVar(value=16)
        self.v_suffix = tk.StringVar(value="_tag")
        self.v_outdir = tk.StringVar(value="")
        self.v_prompt_pos = tk.StringVar(value="不加")          # 不加 / 最上方 / 最下方
        self.v_psize = tk.IntVar(value=22)
        self.v_pmax = tk.IntVar(value=0)                        # max lines, 0 = all
        self.v_palpha = tk.DoubleVar(value=0.55)                # prompt box opacity (0 = no box)
        self.v_pextend = tk.BooleanVar(value=False)             # add canvas instead of drawing over the picture
        self.v_pside = tk.IntVar(value=45)                      # side band width, % of the picture width
        self.dims = (0, 0)
        self.prompt_note = ""
        self._build()
        self.load_settings()
        for v in (self.v_outside, self.v_size, self.v_color, self.v_x, self.v_y, self.v_box, self.v_box_alpha, self.v_border, self.v_lh, self.v_pos,
                  self.v_strength, self.v_show_ckpt, self.v_show_lora, self.v_show_seed, self.v_show_time, self.v_show_ver, self.v_show_opts, self.v_font,
                  self.v_prompt_pos, self.v_psize, self.v_pmax, self.v_palpha, self.v_pextend, self.v_pside):
            v.trace_add("write", lambda *_: self.on_option_change())
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.dirs["folder"] and Path(self.dirs["folder"]).is_dir():
            self.after(150, lambda: self.load_folder(Path(self.dirs["folder"])))

    # ---------------- UI ----------------
    def _build(self) -> None:
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        self.left_pane = ScrollPane(pw)
        left = self.left_pane.body
        right = ttk.Frame(pw, padding=8)
        pw.add(self.left_pane, weight=0)
        pw.add(right, weight=1)

        bar = ttk.Frame(left)
        bar.pack(fill="x")
        ttk.Label(bar, text="加入").grid(row=0, column=0, padx=(0, 6))
        for c, (text, cmd) in enumerate((("檔案", self.add_files), ("資料夾", self.add_folder),
                                         ("重新整理", self.refresh_folder), ("移除", self.remove_selected),
                                         ("清空", self.clear_files)), 1):
            ttk.Button(bar, text=text, width=8, command=cmd).grid(row=0, column=c, sticky="ew", padx=(0, 4))
            bar.columnconfigure(c, weight=1, uniform="b")
        self.lst = tk.Listbox(left, width=46, height=8, exportselection=False, selectmode="extended")
        self.lst.pack(fill="x", pady=(6, 2))
        self.folder_lbl = ttk.Label(left, text="（尚未載入資料夾）", foreground="#888", wraplength=430, justify="left")
        self.folder_lbl.pack(anchor="w", pady=(0, 6))
        self.lst.bind("<<ListboxSelect>>", lambda e: self.load_selected())
        self.lst.bind("<Delete>", lambda e: self.remove_selected())

        ttk.Label(left, text="標籤文字（每行一個，可手動修改；未改過會依 JSON 自動產生）", wraplength=440,
                  justify="left").pack(anchor="w")
        self.txt = tk.Text(left, width=46, height=5, font=("Consolas", 10))
        self.txt.pack(fill="x")
        self.txt.bind("<KeyRelease>", lambda e: self.schedule_preview())
        row = ttk.Frame(left)
        row.pack(fill="x", pady=2)
        for i, (text, var) in enumerate((("主模型", self.v_show_ckpt), ("全部 LoRA", self.v_show_lora),
                                         ("顯示強度", self.v_strength), ("種子", self.v_show_seed),
                                         ("生成耗時", self.v_show_time), ("tela 版本", self.v_show_ver),
                                         ("生成設定", self.v_show_opts))):
            ttk.Checkbutton(row, text=text, variable=var).grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 8))
        ttk.Button(left, text="重新讀 JSON", command=self.reset_text).pack(anchor="e")

        g = ttk.LabelFrame(left, text="樣式", padding=6)
        g.pack(fill="x", pady=6)
        prow = ttk.Frame(g)
        prow.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Label(prow, text="位置").pack(side="left")
        for name in ("左上", "右上", "左下", "右下"):
            ttk.Radiobutton(prow, text=name, value=name, variable=self.v_pos).pack(side="left", padx=4)
        ttk.Checkbutton(prow, text="外側（不蓋住畫面）", variable=self.v_outside).pack(side="left", padx=(8, 0))
        self._scale(g, "文字大小", self.v_size, 10, 96, 1)
        self._scale(g, "X 邊距", self.v_x, 0, 300, 2)
        self._scale(g, "Y 邊距", self.v_y, 0, 300, 3)
        self._scale(g, "行距 (倍)", self.v_lh, 0.9, 2.5, 4, res=0.05)
        self._scale(g, "外框粗細", self.v_border, 0, 8, 5)
        self._scale(g, "底框透明度", self.v_box_alpha, 0.0, 1.0, 6, res=0.05)
        ttk.Checkbutton(g, text="半透明底框", variable=self.v_box).grid(row=7, column=0, sticky="w")
        cbtn = ttk.Frame(g)
        cbtn.grid(row=7, column=1, sticky="e")
        self.color_swatch = tk.Label(cbtn, width=3, bg=self.v_color.get())
        self.color_swatch.pack(side="left")
        ttk.Button(cbtn, text="文字顏色", command=self.pick_color).pack(side="left", padx=4)
        ttk.Label(g, text="字型").grid(row=8, column=0, sticky="w")
        frow = ttk.Frame(g)
        frow.grid(row=8, column=1, sticky="ew")
        ttk.Entry(frow, textvariable=self.v_font, width=26).pack(side="left", fill="x", expand=True)
        ttk.Button(frow, text="…", width=3, command=self.pick_font).pack(side="left")

        pf = ttk.LabelFrame(left, text="提示詞（讀 .meta.json 的 prompt）", padding=6)
        pf.pack(fill="x", pady=(0, 6))
        prw = ttk.Frame(pf)
        prw.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(prw, text="位置").pack(side="left")
        for name in ("不加", "左側", "右側", "最上方", "最下方"):
            ttk.Radiobutton(prw, text=name, value=name, variable=self.v_prompt_pos).pack(side="left", padx=3)
        ttk.Label(pf, text="左 / 右側：影片與圖片都可用，畫布加寬放在畫面之外；上 / 下：僅圖片", foreground="#888",
                  wraplength=430, justify="left").grid(row=1, column=0, columnspan=2, sticky="w")
        self._scale(pf, "提示詞大小", self.v_psize, 10, 72, 2)
        self._scale(pf, "側欄寬度 %", self.v_pside, 20, 120, 3)
        self._scale(pf, "最多行數 (0=全部)", self.v_pmax, 0, 200, 4)
        self._scale(pf, "底框透明度", self.v_palpha, 0.0, 1.0, 5, res=0.05)
        ttk.Checkbutton(pf, text="上 / 下：加高畫布（不蓋住原圖）", variable=self.v_pextend).grid(row=6, column=0, columnspan=2, sticky="w")

        o = ttk.LabelFrame(left, text="輸出", padding=6)
        o.pack(fill="x")
        ttk.Label(o, text="編碼器").grid(row=0, column=0, sticky="w")
        ttk.Combobox(o, textvariable=self.v_encoder, values=["libx264", "h264_nvenc", "hevc_nvenc", "libx265"],
                     width=12, state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(o, text="CRF/CQ").grid(row=0, column=2, sticky="e")
        ttk.Spinbox(o, from_=0, to=40, textvariable=self.v_crf, width=5).grid(row=0, column=3, sticky="w")
        ttk.Label(o, text="檔名後綴").grid(row=1, column=0, sticky="w")
        ttk.Entry(o, textvariable=self.v_suffix, width=12).grid(row=1, column=1, sticky="w")
        ttk.Label(o, text="輸出資料夾（空白=原資料夾）").grid(row=2, column=0, columnspan=4, sticky="w")
        orow = ttk.Frame(o)
        orow.grid(row=3, column=0, columnspan=4, sticky="ew")
        ttk.Entry(orow, textvariable=self.v_outdir, width=36).pack(side="left", fill="x", expand=True)
        ttk.Button(orow, text="…", width=3, command=self.pick_outdir).pack(side="left")
        brow = ttk.Frame(left)
        brow.pack(fill="x", pady=8)
        ttk.Button(brow, text="輸出選取項目", command=lambda: self.run_export(all_files=False)).pack(side="left")
        ttk.Button(brow, text="全部批次輸出", command=lambda: self.run_export(all_files=True)).pack(side="left", padx=6)
        self.prog = ttk.Progressbar(left, mode="determinate")
        self.prog.pack(fill="x")
        self.status = ttk.Label(left, text=f"ffmpeg: {FFMPEG}", wraplength=440, foreground="#666")
        self.status.pack(anchor="w", pady=4)

        top = ttk.Frame(right)
        top.pack(fill="x")
        ttk.Label(top, text="預覽時間 (秒)").pack(side="left")
        self.time_scale = ttk.Scale(top, from_=0, to=10, variable=self.v_time, orient="horizontal",
                                    command=lambda e: self.schedule_preview())
        self.time_scale.pack(side="left", fill="x", expand=True, padx=6)
        self.time_lbl = ttk.Label(top, text="1.0s", width=8)
        self.time_lbl.pack(side="left")
        self.canvas = tk.Label(right, bg="#222", text="加入 Tela 輸出影片或圖片（同資料夾需有 .meta.json）", fg="#aaa")
        self.canvas.pack(fill="both", expand=True, pady=6)
        self.canvas.bind("<Configure>", lambda e: self.schedule_preview())
        self.left_pane.fit_request()
        self.after(80, lambda: self.left_pane.place_sash(pw, 240))

    def _fit_geometry(self, geo):
        """套用視窗大小，但不超過目前螢幕（換螢幕 / 解析度後也不會跑到畫面外）"""
        m = re.match(r"(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?$", str(geo))
        if not m:
            return
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(int(m.group(1)), sw - 16), min(int(m.group(2)), sh - 90)  # 留標題列與工作列
        if m.group(3) is None:
            x, y = max(0, (sw - w) // 2), max(0, (sh - 90 - h) // 2)
        else:
            x, y = int(m.group(3)), int(m.group(4))
            vx, vy = self.winfo_vrootx(), self.winfo_vrooty()  # 多螢幕的整個桌面範圍
            vw, vh = max(sw, self.winfo_vrootwidth()), max(sh, self.winfo_vrootheight())
            x = max(vx, min(x, vx + vw - w))
            y = max(vy, min(y, vy + vh - 90 - h))
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _pump_ui(self) -> None:
        while True:
            try:
                fn = self._ui.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        self.after(100, self._pump_ui)

    def call_soon(self, fn) -> None:
        self._ui.put(fn)

    def _scale(self, parent, label, var, lo, hi, row, res=1):
        """Compact slider: label · slider · editable value on one line."""
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=1)
        f = ttk.Frame(parent)
        f.grid(row=row, column=1, sticky="ew", pady=1)
        tk.Scale(f, from_=lo, to=hi, resolution=res, orient="horizontal", variable=var,
                 showvalue=False, length=200, sliderlength=16, width=10).pack(side="left")
        ttk.Spinbox(f, from_=lo, to=hi, increment=res, textvariable=var, width=6).pack(side="left", padx=4)

    # ---------------- files ----------------
    def add_paths(self, paths, select: bool = True) -> None:
        for p in paths:
            p = Path(p)
            if p.suffix.lower() in MEDIA_EXTS and p not in self.files and not p.stem.endswith(self.v_suffix.get() or "\0"):
                self.files.append(p)
                self.lst.insert("end", ("✓ " if meta_for(p) else "✗ ") + p.name)
        if select and self.files and not self.lst.curselection():
            self.lst.selection_set(0)
            self.load_selected()

    def add_files(self) -> None:
        fs = filedialog.askopenfilenames(initialdir=self._dir("files_dir", "folder"),
                                         filetypes=[("影片 / 圖片", "*.mp4 *.mov *.mkv *.webm *.png *.jpg *.jpeg *.webp"),
                                                    ("影片", "*.mp4 *.mov *.mkv *.webm"),
                                                    ("圖片", "*.png *.jpg *.jpeg *.webp")])
        if fs:
            self.dirs["files_dir"] = str(Path(fs[0]).parent)
            self.save_settings()
            self.add_paths(fs)

    def _dir(self, *keys) -> str | None:
        """First remembered folder that still exists (start folder of a dialog)."""
        return next((self.dirs[k] for k in keys if self.dirs.get(k) and Path(self.dirs[k]).is_dir()), None)

    def pick_outdir(self) -> None:
        cur = self.v_outdir.get().strip()
        d = filedialog.askdirectory(initialdir=cur if cur and Path(cur).is_dir() else self._dir("folder", "files_dir"))
        if d:
            self.v_outdir.set(d)
            self.save_settings()

    def add_folder(self) -> None:
        d = filedialog.askdirectory(initialdir=str(self.folder) if self.folder else self._dir("folder", "files_dir"))
        if d:
            self.load_folder(Path(d))

    def load_folder(self, d: Path) -> None:
        """Load a folder: replaces the old list instead of adding to it."""
        try:
            items = sorted(d.iterdir())
        except OSError as e:
            messagebox.showerror("讀取資料夾失敗", str(e))
            return
        self.clear_files()
        self.folder = d
        if self.dirs["folder"] != str(d):
            self.dirs["folder"] = str(d)
            self.save_settings()                        # at once, not only when the window is closed
        self.folder_lbl.configure(text=str(d))
        self.add_paths(items)
        self.folder_lbl.configure(text=f"{d}（{len(self.files)} 個）")

    def refresh_folder(self) -> None:
        """Rescan the folder: new files appear, deleted ones go, ✓/✗ is updated. Files added by hand from
        elsewhere stay; the selection and hand-edited tag text are kept."""
        if not self.folder and not self.files:
            self.status.configure(text="請先載入資料夾", foreground="#c00")
            return
        try:
            items = sorted(self.folder.iterdir()) if self.folder else []
        except OSError as e:
            messagebox.showerror("讀取資料夾失敗", str(e))
            return
        old = list(self.files)
        selected = {self.files[i] for i in self.lst.curselection()}
        cur = self.current()
        extra = [p for p in old if p.parent != self.folder and p.is_file()]
        self.files.clear()
        self.lst.delete(0, "end")
        self.add_paths([*items, *extra], select=False)
        for i, p in enumerate(self.files):
            if p in selected:
                self.lst.selection_set(i)
        if not self.files:
            self._show_empty()
        elif self.current() != cur or cur is None:
            if not self.lst.curselection():
                self.lst.selection_set(0)
            self.load_selected()
        elif not self.txt.edit_modified():
            self.load_selected()                        # same file: re-read its JSON unless the text was edited
        new, gone = len(set(self.files) - set(old)), len(set(old) - set(self.files))
        self.folder_lbl.configure(text=f"{self.folder or '手動加入的檔案'}（{len(self.files)} 個，新增 {new}，移除 {gone}）")

    def remove_selected(self) -> None:
        sel = list(self.lst.curselection())
        if not sel:
            return
        for idx in reversed(sel):
            self.lst.delete(idx)
            del self.files[idx]
        if self.files:
            self.lst.selection_set(min(sel[0], len(self.files) - 1))
            self.load_selected()
        else:
            self._show_empty()

    def clear_files(self) -> None:
        self.files.clear()
        self.lst.delete(0, "end")
        self.folder = None
        self.folder_lbl.configure(text="（尚未載入資料夾）")
        self._show_empty()

    def _show_empty(self) -> None:
        self.preview_img = None
        self.canvas.configure(image="", text="加入 Tela 輸出影片或圖片（同資料夾需有 .meta.json）")
        self.txt.delete("1.0", "end")
        self.txt.edit_modified(False)

    def current(self) -> Path | None:
        sel = self.lst.curselection()
        return self.files[sel[0]] if sel else None

    def load_selected(self) -> None:
        v = self.current()
        if not v:
            return
        try:
            w, h, dur = probe(v)
        except Exception:
            w, h, dur = 0, 0, 10
        self.dims = (w, h)
        if is_image(v):
            dur = 0.1
        self.time_scale.configure(state="disabled" if is_image(v) else "normal")
        self.duration = max(dur, 0.1)
        self.time_scale.configure(to=max(dur - 0.05, 0.1))
        self.v_time.set(min(self.v_time.get(), self.duration - 0.05))
        self.reset_text()

    # ---------------- text ----------------
    def build_lines(self, video: Path) -> list[str]:
        m = read_meta(video)
        lines = []
        def fmt(name, strength):
            s = strip_ext(name)
            if self.v_strength.get() and strength is not None:
                s += f" ×{strength:g}"
            return s
        if self.v_show_ckpt.get() and m.get("checkpoint"):
            lines.append(strip_ext(m["checkpoint"]))
        if self.v_show_lora.get():
            lines += [fmt(name, st) for name, st in m.get("loras", [])]
        if self.v_show_opts.get() and m.get("options"):
            lines.append(m["options"])
        info = []
        if self.v_show_seed.get() and m.get("seed") is not None:
            info.append(f"seed {m['seed']}")
        if self.v_show_time.get() and m.get("gen_seconds") is not None:
            info.append(f"生成 {m['gen_seconds']:.1f} s")
        if self.v_show_ver.get() and m.get("tela_version"):
            info.append(f"tela v{m['tela_version']}")
        if info:
            lines.append("  ·  ".join(info))
        return lines

    def reset_text(self) -> None:
        v = self.current()
        self.txt.delete("1.0", "end")
        if v:
            self.txt.insert("1.0", "\n".join(self.build_lines(v)))
            self.txt.edit_modified(False)
        self.schedule_preview()

    def on_option_change(self) -> None:
        self.color_swatch.configure(bg=self.v_color.get())
        self.reset_text() if not self.txt.edit_modified() else self.schedule_preview()

    def pick_color(self) -> None:
        c = colorchooser.askcolor(self.v_color.get())[1]
        if c:
            self.v_color.set(c)

    def pick_font(self) -> None:
        f = filedialog.askopenfilename(initialdir=r"C:\Windows\Fonts" if os.name == "nt" else "/",
                                       filetypes=[("字型", "*.ttf *.ttc *.otf")])
        if f:
            self.v_font.set(f)

    # ---------------- filter ----------------
    def _int(self, var, default: int) -> int:
        try:
            return int(var.get())
        except (tk.TclError, ValueError):              # 數值框正在輸入、暫時是空的
            return default

    def fit_prompt(self, prompt: str, size: int, width: int, height: int) -> tuple[list[str], int, int, bool]:
        """換行並讓全部行數放得進 height（0 = 不限）：放不下就縮小文字 → (行, 字級, 行高, 放得下)"""
        lh, font, mx = float(self.v_lh.get()), self.v_font.get().strip(), self._int(self.v_pmax, 0)

        def lay(sz):
            pitch, margin = max(1, round(sz * lh)), max(10, sz // 2)
            lines = wrap_text(prompt, sz, width - 2 * margin, font)
            if mx and len(lines) > mx:
                lines = lines[:mx]
                lines[-1] = lines[-1][: max(1, len(lines[-1]) - 1)] + "…"
            return lines, sz, pitch, not height or len(lines) * pitch + 2 * margin <= height
        best = lay(size)
        if best[3]:
            return best
        lo, hi = min(size, max(12, round(height / 75))), size - 1      # 再小就看不清楚了
        best = lay(lo)
        while best[3] and lo < hi:
            mid = (lo + hi + 1) // 2
            t = lay(mid)
            if t[3]:
                best, lo = t, mid
            else:
                hi = mid - 1
        return best

    def prompt_band(self, video: Path, width: int, tag: str, height: int = 0) -> tuple[str, int, bool]:
        """Extra canvas above / below with the wrapped prompt → (filter, band height, on top)."""
        where = self.v_prompt_pos.get()
        side = where in ("左側", "右側")
        self.prompt_note = ""
        prompt = read_meta(video).get("prompt", "") if where != "不加" and (side or is_image(video)) else ""
        if not prompt or width <= 0:
            return "", 0, False
        if side:
            return self.side_band(prompt, width, where == "左側", tag, height)
        want = self._int(self.v_psize, 22)
        lines, size, pitch, _ok = self.fit_prompt(prompt, want, width, 0 if self.v_pextend.get() else height)
        margin = max(10, size // 2)
        self.prompt_note = self._note(lines, want, size)
        band = len(lines) * pitch + 2 * margin
        band += band % 2                       # even height keeps yuv420p video happy
        top = where == "最上方"
        a = float(self.v_palpha.get())
        if self.v_pextend.get():
            parts = [f"pad=iw:ih+{band}:0:{band if top else 0}:color=0x111111"]   # extra strip, picture untouched
        else:
            parts = [f"drawbox=x=0:y={0 if top else f'ih-{band}'}:w=iw:h={band}:color=black@{a:.2f}:t=fill"] if a > 0 else []
        common = ["expansion=none", f"fontsize={size}", f"fontcolor={self.v_color.get()}", f"x={margin}"]
        if self.v_border.get() > 0:
            common += [f"borderw={max(1, int(self.v_border.get()) - 1)}", "bordercolor=black@0.85"]
        if self.v_font.get().strip():
            common.append(f"fontfile='{ff_path(self.v_font.get().strip())}'")
        y0 = margin if top else f"h-{band}+{margin}"
        for i, line in enumerate(lines):
            tf = self.tmpdir / f"prompt_{tag}_{i}.txt"
            tf.write_text(line, encoding="utf-8")
            y = f"{y0}+{i * pitch}" if not top else str(margin + i * pitch)
            parts.append("drawtext=" + ":".join([f"textfile='{ff_path(str(tf))}'", *common, f"y={y}"]))
        return ",".join(parts), band, top

    @staticmethod
    def _note(lines, want: int, size: int, wider: int = 0) -> str:
        t = f"提示詞 {len(lines)} 行"
        if size != want:
            t += f"，為放下全部，文字 {want}→{size}"
        return t + (f"、側欄加寬到 {wider}%" if wider else "")

    def side_band(self, prompt: str, width: int, left: bool, tag: str, height: int = 0) -> tuple[str, int, str]:
        """Prompt beside the picture: canvas widened left / right (never covers the video) → (filter, band, side)."""
        want, pct, wider = self._int(self.v_psize, 22), max(20, self._int(self.v_pside, 45)), 0
        while True:
            band = max(120, int(width * pct / 100))
            band += band % 2                                  # even width keeps yuv420p video happy
            lines, size, pitch, ok = self.fit_prompt(prompt, want, band, height)
            if ok or pct >= 400:
                break
            pct = wider = pct + 15                            # 縮到最小字還放不下就加寬側欄
        margin = max(10, size // 2)
        self.prompt_note = self._note(lines, want, size, wider)
        parts = [f"pad=iw+{band}:ih:{band if left else 0}:0:color=0x111111"]
        common = ["expansion=none", f"fontsize={size}", f"fontcolor={self.v_color.get()}",
                  f"x={margin}" if left else f"x=w-{band}+{margin}"]
        if self.v_border.get() > 0:
            common += [f"borderw={max(1, int(self.v_border.get()) - 1)}", "bordercolor=black@0.85"]
        if self.v_font.get().strip():
            common.append(f"fontfile='{ff_path(self.v_font.get().strip())}'")
        for i, line in enumerate(lines):
            tf = self.tmpdir / f"prompt_{tag}_{i}.txt"
            tf.write_text(line, encoding="utf-8")
            parts.append("drawtext=" + ":".join([f"textfile='{ff_path(str(tf))}'", *common, f"y={margin + i * pitch}"]))
        return ",".join(parts), band, "left" if left else "right"

    def full_filter(self, video: Path, lines: list[str], tag: str, width: int, height: int = 0) -> str:
        band_f, band, where = self.prompt_band(video, width, tag, height)
        if width > 0 and not self.v_outside.get():           # 畫面上的標籤太長也自動換行，不超出畫面
            size = self._int(self.v_size, 24)
            room = max(size * 4, width - 2 * self._int(self.v_x, 16) - 8)
            lines = [r for ln in lines for r in wrap_text(ln, size, room, self.v_font.get().strip())]
        if self.v_outside.get() and width > 0:               # 標籤放在整個畫面（含提示詞側欄）的上方 / 下方
            tag_f = self.outside_band(lines, tag, width + (band if where in ("left", "right") else 0)) if lines else ""
        elif where in ("left", "right"):                     # keep the tag on the picture, not on the side band
            tag_f = self.filter_for(lines, tag, xshift=band if where == "left" else 0,
                                    xgap=band if where == "right" else 0) if lines else ""
        else:
            top = where is True
            tag_f = self.filter_for(lines, tag, shift=band if top else 0, bottom_gap=0 if top else band) if lines else ""
        return ",".join(x for x in (band_f, tag_f) if x) or "null"

    def outside_band(self, lines: list[str], tag: str, width: int) -> str:
        """模型標籤放在畫面外：依「位置」加高上方或下方畫布，太長的檔名自動換行"""
        size = self._int(self.v_size, 24)
        pitch = max(1, round(size * float(self.v_lh.get())))
        pos, mx, my = self.v_pos.get(), self._int(self.v_x, 16), self._int(self.v_y, 14)
        room = max(size * 4, width - 2 * mx)
        rows = [r for ln in lines for r in wrap_text(ln, size, room, self.v_font.get().strip())]
        band = len(rows) * pitch + 2 * my
        band += band % 2
        top = pos.endswith("上")
        parts = [f"pad=iw:ih+{band}:0:{band if top else 0}:color=0x111111"]
        common = ["expansion=none", f"fontsize={size}", f"fontcolor={self.v_color.get()}",
                  f"x=w-text_w-{mx}" if pos.startswith("右") else f"x={mx}"]
        if self.v_font.get().strip():
            common.append(f"fontfile='{ff_path(self.v_font.get().strip())}'")
        for i, line in enumerate(rows):
            tf = self.tmpdir / f"text_{tag}_{i}.txt"
            tf.write_text(line, encoding="utf-8")
            y = my + i * pitch
            parts.append("drawtext=" + ":".join([f"textfile='{ff_path(str(tf))}'", *common, f"y={y if top else f'h-{band}+{y}'}"]))
        return ",".join(parts)

    def filter_for(self, lines: list[str], tag: str, shift: int = 0, bottom_gap: int = 0,
                   xshift: int = 0, xgap: int = 0) -> str:
        """One drawtext per line: line pitch = font size × 行距, independent of the font's own metrics.
        shift / bottom_gap keep the tag on the picture when a prompt band was added above / below."""
        size = int(self.v_size.get())
        pitch = max(1, round(size * float(self.v_lh.get())))
        pos = self.v_pos.get()
        mx, my, n = int(self.v_x.get()), int(self.v_y.get()), len(lines)
        my_top, my_bot = my + shift, my + bottom_gap
        x_expr = f"w-text_w-{mx + xgap}" if pos.startswith("右") else str(mx + xshift)
        common = ["expansion=none", f"fontsize={size}", f"fontcolor={self.v_color.get()}", f"x={x_expr}"]
        if self.v_font.get().strip():
            common.append(f"fontfile='{ff_path(self.v_font.get().strip())}'")
        if self.v_border.get() > 0:
            common += [f"borderw={int(self.v_border.get())}", "bordercolor=black@0.85"]
        if self.v_box.get():
            pad = max(2, round((pitch - size) / 2) + 1)
            common += ["box=1", f"boxcolor=black@{self.v_box_alpha.get():.2f}", f"boxborderw={pad}"]
        parts = []
        for i, line in enumerate(lines):
            tf = self.tmpdir / f"text_{tag}_{i}.txt"
            tf.write_text(line, encoding="utf-8")
            parts.append("drawtext=" + ":".join([f"textfile='{ff_path(str(tf))}'", *common,
                                                 (f"y=h-{my_bot + (n - 1 - i) * pitch + size}" if pos.endswith("下") else f"y={my_top + i * pitch}")]))
        return ",".join(parts)

    def lines_now(self) -> list[str]:
        return [l for l in self.txt.get("1.0", "end").splitlines() if l.strip()]

    # ---------------- preview ----------------
    def schedule_preview(self) -> None:
        self.time_lbl.configure(text=f"{self.v_time.get():.1f}s")
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(250, self.render_preview)

    def render_preview(self) -> None:
        self._preview_job = None
        v = self.current()
        if not v:
            return
        lines = self.lines_now()
        vf = self.full_filter(v, lines, "preview", *self.dims)
        out = self.tmpdir / "preview.png"
        cw, ch = max(self.canvas.winfo_width() - 4, 200), max(self.canvas.winfo_height() - 4, 150)
        vf += f",scale=w={cw}:h={ch}:force_original_aspect_ratio=decrease"
        t = 0.0 if is_image(v) else float(self.v_time.get())   # read Tk variables on the Tk thread only
        threading.Thread(target=self._preview_worker, args=(v, vf, out, t), daemon=True).start()

    def _preview_worker(self, v: Path, vf: str, out: Path, t: float) -> None:
        cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(v),
               "-frames:v", "1", "-vf", vf, str(out)]
        err = run_ffmpeg(cmd, self.tmpdir / "preview_filter.txt")
        self.call_soon(lambda: self._show_preview(out, err))

    def _show_preview(self, out: Path, err: str) -> None:
        if err or not out.is_file():
            self.status.configure(text="預覽失敗：" + (err[-300:] or "ffmpeg 無輸出"), foreground="#c00")
            return
        if not self.files:                              # list was cleared while ffmpeg ran
            return
        self.preview_img = tk.PhotoImage(file=str(out))
        self.canvas.configure(image=self.preview_img, text="")
        self.status.configure(text="預覽 OK（正式輸出為原解析度，字體大小以像素計）" + (f"\n{self.prompt_note}" if self.prompt_note else ""), foreground="#666")

    # ---------------- export ----------------
    def run_export(self, all_files: bool) -> None:
        sel = [self.files[i] for i in self.lst.curselection()]
        targets = list(self.files) if all_files else sel
        if not targets:
            messagebox.showinfo("提示", "請先加入並選取影片或圖片")
            return
        # 只輸出單支時套用手動修改的文字；多支時每支依自己的 JSON 產生
        manual = self.lines_now() if (not all_files and len(targets) == 1) else None
        self.save_settings()
        # everything that touches Tk is prepared here, on the Tk thread
        enc, crf, suffix = self.v_encoder.get(), int(self.v_crf.get()), self.v_suffix.get()
        outroot = self.v_outdir.get().strip()
        jobs = []
        for i, v in enumerate(targets):
            lines = manual if manual is not None else self.build_lines(v)
            try:
                width, height = probe(v)[:2]
            except Exception:  # noqa: BLE001
                width, height = 0, 0
            vf = self.full_filter(v, lines, f"exp{i}", width, height)
            outdir = Path(outroot) if outroot else v.parent
            jobs.append((v, vf, outdir / f"{v.stem}{suffix}{v.suffix}"))
        threading.Thread(target=self._export_worker, args=(jobs, enc, crf), daemon=True).start()

    def _export_worker(self, jobs: list, enc: str, crf: int) -> None:
        ok, fail = 0, []
        total = len(jobs)
        for i, (v, vf, out) in enumerate(jobs):
            out.parent.mkdir(parents=True, exist_ok=True)
            q = ["-crf", str(crf), "-preset", "medium"] if enc.startswith("lib") else \
                ["-rc", "vbr", "-cq", str(crf), "-b:v", "0", "-preset", "p5"]
            if is_image(v):                    # still: one frame, same format (JPEG/WebP at high quality)
                ext = out.suffix.lower()
                qi = ["-q:v", "2"] if ext in (".jpg", ".jpeg") else (["-quality", "95"] if ext == ".webp" else [])
                cmd = [FFMPEG, "-y", "-v", "error", "-i", str(v), "-vf", vf, "-frames:v", "1", *qi, str(out)]
            else:
                cmd = [FFMPEG, "-y", "-v", "error", "-i", str(v), "-vf", vf,
                       "-c:v", enc, *q, "-pix_fmt", "yuv420p", "-c:a", "copy", "-map_metadata", "0",
                       "-movflags", "+faststart", str(out)]
            self.call_soon(lambda i=i, v=v: (self.status.configure(text=f"輸出中 {i+1}/{total}：{v.name}", foreground="#06c"),
                                             self.prog.configure(maximum=total, value=i)))
            err = run_ffmpeg(cmd, self.tmpdir / f"exp{i}_filter.txt")
            if not err:
                ok += 1
                meta = meta_for(v)
                if meta:  # keep the meta next to the tagged copy too
                    try:
                        shutil.copy2(meta, out.with_name(out.stem + ".meta.json"))
                    except OSError:
                        pass
            else:
                fail.append(f"{v.name}: {err[-200:]}")
        msg = f"完成 {ok}/{total}" + ("\n\n失敗：\n" + "\n".join(fail) if fail else "")
        self.call_soon(lambda: (self.prog.configure(value=total),
                                self.status.configure(text=msg.splitlines()[0], foreground="#080" if not fail else "#c00"),
                                messagebox.showinfo("輸出結果", msg)))

    # ---------------- settings ----------------
    def _setting_vars(self) -> dict:
        return {"font": self.v_font, "size": self.v_size, "color": self.v_color, "x": self.v_x, "y": self.v_y,
                "line_height": self.v_lh, "position": self.v_pos, "outside": self.v_outside, "box": self.v_box, "box_alpha": self.v_box_alpha,
                "border": self.v_border, "show_strength": self.v_strength, "show_ckpt": self.v_show_ckpt,
                "show_lora": self.v_show_lora, "show_seed": self.v_show_seed, "show_time": self.v_show_time,
                "show_version": self.v_show_ver, "show_options": self.v_show_opts, "prompt_position": self.v_prompt_pos, "prompt_size": self.v_psize,
                "prompt_max_lines": self.v_pmax, "prompt_box_alpha": self.v_palpha, "prompt_extend": self.v_pextend,
                "prompt_side_width": self.v_pside,
                "encoder": self.v_encoder,
                "crf": self.v_crf, "suffix": self.v_suffix, "outdir": self.v_outdir}

    def load_settings(self) -> None:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        for key, var in self._setting_vars().items():
            if key in data:
                try:
                    var.set(data[key])
                except tk.TclError:
                    pass
        self.dirs.update({k: str(data.get(k) or "") for k in self.dirs})
        geo = data.get("geometry")
        if geo:
            self._fit_geometry(geo)

    def save_settings(self) -> None:
        data = {k: v.get() for k, v in self._setting_vars().items()}
        data["geometry"] = self.geometry()
        data.update(self.dirs)
        try:
            SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def on_close(self) -> None:
        self.save_settings()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
