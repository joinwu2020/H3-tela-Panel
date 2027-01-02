# -*- coding: utf-8 -*-
"""
Prompt -> SRT -> FFmpeg 燒錄字幕工具
- 解析提示詞 [Shot N] At 00:04.000 與 <d>[Chinese] 台詞</d> 產生 SRT
- Whisper (faster-whisper) 對齊：文字用提示詞原文，時間用 ASR 實際語音
- 單幀預覽 / ffplay 播放預覽
- 設定自動儲存（字型、大小、顏色、提示詞…），可另存/載入預設檔
需求：Python 3.8+、ffmpeg/ffprobe/ffplay
選用：pip install faster-whisper   （ASR 對齊）
      pip install opencc-python-reimplemented   （簡繁比對更準）
"""
import difflib
import sys
import json
import os
import re
import subprocess
import tempfile
import threading
import urllib.request
import urllib.error
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext, colorchooser
import tkinter.font as tkfont

# 打包成 EXE 時 __file__ 會指到暫存資料夾，要改用 EXE 本身所在的資料夾
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(APP_DIR, "subtitle_settings.json")
MODEL_DIR = os.path.join(APP_DIR, "models")  # Whisper 模型下載/存放位置（不打包進 EXE）


def default_tool(name):
    """同資料夾或 ffmpeg\\bin 底下有 ffmpeg.exe 就優先使用，否則用 PATH"""
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (APP_DIR, os.path.join(APP_DIR, "ffmpeg"), os.path.join(APP_DIR, "ffmpeg", "bin")):
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return name


def add_cuda_dll_dirs():
    """讓 ctranslate2 找得到 cuBLAS / cuDNN DLL：本檔旁邊、cuda 資料夾，或 pip 裝的 nvidia-*-cu12"""
    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    pip_dirs = [os.path.join(p, "nvidia", lib, "bin") for p in sys.path if p for lib in ("cublas", "cudnn")]
    for d in (APP_DIR, os.path.join(APP_DIR, "cuda"), *pip_dirs):
        if os.path.isdir(d) and d not in os.environ.get("PATH", "").split(os.pathsep):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")

SHOT_RE = re.compile(r"\[Shot\s*(\d+)\](.*?)(?=\[Shot\s*\d+\]|\Z)", re.S | re.I)
TIME_RE = re.compile(r"At\s+(\d{1,2}):(\d{2}(?:\.\d+)?)", re.I)
DIAL_RE = re.compile(r"<d>\s*(?:\[[^\]]*\]\s*)?(.*?)</d>", re.S | re.I)
SPEAKER_RE = re.compile(r"\((S\d+)\)")
SPLIT_PUNCT = "。！？!?；;…"
ALL_PUNCT = re.compile(r"[，。！？、；：「」『』（）《》〈〉…—～·,.!?;:\"'()\[\]]+")
SRT_TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")

try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
    _S2T = OpenCC("s2twp")  # 簡→台灣繁體（含用詞）
except Exception:
    _T2S = _S2T = None

DEFAULT_LLM = {
    "api_url": "https://integrate.api.nvidia.com/v1/chat/completions",
    "api_key": "",
    "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "temperature": 0.7,
    "max_tokens": 4000,
    "system_prompt": "/no_think",
    "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
    "batch_size": 40,
    "timeout": 180,
}


# ---------------------------------------------------------------- 工具函式
def _noconsole():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def fmt_ts(t):
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def probe_duration(ffprobe, video):
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", video],
                             capture_output=True, text=True, creationflags=_noconsole())
        return float(out.stdout.strip())
    except Exception:
        return None


def split_sentences(text, max_chars):
    parts, buf = [], ""
    for ch in text:
        buf += ch
        if ch in SPLIT_PUNCT:
            parts.append(buf.strip())
            buf = ""
    if buf.strip():
        parts.append(buf.strip())
    result = []
    for p in parts:
        if len(p) <= max_chars:
            result.append(p)
            continue
        b = ""
        for ch in p:
            b += ch
            if ch in "，,、" and len(b) >= max_chars // 2:
                result.append(b)
                b = ""
        if b:
            result.append(b)
    return [r for r in result if r]


def parse_prompt(prompt, duration, opts):
    """回傳 [(start, end, text), ...]，時間依提示詞鏡頭時間估算"""
    shots = []
    for m in SHOT_RE.finditer(prompt):
        body = m.group(2)
        tm = TIME_RE.search(body)
        start = int(tm.group(1)) * 60 + float(tm.group(2)) if tm else None
        lines = []
        for d in DIAL_RE.finditer(body):
            line = d.group(1).strip()
            if opts["speaker"]:
                sp = SPEAKER_RE.findall(body[:d.start()])
                if sp:
                    line = f"{sp[-1]}：{line}"
            lines.append(line)
        shots.append({"start": start, "lines": lines})
    if not shots:
        return []
    if shots[0]["start"] is None:
        shots[0]["start"] = 0.0
    for i, s in enumerate(shots):
        if s["start"] is None:
            prev = shots[i - 1]["start"]
            nxt = next((x["start"] for x in shots[i + 1:] if x["start"] is not None), duration)
            s["start"] = prev + ((nxt or prev + 4) - prev) / 2

    subs = []
    for i, s in enumerate(shots):
        if not s["lines"]:
            continue
        seg_start = s["start"] + opts["lead"]
        seg_end = (shots[i + 1]["start"] if i + 1 < len(shots) else (duration or s["start"] + 4)) - opts["gap"]
        if seg_end <= seg_start:
            seg_end = seg_start + 1.0
        text = "".join(s["lines"])
        pieces = split_sentences(text, opts["max_chars"]) if opts["split"] else [text]
        total = sum(len(p) for p in pieces) or 1
        t, span = seg_start, seg_end - seg_start
        for p in pieces:
            dt = span * len(p) / total
            subs.append((t, t + dt, p))
            t += dt
    return subs


def clean_text(txt, strip_end, remove_all):
    out = []
    for ln in txt.split("\n"):  # 逐行處理，雙語字幕的換行要保留
        if remove_all:
            ln = re.sub(r"[ \t]+", " ", ALL_PUNCT.sub(" ", ln)).strip()
        elif strip_end:
            ln = ln.rstrip("。，,.")
        if ln:
            out.append(ln)
    return "\n".join(out)


def to_srt(subs, strip_end=True, remove_all=False):
    return "\n".join(f"{i}\n{fmt_ts(a)} --> {fmt_ts(b)}\n{clean_text(t, strip_end, remove_all)}\n"
                     for i, (a, b, t) in enumerate(subs, 1))


