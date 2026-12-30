# -*- coding: utf-8 -*-
"""tela 影片檢視器：讀取整個 output 資料夾的 MP4，顯示內嵌的模型 / LoRA / 完整提示詞，並用 ffmpeg 播放。

- 資料來源：MP4 內嵌的 tela 設定（comment 標籤）；沒有內嵌時改讀同名的 .meta.json / .json
- 長影片：依 tela 的分窗與 [Shot N] At MM:SS，播放時自動捲到目前的 || 分段 / 鏡頭；雙擊段落可跳到該時間
- 播放：ffmpeg 解碼畫面到視窗內，ffplay 播放聲音並當時間基準
- 刪除：影片和同名的 .meta.json / .json 一起移到資源回收筒（Delete 鍵），接著播放下一支
- 需求：Python 3.8+、ffmpeg / ffprobe / ffplay（PATH、本程式旁邊、或按「ffmpeg 位置」指定）
- 選用：pip install tkinterdnd2（可把資料夾或影片拖進視窗）
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    BaseTk = TkinterDnD.Tk
except Exception:  # noqa: BLE001 - 沒裝就不能拖放，其他功能照常
    DND_FILES, BaseTk = None, tk.Tk

APP = "tela 影片檢視器"
HERE = Path(__file__).resolve().parent
CFG = HERE / "tela_video_viewer_settings.json"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXTS = (".mp4", ".mov", ".mkv", ".webm")


# ---------------------------------------------------------------- 工具
def load_cfg():
    try:
        d = json.loads(CFG.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cfg(d):
    try:
        CFG.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def find_tool(name, folder=""):
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (folder, HERE, HERE / "ffmpeg" / "bin", HERE / "ffmpeg", HERE.parent / "ffmpeg" / "bin"):
        if d and (Path(d) / exe).is_file():
            return str(Path(d) / exe)
    return shutil.which(name) or ""


def split_spec(spec):
    """'檔名.safetensors:0.8:fold' → (檔名, 強度, 模式)；路徑裡的 C: 不會被當成分隔"""
    m = re.match(r"^(.*?\.(?:safetensors|sft|pt|ckpt))(?::(.*))?$", spec, re.I | re.S)
    path, rest = (m.group(1), m.group(2) or "") if m else (spec, "")
    parts = rest.split(":") if rest else []
    return re.split(r"[\\/]", path)[-1], (parts[0] if parts else "1") or "1", ":".join(parts[1:])


# ---------------------------------------------------------------- 提示詞時間軸
def window_spans(frames, win, overlap=22):
    """tela 分窗的 [(起, 迄)] 秒；與 tela 相同算法：17 幀 = 5 個 latent，最後一窗貼齊片尾"""
    lat = lambda n: (n - 5) // 17 * 5 + 2  # noqa: E731
    total, w = lat(5 + -(-max(0, frames - 5) // 17) * 17), lat(win)
    if win < 22 or total <= w:
        return [(0.0, frames / 24)]
    stride = max(5, (w - max(5, round(overlap * 5 / 17)) + 2) // 5 * 5)
    return [(x * 3.4 / 24, min(frames, x * 3.4 + win) / 24) for x in [*range(0, total - w, stride), total - w]]


SHOT_RE = re.compile(r"\[\s*(?:Shot|鏡頭|镜头)\s*(\d+)\s*\]", re.I)
AT_RE = re.compile(r"[\s,:：(\[]*(?:At\s+)?(?:(\d+):(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*s?\s*[-–~]\s*\d+(?:\.\d+)?\s*s)", re.I)
BODY_RE = re.compile(r"^\s*(?:detailed_description|integrated_multimodal_description)\s*:", re.I | re.M)
NEXT_RE = re.compile(r"^\s*(?:overall_soundscape|non_diegetic_music|retention_analysis|subject_definitions|summary)\s*:", re.I | re.M)


def find_shots(text, a, b):
    """text[a:b] 這一段裡的鏡頭 → [(編號, 相對秒數或 None, 起, 迄)]"""
    m = BODY_RE.search(text, a, b)
    if m:                                                      # 只看描述段，前面的 (throughout [Shot 1]) 不算
        n = NEXT_RE.search(text, m.end(), b)
        a, b = m.end(), n.start() if n else b
    out, last = [], 0
    for m in SHOT_RE.finditer(text, a, b):
        if int(m.group(1)) > last:                             # 內文再提到前面的鏡頭不算新鏡頭
            last = int(m.group(1))
            t = AT_RE.match(text, m.end(), b)
            sec = None if not t else int(t.group(1)) * 60 + float(t.group(2)) if t.group(1) else float(t.group(3))
            out.append([last, sec, m.start(), b])
    for x, y in zip(out, out[1:]):
        x[3] = y[2]
    return out


def make_timeline(text, plan, dur):
    """→ ([(起秒, 迄秒, 起字元, 迄字元, 說明)], 是否推估)；只有一個區間時回傳空清單"""
    frames, win = plan.get("frames") or round(dur * 24), plan.get("win") or 0
    segs, guess = plan.get("segs"), False
    if segs:                                                   # --shots 分鏡：每鏡長度已知
        spans, t = [], 0.0
        for d in plan["durs"]:
            spans.append((t, t + d))
            t += d
        unit = "鏡頭"
    else:
        unit = "窗"
        spans = window_spans(frames, win, plan.get("overlap", 22)) if win else [(0.0, dur)]
        sep = r"\|\|" if "||" in text else r"\s\|\s" if len(spans) > 1 and "\n" not in text.strip() else None
        cuts = [(m.start(), m.end()) for m in re.finditer(sep, text)] if sep else []
        segs = list(zip([0] + [c[1] for c in cuts], [c[0] for c in cuts] + [len(text)]))
        segs = [(a, b) for a, b in segs if text[a:b].strip()]
        if len(segs) > 1 and len(spans) == 1:                  # 沒有分窗紀錄：平均分配
            guess = True
            spans = [(dur * i / len(segs), dur * (i + 1) / len(segs)) for i in range(len(segs))]
    if not segs or dur <= 0:
        return [], False
    out = []
    for i, (t0, t1) in enumerate(spans):
        a, b = segs[min(i, len(segs) - 1)]                     # 窗比段多時，tela 重複最後一段
        a += len(text[a:b]) - len(text[a:b].lstrip())
        b = a + len(text[a:b].rstrip())
        lo = (t0 + spans[i - 1][1]) / 2 if i else 0.0          # 重疊區的中點換窗
        hi = (spans[i + 1][0] + t1) / 2 if i + 1 < len(spans) else max(dur, t1)
        head = f"第 {i + 1}/{len(spans)} {unit}" if len(spans) > 1 else ""
        shots = find_shots(text, a, b)
        if not shots:
            out.append((lo, hi, a, b, head))
            continue
        ts = [x[1] for x in shots]
        # 時間預設以窗開頭為 0；rope=global 或寫的時間超過窗長時，視為整支影片的時間
        base = 0.0 if plan.get("global") or any(x is not None and x > t1 - t0 + 0.5 for x in ts) else t0
        ts = [base + x if x is not None else None for x in ts]
        ts[0] = t0 if ts[0] is None else ts[0]
        for k in range(1, len(ts)):                            # 沒寫時間的鏡頭：在前後已知時間之間平均分配
            if ts[k] is None:
                n = next((q for q in range(k, len(ts)) if ts[q] is not None), len(ts))
                ts[k] = ts[k - 1] + ((ts[n] if n < len(ts) else t1) - ts[k - 1]) / (n - k + 1)
                guess = True
        for k, x in enumerate(shots):
            u = lo if k == 0 else max(lo, ts[k])
            v = min(hi, ts[k + 1]) if k + 1 < len(ts) else hi
            if v - u > 0.02:
                out.append((u, v, x[2], x[2] + len(text[x[2]:x[3]].rstrip()), f"{head} [Shot {x[0]}]".strip()))
    return (out, guess) if len({x[2] for x in out}) > 1 else ([], False)


def num(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def from_spec(j):
    """tela 內嵌的 RenderSpec"""
    opts = [o.split("=", 1) for o in j.get("options") or [] if isinstance(o, str) and "=" in o]
    one = {k: v for k, v in opts}
    models, base = [], lambda p: re.split(r"[\\/]", str(p))[-1]
    ck = j.get("model") or one.get("checkpoint")
    if ck:
        models.append(("模型", base(ck), ""))
    for k, v in opts:
        if k == "lora" and v.lower() not in ("none", "off", ""):
            n, st, mode = split_spec(v)
            models.append(("LoRA", n, st + (f" · {mode}" if mode else "")))
    for r in j.get("refmods") or []:
        n, st, _ = split_spec(str(r))
        models.append(("RefMod", n, st))
    for k, label in (("controlnet", "ControlNet"), ("latent-upscaler", "二採放大"), ("upscaler", "放大"),
                     ("dwd-adapter", "DWD"), ("text-encoder", "文字編碼器")):
        if one.get(k, "").lower() not in ("", "off", "none", "auto"):
            models.append((label, base(one[k]), ""))
    par = []
    for label, v in (("尺寸", j.get("size")), ("seed", j.get("seed")), ("取樣器", one.get("sampler") or j.get("sampler")),
                     ("步數", len(one["knots"].split(",")) - 1 if one.get("knots") else one.get("steps") or j.get("steps")),
                     ("CFG", j.get("cfg")), ("聲音", one.get("audio")),
                     ("分窗", one.get("window-frames") if one.get("window-frames") not in (None, "0") else None),
                     ("tela", j.get("tela_version"))):
        if v not in (None, ""):
            par.append(f"{label} {v}")
    refs = [base(re.sub(r":(?:[\d.]+mp|\d+x\d+|match|max|prompt|w[\d,\-]+)(?=:|$)", "", str(r))) for r in j.get("refs") or []]
    prompt = str(j.get("prompt") or "").replace("\r\n", "\n")
    plan = {"frames": num(j.get("frames")), "win": num(one.get("window-frames")), "overlap": num(one.get("window-overlap"), 22),
            "global": one.get("window-rope") == "global"}
    if not prompt and isinstance(j.get("shots"), list):
        segs, durs = [], []
        for i, x in enumerate(x for x in j["shots"] if isinstance(x, dict)):
            prompt += ("\n\n" if prompt else "") + f"── 分鏡 {i + 1} ──\n"
            body = str(x.get("prompt") or "").replace("\r\n", "\n")
            segs.append((len(prompt), len(prompt) + len(body)))
            prompt += body
            durs.append((num(x.get("frames")) or num(float(x.get("seconds") or 0) * 24) or num(j.get("frames")) or 124) / 24)
        plan = {"segs": segs, "durs": durs}
    return {"models": models, "prompt": prompt, "neg": str(j.get("prompt_neg") or one.get("prompt-neg") or ""),
            "params": par, "refs": refs, "source": "影片內嵌", "plan": plan}


def from_panel(j):
    """H3 Panel 的 .meta.json"""
    models = [("模型", j["checkpoint"], "")] if j.get("checkpoint") else []
    loras = j.get("loras") or [{"file": j[k], "strength": ""} for k in ("lora", "lora2") if j.get(k)]
    for x in loras:
        mode = str(x.get("mode") or "auto")
        models.append(("LoRA", re.split(r"[\\/]", str(x.get("file", "")))[-1],
                       str(x.get("strength", "")) + (f" · {mode}" if mode != "auto" else "")))
    if j.get("upscaler"):
        models.append(("放大", str(j["upscaler"]), ""))
    par = [f"{a} {j[k]}" for a, k in (("尺寸", "size"), ("seed", "seed"), ("tela", "tela_version")) if j.get(k)]
    cmd = str((j.get("tela") or {}).get("render_command") or "") if isinstance(j.get("tela"), dict) else ""
    arg = lambda k: num((re.search(rf"--{k}\W+(\d+)", cmd) or [0, 0])[1])  # noqa: E731
    p = j.get("params") if isinstance(j.get("params"), dict) else {}
    plan = {"frames": arg("frames") or num(j.get("frames")), "win": arg("window-frames") or num(p.get("window")),
            "overlap": arg("window-overlap") or 22, "global": bool(re.search(r"--window-rope\W+global", cmd))}
    return {"models": models, "prompt": str(j.get("prompt") or "").replace("\r\n", "\n"), "neg": str(j.get("prompt_neg") or ""),
            "params": par, "refs": [], "source": ".meta.json", "plan": plan}


def read_info(path, ffprobe):
    """影片資訊 + tela 設定。讀不到時 err 有說明，不丟例外"""
    d = {"w": 0, "h": 0, "fps": 24.0, "dur": 0.0, "audio": False, "models": [], "prompt": "", "neg": "",
         "params": [], "refs": [], "source": "", "err": "", "timeline": [], "guess": False}
    tag = ""
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                           capture_output=True, stdin=subprocess.DEVNULL, creationflags=NOWIN, timeout=60)
        j = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        for s in j.get("streams", []):
            if s.get("codec_type") == "audio":
                d["audio"] = True
            elif s.get("codec_type") == "video" and not d["w"]:
                d["w"], d["h"] = int(s.get("width") or 0), int(s.get("height") or 0)
                a, _, b = str(s.get("avg_frame_rate") or "24/1").partition("/")
                d["fps"] = (float(a) / float(b or 1)) if float(b or 1) and float(a) else 24.0
                rot = next((abs(int(float(x["rotation"]))) for x in s.get("side_data_list", []) if "rotation" in x), 0)
                if rot % 180 == 90:
                    d["w"], d["h"] = d["h"], d["w"]
        f = j.get("format", {})
        d["dur"] = float(f.get("duration") or 0)
        tags = {k.lower(): v for k, v in (f.get("tags") or {}).items()}
        tag = tags.get("comment") or tags.get("tela") or tags.get("description") or ""
        if not d["w"]:
            d["err"] = "無法讀取影片（檔案損壞或還在寫入）"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        d["err"] = f"無法讀取影片：{e}"
    got = None
    try:
        j = json.loads(tag)
        if isinstance(j, dict) and ("prompt" in j or "options" in j or "shots" in j):
            got = from_spec(j)
    except ValueError:
        pass
    p = Path(path)
    for side in (p.with_name(p.stem + ".meta.json"), p.with_suffix(".json")):
        if got and got["models"] and got["prompt"]:
            break
        try:
            j = json.loads(side.read_text(encoding="utf-8-sig"))
            alt = from_spec(j) if "options" in j else from_panel(j)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            continue
        if not got:
            got = alt
        else:
            if not got["prompt"]:
                got["prompt"], got["plan"] = alt["prompt"], alt["plan"]
            got["models"] = got["models"] or alt["models"]
    if got:
        d.update(got)
        try:
            d["timeline"], d["guess"] = make_timeline(got["prompt"], got["plan"], d["dur"])
        except (ValueError, IndexError, TypeError, ZeroDivisionError):
            pass                                               # 提示詞格式特殊：只是不能跟隨，其他照常
    return d


def sidecars(p):
    return [x for x in (p.with_name(p.stem + ".meta.json"), p.with_suffix(".json"), p.with_suffix(".txt")) if x.is_file()]


def to_trash(paths):
    """移到資源回收筒；失敗丟 OSError"""
    paths = [os.path.abspath(str(p)) for p in paths]
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Op(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                        ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
                        ("maps", ctypes.c_void_p), ("title", ctypes.c_void_p)]
        buf = ctypes.create_unicode_buffer("\0".join(paths) + "\0")       # 結尾要有兩個 \0
        # 可復原 | 不再詢問 | 不顯示進度 | 不顯示錯誤視窗 | 無法放進回收筒（網路磁碟等）時先警告
        op = Op(None, 3, ctypes.addressof(buf), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, 0, None, None)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if op.aborted:
            raise OSError("已取消")
        if rc:
            raise OSError("檔案正在使用中" if rc == 32 else f"Windows 錯誤代碼 {rc}")
    elif sys.platform == "darwin":
        for p in paths:
            dst = Path.home() / ".Trash" / os.path.basename(p)
            shutil.move(p, str(dst if not dst.exists() else dst.with_name(f"{int(time.time())}_{dst.name}")))
    else:
        r = subprocess.run(["gio", "trash", *paths], capture_output=True, text=True)
        if r.returncode:
            raise OSError(r.stderr.strip() or "無法移到垃圾桶")


def hms(t):
    t = max(0, int(t))
    return f"{t // 60}:{t % 60:02d}"


# ---------------------------------------------------------------- 播放器
class Player(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.path, self.info = None, None
        self.gen = 0                 # 每次重新開始就 +1，舊執行緒看到不同就結束
        self.procs = []
        self.frames = queue.Queue(maxsize=10)
        self.playing, self.pos, self.eof = False, 0.0, False
        self.aclock = None           # (ffplay 回報的秒數, 收到的時間)
        self.wall = None
        self.dragging, self._resize, self._size = False, None, (0, 0)
        self.next = None
        self.img = None
        bar = ttk.Frame(self, padding=(0, 6, 0, 0))
        bar.pack(side="bottom", fill="x")
        self.btn = ttk.Button(bar, text="▶ 播放", width=8, command=self.toggle)
        self.btn.pack(side="left")
        self.lbl = ttk.Label(bar, text="0:00 / 0:00", width=13, anchor="center")
        self.lbl.pack(side="left", padx=4)
        self.loop = tk.BooleanVar(value=bool(app.cfg.get("loop", True)))
        self.vol = tk.IntVar(value=int(app.cfg.get("volume", 80)))
        v = ttk.Scale(bar, from_=0, to=100, length=80, value=self.vol.get(), command=lambda x: self.vol.set(int(float(x))))
        v.pack(side="right")
        v.bind("<ButtonRelease-1>", lambda e: self.playing and self.start(self.pos))
        ttk.Label(bar, text="音量").pack(side="right", padx=(6, 2))
        ttk.Checkbutton(bar, text="循環", variable=self.loop).pack(side="right", padx=4)
        self.seek = ttk.Scale(self, from_=0, to=1)
        self.seek.pack(side="bottom", fill="x", pady=(6, 0))
        self.seek.bind("<Button-1>", self._seek_down)
        self.seek.bind("<B1-Motion>", self._seek_move)
        self.seek.bind("<ButtonRelease-1>", self._seek_up)
        self.cv = tk.Canvas(self, background="#111", highlightthickness=0, width=320, height=240)
        self.cv.pack(fill="both", expand=True)
        self.item = self.cv.create_image(0, 0, anchor="center")
        self.msg = self.cv.create_text(0, 0, fill="#aaa", justify="center", text="選擇左側的影片開始播放")
        self.cv.bind("<Configure>", self._on_resize)
        self.cv.bind("<Button-1>", lambda e: (self.cv.focus_set(), self.toggle()))
        self.after(10, self._tick)

    # -- 開始 / 停止
    def open(self, path, info):
        self.path, self.info = path, info
        self.seek.configure(to=max(0.1, info["dur"]))
        self.start(0.0)

    def close(self):
        self._kill()
        self.path, self.info, self.playing = None, None, False
        self.cv.itemconfigure(self.item, image="")
        self.img = None
        self.text("選擇左側的影片開始播放")
        self._ui()

    def text(self, t):
        self.cv.itemconfigure(self.msg, text=t)

    def _kill(self):
        self.gen += 1
        for p in self.procs:
            try:
                p.kill()
            except OSError:
                pass
        for p in self.procs:
            try:
                p.wait(1)
            except subprocess.SubprocessError:
                pass
        self.procs = []
        self.frames = queue.Queue(maxsize=10)
        self.next, self.eof, self.aclock, self.wall = None, False, None, None
        self.wait_audio = False

    def _fit(self):
        W, H = max(64, self.cv.winfo_width()), max(64, self.cv.winfo_height())
        w, h = self.info["w"] or 16, self.info["h"] or 9
        k = min(W / w, H / h)
        return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)

    def start(self, pos, paused=False):
        self._kill()
        if not self.path:
            return
        ff = self.app.tool("ffmpeg")
        if self.info["err"] or not ff:
            self.playing, self.pos = False, 0.0
            self.text(self.info["err"] or "找不到 ffmpeg，請按上方「ffmpeg 位置」指定資料夾")
            self.cv.itemconfigure(self.item, image="")
            self._ui()
            return
        self.text("")
        dur = self.info["dur"]
        self.pos = min(max(0.0, pos), max(0.0, dur - 0.05)) if dur else max(0.0, pos)
        self.playing = not paused
        w, h = self._size = self._fit()
        fps = min(60.0, self.info["fps"] or 24.0)
        cmd = [ff, "-v", "error", "-nostdin", "-ss", f"{self.pos:.3f}", "-i", str(self.path), "-map", "0:v:0", "-an", "-sn",
               "-vf", f"fps={fps:.5f},scale={w}:{h}:flags=bilinear"] + (["-frames:v", "1"] if paused else []) + [
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 creationflags=NOWIN, bufsize=0)
        except OSError as e:
            self.playing = False
            self.text(f"ffmpeg 無法執行：{e}")
            return self._ui()
        self.procs.append(p)
        threading.Thread(target=self._decode, args=(self.gen, p, self.frames, w, h, fps, self.pos), daemon=True).start()
        fp = self.app.tool("ffplay")
        if self.playing and self.info["audio"] and fp and self.vol.get() > 0:
            try:
                # ffplay 自己跳轉只會停在關鍵影格，所以由 ffmpeg 精準切出聲音再交給它
                c = subprocess.Popen([ff, "-v", "error", "-nostdin", "-ss", f"{self.pos:.3f}", "-i", str(self.path), "-map", "0:a:0",
                                      "-vn", "-ac", "2", "-f", "wav", "pipe:1"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NOWIN)
                self.procs.append(c)
                a = subprocess.Popen([fp, "-v", "error", "-stats", "-nodisp", "-autoexit", "-volume", str(self.vol.get()),
                                      "-f", "wav", "-i", "pipe:0"], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, stdin=c.stdout, creationflags=NOWIN, bufsize=0)
                c.stdout.close()
                self.procs.append(a)
                self.wait_audio = True
                self.wall = time.perf_counter() + 2.0          # 2 秒內沒有聲音時鐘就改用系統時間
                threading.Thread(target=self._audio_clock, args=(self.gen, a, self.pos), daemon=True).start()
            except OSError:
                pass
        self._ui()

    def _decode(self, gen, p, q, w, h, fps, t0):
        size, head, n = w * h * 3, b"P6 %d %d 255\n" % (w, h), 0
        while gen == self.gen:
            buf = bytearray()
            while len(buf) < size:
                try:
                    b = p.stdout.read(size - len(buf))
                except (OSError, ValueError):
                    b = b""
                if not b:
                    break
                buf += b
            if len(buf) < size:
                break
            item = (t0 + n / fps, head + bytes(buf))
            n += 1
            while gen == self.gen:
                try:
                    q.put(item, timeout=0.2)
                    break
                except queue.Full:
                    pass
        while gen == self.gen:
            try:
                q.put((None, None), timeout=0.2)
                break
            except queue.Full:
                pass

    def _audio_clock(self, gen, p, t0):
        """ffplay -stats 每隔幾十毫秒印一次目前播放秒數"""
        buf = b""
        while gen == self.gen:
            try:
                b = p.stderr.read(256)
            except (OSError, ValueError):
                break
            if not b:
                break
            buf += b
            *lines, buf = re.split(rb"[\r\n]", buf)
            for ln in reversed(lines):
                m = re.match(rb"\s*(-?\d+\.\d+)\s+M-A", ln)
                if m:
                    if gen == self.gen:
                        self.aclock = (t0 + float(m.group(1)), time.perf_counter())
                    break

    def _now(self):
        t = time.perf_counter()
        if self.aclock:
            return self.aclock[0] + (t - self.aclock[1])
        if self.wall is None:                                  # 沒有聲音：從第一格畫面開始計時
            if self.next is None:
                return self.pos
            self.wall = t
            self._base = self.pos
        elif self.wait_audio:
            if t < self.wall:                                  # 等 ffplay 出聲
                return self.pos
            self.wait_audio, self._base, self.wall = False, self.pos, t
        return self._base + (t - self.wall)

    # -- 畫面更新
    def _tick(self):
        try:
            if self.path and (self.playing or not self.eof):
                self._step()
        finally:
            self.after(8, self._tick)

    def _step(self):
        if self.next is None and not self.eof:
            self._pull()
        if not self.playing:
            if self.next:
                self._show(self.next)
                self.next, self.eof = None, True
            return
        now, show = self._now(), None
        while self.next and self.next[0] <= now + 0.004:
            show, self.next = self.next, None
            self._pull()
        if show:
            self._show(show)
        if self.eof and self.next is None:
            if self.loop.get():
                self.start(0.0)
            else:
                self._kill()
                self.playing, self.eof, self.pos = False, True, 0.0
                self._ui()

    def _pull(self):
        try:
            t, data = self.frames.get_nowait()
        except queue.Empty:
            return
        if t is None:
            self.eof = True
        else:
            self.next = (t, data)

    def _show(self, fr):
        self.img = tk.PhotoImage(master=self, data=fr[1], format="ppm")
        self.cv.itemconfigure(self.item, image=self.img)
        self.pos = fr[0]
        self._ui(False)
        self.app.follow(self.pos)

    def _ui(self, button=True):
        if button:
            self.btn.configure(text="⏸ 暫停" if self.playing else "▶ 播放")
        d = self.info["dur"] if self.info else 0
        if not self.dragging:
            self.seek.set(self.pos)
        self.lbl.configure(text=f"{hms(self.pos)} / {hms(d)}")

    # -- 操作
    def toggle(self):
        if not self.path:
            return
        self.start(self.pos, paused=self.playing)

    def jump(self, sec):
        if self.path:
            self.start(self.pos + sec, paused=not self.playing)

    def _seek_to(self, e):
        w = max(1, self.seek.winfo_width() - 16)
        self.pos = min(1.0, max(0.0, (e.x - 8) / w)) * float(self.seek.cget("to"))
        self.seek.set(self.pos)
        self.lbl.configure(text=f"{hms(self.pos)} / {hms(self.info['dur'])}")

    def _seek_down(self, e):
        if self.path:
            self.dragging, self._was = True, self.playing
            self._kill()
            self.playing, self.eof = False, True
            self._seek_to(e)
        return "break"

    def _seek_move(self, e):
        if self.dragging:
            self._seek_to(e)
        return "break"

    def _seek_up(self, e):
        if self.dragging:
            self.dragging = False
            self.start(self.pos, paused=not self._was)
        return "break"

    def _on_resize(self, e):
        self.cv.coords(self.item, e.width // 2, e.height // 2)
        self.cv.coords(self.msg, e.width // 2, e.height // 2)
        self.cv.itemconfigure(self.msg, width=max(100, e.width - 40))
        if self._resize:
            self.after_cancel(self._resize)
        self._resize = self.after(250, self._resized)

    def _resized(self):
        self._resize = None
        if self.path and not self.dragging and self._fit() != self._size:
            self.start(self.pos, paused=not self.playing)


# ---------------------------------------------------------------- 主視窗
class App(BaseTk):
    def __init__(self):
        super().__init__()
        self.cfg = load_cfg()
        self.title(APP)
        self._fit_geometry(self.cfg.get("geometry") or "1500x880")
        self.minsize(640, 380)
        self.folder = ""
        self.files = []              # [Path]，新的在前
        self.cache = {}              # path → (mtime, size, info)
        self.current = None
        self.scan_id = 0
        self.ui = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=4)
        self._filter_job = None
        rh = tkfont.nametofont("TkDefaultFont").metrics("linespace") + 8
        ttk.Style(self).configure("Treeview", rowheight=rh)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._quit)
        if DND_FILES:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", lambda e: self.load_paths(self.tk.splitlist(e.data)))
        self.bind("<space>", self._key(lambda: self.player.toggle()))
        self.bind("<Left>", self._key(lambda: self.player.jump(-3)))
        self.bind("<Right>", self._key(lambda: self.player.jump(3)))
        self.bind("<Delete>", self._key(self.delete))
        self.bind("<F5>", lambda e: self.refresh())
        self.after(50, self._pump)
        self.after(150, self._first)

    def _fit_geometry(self, geo):
        m = re.match(r"(\d+)x(\d+)", str(geo))
        w, h = (int(m.group(1)), int(m.group(2))) if m else (1500, 880)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 110)
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 30)}")

    def _key(self, fn):
        def run(e):
            if e.widget.winfo_class() in ("Entry", "TEntry", "Text", "TButton", "TCheckbutton"):
                return None
            fn()
            return "break"
        return run

    def tool(self, name):
        return find_tool(name, self.cfg.get("ffmpeg_dir", ""))

    # -- 介面
    def _build(self):
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        for text, cmd in (("資料夾", self.pick_folder), ("檔案", self.pick_files), ("重新整理", self.refresh), ("刪除", self.delete),
                          ("開啟所在位置", self.reveal), ("ffmpeg 位置", self.pick_ffmpeg)):
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=(0, 4))
        self.ask = tk.BooleanVar(value=bool(self.cfg.get("confirm_delete", True)))
        ttk.Checkbutton(top, text="刪除前確認", variable=self.ask).pack(side="left", padx=4)
        self.status = ttk.Label(top, text="", foreground="#666")
        self.status.pack(side="left", padx=8)

        pw = self.pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # 影片清單
        a = ttk.Frame(pw)
        row = ttk.Frame(a)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="搜尋").pack(side="left", padx=(0, 4))
        self.find = tk.StringVar()
        ent = ttk.Entry(row, textvariable=self.find, width=12)
        ent.pack(side="left", fill="x", expand=True)
        ent.bind("<Escape>", lambda e: self.find.set(""))
        self.find.trace_add("write", lambda *_: self._filter_later())
        self.list = self._tree(a, ("name", "date", "lora"), (("檔名 / 提示詞", 210, True), ("日期", 92, False), ("LoRA", 46, False)))
        self.list.bind("<<TreeviewSelect>>", self._on_select)
        self.list.bind("<Double-1>", lambda e: self.player.path and self.player.start(0.0))
        pw.add(a, weight=1)

        # 模型 / LoRA + 提示詞
        mid = ttk.PanedWindow(pw, orient="vertical")
        b = ttk.Frame(mid)
        self._head(b, "模型 / LoRA", (("複製", self.copy_models),))
        self.models = self._tree(b, ("kind", "st", "file"), (("類型", 76, False), ("強度", 64, False), ("檔名", 300, True)), 6)
        self.models.bind("<Double-1>", self._copy_model_name)
        mid.add(b, weight=1)
        c = ttk.Frame(mid)
        self._head(c, "完整提示詞", (("複製", self.copy_prompt),))
        self.follow_row = ttk.Frame(c)
        self.follow_on = tk.BooleanVar(value=bool(self.cfg.get("follow", True)))
        ttk.Checkbutton(self.follow_row, text="跟隨播放", variable=self.follow_on,
                        command=lambda: self.follow(self.player.pos, True)).pack(side="left")
        self.follow_lbl = ttk.Label(self.follow_row, text="", foreground="#0a5ca8")
        self.follow_lbl.pack(side="left", padx=6)
        self.region = None
        self.params = ttk.Label(c, text="", foreground="#666", justify="left")
        self.params.pack(side="bottom", fill="x", pady=(4, 0))
        self.params.bind("<Configure>", lambda e: self.params.configure(wraplength=max(120, e.width - 8)))
        box = self.prompt_box = ttk.Frame(c)
        box.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(box, orient="vertical")
        sb.pack(side="right", fill="y")
        self.prompt = tk.Text(box, wrap="word", width=40, height=8, relief="flat", padx=8, pady=6, spacing3=4,
                              font=tkfont.nametofont("TkTextFont"), yscrollcommand=sb.set)
        self.prompt.pack(side="left", fill="both", expand=True)
        sb.configure(command=self.prompt.yview)
        self.prompt.tag_configure("h", foreground="#0a5ca8")
        self.prompt.tag_configure("now", background="#fff0b3", foreground="#000")
        self.prompt.tag_raise("sel")
        self.prompt.bind("<Double-1>", self._jump_to_text)
        self.prompt.configure(state="disabled")
        self.prompt.bind("<Button-1>", lambda e: self.prompt.focus_set())
        mid.add(c, weight=3)
        pw.add(mid, weight=2)

        self.player = Player(pw, self)
        pw.add(self.player, weight=4)
        self.after(120, self._sashes)

    def _sashes(self):
        w = self.pw.winfo_width()
        s = self.cfg.get("sash")
        try:
            x, y = (s if isinstance(s, list) and len(s) == 2 else (0.22, 0.52))
            self.pw.sashpos(0, int(w * min(0.6, max(0.1, float(x)))))
            self.pw.sashpos(1, int(w * min(0.85, max(0.2, float(y)))))
        except (tk.TclError, TypeError, ValueError):
            pass

    def _head(self, parent, text, buttons):
        r = ttk.Frame(parent)
        r.pack(fill="x", pady=(0, 3))
        ttk.Label(r, text=text, font=("TkDefaultFont", 10, "bold")).pack(side="left")
        for t, cmd in buttons:
            ttk.Button(r, text=t, command=cmd, width=6).pack(side="right")

    def _tree(self, parent, cols, heads, height=8):
        f = ttk.Frame(parent)
        f.pack(fill="both", expand=True)
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        t = ttk.Treeview(f, columns=cols, show="headings", height=height, selectmode="browse")
        for c, (text, w, stretch) in zip(cols, heads):
            t.heading(c, text=text, anchor="w")
            t.column(c, width=w, minwidth=w if not stretch else 120, stretch=stretch, anchor="w")
        v = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        h = ttk.Scrollbar(f, orient="horizontal", command=t.xview)
        t.configure(yscrollcommand=v.set, xscrollcommand=h.set)
        t.grid(row=0, column=0, sticky="nsew")
        v.grid(row=0, column=1, sticky="ns")
        h.grid(row=1, column=0, sticky="ew")
        return t

    # -- 載入
    def _first(self):
        if not self.tool("ffprobe") or not self.tool("ffmpeg"):
            self.player.text("找不到 ffmpeg / ffprobe，請按上方「ffmpeg 位置」指定資料夾")
        args = [a for a in sys.argv[1:] if os.path.exists(a)]
        if args:
            self.load_paths(args)
        elif self.cfg.get("folder") and os.path.isdir(self.cfg["folder"]):
            self.load_folder(self.cfg["folder"])
        else:
            self.status.configure(text="按「資料夾」選擇 output 資料夾" + ("，或直接拖進來" if DND_FILES else ""))

    def pick_folder(self):
        d = filedialog.askdirectory(parent=self, title="選擇 output 資料夾", initialdir=self.folder or self.cfg.get("folder") or None)
        if d:
            self.load_folder(d)

    def pick_files(self):
        fs = filedialog.askopenfilenames(parent=self, title="選擇影片", initialdir=self.folder or self.cfg.get("folder") or None,
                                         filetypes=[("影片", " ".join("*" + e for e in EXTS)), ("所有檔案", "*.*")])
        if fs:
            self.load_paths(fs)

    def pick_ffmpeg(self):
        d = filedialog.askdirectory(parent=self, title="選擇 ffmpeg.exe 所在的資料夾", initialdir=self.cfg.get("ffmpeg_dir") or None)
        if not d:
            return
        for x in (Path(d), Path(d) / "bin"):
            if (x / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")).is_file():
                self.cfg["ffmpeg_dir"] = str(x)
                save_cfg(self.cfg)
                self.cache.clear()
                self.refresh()
                return
        messagebox.showerror(APP, "這個資料夾裡沒有 ffmpeg.exe。", parent=self)

    def load_paths(self, paths):
        paths = [Path(p) for p in paths]
        dirs = [p for p in paths if p.is_dir()]
        if dirs:
            return self.load_folder(dirs[0])
        fs = [p for p in paths if p.suffix.lower() in EXTS and p.is_file()]
        if fs:
            self.folder = ""
            self._set_files(fs, fs[0])

    def load_folder(self, folder, keep=None):
        """讀取整個資料夾（含子資料夾），取代原本的清單"""
        self.folder = str(folder)
        self.cfg["folder"] = self.folder
        save_cfg(self.cfg)
        self.scan_id += 1
        sid = self.scan_id
        self.status.configure(text="掃描資料夾…")

        def work():
            out = []
            for root, _d, names in os.walk(self.folder):
                for n in names:
                    if n.lower().endswith(EXTS):
                        p = Path(root) / n
                        try:
                            out.append((p.stat().st_mtime, p))
                        except OSError:
                            pass
            out.sort(key=lambda x: x[0], reverse=True)
            self.ui.put(lambda: sid == self.scan_id and self._set_files([p for _, p in out], keep))
        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        if self.folder:
            self.load_folder(self.folder, self.current)
        elif self.files:
            self._set_files([p for p in self.files if p.is_file()], self.current)

    def _set_files(self, files, select=None):
        self.scan_id += 1
        sid = self.scan_id
        self.files = files
        probe = self.tool("ffprobe")
        self.pending = 0
        for p in files:
            if self._info(p) is None and probe:
                self.pending += 1
                self.pool.submit(self._index, sid, p, probe)
        self._fill(select)
        if not files:
            self._show_info(None)
            self.player.close()

    def _info(self, p):
        c = self.cache.get(str(p))
        if not c:
            return None
        try:
            st = p.stat()
        except OSError:
            return None
        return c[2] if (st.st_mtime, st.st_size) == c[:2] else None

    def _index(self, sid, p, probe):
        if sid != self.scan_id:
            return
        try:
            st = p.stat()
            info = read_info(p, probe)
        except OSError:
            self.ui.put(lambda: self._indexed(sid, p, None))
            return
        self.ui.put(lambda: self._indexed(sid, p, (st.st_mtime, st.st_size, info)))

    def _indexed(self, sid, p, entry):
        if entry:
            self.cache[str(p)] = entry
        if sid != self.scan_id:
            return
        self.pending -= 1
        iid = str(p)
        if self.list.exists(iid):
            self.list.item(iid, values=self._row(p))
        if self.pending <= 0 and self.find.get().strip():
            self._filter_later()
        if self.pending % 10 == 0 or self.pending < 5:
            self._count()

    def _row(self, p):
        i = self._info(p)
        try:
            when = time.strftime("%m-%d %H:%M", time.localtime(p.stat().st_mtime))
        except OSError:
            when = ""
        if not i:
            return p.name, when, "…"
        n = sum(1 for m in i["models"] if m[0] == "LoRA")
        text = " ".join(i["prompt"].split())[:80]
        return p.name + (f"  —  {text}" if text else "  （無提示詞）"), when, str(n) if n else "-"

    def _filter_later(self):
        if self._filter_job:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(200, self._fill)

    def _match(self, p, words):
        if not words:
            return True
        i = self._info(p)
        hay = str(p.name).lower()
        if i:
            hay += " " + i["prompt"].lower() + " " + " ".join(m[1] for m in i["models"]).lower() + " " + " ".join(i["params"]).lower()
        return all(w in hay for w in words)

    def _fill(self, select=None):
        self._filter_job = None
        words = self.find.get().lower().split()
        keep = str(select or self.current or "")
        self.list.delete(*self.list.get_children())
        for p in self.files:
            iid = str(p)
            if self._match(p, words) and not self.list.exists(iid):
                self.list.insert("", "end", iid=iid, values=self._row(p))
        rows = self.list.get_children()
        self._count()
        if keep and self.list.exists(keep):
            self.list.selection_set(keep)
            self.list.see(keep)
        elif rows and not words:
            self.list.selection_set(rows[0])

    def _count(self):
        shown, total = len(self.list.get_children()), len(self.files)
        t = f"{shown} / {total} 支" if shown != total else f"{total} 支影片"
        if getattr(self, "pending", 0) > 0:
            t += f"，讀取中（剩 {self.pending}）"
        self.status.configure(text=t + (f"　{self.folder}" if self.folder else ""))

    # -- 選取
    def _on_select(self, _e=None):
        s = self.list.selection()
        if not s or (self.current and str(self.current) == s[0] and self.player.path):
            return
        p = self.current = Path(s[0])
        i = self._info(p)
        if i:
            return self._open(p, i)
        probe = self.tool("ffprobe")
        if not probe:
            return self.player.text("找不到 ffprobe，請按上方「ffmpeg 位置」指定資料夾")

        def work():
            info = read_info(p, probe)
            self.ui.put(lambda: self.current == p and self._open(p, info))
        threading.Thread(target=work, daemon=True).start()

    def _open(self, p, i):
        self.title(f"{p.name} — {APP}")
        self._show_info(i)
        self.player.open(p, i)

    def _show_info(self, i):
        self.models.delete(*self.models.get_children())
        self.prompt.configure(state="normal")
        self.prompt.delete("1.0", "end")
        if i:
            ft = tkfont.nametofont("TkDefaultFont")
            for k, n, st in i["models"]:
                self.models.insert("", "end", values=(k, st, n))
            for col, k, least in (("st", 2, 64), ("file", 1, 120)):      # 檔名太長時可以左右捲動看完整
                w = max([least] + [ft.measure(m[k]) + 24 for m in i["models"]])
                self.models.column(col, width=w, minwidth=w)
            if i["prompt"]:
                self.prompt.insert("end", i["prompt"])
            else:
                self.prompt.insert("end", "這支影片沒有內嵌 tela 設定，也沒有同名的 .meta.json。", "h")
            if i["neg"]:
                self.prompt.insert("end", "\n\n負向提示詞\n", "h")
                self.prompt.insert("end", i["neg"])
            if i["refs"]:
                self.prompt.insert("end", "\n\n參考檔案\n", "h")
                self.prompt.insert("end", "\n".join(i["refs"]))
            par = [f"{i['w']}x{i['h']}", f"{i['dur']:.1f} 秒", f"{i['fps']:.4g} fps"] if i["w"] else []
            par += [x for x in i["params"] if x != f"尺寸 {i['w']}x{i['h']}"]
            self.params.configure(text="  ·  ".join(par + ([f"來源：{i['source']}"] if i["source"] else [])))
        else:
            self.params.configure(text="")
        self.prompt.configure(state="disabled")

        self.region = None
        if i and i["timeline"]:
            self.follow_row.pack(fill="x", pady=(0, 3), before=self.prompt_box)
            self.follow(0.0, True)
        else:
            self.follow_row.pack_forget()

    # -- 提示詞跟隨播放
    def follow(self, t, force=False):
        """標示目前秒數對應的 || 分段 / [Shot]，換段時捲動過去（同一段內可以自由捲動）"""
        i = self._info(self.current) if force and self.current else getattr(self.player, "info", None)
        tl = i["timeline"] if i else []
        if not tl:
            return
        k = next((n for n, x in enumerate(tl) if t < x[1]), len(tl) - 1)
        if k == self.region and not force:
            return
        self.region = k
        t0, t1, a, b, label = tl[k]
        self.prompt.tag_remove("now", "1.0", "end")
        self.follow_lbl.configure(text=f"{label}　{hms(t0)}–{hms(t1)}" + ("（推估）" if i["guess"] else ""))
        if self.follow_on.get():
            self.prompt.tag_add("now", f"1.0+{a}c", f"1.0+{b}c")
            self.prompt.yview(f"1.0+{a}c")

    def _jump_to_text(self, e):
        """雙擊提示詞的某一段 → 影片跳到那一段"""
        i = self.player.info
        if not i or not i["timeline"]:
            return None
        n = len(self.prompt.get("1.0", self.prompt.index(f"@{e.x},{e.y}")))
        hit = [x for x in i["timeline"] if x[2] <= n < x[3]]
        if not hit:
            return None
        self.player.start(hit[0][0] + 0.02, paused=not self.player.playing)
        return "break"

    # -- 複製 / 開啟
    def _copy(self, text, what):
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status.configure(text=f"已複製{what}")
            self.after(2500, self._count)

    def copy_prompt(self):
        i = self._info(self.current) if self.current else None
        self._copy(i and i["prompt"], "提示詞")

    def copy_models(self):
        i = self._info(self.current) if self.current else None
        self._copy(i and "\n".join("\t".join(x for x in m if x) for m in i["models"]), "模型 / LoRA")

    def _copy_model_name(self, e):
        r = self.models.identify_row(e.y)
        if r:
            self._copy(str(self.models.set(r, "file")), "檔名")

    def delete(self):
        """影片 + 同名 JSON 移到資源回收筒，接著選下一支"""
        p = self.current
        if not p or str(p) not in self.list.selection():
            return
        files = ([p] if p.is_file() else []) + sidecars(p)
        if files and self.ask.get() and not messagebox.askokcancel(
                APP, "移到資源回收筒？\n\n" + "\n".join(x.name for x in files), parent=self):
            return
        rows = self.list.get_children()
        i = rows.index(str(p))
        self.player.close()                                    # 先停止播放，Windows 才能刪除
        err = ""
        for n in range(4):                                     # 背景讀取資訊時可能短暫占用
            try:
                left = [x for x in files if x.exists()]
                if left:
                    to_trash(left)
                err = ""
                break
            except OSError as e:
                err = str(e)
                if err == "已取消":
                    break
                time.sleep(0.25)
        if p.is_file():
            if err != "已取消":
                messagebox.showerror(APP, f"無法刪除 {p.name}\n{err}", parent=self)
            info = self._info(p)
            if info:
                self.player.open(p, info)
            return
        self.files = [x for x in self.files if x != p]
        self.cache.pop(str(p), None)
        self.current = None
        self.list.delete(str(p))
        rows = self.list.get_children()
        self._count()
        if rows:
            nxt = rows[min(i, len(rows) - 1)]
            self.list.selection_set(nxt)
            self.list.focus(nxt)
            self.list.see(nxt)
            self.list.focus_set()
        else:
            self._show_info(None)
            self.title(APP)
        left = [x.name for x in files if x.exists()]
        if left:
            messagebox.showwarning(APP, "影片已刪除，但這些檔案沒有刪掉：\n" + "\n".join(left), parent=self)

    def reveal(self):
        if not self.current:
            return
        try:
            if os.name == "nt":
                subprocess.Popen(f'explorer /select,"{os.path.normpath(self.current)}"')
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(self.current.parent)])
        except OSError:
            pass

    def _pump(self):
        for _ in range(60):
            try:
                fn = self.ui.get_nowait()
            except queue.Empty:
                break
            fn()
        self.after(30, self._pump)

    def _quit(self):
        self.scan_id += 1
        self.player._kill()
        w = max(1, self.pw.winfo_width())
        self.cfg.update(geometry=f"{self.winfo_width()}x{self.winfo_height()}", volume=self.player.vol.get(),
                        loop=self.player.loop.get(), confirm_delete=self.ask.get(), follow=self.follow_on.get(), sash=[self.pw.sashpos(0) / w, self.pw.sashpos(1) / w])
        save_cfg(self.cfg)
        self.pool.shutdown(wait=False)
        self.destroy()


if __name__ == "__main__":
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            pass
    App().mainloop()