def parse_srt(text):
    subs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        for j, ln in enumerate(lines):
            m = SRT_TIME_RE.search(ln)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                subs.append((a, b, "\n".join(lines[j + 1:])))
                break
    return subs


def hex_to_ass(hex_color, alpha=0):
    h = hex_color.lstrip("#")
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


# ---------------------------------------------------------------- Whisper 對齊
def _key(ch):
    if ALL_PUNCT.fullmatch(ch) or ch.isspace():
        return None
    if _T2S:
        ch = _T2S.convert(ch)
    return ch.lower()


def whisper_chars(model, video, hint):
    """回傳 [(char_key, t0, t1), ...]，每個詞的時間平均分給它的每個字"""
    segments, _ = model.transcribe(video, language="zh", word_timestamps=True,
                                   initial_prompt=hint[:200] if hint else None,
                                   condition_on_previous_text=False)
    out, raw = [], []
    for seg in segments:
        raw.append(seg.text)
        for w in seg.words or []:
            chars = [c for c in w.word if _key(c)]
            if not chars:
                continue
            step = (w.end - w.start) / len(chars)
            for k, c in enumerate(chars):
                out.append((_key(c), w.start + k * step, w.start + (k + 1) * step))
    return out, "".join(raw)


def whisper_to_subs(model, video, hint, max_chars=18, gap_split=0.6, to_trad=True):
    """沒有提示詞時：直接用 Whisper 斷句產生字幕。
    依 標點 / 停頓 / 字數 切段，時間取自逐字時間戳。"""
    segments, info = model.transcribe(video, word_timestamps=True,
                                      initial_prompt=hint or None,
                                      condition_on_previous_text=False,
                                      vad_filter=False)
    subs, raw = [], []
    buf = []  # [(word, start, end)]

    def vis(ws):
        return len(ALL_PUNCT.sub("", "".join(w for w, _, _ in ws)).replace(" ", ""))

    def emit(ws):
        t = "".join(w for w, _, _ in ws).strip()
        if t:
            subs.append((ws[0][1], ws[-1][2], t))

    for seg in segments:
        raw.append(seg.text)
        words = [(w.word, w.start, w.end) for w in (seg.words or [])]
        for k, wd in enumerate(words):
            if buf and wd[1] - buf[-1][2] > gap_split:  # 明顯停頓 → 斷
                emit(buf); buf = []
            buf.append(wd)
            tail = wd[0].strip()[-1:]
            if tail in SPLIT_PUNCT or (tail in "，,、" and vis(buf) >= max_chars // 2):
                emit(buf); buf = []
            elif vis(buf) > max_chars:
                # 超過字數：在後 2/3 範圍內找停頓最長的詞界切開，而不是硬切
                lo = max(1, len(buf) // 3)
                cut = max(range(lo, len(buf)), key=lambda j: buf[j][1] - buf[j - 1][2])
                emit(buf[:cut]); buf = buf[cut:]
        if buf:
            emit(buf); buf = []  # 每個 segment 結束一定斷
    if to_trad and _S2T:
        subs = [(a, b, _S2T.convert(t)) for a, b, t in subs]
        raw = [_S2T.convert(x) for x in raw]
    return subs, "".join(raw), getattr(info, "language", "")


# ---------------------------------------------------------------- LLM（OpenAI 相容 API）
def llm_chat(cfg, user_msg, system_extra=""):
    sys_prompt = (cfg.get("system_prompt") or "").strip()
    if system_extra:
        sys_prompt = (sys_prompt + "\n" + system_extra).strip()
    messages = []
    if sys_prompt:
        messages.append({"role": "system", "content": sys_prompt})
    messages.append({"role": "user", "content": user_msg})
    body = {"model": cfg["model"], "messages": messages,
            "temperature": float(cfg.get("temperature", 0.7)),
            "max_tokens": int(cfg.get("max_tokens", 4000)), "stream": False}
    extra = cfg.get("extra_body") or {}
    if isinstance(extra, str):
        extra = json.loads(extra) if extra.strip() else {}
    body.update(extra)
    req = urllib.request.Request(cfg["api_url"], data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json",
                                          "Authorization": f"Bearer {cfg.get('api_key', '')}"})
    try:
        with urllib.request.urlopen(req, timeout=float(cfg.get("timeout", 180))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:800]}")
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    # 有些模型把思考放在 <think> 裡
    return re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()


def _parse_llm_list(text, n):
    """從回應中抓 JSON 陣列 [{"i":1,"t":"..."}]；失敗再試 '1: xxx' 格式"""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    a, b = text.find("["), text.rfind("]")
    result = {}
    if a != -1 and b > a:
        try:
            for item in json.loads(text[a:b + 1]):
                if isinstance(item, dict) and "i" in item:
                    result[int(item["i"])] = str(item.get("t", ""))
                elif isinstance(item, str):
                    result[len(result) + 1] = item
        except Exception:
            result = {}
    if not result:
        for m in re.finditer(r"^\s*(\d+)\s*[:：.、]\s*(.+)$", text, re.M):
            result[int(m.group(1))] = m.group(2).strip()
    return result


TASK_FIX = ("你是專業字幕校對。下面是語音辨識產生的字幕，請修正錯字、同音字、漏字與標點，"
            "統一使用台灣繁體中文。不要改變意思、不要增刪句子、不要合併或拆分條目。")
TASK_TR = ("你是專業影視字幕翻譯。請把下面每條字幕翻譯成{lang}，語氣自然口語、符合角色情緒，"
           "長度適合字幕閱讀。不要合併或拆分條目。")
FORMAT_RULE = ('輸入是 JSON 陣列，每項 {"i": 編號, "t": 文字}。'
               '只輸出相同格式的 JSON 陣列（同樣的 i、同樣的數量），不要任何說明或 markdown。')


def llm_process(cfg, texts, task, extra_note="", progress=None):
    """批次送出，回傳與 texts 等長的新文字；某條沒回來就保留原文"""
    out = list(texts)
    bs = max(1, int(cfg.get("batch_size", 40)))
    missing = 0
    for start in range(0, len(texts), bs):
        chunk = texts[start:start + bs]
        payload = json.dumps([{"i": k + 1, "t": t} for k, t in enumerate(chunk)], ensure_ascii=False)
        msg = task + ("\n" + extra_note if extra_note else "") + "\n" + FORMAT_RULE + "\n\n" + payload
        reply = llm_chat(cfg, msg)
        got = _parse_llm_list(reply, len(chunk))
        for k in range(len(chunk)):
            t = got.get(k + 1)
            if t and t.strip():
                out[start + k] = t.strip()
            else:
                missing += 1
        if progress:
            progress(min(start + bs, len(texts)), len(texts))
    return out, missing


TR_MODES = ["中→英", "英→中", "雙語：中上英下", "雙語：英上中下", "自訂語言"]
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def is_chinese(texts):
    """CJK 字元多於拉丁字母就當作中文"""
    s = "".join(texts)
    cjk = len(CJK_RE.findall(s))
    latin = len(re.findall(r"[A-Za-z]", s))
    return cjk >= latin / 3


def first_line(t):
    return t.split("\n")[0].strip()


def style_second_line(srt_text, size, color=None):
    """燒錄用：雙語字幕的第 2 行起改字級/顏色（FFmpeg 的 SRT 支援 <font> 標籤）"""
    out = []
    for block in re.split(r"\n\s*\n", srt_text.strip()):
        lines = block.splitlines()
        ti = next((j for j, ln in enumerate(lines) if "-->" in ln), None)
        if ti is not None and len(lines) > ti + 2:
            attrs = f' size="{size}"' + (f' color="{color}"' if color else "")
            lines = lines[:ti + 2] + [f"<font{attrs}>{ln}</font>" for ln in lines[ti + 2:]]
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def align_subs(subs, asr, pad_end=0.25, min_ratio=0.3):
    """文字保留提示詞原文，只把時間換成 ASR 對到的時間"""
    pkeys, owner = [], []
    for i, (_, _, txt) in enumerate(subs):
        for c in txt:
            k = _key(c)
            if k:
                pkeys.append(k)
                owner.append(i)
    akeys = [a[0] for a in asr]
    sm = difflib.SequenceMatcher(None, pkeys, akeys, autojunk=False)
    hit = {}
    for blk in sm.get_matching_blocks():
        for n in range(blk.size):
            hit.setdefault(owner[blk.a + n], []).append(blk.b + n)

    new, matched = [], 0
    for i, (a, b, txt) in enumerate(subs):
        total = sum(1 for c in txt if _key(c))
        idx = hit.get(i, [])
        if idx and len(idx) >= max(1, total * min_ratio):
            new.append([asr[min(idx)][1], asr[max(idx)][2] + pad_end, txt, True])
            matched += 1
        else:
            new.append([a, b, txt, False])
    # 修正重疊
    for i in range(len(new) - 1):
        if new[i][1] > new[i + 1][0]:
            new[i][1] = max(new[i][0] + 0.3, new[i + 1][0] - 0.02)
    return [(a, b, t) for a, b, t, _ in new], matched


# ---------------------------------------------------------------- UI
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
    def __init__(self):
        super().__init__()
        self.title("提示詞 → 字幕燒錄 (FFmpeg + Whisper)")
        self._fit_geometry("1400x860")
        self.minsize(420, 300)
        self.tmpdir = tempfile.mkdtemp(prefix="subprev_")
        self.whisper_model = None
        self.whisper_key = None
        self.duration = None
        self._img = None
        self.video_dir = ""   # 上次選影片的資料夾
        self.color = "#FFFFFF"
        self.ocolor = "#000000"
        self._build()
        self.load_settings(SETTINGS_FILE, silent=True)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- 版面
    def _build(self):
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        self.left_pane, self.right_pane = ScrollPane(pw), ScrollPane(pw)
        f, right = self.left_pane.body, self.right_pane.body
        pw.add(self.left_pane, weight=3)
        pw.add(self.right_pane, weight=2)

        row = ttk.Frame(f); row.pack(fill="x")
        ttk.Label(row, text="影片：").pack(side="left")
        self.video = tk.StringVar()
        ttk.Entry(row, textvariable=self.video).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="選擇", command=self.pick_video).pack(side="left")

        row = ttk.Frame(f); row.pack(fill="x", pady=2)
        ttk.Label(row, text="FFmpeg：").pack(side="left")
        self.ffmpeg = tk.StringVar(value=default_tool("ffmpeg"))
        ttk.Button(row, text="儲存設定", command=lambda: self.save_settings(SETTINGS_FILE)).pack(side="right")
        ttk.Button(row, text="載入預設檔", command=self.load_preset).pack(side="right", padx=2)
        ttk.Button(row, text="另存預設檔", command=self.save_preset).pack(side="right")
        ttk.Button(row, text="選擇", command=self.pick_ffmpeg).pack(side="right", padx=(0, 8))
        ttk.Entry(row, textvariable=self.ffmpeg, width=10).pack(side="left", fill="x", expand=True)

        ttk.Label(f, text="提示詞（貼上整段）：").pack(anchor="w")
        self.prompt = scrolledtext.ScrolledText(f, height=6, wrap="word")
        self.prompt.pack(fill="both", expand=True)

        # ---- 樣式
        opt = ttk.LabelFrame(f, text="字幕樣式", padding=6); opt.pack(fill="x", pady=4)
        self.font = tk.StringVar(value="Microsoft JhengHei")
        self.size = tk.IntVar(value=22)
        self.outline = tk.DoubleVar(value=2)
        self.shadow = tk.DoubleVar(value=0)
        self.margin = tk.IntVar(value=30)
        self.bold = tk.BooleanVar(value=False)
        self.box = tk.BooleanVar(value=False)
        self.box_alpha = tk.IntVar(value=50)

        r0 = ttk.Frame(opt); r0.pack(fill="x")
        ttk.Label(r0, text="字型").pack(side="left")
        fams = sorted({x for x in tkfont.families() if not x.startswith("@")})
        cb = ttk.Combobox(r0, textvariable=self.font, values=fams, width=26)
        cb.pack(side="left", padx=(0, 6))
        cb.bind("<<ComboboxSelected>>", lambda e: self._demo())
        self.font_demo = ttk.Label(r0, text="字幕 Abc")
        self.font_demo.pack(side="left", padx=6)
        ttk.Checkbutton(r0, text="粗體", variable=self.bold).pack(side="left", padx=6)
        self.c_btn = tk.Button(r0, text="字色", width=6, command=lambda: self._pick("color"))
        self.c_btn.pack(side="left", padx=2)
        self.o_btn = tk.Button(r0, text="描邊色", width=6, command=lambda: self._pick("ocolor"))
        self.o_btn.pack(side="left", padx=2)

        r1 = ttk.Frame(opt); r1.pack(fill="x", pady=2)
        for lbl, var, w in [("字級", self.size, 5), ("描邊", self.outline, 4), ("陰影", self.shadow, 4),
                            ("底部邊距", self.margin, 5), ("底框透明%", self.box_alpha, 4)]:
            ttk.Label(r1, text=lbl).pack(side="left")
            ttk.Entry(r1, textvariable=var, width=w).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(r1, text="半透明底框", variable=self.box).pack(side="left")

        # ---- 文字與時間
        opt2 = ttk.LabelFrame(f, text="文字 / 時間軸 / 輸出", padding=6); opt2.pack(fill="x")
        self.max_chars = tk.IntVar(value=18)
        self.lead = tk.DoubleVar(value=0.2)
        self.gap = tk.DoubleVar(value=0.1)
        self.split = tk.BooleanVar(value=True)
        self.speaker = tk.BooleanVar(value=False)
        self.strip = tk.BooleanVar(value=True)
        self.remove_all = tk.BooleanVar(value=False)
        self.crf = tk.IntVar(value=18)
        self.mode = tk.StringVar(value="burn")
        self.w_model = tk.StringVar(value="large-v3")
        self.w_device = tk.StringVar(value="cuda")
        self.w_pad = tk.DoubleVar(value=0.25)

        r2 = ttk.Frame(opt2); r2.pack(fill="x")
        for lbl, var in [("每段最多字", self.max_chars), ("鏡頭延遲(s)", self.lead), ("鏡頭提前結束(s)", self.gap)]:
            ttk.Label(r2, text=lbl).pack(side="left")
            ttk.Entry(r2, textvariable=var, width=5).pack(side="left", padx=(0, 8))
        ttk.Label(r2, text="CRF").pack(side="left")
        ttk.Entry(r2, textvariable=self.crf, width=4).pack(side="left")
        r4 = ttk.Frame(opt2); r4.pack(fill="x")
        ttk.Checkbutton(r4, text="依標點分段", variable=self.split).pack(side="left")
        ttk.Checkbutton(r4, text="角色標籤", variable=self.speaker).pack(side="left")
        ttk.Checkbutton(r4, text="去句尾句號", variable=self.strip).pack(side="left")
        ttk.Checkbutton(r4, text="去全部標點", variable=self.remove_all).pack(side="left")

        r3 = ttk.Frame(opt2); r3.pack(fill="x", pady=2)
        ttk.Label(r3, text="Whisper 模型").pack(side="left")
        ttk.Combobox(r3, textvariable=self.w_model, width=12,
                     values=["large-v3", "large-v3-turbo", "medium", "small"]).pack(side="left", padx=(0, 6))
        ttk.Combobox(r3, textvariable=self.w_device, width=6, values=["cuda", "cpu"]).pack(side="left", padx=(0, 6))
        ttk.Label(r3, text="句尾延長(s)").pack(side="left")
        ttk.Entry(r3, textvariable=self.w_pad, width=5).pack(side="left", padx=(0, 12))
        for t, v in [("燒錄硬字幕", "burn"), ("軟字幕", "soft"), ("只輸出SRT", "srt")]:
            ttk.Radiobutton(r4, text=t, variable=self.mode, value=v).pack(side="left", padx=(8, 0))

        # ---- ASR / AI
        ai = ttk.LabelFrame(f, text="無提示詞 ASR / AI 修正與翻譯", padding=6); ai.pack(fill="x", pady=(4, 0))
        self.to_trad = tk.BooleanVar(value=True)
        self.asr_hint = tk.StringVar(value="以下是繁體中文的對白字幕。")
        self.tr_mode = tk.StringVar(value="雙語：中上英下")
        self.tr_lang = tk.StringVar(value="日本語")
        self.second_pct = tk.IntVar(value=75)
        self.second_color = "#FFFFFF"
        self.second_use_color = tk.BooleanVar(value=False)
        self.ai_note = tk.StringVar(value="")
        self.llm = dict(DEFAULT_LLM)
        a1 = ttk.Frame(ai); a1.pack(fill="x")
        ttk.Button(a1, text="Whisper 直接轉字幕", command=self.asr_only).pack(side="left")
        ttk.Checkbutton(a1, text="轉台灣繁體", variable=self.to_trad).pack(side="left", padx=4)
        ttk.Label(a1, text="提示/專有名詞").pack(side="left")
        ttk.Entry(a1, textvariable=self.asr_hint, width=36).pack(side="left", fill="x", expand=True, padx=4)
        a2 = ttk.Frame(ai); a2.pack(fill="x", pady=(4, 0))
        ttk.Button(a2, text="API 設定…", command=self.api_dialog).pack(side="right")
        ttk.Button(a2, text="AI 修正字幕", command=self.ai_fix).pack(side="left")
        ttk.Button(a2, text="AI 翻譯", command=self.ai_translate).pack(side="left", padx=4)
        ttk.Combobox(a2, textvariable=self.tr_mode, values=TR_MODES, width=14,
                     state="readonly").pack(side="left")
        ttk.Label(a2, text="自訂語言").pack(side="left", padx=(6, 0))
        ttk.Combobox(a2, textvariable=self.tr_lang, width=9,
                     values=["English", "繁體中文", "简体中文", "日本語", "한국어", "Español", "ภาษาไทย",
                             "Tiếng Việt"]).pack(side="left")
        a3 = ttk.Frame(ai); a3.pack(fill="x", pady=(4, 0))
        ttk.Button(a3, text="只留第一行", command=self.keep_first_line).pack(side="left", padx=(0, 6))
        ttk.Label(a3, text="雙語第二行字級%").pack(side="left")
        ttk.Entry(a3, textvariable=self.second_pct, width=4).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(a3, text="第二行另設顏色", variable=self.second_use_color).pack(side="left")
        self.s_btn = tk.Button(a3, text="第二行色", width=7, command=lambda: self._pick("second_color"))
        self.s_btn.pack(side="left", padx=4)
        ttk.Label(a3, text="補充指示").pack(side="left")
        ttk.Entry(a3, textvariable=self.ai_note, width=20).pack(side="left", fill="x", expand=True, padx=4)

        btns = ttk.Frame(f); btns.pack(fill="x", pady=4)
        ttk.Button(btns, text="① 解析提示詞", command=self.parse).pack(side="left")
        ttk.Button(btns, text="② Whisper 對齊時間", command=self.align).pack(side="left", padx=4)
        ttk.Button(btns, text="③ 輸出", command=self.run).pack(side="left")
        self.status = tk.StringVar(value="就緒")
        ttk.Label(btns, textvariable=self.status, foreground="#0a5").pack(side="left", padx=10)

        ttk.Label(f, text="SRT（可手動修改，預覽/輸出以此為準）：").pack(anchor="w")
        self.srt_box = scrolledtext.ScrolledText(f, height=8)
        self.srt_box.pack(fill="both", expand=True)
        self.srt_box.bind("<Double-Button-1>", self.jump_to_line)

        # ---- 右側預覽
        ttk.Label(right, text="畫面預覽（雙擊左側字幕時間可跳轉）").pack(anchor="w")
        self.view = tk.Frame(right, background="#222", width=320, height=200)
        self.view.pack(fill="both", expand=True)
        self.view.pack_propagate(False)
        self.canvas = tk.Label(self.view, background="#222")
        self.canvas.pack(fill="both", expand=True)
        self._resize_job = None
        self._frame_no = 0
        self.view.bind("<Configure>", self._on_resize)
        self.tvar = tk.DoubleVar(value=1.0)
        self.scale = ttk.Scale(right, from_=0, to=10, variable=self.tvar, orient="horizontal")
        self.scale.pack(fill="x", pady=4)
        self.scale.bind("<ButtonRelease-1>", lambda e: self.render_frame())
        pr = ttk.Frame(right); pr.pack(fill="x")
        self.tlabel = ttk.Label(pr, text="0.00s")
        self.tlabel.pack(side="left")
        self.tvar.trace_add("write", lambda *a: self.tlabel.configure(text=f"{self.tvar.get():.2f}s"))
        ttk.Button(pr, text="預覽此幀", command=self.render_frame).pack(side="left", padx=6)
        ttk.Button(pr, text="▶ ffplay 播放", command=self.play).pack(side="left")
        ttk.Label(right, text="ASR 辨識結果（參考）：").pack(anchor="w", pady=(8, 0))
        self.asr_box = scrolledtext.ScrolledText(right, height=6, width=40, wrap="word")
        self.asr_box.pack(fill="x")
        self.left_pane.fit_request()
        self.after(80, lambda: self.left_pane.place_sash(pw, 380))
        self.right_pane.fit_request()

    # ---------- 小工具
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

    def _demo(self):
        try:
            self.font_demo.configure(font=(self.font.get(), 14))
        except tk.TclError:
            pass

    def _color_btn(self, btn, c):
        r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
        btn.configure(bg=c, activebackground=c,
                      fg="black" if (r * 299 + g * 587 + b * 114) / 1000 > 128 else "white")

    def _pick(self, which):
        c = colorchooser.askcolor(color=getattr(self, which), title="選擇顏色")[1]
        if c:
            setattr(self, which, c)
            btn = {"color": self.c_btn, "ocolor": self.o_btn, "second_color": self.s_btn}[which]
            self._color_btn(btn, c)

    def pick_video(self):
        cur = os.path.dirname(self.video.get().strip()) or self.video_dir
        p = filedialog.askopenfilename(initialdir=cur if os.path.isdir(cur) else (self.video_dir or None),
                                       filetypes=[("Video", "*.mp4 *.mov *.mkv *.webm"), ("All", "*.*")])
        if p:
            self.video.set(p)
            self.save_settings(SETTINGS_FILE, silent=True)
            self._update_duration()

    def pick_ffmpeg(self):
        cur = os.path.dirname(self.ffmpeg.get())
        p = filedialog.askopenfilename(initialdir=cur if cur and os.path.isdir(cur) else None,
                                       filetypes=[("ffmpeg", "ffmpeg*"), ("All", "*.*")])
        if p:
            self.ffmpeg.set(p)
            self.save_settings(SETTINGS_FILE, silent=True)

    def _tool(self, name):
        ff = self.ffmpeg.get()
        d, b = os.path.split(ff)
        return os.path.join(d, b.replace("ffmpeg", name)) if d else name

    def _update_duration(self):
        v = self.video.get()
        self.duration = probe_duration(self._tool("ffprobe"), v) if v and os.path.isfile(v) else None
        if self.duration:
            self.scale.configure(to=self.duration)

    def _opts(self):
        return dict(max_chars=self.max_chars.get(), lead=self.lead.get(), gap=self.gap.get(),
                    split=self.split.get(), speaker=self.speaker.get())

    def _set_srt(self, subs):
        self.srt_box.delete("1.0", "end")
        self.srt_box.insert("1.0", to_srt(subs, self.strip.get(), self.remove_all.get()))

    def style_string(self):
        if self.box.get():
            a = int(255 * max(0, min(100, self.box_alpha.get())) / 100)
            border = f"BorderStyle=3,OutlineColour={hex_to_ass(self.ocolor, a)},BackColour={hex_to_ass(self.ocolor, a)}"
        else:
            border = f"BorderStyle=1,OutlineColour={hex_to_ass(self.ocolor)},BackColour=&H80000000"
        return (f"FontName={self.font.get()},FontSize={self.size.get()},"
                f"PrimaryColour={hex_to_ass(self.color)},{border},Bold={-1 if self.bold.get() else 0},"
                f"Outline={self.outline.get()},Shadow={self.shadow.get()},MarginV={self.margin.get()},Alignment=2")

    def _sub_filter(self, srt_name):
        return f"subtitles='{srt_name}':charenc=UTF-8:force_style='{self.style_string()}'"

    def _styled_srt(self):
        txt = self.srt_box.get("1.0", "end").strip() + "\n"
        size = max(6, round(self.size.get() * self.second_pct.get() / 100))
        color = self.second_color if self.second_use_color.get() else None
        if size != self.size.get() or color:
            txt = style_second_line(txt, size, color)
        return txt

    def _write_tmp_srt(self):
        p = os.path.join(self.tmpdir, "preview.srt")
        with open(p, "w", encoding="utf-8") as fp:
            fp.write(self._styled_srt())
        return "preview.srt"

    # ---------- 步驟
    def parse(self):
        self._update_duration()
        subs = parse_prompt(self.prompt.get("1.0", "end"), self.duration, self._opts())
        if not subs:
            messagebox.showwarning("提示", "找不到 [Shot N] 或 <d>…</d> 台詞")
            return
        self._set_srt(subs)
        d = f"{self.duration:.2f}s" if self.duration else "未知"
        self.status.set(f"解析 {len(subs)} 條字幕（提示詞時間）；影片長度 {d}")

    def align(self):
        video = self.video.get()
        if not os.path.isfile(video):
            messagebox.showerror("錯誤", "請先選擇影片"); return
        self._update_duration()
        subs = parse_prompt(self.prompt.get("1.0", "end"), self.duration, self._opts())
        if not subs:
            messagebox.showwarning("提示", "提示詞沒有台詞可對齊"); return
        self.status.set("Whisper 處理中…（第一次會下載/載入模型）")
        hint = "".join(t for _, _, t in subs)
        threading.Thread(target=self._align_worker, args=(video, subs, hint), daemon=True).start()

    def _get_model(self):
        """載入（或沿用）Whisper 模型；沒裝 faster-whisper 會丟出 RuntimeError"""
        add_cuda_dll_dirs()
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise RuntimeError("沒有安裝 faster-whisper。\n"
                               "請執行 H3 Panel 資料夾的「pythonSetup.bat」，並在詢問 Whisper 套件時選擇安裝。")
        key = (self.w_model.get(), self.w_device.get())
        if self.whisper_model is None or self.whisper_key != key:
            ct = "float16" if key[1] == "cuda" else "int8"
            name = key[0]
            local = name if os.path.isdir(name) else os.path.join(MODEL_DIR, name)
            if os.path.isfile(os.path.join(local, "model.bin")):
                name = local  # 直接用本機模型資料夾（離線）
            os.makedirs(MODEL_DIR, exist_ok=True)
            self.whisper_model = WhisperModel(name, device=key[1], compute_type=ct,
                                              download_root=MODEL_DIR)
            self.whisper_key = key
        return self.whisper_model

    @staticmethod
    def _whisper_err(e):
        msg = str(e)
        if re.search(r"cublas|cudnn|cuda", msg, re.I):
            msg += "\n\nGPU 用的 DLL 沒裝好：重新執行「pythonSetup.bat」安裝，或把裝置改成 cpu。"
        return msg

    def _fail(self, title, err):
        self.after(0, lambda: (self.status.set(title), messagebox.showerror(title, err)))

    # ---------- 無提示詞 ASR
    def asr_only(self):
        video = self.video.get()
        if not os.path.isfile(video):
            messagebox.showerror("錯誤", "請先選擇影片"); return
        self._update_duration()
        self.status.set("Whisper 轉字幕中…（第一次會下載/載入模型）")
        args = (video, self.asr_hint.get().strip(), self.max_chars.get(), self.to_trad.get())
        threading.Thread(target=self._asr_worker, args=args, daemon=True).start()

    def _asr_worker(self, video, hint, max_chars, to_trad):
        try:
            subs, raw, lang = whisper_to_subs(self._get_model(), video, hint, max_chars=max_chars,
                                              to_trad=to_trad)
        except Exception as e:
            self._fail("Whisper 失敗", self._whisper_err(e)); return
        if to_trad and not _S2T:
            raw = "（未安裝 opencc，無法轉繁體）\n" + raw

        def done():
            self._set_srt(subs)
            self.asr_box.delete("1.0", "end")
            self.asr_box.insert("1.0", raw)
            self.status.set(f"ASR 完成：{len(subs)} 條字幕（偵測語言 {lang}）。可再按「AI 修正字幕」")
        self.after(0, done)

    # ---------- LLM
    def _current_subs(self):
        subs = parse_srt(self.srt_box.get("1.0", "end"))
        if not subs:
            messagebox.showwarning("提示", "SRT 區是空的，請先解析提示詞或用 Whisper 轉字幕")
        return subs

    def _check_api(self):
        if not self.llm.get("api_url") or not self.llm.get("model"):
            self.api_dialog(); return False
        return True

    def ai_fix(self):
        subs = self._current_subs()
        if not subs or not self._check_api():
            return
        note = self.ai_note.get().strip()
        prompt_text = "".join(DIAL_RE.findall(self.prompt.get("1.0", "end")))
        if prompt_text:
            note += "\n原始劇本台詞（請以此為準修正用字）：" + prompt_text[:3000]
        if self.asr_hint.get().strip():
            note += "\n專有名詞/提示：" + self.asr_hint.get().strip()
        self._run_llm(subs, TASK_FIX, note, mode="replace", label="AI 修正")

    def keep_first_line(self):
        subs = self._current_subs()
        if subs:
            self._set_srt([(a, b, first_line(t)) for a, b, t in subs])
            self.status.set("已移除第二行（還原成單語）")

    def ai_translate(self):
        subs = self._current_subs()
        if not subs or not self._check_api():
            return
        # 已經是雙語的字幕只拿第一行當原文，重翻不會疊成三行
        subs = [(a, b, first_line(t)) for a, b, t in subs]
        mode = self.tr_mode.get()
        src_zh = is_chinese([t for *_, t in subs])
        if mode == "中→英":
            target, layout = "English", "replace"
        elif mode == "英→中":
            target, layout = "台灣繁體中文", "replace"
        elif mode.startswith("雙語"):
            target = "English" if src_zh else "台灣繁體中文"
            zh_top = mode == "雙語：中上英下"
            # 原文是中文：中上英下 → 原文在上；原文是英文：中上英下 → 譯文在上
            layout = "src_top" if zh_top == src_zh else "tr_top"
        else:
            target, layout = self.tr_lang.get(), "src_top"
        if mode == "中→英" and not src_zh or mode == "英→中" and src_zh:
            if not messagebox.askyesno("確認", f"字幕看起來不是「{mode[0]}文」，仍要執行「{mode}」嗎？"):
                return
        task = TASK_TR.format(lang=target)
        self._run_llm(subs, task, self.ai_note.get().strip(), mode=layout, label=f"AI 翻譯（{mode}）")

    def _run_llm(self, subs, task, note, mode, label):
        cfg = dict(self.llm)
        self.status.set(f"{label}中… 0/{len(subs)}")

        def prog(done, total):
            self.after(0, lambda: self.status.set(f"{label}中… {done}/{total}"))

        def work():
            texts = [t for _, _, t in subs]
            try:
                new, missing = llm_process(cfg, texts, task, note, prog)
            except Exception as e:
                self._fail(f"{label}失敗", str(e)); return
            if mode == "src_top":
                result = [(a, b, f"{t}\n{n}") for (a, b, t), n in zip(subs, new)]
            elif mode == "tr_top":
                result = [(a, b, f"{n}\n{t}") for (a, b, t), n in zip(subs, new)]
            else:
                result = [(a, b, n) for (a, b, _), n in zip(subs, new)]

            def done():
                self._set_srt(result)
                msg = f"{label}完成：{len(subs)} 條"
                if missing:
                    msg += f"，其中 {missing} 條模型沒回傳、保留原文"
                self.status.set(msg)
            self.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def api_dialog(self):
        win = tk.Toplevel(self)
        win.title("LLM API 設定（OpenAI 相容）")
        win.transient(self)
        win.grab_set()
        frm = ttk.Frame(win, padding=10); frm.pack(fill="both", expand=True)
        vals = {}
        fields = [("api_url", "API URL", 60), ("api_key", "API Key", 60), ("model", "Model", 60),
                  ("temperature", "Temperature", 8), ("max_tokens", "Max tokens", 8),
                  ("batch_size", "每批條數", 8), ("timeout", "逾時(秒)", 8)]
        for r_, (k, lbl, w) in enumerate(fields):
            ttk.Label(frm, text=lbl).grid(row=r_, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(self.llm.get(k, "")))
            e = ttk.Entry(frm, textvariable=v, width=w, show="*" if k == "api_key" else "")
            e.grid(row=r_, column=1, sticky="we", pady=2)
            vals[k] = v
            if k == "api_key":
                key_entry = e
                show = tk.BooleanVar(value=False)
                ttk.Checkbutton(frm, text="顯示", variable=show,
                                command=lambda: key_entry.configure(show="" if show.get() else "*")
                                ).grid(row=r_, column=2)
        n = len(fields)
        ttk.Label(frm, text="System prompt").grid(row=n, column=0, sticky="nw")
        sp = tk.Text(frm, height=3, width=60); sp.grid(row=n, column=1, sticky="we", pady=2)
        sp.insert("1.0", self.llm.get("system_prompt", ""))
        ttk.Label(frm, text="extra_body (JSON)").grid(row=n + 1, column=0, sticky="nw")
        eb = tk.Text(frm, height=4, width=60); eb.grid(row=n + 1, column=1, sticky="we", pady=2)
        extra = self.llm.get("extra_body") or {}
        eb.insert("1.0", extra if isinstance(extra, str) else json.dumps(extra, ensure_ascii=False))
        info = tk.StringVar(value="")
        ttk.Label(frm, textvariable=info, foreground="#06c", wraplength=520).grid(
            row=n + 3, column=0, columnspan=3, sticky="w", pady=4)

        def collect():
            cfg = dict(self.llm)
            for k, v in vals.items():
                cfg[k] = v.get().strip()
            for k, typ in (("temperature", float), ("max_tokens", int), ("batch_size", int), ("timeout", float)):
                try:
                    cfg[k] = typ(cfg[k])
                except ValueError:
                    cfg[k] = DEFAULT_LLM[k]
            cfg["system_prompt"] = sp.get("1.0", "end-1c")
            raw = eb.get("1.0", "end-1c").strip()
            cfg["extra_body"] = json.loads(raw) if raw else {}
            return cfg

        def test():
            try:
                cfg = collect()
            except json.JSONDecodeError as e:
                info.set(f"extra_body 不是合法 JSON：{e}"); return
            info.set("測試中…")

            def work():
                try:
                    rep = llm_chat(cfg, "請只回覆：OK")
                    self.after(0, lambda: info.set(f"連線成功，模型回覆：{rep[:200]}"))
                except Exception as e:
                    err = str(e)
                    self.after(0, lambda: info.set(f"失敗：{err[:400]}"))
            threading.Thread(target=work, daemon=True).start()

        def ok():
            try:
                self.llm = collect()
            except json.JSONDecodeError as e:
                info.set(f"extra_body 不是合法 JSON：{e}"); return
            self.save_settings(SETTINGS_FILE, silent=True)
            self.status.set("API 設定已儲存")
            win.destroy()

        bf = ttk.Frame(frm); bf.grid(row=n + 2, column=1, sticky="e", pady=6)
        ttk.Button(bf, text="測試連線", command=test).pack(side="left", padx=4)
        ttk.Button(bf, text="儲存", command=ok).pack(side="left")
        ttk.Button(bf, text="取消", command=win.destroy).pack(side="left", padx=4)
        frm.columnconfigure(1, weight=1)

    def _align_worker(self, video, subs, hint):
        try:
            asr, raw = whisper_chars(self._get_model(), video, hint)
            new, matched = align_subs(subs, asr, pad_end=self.w_pad.get())
        except Exception as e:
            self._fail("Whisper 失敗", self._whisper_err(e))
            return

        def done():
            self._set_srt(new)
            self.asr_box.delete("1.0", "end")
            self.asr_box.insert("1.0", raw)
            self.status.set(f"對齊完成：{matched}/{len(new)} 句採用 ASR 時間，其餘保留提示詞時間")
        self.after(0, done)

    def jump_to_line(self, event):
        idx = self.srt_box.index(f"@{event.x},{event.y}")
        line = self.srt_box.get(f"{idx} linestart", f"{idx} lineend")
        m = SRT_TIME_RE.search(line)
        if m:
            g = [int(x) for x in m.groups()]
            a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
            b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
            self.tvar.set((a + b) / 2)
            self.render_frame()
            return "break"

    def render_frame(self):
        video = self.video.get()
        if not os.path.isfile(video):
            return
        name = self._write_tmp_srt()
        self._frame_no += 1
        no = self._frame_no                       # 連續拖動 / 縮放時只顯示最後一張
        png = os.path.join(self.tmpdir, f"frame_{no}.png")
        w = max(16, self.view.winfo_width() - 4)
        h = max(16, self.view.winfo_height() - 4)
        # -ss 放在 -i 後面，字幕時間才會正確；先燒字幕再縮放，等比例塞進預覽區
        fit = f"scale=iw*sar:ih,setsar=1,scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos"
        cmd = [self.ffmpeg.get(), "-v", "error", "-y", "-i", video, "-ss", f"{self.tvar.get():.3f}",
               "-vf", f"{self._sub_filter(name)},{fit}", "-frames:v", "1", png]

        def work():
            p = subprocess.run(cmd, cwd=self.tmpdir, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", creationflags=_noconsole())
            if p.returncode == 0:
                self.after(0, self._show_png, png, no)
            else:
                err = p.stderr[-800:]
                self.after(0, lambda: messagebox.showerror("預覽失敗", err))
        threading.Thread(target=work, daemon=True).start()

    def _show_png(self, png, no):
        if no == self._frame_no:
            self._img = tk.PhotoImage(file=png)
            self.canvas.configure(image=self._img)
        try:
            os.remove(png)
        except OSError:
            pass

    def _on_resize(self, event):
        if self._img is None:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(400, self.render_frame)

    def play(self):
        video = self.video.get()
        if not os.path.isfile(video):
            return
        name = self._write_tmp_srt()
        # ffplay 預設照影片原尺寸開窗，直式 / 高解析影片會超出螢幕：等比例縮到螢幕內（小影片不放大）
        w, h = int(self.winfo_screenwidth() * 0.9), int(self.winfo_screenheight() * 0.82)
        fit = (f"scale=iw*sar:ih,setsar=1,scale='min({w},iw)':'min({h},ih)'"
               ":force_original_aspect_ratio=decrease:force_divisible_by=2")
        try:
            subprocess.Popen([self._tool("ffplay"), "-autoexit", "-window_title", "字幕預覽",
                              "-vf", f"{self._sub_filter(name)},{fit}", video], cwd=self.tmpdir)
        except OSError as e:
            messagebox.showerror("找不到 ffplay", f"{e}\n請把 ffplay.exe 放在 ffmpeg.exe 旁邊")

    def run(self):
        video = self.video.get()
        if not os.path.isfile(video):
            messagebox.showerror("錯誤", "請先選擇影片"); return
        if not self.srt_box.get("1.0", "end").strip():
            self.parse()
        base, _ = os.path.splitext(video)
        srt_path = base + ".srt"
        with open(srt_path, "w", encoding="utf-8") as fp:
            fp.write(self.srt_box.get("1.0", "end").strip() + "\n")
        mode = self.mode.get()
        if mode == "srt":
            self.status.set(f"已輸出 {srt_path}"); return
        srt_dir, srt_name = os.path.split(srt_path)
        if mode == "burn":
            out = base + "_sub.mp4"
            # 燒錄用帶第二行樣式的暫存 SRT；輸出的 .srt 保持乾淨
            with open(os.path.join(self.tmpdir, "burn.srt"), "w", encoding="utf-8") as fp:
                fp.write(self._styled_srt())
            srt_dir, srt_name = self.tmpdir, "burn.srt"
            cmd = [self.ffmpeg.get(), "-y", "-i", video, "-vf", self._sub_filter(srt_name),
                   "-c:v", "libx264", "-crf", str(self.crf.get()), "-preset", "medium",
                   "-pix_fmt", "yuv420p", "-c:a", "copy", out]
        else:
            out = base + "_softsub.mp4"
            cmd = [self.ffmpeg.get(), "-y", "-i", video, "-i", srt_path, "-map", "0", "-map", "1",
                   "-c", "copy", "-c:s", "mov_text", "-metadata:s:s:0", "language=chi", out]
        self.status.set("FFmpeg 處理中…")
        threading.Thread(target=self._exec, args=(cmd, srt_dir, out), daemon=True).start()

    def _exec(self, cmd, cwd, out):
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=_noconsole())
        if p.returncode == 0:
            self.after(0, lambda: self.status.set(f"完成：{out}"))
        else:
            err = p.stderr[-1500:]
            self.after(0, lambda: (self.status.set("失敗"), messagebox.showerror("FFmpeg 錯誤", err)))

    # ---------- 設定
    VARS = ["video", "ffmpeg", "font", "size", "outline", "shadow", "margin", "bold", "box", "box_alpha",
            "max_chars", "lead", "gap", "split", "speaker", "strip", "remove_all", "crf", "mode",
            "w_model", "w_device", "w_pad", "to_trad", "asr_hint", "tr_lang", "tr_mode", "second_pct", "second_use_color", "ai_note"]

    def get_settings(self):
        d = {}
        for k in self.VARS:
            try:
                d[k] = getattr(self, k).get()
            except tk.TclError:
                pass
        d["color"], d["ocolor"], d["second_color"] = self.color, self.ocolor, self.second_color
        d["prompt"] = self.prompt.get("1.0", "end-1c")
        d["llm"] = self.llm
        d["geometry"] = self.geometry()
        return d

    def apply_settings(self, d):
        # 設定檔裡的 ffmpeg 路徑若已不存在（例如換電腦），改回自動偵測
        ff = d.get("ffmpeg")
        if ff and os.path.sep in ff and not os.path.isfile(ff):
            d = dict(d, ffmpeg=default_tool("ffmpeg"))
        for k in self.VARS:
            if k in d:
                try:
                    getattr(self, k).set(d[k])
                except tk.TclError:
                    pass
        self.color = d.get("color", self.color)
        self.second_color = d.get("second_color", self.second_color)
        llm = dict(DEFAULT_LLM)
        llm.update(d.get("llm") or {})
        # 也接受把 api_url / api_key… 直接寫在最外層的 JSON（方便直接貼現有的設定）
        llm.update({k: d[k] for k in DEFAULT_LLM if k in d})
        self.llm = llm
        self.ocolor = d.get("ocolor", self.ocolor)
        if "prompt" in d:
            self.prompt.delete("1.0", "end")
            self.prompt.insert("1.0", d["prompt"])
        if d.get("geometry"):
            self._fit_geometry(d["geometry"])
        self._color_btn(self.c_btn, self.color)
        self._color_btn(self.o_btn, self.ocolor)
        self._color_btn(self.s_btn, self.second_color)
        self.after(100, self._demo)
        self.after(200, self._update_duration)

    def save_settings(self, path, silent=False):
        try:
            with open(path, "w", encoding="utf-8") as fp:
                d = self.get_settings()
                if path == SETTINGS_FILE:  # 上次的影片與資料夾只記在自動設定，不寫進另存的預設檔
                    v = self.video.get().strip()
                    if os.path.isdir(os.path.dirname(v)):
                        self.video_dir = os.path.dirname(v)
                    d["video"], d["video_dir"] = v, self.video_dir
                json.dump(d, fp, ensure_ascii=False, indent=2)
            if not silent:
                self.status.set(f"設定已儲存：{os.path.basename(path)}")
        except Exception as e:
            if not silent:
                messagebox.showerror("儲存失敗", str(e))

    def load_settings(self, path, silent=False):
        if not os.path.isfile(path):
            self._color_btn(self.c_btn, self.color)
            self._color_btn(self.o_btn, self.ocolor)
            self._color_btn(self.s_btn, self.second_color)
            self.after(100, self._demo)
            return
        try:
            with open(path, encoding="utf-8") as fp:
                d = json.load(fp)
            self.apply_settings(d)
            if path == SETTINGS_FILE:
                if os.path.isdir(d.get("video_dir") or ""):
                    self.video_dir = d["video_dir"]
                if os.path.isfile(d.get("video") or ""):
                    self.video.set(d["video"])
            if not silent:
                self.status.set(f"已載入：{os.path.basename(path)}")
        except Exception as e:
            if not silent:
                messagebox.showerror("載入失敗", str(e))

    def save_preset(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON", "*.json")],
                                         initialdir=APP_DIR)
        if p:
            self.save_settings(p)

    def load_preset(self):
        p = filedialog.askopenfilename(filetypes=[("JSON", "*.json")], initialdir=APP_DIR)
        if p:
            self.load_settings(p)

    def on_close(self):
        self.save_settings(SETTINGS_FILE, silent=True)
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
