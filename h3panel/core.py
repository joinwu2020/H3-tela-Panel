# -*- coding: utf-8 -*-
"""H3 Panel core: settings, i18n, mode schema, tela CLI command builder, job queue.

No UI code here, so any front-end (Tk now, Qt later) can reuse it.
"""
from __future__ import annotations


PANEL_VERSION = "20270102.1"
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TEMP = ROOT / "Temp"                 # sheets, single views, decoded previews: never mixed with finished work
LOCALES = ROOT / "locales"
PLUGINS = ROOT / "plugins"
SETTINGS_FILE = DATA / "settings.json"
HISTORY_FILE = DATA / "history.json"
NOWIN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
TELA_FLAGS = NOWIN               # creation flags for tela itself; becomes 0 once a hidden UTF-8 console exists


def ensure_utf8_console() -> None:
    """tela prints UTF-8 only when its console is UTF-8. With CREATE_NO_WINDOW it gets a fresh console in the
    system code page (Big5 on zh-TW Windows) and fails with "No mapping for the Unicode character exists in the
    target multi-byte code page". So H3 Panel owns one hidden console set to UTF-8 and lets tela inherit it."""
    global TELA_FLAGS
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        if not k32.GetConsoleWindow():
            if k32.AllocConsole():
                hwnd = k32.GetConsoleWindow()
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 0)        # SW_HIDE
        if k32.GetConsoleWindow():
            k32.SetConsoleOutputCP(65001)
            k32.SetConsoleCP(65001)
            TELA_FLAGS = 0                                        # inherit the hidden UTF-8 console
    except Exception:  # noqa: BLE001
        pass


def tela_env() -> dict:
    return dict(os.environ, NO_COLOR="1", PYTHONIOENCODING="utf-8")


CODEPAGE_ERR = "No mapping for the Unicode character"


def run_tela(args: list[str], timeout: int = 60) -> str:
    """Run a short tela command (doctor…) and return its text output."""
    text = _run_tela_once(args, timeout)
    if CODEPAGE_ERR in text and os.name == "nt":
        # fallback: let cmd switch its console to UTF-8 first (safe here: doctor args have no special characters)
        text = _run_tela_once(["cmd", "/d", "/c", "chcp", "65001", ">nul", "&&", *args], timeout)
    return text


def _run_tela_once(args: list[str], timeout: int) -> str:
    r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=TELA_FLAGS, env=tela_env(),
                       stdin=subprocess.DEVNULL)
    out = (r.stdout or b"") + (r.stderr or b"")
    for enc in ("utf-8", "cp950", "mbcs" if os.name == "nt" else "latin-1"):
        try:
            return out.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return out.decode("utf-8", "replace")

DEFAULT_SETTINGS: dict[str, Any] = {
    "language": "zh-TW",
    "tela_exe": "",            # empty = search bin/tela.exe, ../bin/tela.exe, PATH
    "models_dir": "",
    "output_dir": "",          # empty = ./outputs
    "vram_budget": "auto",
    "ram_budget": "auto",      # --ram-budget (tela 0.6: a real host-RAM ceiling)
    "spill_dir": "",           # --spill-dir: where weights go when RAM is short ("" = tela cache)
    "gpu_limit": "100",        # --gpu-limit duty cycle %
    "residency": "auto",       # --residency keep | park (DiT weights between stages)
    "spark": "on",
    "crf": 12,
    "text_encoder": "",        # empty = tela default
    "extra_args": "",
    "engine": "serve",         # serve = models stay loaded (fast batches); render = one process per job
    "tela_port": 8765,
    "serve_idle_min": 0,       # stop serve after N idle minutes to free VRAM (0 = never)
    "input_dir": "",           # default folder for file pickers (files are used in place, never copied)
    "metadata": "embed",
    "prompt_txt": "on",        # <output>.txt: model, LoRA strengths, seed and prompt, for sharing
    "t8_engine": "auto",       # prompt enhance: auto = official H3 guide for windowed clips, T8 node otherwise       # tela 0.5.21 --metadata embed|sidecar|none
    "preview": "on",           # tela render --preview <auto|on|vae|linear|off>[:fps=N] → separate live preview window
    "preview_fps": "",         # tela 0.5.22 TAEH3 preview frame rate ("" = tela default, 6 / 12 / full)
    "vae_dec": "int8",         # --quant vae-video-dec=int8|fp16|int4|int8:bf16 (fp16 needs minimax_h3_video_vae_fp16)
    "text_quant": "auto",      # --quant text=auto|int8|w4a8|w4a16|nvfp4a8|bf16
    "refiner_residency": "auto",  # --refiner-residency auto|host
    "spark_reblock": "auto",
    "spectral": "off",         # off | on | speed (tela 0.5.24: speed also shrinks dense refs / guide on coarse steps)
    "video_codec": "libx264",  # tela 0.5.24 --video-codec libx264 | h264_nvenc | auto
    "video_preset": "",        # --video-preset (p1..p7 for NVENC, ultrafast..placebo for x264); empty = tela default
    "cuda_graph": "auto",      # --cuda-graph off | auto | on (render)         # tela 0.5.23 Spectral Tracing (--spectral on): ~1.2-1.3x faster, auto-skipped when incompatible   # --spark-reblock-reuse: auto = off for ≤ 4-step windowed runs (tela docs), else tela default
    "t8_node_dir": "",         # T8 prompt-enhancer node folder (empty = ComfyUI/custom_nodes/…)
    "t8_api_base": "",
    "t8_api_model": "",
    "t8_api_key": "",
    "t8_api_extra": "",        # JSON merged into every API request, e.g. Qwen4 no-thinking
    "t8_language": "中文",
    "t8_rewrite": "balanced",
    "geometry": "",
}

# ---------------------------------------------------------------- json helpers

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Settings(dict):
    def __init__(self) -> None:
        super().__init__({**DEFAULT_SETTINGS, **load_json(SETTINGS_FILE, {})})

    def save(self) -> None:
        save_json(SETTINGS_FILE, dict(self))


# ---------------------------------------------------------------- i18n

class I18n:
    """Keys are short ids; locale files are flat JSON. Missing keys fall back to zh-TW, then the key."""

    def __init__(self, lang: str) -> None:
        self.lang = lang
        self.base = load_json(LOCALES / "zh-TW.json", {})
        self.cur = load_json(LOCALES / f"{lang}.json", {}) if lang != "zh-TW" else self.base

    def __call__(self, key: str, **kw) -> str:
        s = self.cur[key] if key in self.cur else self.base.get(key, key)
        return s.format(**kw) if kw else s

    @staticmethod
    def languages() -> list[str]:
        return sorted(p.stem for p in LOCALES.glob("*.json"))


# ---------------------------------------------------------------- H3 constants (from H3-tela Studio)

FPS = 24
VALID_FRAMES = [17 * (k + 1) + 5 for k in range(847)]         # 22 … 14404 (≈ 600 s; H3 needs 17k+5; > 651 needs windows)
K8 = "1.0,0.976744,0.947368,0.909091,0.857143,0.782609,0.666667,0.461538,0.0"
K6 = "1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0"
K25 = ("1.0,0.986,0.972,0.957,0.940,0.923,0.905,0.885,0.864,0.842,0.818,0.792,0.765,0.735,0.702,0.667,"
       "0.628,0.585,0.538,0.486,0.429,0.364,0.290,0.207,0.111,0.0")
# Viggle Remake 6-step curves (tela preset viggle-remake and skills/tela/models/minimax-h3.md): swap = replace the person, edit = edit the video
K_REMAKE_SWAP = "1.0,0.990476,0.965243,0.923077,0.8,0.631579,0.0"
K_REMAKE_EDIT = "1.0,0.983607,0.96,0.923077,0.857143,0.705882,0.0"
TURBO_FL = "minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"
TURBO_REF = "minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16.safetensors"
PIKA_REF = "pika_h3_flex_ref2va_v1_bf16.safetensors"
VIDEO_RATIOS = ["16:9", "9:16", "4:3", "3:4", "1:1"]
IMAGE_RATIOS = ["3:4", "4:3", "1:1", "9:16", "16:9"]
SIDES = ["480", "544", "640", "736", "864", "1088"]
MP_TIERS = ["2", "4", "8", "16"]


def probe_duration(path: str, s: "Settings | None" = None) -> float:
    """Video length in seconds via ffprobe (PATH or next to tela.exe); 0 if unknown."""
    cands = [shutil.which("ffprobe") or ""]
    if s is not None:
        cands.append(str(Path(tela_exe(s)).parent / ("ffprobe.exe" if os.name == "nt" else "ffprobe")))
    for exe in [c for c in cands if c and Path(c).exists()]:
        try:
            r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                               capture_output=True, text=True, timeout=30, creationflags=NOWIN)
            return float((r.stdout or "0").strip() or 0)
        except Exception:  # noqa: BLE001
            continue
    return 0.0


# Official 32-multiple video ladder (same as Tela-H3-Studio v0.4.8), incl. Viggle Remake 480p / 0.57 MP
VIDEO_SIZE_MAP: dict[str, dict[str, str]] = {
    "0.38": {"16:9": "832x480", "9:16": "480x832", "4:3": "704x544", "3:4": "544x704", "1:1": "608x608"},
    "0.5": {"16:9": "928x544", "9:16": "544x928", "4:3": "832x608", "3:4": "608x832", "1:1": "704x704"},
    "0.57": {"16:9": "1024x576", "9:16": "576x1024", "4:3": "864x640", "3:4": "640x864", "1:1": "768x768"},
    "0.7": {"16:9": "1120x640", "9:16": "640x1120", "4:3": "960x736", "3:4": "736x960", "1:1": "832x832"},
    "0.98": {"16:9": "1312x736", "9:16": "736x1312", "4:3": "1152x864", "3:4": "864x1152", "1:1": "992x992"},
}


def _ff_tool(name: str, s: "Settings | None" = None) -> str:
    cands = [shutil.which(name) or ""]
    if s is not None:
        cands.append(str(Path(tela_exe(s)).parent / (name + (".exe" if os.name == "nt" else ""))))
    return next((c for c in cands if c and Path(c).exists()), "")


def count_frames(path: str, s: "Settings | None" = None) -> int:
    """Exact number of video frames (decoded packet count) via ffprobe; 0 if unknown."""
    exe = _ff_tool("ffprobe", s)
    if not exe:
        return 0
    try:
        r = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                            "stream=nb_read_packets", "-of", "csv=p=0", path], capture_output=True, text=True,
                           timeout=120, creationflags=NOWIN)
        return int((r.stdout or "0").strip().split(",")[0] or 0)
    except (ValueError, OSError, subprocess.SubprocessError):
        return 0


def _grid_up(frames: int) -> int:
    """tela's frame grid (17k+5), rounding up."""
    return frames if frames <= 5 else 5 + -(-(frames - 5) // 17) * 17


def probe_video(path: str, s: "Settings | None" = None) -> dict:
    """{w, h, duration, has_audio} via ffprobe (rotation aware); zeros when unknown."""
    res = {"w": 0, "h": 0, "duration": 0.0, "has_audio": False}
    exe = _ff_tool("ffprobe", s)
    if not exe:
        return res
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries",
                            "stream=codec_type,width,height:stream_tags=rotate:stream_side_data=rotation:format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=30, creationflags=NOWIN,
                           encoding="utf-8", errors="replace")
        d = json.loads(r.stdout or "{}")
    except Exception:  # noqa: BLE001
        return res
    for st in d.get("streams", []):
        if st.get("codec_type") == "audio":
            res["has_audio"] = True
        if st.get("codec_type") == "video" and not res["w"]:
            w, h = int(st.get("width") or 0), int(st.get("height") or 0)
            rot = str((st.get("tags") or {}).get("rotate") or "")
            for sd in st.get("side_data_list") or []:
                rot = str(sd.get("rotation", rot))
            if rot.lstrip("-") in ("90", "270"):
                w, h = h, w
            res["w"], res["h"] = w, h
    try:
        res["duration"] = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        pass
    return res


def nearest_aspect(w: int, h: int) -> str:
    if not w or not h:
        return "9:16"
    r = w / h
    return min(("16:9", "9:16", "4:3", "3:4", "1:1"), key=lambda a: abs(ratio_value(a) - r))


KIND_OF_FIGURE = {      # char_type → (noun, what has to survive the swap)
    "realistic": ("person", "face, skin tone, hairstyle, clothing and build"),
    "anime": ("anime figure", "drawn face, hair, costume and the proportions of the drawing style"),
    "cartoon_3d": ("3D cartoon figure", "sculpted face, surface, costume and its own short, compact proportions"),
}


def swap_prompt_template(desc: str, *, char_type: str = "realistic", style: str = "concise", keep_audio: bool = True,
                         extra_count: int = 0, turnaround: bool = False, target_desc: str = "") -> str:
    """Character swap: <Picture 1> takes over a performance in <Video 1>. One paragraph, or the six H3 sections."""
    noun, traits = KIND_OF_FIGURE.get(char_type, KIND_OF_FIGURE["realistic"])
    who = " ".join(desc.split()).rstrip(".")
    old = f"the {target_desc.strip()}" if target_desc.strip() else "the leading performer"
    more = [f"<Picture {i}>" for i in range(2, extra_count + 2)]
    sheet = "<Picture 1> is a sheet with several views of one and the same figure; a single figure is on screen. " if turnaround else ""
    if style != "h3_6section":
        text = f"Swap {old} of <Video 1> for the {noun} in <Picture 1>" + (f": {who}. " if who else ". ") + sheet
        text += f"The {traits} follow <Picture 1> from the first frame to the last. "
        if more:
            text += f"Finer details of the costume and props come from {' and '.join(more)}. "
        return text + ("Each step, gesture and glance happens at the same moment and place as in <Video 1>, "
                       "and the location, the light, the camera and everybody else are those of <Video 1>.")
    out = ["subject_definitions:",
           f"<Subject 1>: The {noun} in <Picture 1>, follow the reference picture exactly." + (f" {who[0].upper()}{who[1:]}." if who else "")
           + (f" {sheet.strip()}" if sheet else "")]
    out += [f"{x}: Close reference for the costume and props of <Subject 1>." for x in more]
    out += [f"<Subject 2>: The performer to be exchanged, {old} of <Video 1>.",
            "<Video 1>: The clip that is edited; it gives the performance, the location, the light and the camera."]
    if keep_audio:
        out.append("<Audio 1>: The sound of <Video 1>.")
    out += ["", "summary:",
            f"[video editing + reference generation{' + audio reuse' if keep_audio else ''}] <Subject 1> takes the part of "
            "<Subject 2> in <Video 1>; the rest of the clip is unchanged.",
            "", "retention_analysis:",
            f"<Subject 1> (throughout [Shot 1]): fully_preserved, {traits} from <Picture 1>.",
            "<Subject 2> (performance only): attribute_transfer, its place in the frame, movement and timing pass to <Subject 1>.",
            "<Video 1> (location, light, camera, other people): fully_preserved."]
    if keep_audio:
        out.append("<Audio 1>: fully_copy.")
    out += ["", "detailed_description:",
            "[Shot 1] The framing and the camera path are those of <Video 1>. <Subject 1> is where <Subject 2> was, and moves, "
            "turns and reacts in step with the original performance. Light and shadow of the location fall naturally on <Subject 1>.",
            "", "overall_soundscape:", "The sound of <Audio 1>, from start to end." if keep_audio else "The natural sound of the location and of the movements.",
            "", "non_diegetic_music:", "N/A"]
    return "\n".join(out)


_COMPLETE_PROMPT_RE = re.compile(r"<Video\s+\d+>|<Audio\s+\d+>|^\s*(subject_definitions:|integrated_multimodal_description:)",
                                 re.I | re.M)


def is_complete_prompt(text: str) -> bool:
    return bool(_COMPLETE_PROMPT_RE.search(text or ""))


def _split_latent_steps(total: int) -> tuple[int, int]:
    """Stage-1 (low-res, high noise) + stage-2 (high-res) steps for --latent-upscaler <S1>+<S2>."""
    table = {2: (1, 1), 3: (2, 1), 4: (3, 1), 5: (3, 2), 6: (4, 2), 8: (6, 2), 15: (10, 5), 25: (17, 8)}
    if total in table:
        return table[total]
    s2 = max(1, round(total * 0.3))
    return max(1, total - s2), s2


def find_latent_upscaler(kind: str, s: "Settings") -> str:
    """models/latent_upscale_models: 3d-conv = minimax_h3_latent_upscaler_3d_conv_v1_*.safetensors,
    lms = h3_upscaler_lms_v0.1*.safetensors."""
    try:
        d = models_dir(s) / "latent_upscale_models"
    except Exception:  # noqa: BLE001
        return ""
    if not d.is_dir():
        return ""
    for f in sorted(d.rglob("*.safetensors")):
        n = f.name.lower()
        if kind == "refvsr":
            if re.search(r"refvsr|taomate", n) and "adapter" not in n and "lora" not in n:
                return str(f)
            continue
        if (kind == "lms" and "lms" in n) or (kind != "lms" and "3d_conv" in n and "lms" not in n):
            return str(f)
    return ""


def _st_header(p: Path) -> dict[str, Any]:
    """safetensors header (tensor name -> {dtype, shape}); {} when the file is not readable."""
    try:
        with open(p, "rb") as fh:
            n = int.from_bytes(fh.read(8), "little")
            return json.loads(fh.read(n)) if 0 < n < 100 * 2**20 else {}
    except (OSError, ValueError):
        return {}


def _upscale_roots(s: "Settings") -> list[Path]:
    """The panel's model folder first, then the places tela searches by itself."""
    home, env = Path.home(), os.environ
    hub = Path(env.get("HF_HUB_CACHE") or Path(env.get("HF_HOME") or home / ".cache" / "huggingface") / "hub")
    c = [models_dir(s), *(Path(env[k]) for k in ("TELA_MODELS", "COMFYUI_MODELS") if env.get(k)), home / ".tela" / "models",
         home / "ComfyUI" / "models", home / "Documents" / "ComfyUI" / "models", *hub.glob("models--*/snapshots/*")]
    return [p for p in dict.fromkeys(c) if p.is_dir()]


def _seedvr2_ok(h: dict[str, Any]) -> bool:
    """tela needs the Comfy-Org layout: text conditioning inside the file and INT8 / BF16 / FP16 weights (no fp8, nvfp4)."""
    if not any(k.endswith("positive_conditioning") for k in h):
        return False
    qkv = next((v for k, v in h.items() if re.search(r"blocks\.0\.attn\.proj_qkv\.(vid|all)\.weight$", k)), {})
    return qkv.get("dtype") in ("I8", "F16", "BF16", "F32")


def resolve_upscaler(spec: str, s: "Settings") -> tuple[str, list[str]]:
    """--upscaler alias -> (spec with full file paths, extra flags). tela only looks in its own default folders unless it
    gets --models, so a ComfyUI folder elsewhere is never found; seedvr2 also needs the right kind of file."""
    name, _, mods = spec.partition(":")
    root = models_dir(s)
    flags = ["--models", ascii_path(str(root), s)]
    low = name.lower()
    if low.startswith("relayvsr"):
        x = "x4" if "x4" in low else "x2"
        has = any(f.name.lower().startswith(f"relayvsr_{x}") for d in ("diffusion_models", "upscale_models")
                  for f in (root / d).glob("*.safetensors"))
        return spec, flags if has and any((root / "vae").rglob("relayvsr_flash_vae*.safetensors")) else []
    if low not in ("seedvr2", "seedvr2-3b", "seedvr2-7b"):
        return spec, []
    size = "7b" if low.endswith("7b") else "3b"
    roots = _upscale_roots(s)

    def files(folders):
        seen = []
        for r in roots:
            for d in folders:
                if (r / d).is_dir():
                    seen += [f for f in sorted((r / d).rglob("*.safetensors")) if f not in seen]
        return seen
    cand = [f for f in files(("diffusion_models", "upscale_models", "SEEDVR2"))
            if "seedvr2" in f.name.lower() and size in f.name.lower() and "vae" not in f.name.lower()]
    good = [f for f in cand if _seedvr2_ok(_st_header(f))]
    want = "seedvr2_7b_sharp_fp16.safetensors" if size == "7b" else "seedvr2_3b_int8_convrot.safetensors"
    if not good:
        raise JobError(f"err_up_format:{cand[0].name}|{want}" if cand else f"err_up_missing:{want}|{root}")
    order = ("sharp", "int8") if size == "7b" else ("int8", "fp16")
    good.sort(key=lambda f: next((i for i, k in enumerate(order) if k in f.name.lower()), 9))
    vae = ""
    if "vae=" not in mods:
        vf = [f for f in files(("vae", "SEEDVR2")) if "ema_vae" in f.name.lower()]
        vf = [f for f in vf if {"encoder.conv_in.weight", "decoder.conv_out.weight"} <= _st_header(f).keys()]
        if not vf:
            raise JobError(f"err_up_missing:seedvr2_ema_vae_fp16.safetensors|{root / 'vae'}")
        vae = f"vae={ascii_path(str(vf[0]), s)}"
    return ":".join(x for x in (ascii_path(str(good[0]), s), mods, vae) if x), flags


def free_ram() -> int:
    """Host RAM tela can still get, in bytes (the smaller of free physical memory and free commit); 0 = unknown."""
    try:
        if os.name == "nt":
            import ctypes

            class Mem(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail", "v_total", "v_avail", "ext")]
            m = Mem()
            m.size = ctypes.sizeof(m)
            return int(min(m.avail, m.page_avail)) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 0
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
    except (OSError, AttributeError, ValueError):
        return 0


UPSCALE_OVERLAP = 8          # frames shared by two neighbouring parts, cross-faded when they are joined


def plan_segments(total: int, cap: int, overlap: int = UPSCALE_OVERLAP) -> list[tuple[int, int]]:
    """[(first frame, length)]: equal parts of 4n+1 frames (SeedVR2's temporal grid), each at most `cap` long."""
    cap = (cap - 1) // 4 * 4 + 1
    if total <= cap:
        return [(0, total)]
    if cap < overlap * 2 + 1:
        return []
    n = -(-(total - overlap) // (cap - overlap))
    length = min(cap, -(-(-(-(total + (n - 1) * overlap) // n) - 1) // 4) * 4 + 1)
    return [((total - length) * i // (n - 1), length) for i in range(n)]


def refmod_specs(paths: list[str], strength: float, s: "Settings") -> list[str]:
    """--refmod name[:strength]; files with an ASCII name inside models/refmods go by name, others by (ASCII) path."""
    out = []
    rdir = (models_dir(s) / "refmods").resolve()
    for p in paths or []:
        pp = Path(p)
        try:
            name = pp.stem if pp.stem.isascii() and pp.resolve().parent == rdir else ascii_path(str(pp), s).replace("\\", "/")
        except OSError:
            name = ascii_path(str(pp), s).replace("\\", "/")
        st = max(0.0, min(1.0, float(strength if strength not in ("", None) else 1.0)))
        out.append(name if abs(st - 1) < 1e-6 else f"{name}:{st:g}")
    return out


def form_frames(v: dict, s: "Settings | None" = None) -> int:
    """Frame count of a video form. One audio track that drives the video (multi-ref, audio = forced, no guide video):
    seconds 0 = as long as the song, and a windowed run never outlasts it. tela slices the track per window by time;
    past the end of the file the later windows would hear a shifted part of the song."""
    sec = float(v.get("seconds") if v.get("seconds") not in ("", None) else 5)
    song = v.get("audio_file") if not v.get("video") and (v.get("audio") or "forced") == "forced" else ""
    frames = frames_for(sec or 5)
    win = str(v.get("window") or "off")
    if song and (sec <= 0 or (win.isdigit() and int(win) > 1 and frames > int(win))):
        dur = probe_video(song, s)["duration"]
        if dur <= 0:
            if sec <= 0:
                raise JobError("err_song_len")
            return frames
        fit = max([n for n in VALID_FRAMES if n <= dur * FPS + 0.01] or VALID_FRAMES[:1])
        return fit if sec <= 0 else min(frames, fit)
    return frames


def frames_for(seconds: float) -> int:
    want = seconds * FPS - 0.5
    return next((v for v in VALID_FRAMES if v >= want), VALID_FRAMES[-1])


def snap32(v: float) -> int:
    return max(64, round(v / 32) * 32)


def ratio_value(r: str) -> float:
    """"16:9", "2.35:1", "16/9", "1920x1080" or a plain number; anything typed that makes no sense is a readable error."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:[:：/xX×*]\s*(\d+(?:\.\d+)?))?\s*", str(r))
    a, b = (float(m[1]), float(m[2] or 1)) if m else (0.0, 0.0)
    if not a or not b or not 1 / 8 <= a / b <= 8:
        raise JobError(f"err_ratio:{r}")
    return a / b


def exact_size(r: str) -> str:
    """"1920x1080" typed as ratio means these pixels (rounded to 32), whatever the megapixel field says."""
    m = re.fullmatch(r"\s*(\d{3,4})\s*[xX×*]\s*(\d{3,4})\s*", str(r))
    return "x".join(str(max(256, round(int(x) / 32) * 32)) for x in m.groups()) if m else ""


def video_size(ratio: str, side: int) -> str:
    ar = ratio_value(ratio)
    w, h = (snap32(side * ar), side) if ar >= 1 else (side, snap32(side / ar))
    return f"{w}x{h}"


def auto_size(srcs: list[str], side: int, s: "Settings | None" = None) -> str:
    """ratio=auto: keep the shape of the first readable reference and put the chosen short side on it."""
    for p in srcs:
        w = h = 0
        if p and Path(p).is_file():
            try:                                       # pictures: PIL knows the EXIF rotation of phone photos
                from PIL import Image, ImageOps
                with Image.open(p) as im:
                    w, h = ImageOps.exif_transpose(im).size
            except Exception:  # noqa: BLE001 - no PIL, or a video
                m = probe_video(p, s)
                w, h = m["w"], m["h"]
        if w and h:
            ar = min(3.0, max(1 / 3, w / h))
            a, b = (snap32(side * ar), snap32(side)) if ar >= 1 else (snap32(side), snap32(side / ar))
            return f"{a}x{b}"
    return f"{side * side * 16 / 9 / 1e6:.2f}mp"       # unreadable: same pixel count as 16:9 at this short side


def image_size(ratio: str, mp: float) -> str:
    r = ratio_value(ratio)
    if exact_size(ratio):
        return exact_size(ratio)
    return f"{round((mp * 1e6 * r) ** 0.5 / 32) * 32}x{round((mp * 1e6 / r) ** 0.5 / 32) * 32}"


# Presets: id -> sampler options + LoRAs to add (looked up by file name inside models/loras)
# Tela-H3-Studio v0.5.1 "推理流派" (six built-in recipes) — independent re-implementation, same parameters.
KCZX15 = "1,0.99,0.975,0.95,0.915,0.87,0.81,0.735,0.645,0.545,0.435,0.325,0.22,0.13,0.055,0"
ANYFLOW_FL = "re:anyflow.*(fl2v|t2v)||re:anyflow"
ANYFLOW_REF = "re:anyflow.*ref2v||re:anyflow"
PIKA_FL = "re:pika.*(fl2v|t2v)||re:pika"
DWD_PIH3 = "re:pi[_-]?h3||re:dwd"


CK_FL = r"fl2va"
CK_REF = r"singularity.*ref2va|ref2va"
CK_FL_INT8 = r"fl2va.*int8|int8.*fl2va"


def _schools(turbo: str, anyflow: str, pika: str, ref: bool = False) -> list[dict[str, Any]]:
    """`ckpt` = the checkpoint each school is paired with (tela presets/anyflow2-*.txt, default.txt, Studio v0.5.1);
    picking the preset in the UI switches the checkpoint to the first match."""
    own = CK_REF if ref else CK_FL
    return [
        {"id": "lightx2v8", "sampler": "euler", "cfg": 1, "steps": 8, "shift": "6/3", "loras": [turbo], "ckpt": own},
        {"id": "anyflow2", "sampler": "euler", "cfg": 1, "steps": 4, "shift": "12/3", "loras": [anyflow], "ckpt": own},
        {"id": "pika6", "sampler": "lcm", "cfg": 1, "knots": K6, "loras": [pika], "ckpt": CK_REF},
        {"id": "czx15", "sampler": "euler", "cfg": 1, "knots": KCZX15, "render": True, "ckpt": own,
         "extra": ["--spark-tau", "1.3", "--spark-warmup", "0.2", "--spark-min-rows", "12288"]},
        {"id": "native25", "sampler": "euler", "cfg": 1, "steps": 25, "render": True, "ckpt": own,
         "extra": ["--step-cache", "liteca"]},          # tela 0.5.24 LiteCa: 10+ step deterministic schedules
        {"id": "pih3", "sampler": "piflow", "cfg": 1, "steps": 4, "render": True, "dwd": DWD_PIH3, "ckpt": CK_FL_INT8},
    ]


PRESETS: dict[str, list[dict[str, Any]]] = {
    "ref": [
        *_schools(TURBO_REF, ANYFLOW_REF, PIKA_REF, ref=True)[:2],
        {"id": "pika6", "sampler": "lcm", "cfg": 1, "knots": K6, "loras": [PIKA_REF], "ckpt": CK_REF},  # Pika H3 Flex
        *_schools(TURBO_REF, ANYFLOW_REF, PIKA_REF, ref=True)[3:],
        {"id": "turbo8", "sampler": "euler", "cfg": 1, "knots": K8, "loras": [TURBO_REF]},
        {"id": "default"},
        {"id": "std32", "sampler": "euler", "cfg": 4.5, "steps": 32, "shift": "6/3"},     # undistilled base
    ],
    "fl": [
        *_schools(TURBO_FL, ANYFLOW_FL, PIKA_FL),
        {"id": "turbo8", "sampler": "euler", "cfg": 1, "shift": "6/3", "knots": K8, "loras": [TURBO_FL]},
        {"id": "std32", "sampler": "euler", "cfg": 4.5, "steps": 32, "shift": "6/3"},
        {"id": "default"},
    ],
    "t2v": [
        *_schools(TURBO_FL, ANYFLOW_FL, PIKA_FL),
        {"id": "turbo8", "sampler": "euler", "cfg": 1, "shift": "6/3", "knots": K8, "loras": [TURBO_FL]},
        {"id": "std32", "sampler": "euler", "cfg": 4.5, "steps": 32, "shift": "6/3"},
        {"id": "default"},
    ],
    "remake": [
        {"id": "remake6"},          # euler / cfg 1 / Viggle knots / --remake on (as Tela-H3-Studio v0.4.8)
    ],
    "img": [
        {"id": "img6", "steps": 6},           # H3 Image distilled: 6 steps
        {"id": "custom"},                     # steps from the 步數 field
    ],
}

# Form schema shared by every UI. type: combo / text / multiline / int / float / check / file / files

# context windows (tela long-video): official 124 / 141, plus 12 s / 15 s windows; overlap 22
WINDOWS = ["off", "124", "141", "192", "294", "362"]
MODES: dict[str, dict[str, Any]] = {
    "img": {"image": True, "ckpt_hint": r"h3[-_]?image|image", "fields": [
        {"key": "pics", "type": "files", "kind": "image", "optional": True, "label": "f_pics_opt"},
        {"key": "img_steps", "type": "int", "default": 6, "min": 1, "max": 80},
        {"key": "ratio", "type": "combo", "options": IMAGE_RATIOS, "default": "3:4", "editable": True},
        {"key": "mp", "type": "combo", "options": MP_TIERS, "default": "4"},
        {"key": "count", "type": "int", "default": 1, "min": 1, "max": 20},
    ]},
    "t2v": {"ckpt_hint": r"fl2va", "fields": [
        {"key": "ratio", "type": "combo", "options": VIDEO_RATIOS, "default": "16:9"},
        {"key": "side", "type": "combo", "options": SIDES, "default": "736"},
        {"key": "seconds", "type": "float", "default": 5.0, "min": 1, "max": 600},
        {"key": "audio", "type": "combo", "options": ["generate", "none"], "default": "generate"},
        {"key": "window", "type": "combo", "options": WINDOWS, "default": "off"},
    ]},
    "fl": {"ckpt_hint": r"fl2va", "fields": [
        {"key": "first", "type": "file", "kind": "image", "optional": True},
        {"key": "last", "type": "file", "kind": "image", "optional": True},
        {"key": "ratio", "type": "combo", "options": ["auto", *VIDEO_RATIOS], "default": "auto"},
        {"key": "side", "type": "combo", "options": SIDES, "default": "736"},
        {"key": "seconds", "type": "float", "default": 5.0, "min": 1, "max": 600},
        {"key": "audio", "type": "combo", "options": ["generate", "none"], "default": "generate"},
    ]},
    "ref": {"ckpt_hint": r"ref2va|singularity", "fields": [
        {"key": "pics", "type": "files", "kind": "image"},
        {"key": "video", "type": "file", "kind": "video", "optional": True},
        {"key": "audio_file", "type": "file", "kind": "audio", "optional": True},
        {"key": "ratio", "type": "combo", "options": ["auto", *VIDEO_RATIOS], "default": "auto"},
        {"key": "side", "type": "combo", "options": SIDES, "default": "736"},
        {"key": "seconds", "type": "float", "default": 5.0, "min": 1, "max": 600},
        {"key": "audio", "type": "combo", "options": ["forced", "generate", "none"], "default": "forced"},
        {"key": "window", "type": "combo", "options": WINDOWS, "default": "off"},
    ]},
}
MODES["remake"] = {"ckpt_hint": r"remake|viggle", "remake": True, "fields": [
    {"key": "variant", "type": "combo", "options": ["swap", "edit"], "default": "swap"},
    {"key": "guide", "type": "file", "kind": "video"},
    {"key": "pics", "type": "files", "kind": "image", "optional": True},
    {"key": "refmods", "type": "files", "kind": "refmod", "optional": True},
    {"key": "refmod_strength", "type": "float", "default": 1.0, "min": 0, "max": 1},
    {"key": "char_type", "type": "combo", "options": ["realistic", "anime", "cartoon_3d"], "default": "realistic"},
    {"key": "prompt_style", "type": "combo", "options": ["concise", "h3_6section"], "default": "concise"},
    {"key": "start", "type": "float", "default": 0, "min": 0, "max": 3600},
    {"key": "seconds", "type": "float", "default": 0, "min": 0, "max": 600},
    {"key": "window", "type": "combo", "options": ["auto", "off", "124", "141", "192", "226", "294", "362"], "default": "auto"},
    {"key": "ratio", "type": "combo", "options": ["auto", "16:9", "9:16", "4:3", "3:4", "1:1"], "default": "auto"},
    {"key": "out_mp", "type": "combo", "options": ["0.38", "0.5", "0.57", "0.7", "0.98"], "default": "0.57"},
    {"key": "guide_mp", "type": "combo", "options": ["auto", "0.28", "0.38", "0.46", "1:1"], "default": "auto"},
    {"key": "blur", "type": "combo", "options": ["none", "face", "full_body"], "default": "none"},
    {"key": "audio", "type": "combo", "options": ["auto", "forced", "generate", "none"], "default": "auto"},
    {"key": "pins", "type": "text", "default": ""},
    {"key": "keyframe_until", "type": "float", "default": 0.9, "min": 0, "max": 1},
]}
next(f for f in MODES["ref"]["fields"] if f["key"] == "seconds")["min"] = 0      # 0 = as long as the song
MODES["ref"]["fields"].insert(1, {"key": "refmods", "type": "files", "kind": "refmod", "optional": True})
MODES["img"]["fields"].insert(1, {"key": "refmods", "type": "files", "kind": "refmod", "optional": True})
MODES["img"]["fields"].insert(2, {"key": "refmod_strength", "type": "float", "default": 1.0, "min": 0, "max": 1})
MODES["ref"]["fields"].insert(2, {"key": "refmod_strength", "type": "float", "default": 1.0, "min": 0, "max": 1})

# tela ≥ 0.5.19: chained 2D / 3D upscale after generation (generator is deloaded first)
UPSCALERS = ["off", "relayvsr:x2", "relayvsr:x4", "seedvr2:x2", "seedvr2-7b:x2"]
for _m in MODES.values():
    _m["fields"].append({"key": "upscaler", "type": "combo", "options": UPSCALERS, "default": "off"})
# standalone upscale jobs (tab_upscale.py) — no checkpoint, no prompt
MODES["upscale"] = {"ckpt_hint": "", "upscale": True, "fields": []}
# `tela decode` jobs (tela 0.6.0, tab_decode.py): stitch / decode latent .safetensors segments
MODES["decode"] = {"ckpt_hint": "", "upscale": True, "fields": []}

# tela 0.5.20 additions -----------------------------------------------------------------------------------------
# prompt-only refs (--ref <path>:prompt): Qwen3-VL sees them, no VAE / DiT rows (mood, style, lighting)
MODES["ref"]["fields"].insert(1, {"key": "prompt_refs", "type": "files", "kind": "upmedia", "optional": True})
# image ref sizing: auto (= match, ComfyUI ref_image_size="match") / max (short edge ≤ 2048) / explicit
MODES["ref"]["fields"].append({"key": "pic_size", "type": "combo", "options": ["auto", "match", "max", "0.92mp", "0.5mp"],
                               "default": "auto"})
# how windows meet: warmup carries a few frames from window to window first, average denoises all windows together from the start
SEAMS = ["auto", "warmup:4:5", "warmup:3:5", "warmup:2:5", "warmup:1:5", "average"]
for _k in ("t2v", "ref", "remake"):                            # every mode with windows; music video and drama copy it from ref
    _f = MODES[_k]["fields"]
    _f.insert([f["key"] for f in _f].index("window") + 1, {"key": "seam", "type": "combo", "options": SEAMS, "default": "auto", "editable": True})
# ControlNet (MiniMax-H3 video, INT8 / BF16 DiT only; not with context windows)
for _k in ("t2v", "fl", "ref"):
    MODES[_k]["fields"] += [
        {"key": "control", "type": "file", "kind": "upmedia", "optional": True},
        {"key": "controlnet", "type": "file", "kind": "cnet", "optional": True},
        {"key": "cn_strength", "type": "float", "default": 1.0, "min": -10, "max": 10},
        {"key": "cn_start", "type": "float", "default": 0.0, "min": 0, "max": 1},
        {"key": "cn_end", "type": "float", "default": 1.0, "min": 0, "max": 1},
    ]
# SelfLift latent upscaler (tela 0.5.20 --latent-upscaler): two-stage sampling, low-res S1 + high-res S2
for _k in ("t2v", "fl", "ref"):
    MODES[_k]["fields"] += [
        {"key": "latent_up", "type": "combo", "options": ["off", "3d-conv", "lms", "refvsr", "refine"], "default": "off"},
        {"key": "latent_scale", "type": "combo", "options": ["x1.5", "x2"], "default": "x2"},
        {"key": "latent_denoise", "type": "float", "default": 0.35, "min": 0.05, "max": 1.0},
    ]
# training-free steering vectors (--dial name[:strength])
for _k in ("img", "t2v", "fl", "ref"):
    MODES[_k]["fields"] += [
        {"key": "dials", "type": "files", "kind": "dial", "optional": True},
        {"key": "dial_strength", "type": "float", "default": 1.0, "min": -10, "max": 10},
        {"key": "dial_hold", "type": "check", "default": False},
    ]

# tela 0.5.21 additions -----------------------------------------------------------------------------------------
# --extend <clip>[:<frames>][:at=<idx>][:no-audio][:soft]: continue an existing video+audio clip seamlessly
for _k in ("t2v", "fl", "ref"):
    MODES[_k]["fields"] += [
        {"key": "extend", "type": "file", "kind": "extclip", "optional": True},
        {"key": "extend_frames", "type": "int", "default": 0, "min": 0, "max": 2000},
        {"key": "extend_from", "type": "combo", "options": ["auto", "tail", "head"], "default": "auto"},
        {"key": "extend_at", "type": "int", "default": 0, "min": -2000, "max": 2000},
        {"key": "extend_soft", "type": "check", "default": False},
        {"key": "extend_noaudio", "type": "check", "default": False},
    ]
# tela 0.6.0: --prefix-noise-aug (softens hard-locked prefix frames), latent output for lossless continuation
for _k in ("t2v", "fl", "ref"):
    MODES[_k]["fields"] += [{"key": "prefix_aug", "type": "float", "default": 0.0, "min": 0, "max": 0.5},
                            {"key": "latent_out", "type": "check", "default": False}]
MODES["remake"]["fields"].append({"key": "prefix_aug", "type": "float", "default": 0.0, "min": 0, "max": 0.5})
# --guidance / --slg: composable guidance for the undistilled base (cfg > 1, single pass)
GUIDANCE = ["off", "zero-star", "apg", "tcfg", "zero-star,tcfg", "zero-star,tcfg,norm=1.0"]
for _k in ("t2v", "fl", "ref"):
    MODES[_k]["fields"] += [
        {"key": "guidance", "type": "combo", "options": GUIDANCE, "default": "off"},
        {"key": "slg", "type": "text", "default": ""},
    ]
# --dub <video>: new synchronized soundtrack on an existing video, video stream copied untouched (-c:v copy)
MODES["dub"] = {"ckpt_hint": r"ref2va|singularity|fl2va", "dub": True, "fields": [
    {"key": "dub_video", "type": "file", "kind": "video"},
    {"key": "dub_lock", "type": "file", "kind": "audio", "optional": True},
    {"key": "dub_lock_range", "type": "text", "default": ""},
    {"key": "dub_wav", "type": "check", "default": False},
]}
PRESETS["dub"] = [dict(p) for p in PRESETS["ref"]]
# Ideogram 4.6 dev (tela 0.5.21): 9.3B CFG-free DiT, 12 Euler steps, Qwen3-VL-8B text, Flux.2 VAE, --snapback
IDEO_TASKS = ["t2i", "edit", "outfit", "sheet", "relight", "fusion", "inpaint"]
MODES["ideo"] = {"ckpt_hint": r"ideogram", "ckpt_only": r"ideogram", "image": True, "ideogram": True, "fields": [
    {"key": "task", "type": "combo", "options": IDEO_TASKS, "default": "t2i"},
    {"key": "pics", "type": "files", "kind": "image", "optional": True, "label": "f_pics_opt"},
    {"key": "ratio", "type": "combo", "options": ["auto", "1:1", "3:4", "4:3", "2:3", "3:2", "9:16", "16:9", "2:1", "3:1"],
     "default": "auto", "editable": True},
    {"key": "ideo_mp", "type": "combo", "options": ["1", "1.5", "2", "4"], "default": "1"},
    {"key": "ideo_mask", "type": "file", "kind": "image", "optional": True},       # inpaint: white = repaint
    {"key": "ideo_feather", "type": "int", "default": 20, "min": 0, "max": 200},
    {"key": "ideo_denoise", "type": "float", "default": 0.9, "min": 0.05, "max": 1.0},
    {"key": "snapback", "type": "combo", "options": ["auto", "on", "off"], "default": "auto"},
    {"key": "steps", "type": "int", "default": 12, "min": 1, "max": 50},
    {"key": "count", "type": "int", "default": 1, "min": 1, "max": 20},
    {"key": "ideo_lang", "type": "combo", "options": ["en", "en+zh", "zh"], "default": "en"},
]}
PRESETS["ideo"] = [{"id": "ideo12"}]
# MAGI-2 482B (tela 0.6.4, magi2.py): its own checkpoint folder, companions and prompt form
MODES["magi2"] = {"ckpt_hint": "", "magi": True, "fields": [
    {"key": "magi_dir", "type": "file", "kind": "dir", "optional": True},
    {"key": "pics", "type": "files", "kind": "image", "optional": True, "label": "f_pics_opt"},
    {"key": "magi_res", "type": "combo", "options": ["540p", "720p"], "default": "540p"},
    {"key": "ratio", "type": "combo", "options": ["9:16", "16:9", "3:4", "4:3", "1:1", "21:9"], "default": "9:16"},
    {"key": "seconds", "type": "float", "default": 5.0, "min": 1, "max": 8},
    {"key": "magi_fps", "type": "combo", "options": ["25", "12.5"], "default": "25"},
    {"key": "magi_vram", "type": "combo", "options": ["auto", "28gb", "24gb", "20gb", "16gb"], "default": "auto", "editable": True},
    {"key": "magi_ram", "type": "combo", "options": ["auto", "48gb", "40gb", "32gb"], "default": "48gb", "editable": True},
    {"key": "magi_crf", "type": "int", "default": 12, "min": 0, "max": 40},
    {"key": "magi_format", "type": "combo", "options": ["auto", "json", "text"], "default": "auto"},
]}
PRESETS["magi2"] = [{"id": "magi_unipc8", "sampler": "unipc", "steps": 8}, {"id": "magi_euler16", "sampler": "euler", "steps": 16},
                    {"id": "magi_dmd6", "sampler": "euler", "steps": 6, "loras": ["re:magi2?.*dmd2"]}]
# Music video (tab_mv.py): the multi-ref mode once per part of a song; jobs are queued as "ref"
_REF = {f["key"]: f for f in MODES["ref"]["fields"]}
MODES["mv"] = {"ckpt_hint": MODES["ref"]["ckpt_hint"], "fields": [
    {"key": "cast", "type": "cast", "default": []},                    # [[picture, man / woman / animal]]
    {"key": "sets", "type": "sets", "default": []},                    # [[picture, windows]], see mv_cast.py
    {"key": "song", "type": "file", "kind": "audio"},
    {"key": "voice", "type": "file", "kind": "audio", "optional": True},
    {"key": "lyric", "type": "file", "kind": "lyric", "optional": True},
    {"key": "subs", "type": "combo", "options": ["ktv", "plain", "off"], "default": "ktv"},
    {"key": "final_up", "type": "combo", "options": UPSCALERS, "default": "off"},
    {"key": "prompt_mode", "type": "combo", "options": ["auto", "custom"], "default": "auto"},
    {"key": "light", "type": "combo", "options": ["disco", "concert", "laser", "neon", "retro", "festival", "christmas", "starry", "aurora", "sunset", "moonlight", "spotlight", "arena", "cyber", "rain", "snow", "sakura", "firefly", "ocean", "fireworks", "warm", "candle", "off"], "default": "disco"},
    {"key": "scene_note", "type": "text", "default": ""},
    dict(_REF["refmods"]), dict(_REF["refmod_strength"]),
    dict(_REF["window"], options=["124", "141", "294", "362"], default="141"), dict(_REF["seam"]), dict(_REF["ratio"], options=VIDEO_RATIOS, default="9:16"), dict(_REF["side"], default="544"),
    dict(_REF["latent_up"]), dict(_REF["latent_scale"], default="x1.5"), dict(_REF["latent_denoise"]),
    dict(_REF["pic_size"]),
]}
PRESETS["mv"] = [dict(p) for p in PRESETS["ref"]]
# Short drama (tab_drama.py): one multi-ref job per line of a script, driven by its recorded voice; queued as "ref"
MODES["drama"] = {"ckpt_hint": MODES["ref"]["ckpt_hint"], "fields": [
    {"key": "lines", "type": "file", "kind": "csv"},
    {"key": "shots", "type": "file", "kind": "csv", "optional": True},
    {"key": "shot_dir", "type": "file", "kind": "dir", "optional": True},
    {"key": "wave_dir", "type": "file", "kind": "dir"},
    {"key": "cast_dir", "type": "file", "kind": "dir"},
    {"key": "chain", "type": "combo", "options": ["scene", "line"], "default": "scene"},
    {"key": "chain_sec", "type": "float", "default": 60, "min": 5, "max": 300},
    {"key": "drama_subs", "type": "combo", "options": ["burn", "srt", "off"], "default": "burn"},
    {"key": "final_up", "type": "combo", "options": UPSCALERS, "default": "off"},
    {"key": "bgm", "type": "files", "kind": "audio", "optional": True},
    {"key": "bgm_vol", "type": "int", "default": 25, "min": 0, "max": 100},
    {"key": "tail", "type": "float", "default": 0.3, "min": 0, "max": 5},
    {"key": "min_sec", "type": "float", "default": 2.0, "min": 0.5, "max": 15},
    dict(_REF["ratio"], options=["auto", *VIDEO_RATIOS], default="auto"), dict(_REF["side"], default="544"),
    dict(_REF["window"]), dict(_REF["seam"]), dict(_REF["latent_up"]), dict(_REF["latent_scale"], default="x1.5"), dict(_REF["latent_denoise"]),
    dict(_REF["pic_size"]),
]}
PRESETS["drama"] = [dict(p) for p in PRESETS["ref"]]
# dance / motion / look LoRAs of the T8 music workflow (first pass); only the ones that are installed are filled in.
# Its acceleration LoRAs are left out: the sampling preset already brings one.
MV_LORAS = [("Dance Beat-Sync Slider.safetensors", 0.7), ("DANCE-minimax-h3.safetensors", 0.7),
            ("Motion_Repair_V2.safetensors", 0.5), ("motion_speed_slider_mmh3_v1.1.safetensors", 3.0),
            ("真实电影质感V0.1.safetensors", 0.2)]


def ideo_size(ratio: str, mp: float) -> str:
    """Multiples of 32, each side 256..4096, ≤ 16.7 MP, ≤ 6:1."""
    r = max(1 / 6, min(6.0, ratio_value(ratio)))
    if exact_size(ratio):
        return "x".join(str(min(4096, int(x))) for x in exact_size(ratio).split("x"))
    area = mp * 1024 * 1024                       # 1 = 1K (1024×1024), 4 = 2K (2048×2048)
    w = max(256, min(4096, round((area * r) ** 0.5 / 32) * 32))
    h = max(256, min(4096, round((area / r) ** 0.5 / 32) * 32))
    return f"{w}x{h}"


def ideo_assets(s: "Settings") -> dict[str, str]:
    """Flux.2 VAE and Qwen3-VL-8B text encoder that tela auto-discovers for Ideogram 4.6."""
    m = models_dir(s)
    find = lambda sub, pat: next((str(p) for p in sorted((m / sub).glob(pat))), "") if (m / sub).is_dir() else ""  # noqa: E731
    return {"vae": find("vae", "flux2-vae*.safetensors") or find("vae", "flux2*vae*.safetensors"),
            "te": find("text_encoders", "qwen3vl_8b*.safetensors")}


UNPRUNED = re.compile(r"minimax_h3_(fl2va|ref2va)_(bf16|int8_convrot)", re.I)


def is_unpruned(ck: str) -> bool:
    """Comfy-Org unpruned H3 checkpoints (tela ≥ 0.5.21 loads them; ControlNet / AdaLN LoRAs need pruned)."""
    n = Path(ck).name
    return bool(UNPRUNED.search(n)) and "pruned" not in n.lower()


# Fields every mode has (rendered by the UI around the mode fields)
COMMON_FIELDS = [
    {"key": "checkpoint", "type": "combo"},
    {"key": "preset", "type": "combo"},
    {"key": "loras", "type": "loras", "default": []},
    {"key": "prompt", "type": "multiline"},
    {"key": "prompt_neg", "type": "text"},
    {"key": "seed", "type": "int", "default": -1, "min": -1, "max": 2**31 - 1},
]
EXT = {"refmod": (".safetensors",), "image": (".png", ".jpg", ".jpeg", ".webp", ".bmp"), "video": (".mp4", ".mov", ".mkv", ".webm", ".avi"),
       "audio": (".wav", ".mp3", ".flac", ".m4a", ".ogg")}
EXT["lyric"] = (".lrc", ".srt")
EXT["csv"] = (".csv", ".tsv", ".txt")
EXT["media"] = EXT["image"] + EXT["video"] + EXT["audio"]
EXT["upmedia"] = EXT["video"] + EXT["image"]
EXT["latent"] = (".safetensors",)
EXT["extclip"] = EXT["video"] + EXT["latent"]
EXT["cnet"] = (".safetensors",)
EXT["dial"] = (".safetensors", ".gguf", ".pt")


def default_values(mode: str) -> dict[str, Any]:
    vals = {f["key"]: f.get("default", "" if f["type"] not in ("files",) else []) for f in COMMON_FIELDS}
    vals.update({f["key"]: f.get("default", [] if f["type"] == "files" else "") for f in MODES[mode]["fields"]})
    vals["preset"] = PRESETS[mode][0]["id"]
    vals["loras"] = []
    vals.pop("lora", None)
    vals.pop("lora_strength", None)
    return vals


# ---------------------------------------------------------------- paths & models

def tela_exe(s: Settings) -> str:
    if s.get("tela_exe") and Path(s["tela_exe"]).is_file():
        return s["tela_exe"]
    for c in (ROOT / "tela" / "bin" / "tela.exe", ROOT / "bin" / "tela.exe", ROOT.parent / "bin" / "tela.exe",
              ROOT / "tela.exe", ROOT / "tela" / "tela.exe",
              Path(os.environ.get("LOCALAPPDATA") or ROOT) / "tela" / "bin" / "tela.exe"):      # official install.ps1
        if c.is_file():
            return str(c)
    return shutil.which("tela") or "tela"


def _is_models(p: Path) -> bool:
    return p.is_dir() and (p / "diffusion_models").is_dir()


def detect_models_dir(s: Settings) -> str:
    """ComfyUI-style models folder: env TELA_MODELS → what `tela doctor` uses → common ComfyUI locations."""
    env = os.environ.get("TELA_MODELS", "")
    if env and _is_models(Path(env)):
        return env
    try:
        m = re.search(r"^\s*models\s+(.+?)\s+\[", run_tela([tela_exe(s), "doctor"]), re.M)
        if m and _is_models(Path(m.group(1).strip())):
            return m.group(1).strip()
    except Exception:  # noqa: BLE001
        pass
    home = Path.home()
    cands = [ROOT / "models", ROOT.parent / "models", home / "Documents" / "comfy" / "ComfyUI" / "models",
             home / "Documents" / "ComfyUI" / "models", home / "ComfyUI" / "models"]
    for drv in "CDEF":
        cands += [Path(f"{drv}:/ComfyUI/models"), Path(f"{drv}:/ComfyUI_windows_portable/ComfyUI/models"),
                  Path(f"{drv}:/AIGC/ComfyUI_windows_portable/ComfyUI/models")]
    return next((str(c) for c in cands if _is_models(c)), "")


def models_dir(s: Settings) -> Path:
    if s.get("models_dir") and Path(s["models_dir"]).is_dir():
        return Path(s["models_dir"])
    found = detect_models_dir(s)
    if found:
        s["models_dir"] = found          # remember it; shown in Settings
        s.save()
        return Path(found)
    return ROOT / "models"


def output_dir(s: Settings) -> Path:
    d = Path(s["output_dir"]) if s.get("output_dir") else ROOT / "outputs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_preview(values: dict) -> bool:
    """Made with 生成分鏡 or drawn again as a single view: goes to Temp. Everything sent with 加入佇列 is a finished picture."""
    return values.get("sheet_name") is not None or bool(values.get("view_of"))


def _temp_files() -> list[Path]:
    """Previews only: the file, or its folder inside Temp, is called temp_…; anything else in Temp is not ours to delete."""
    return [p for p in TEMP.rglob("*") if p.is_file() and any(x.startswith("temp_") for x in p.relative_to(TEMP).parts)]


def temp_size() -> int:
    return sum(p.stat().st_size for p in _temp_files())


def clear_temp() -> int:
    """Delete the temp_ files. Returns how many could not be deleted (still open)."""
    for p in _temp_files():
        try:
            p.unlink()
        except OSError:
            pass
    for d in sorted((x for x in TEMP.rglob("temp_*") if x.is_dir()), key=lambda x: -len(x.parts)):
        for sub in [*(x for x in d.rglob("*") if x.is_dir()), d]:
            try:
                sub.rmdir()
            except OSError:
                pass
    return len(_temp_files())


# Other model families that live in the same ComfyUI folders (from Tela Studio's model_registry)
NON_H3 = ("flux", "klein", "wan2", "wan_", "ltx", "hunyuan", "qwen_image", "qwen-image", "qwen2", "z_image", "z-image",
          "sdxl", "sd3", "sd15", "cosmos", "mochi", "cogvideo", "ace_step", "music", "controlnet", "pony",
          "illustrious", "seedvr", "taeh3", "chroma", "hidream", "lumina", "pixart", "kolors", "auraflow")


def _h3_like(rel: str) -> bool:
    low = rel.lower()
    return not any(k in low for k in NON_H3)


_SCAN_CACHE: dict[str, Any] = {}


def scan_models(s: Settings, refresh: bool = False) -> dict[str, list[str]]:
    """H3 checkpoints = diffusion_models/*.safetensors except known other families (≥ 5 GB); LoRAs likewise."""
    m = models_dir(s)
    key = str(m)
    if not refresh and _SCAN_CACHE.get("key") == key and time.time() - _SCAN_CACHE.get("t", 0) < 30:
        return _SCAN_CACHE["data"]
    ck, lo = [], []
    if (m / "diffusion_models").is_dir():
        for p in sorted((m / "diffusion_models").rglob("*.safetensors"), key=lambda x: x.name.lower()):
            rel = p.relative_to(m / "diffusion_models").as_posix()
            try:
                big = p.stat().st_size > 5 * 2**30
            except OSError:
                big = False
            if big and _h3_like(rel) and "magi" not in rel.lower():
                ck.append(str(p))
    if (m / "loras").is_dir():
        for p in sorted((m / "loras").rglob("*.safetensors"), key=lambda x: x.as_posix().lower()):
            rel = p.relative_to(m / "loras").as_posix()
            if not rel.lower().startswith(("_ascii/", "_h3tela_ascii/")) and _h3_like(rel):
                lo.append(rel)
    data = {"checkpoints": ck, "loras": lo}
    _SCAN_CACHE.update(key=key, t=time.time(), data=data)
    return data


def find_lora(loras: list[str], name: str) -> str:
    """Exact file name, or `re:<regex>` alternatives separated by `||` (first that matches wins)."""
    if name.startswith("re:"):
        for pat in name[3:].split("||"):
            pat = pat[3:] if pat.startswith("re:") else pat
            hit = next((x for x in sorted(loras) if re.search(pat, Path(x).name, re.I)), "")
            if hit:
                return hit
        return ""
    return next((x for x in loras if Path(x).name.lower() == name.lower()), "")


def _short_path(p: str) -> str:
    """Windows 8.3 short name (ASCII) when the volume has them; '' otherwise."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 32768) and buf.value.isascii():
            return buf.value
    except Exception:  # noqa: BLE001
        pass
    return ""


def ascii_path(path: str, s: Settings) -> str:
    """tela on Windows cannot open non-ASCII paths. Use the 8.3 short name if possible, otherwise one
    hard link per file (same name every time, so nothing piles up; a hard link takes no extra space)."""
    if os.name != "nt" or not path or path.isascii():
        return path
    src = Path(path)
    if not src.exists():
        return path
    short = _short_path(str(src))
    if short:
        return short
    if src.is_dir():
        return path
    h = hashlib.md5(str(src).encode("utf-8")).hexdigest()[:12]
    # hard links only work on the same drive: keep the link folder next to the panel if possible, else on that drive
    same_drive = Path(src.anchor).resolve() == Path(ROOT.anchor).resolve()
    cache = (DATA / "_ascii") if same_drive else Path(src.anchor) / "_h3panel_ascii"
    cache.mkdir(parents=True, exist_ok=True)
    dst = cache / f"{h}{src.suffix.lower()}"
    if not dst.exists() or dst.stat().st_size != src.stat().st_size:
        dst.unlink(missing_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    return str(dst)


# ---------------------------------------------------------------- job plan (shared by serve and render)

class JobError(ValueError):
    pass


def memory_flags(s: "Settings") -> list[str]:
    rb = str(s.get("ram_budget") or "auto").strip().lower()
    f = [] if rb in ("", "auto") else ["--ram-budget", rb]
    sd = str(s.get("spill_dir") or "").strip()
    return f + (["--spill-dir", sd] if sd else [])


def need_tela(s: "Settings", ver: tuple) -> None:
    """Refuse a feature the installed tela is known not to have (unknown version = let tela decide)."""
    v = known_tela_version(tela_exe(s))
    if v and tuple(int(x) for x in v.split(".")) < ver:
        raise JobError("err_need_tela:" + ".".join(map(str, ver)) + ":" + v)


def error_text(t: Callable, e: Exception) -> str:
    """JobError code (with its :values) → message in the UI language."""
    head, _, rest = str(e).partition(":")
    if head in ("err_up_missing", "err_up_format"):
        a, _, b = rest.partition("|")
        return t(head, name=a, dir=b, want=b)
    msg = str(e)
    if head == "err_magi_files":
        return t(head, names="\n".join("・" + x for x in rest.split("|")))
    if head == "err_magi_lora":
        return t(head, name=rest)
    if head in ("err_magi_json", "err_magi_ear"):
        return t(head, why=rest)
    if head == "err_magi_figure":
        return t(head, n=rest.split(":")[0], have=rest.split(":")[1])
    if msg.startswith("err_need_tela:"):
        _, need, have = msg.split(":")
        return t("err_need_tela", need=need, have=have)
    return t(msg)


def latent_info(path: str) -> dict:
    """Header of a tela_av_latent_v1 .safetensors: {w, h, frames, audio}; {} when it is something else."""
    try:
        with open(path, "rb") as fh:
            n = int.from_bytes(fh.read(8), "little")
            if not 2 <= n <= 50_000_000:
                return {}
            head = json.loads(fh.read(n))
        _c, t, h, w = head["video"]["shape"]
        if (head.get("__metadata__") or {}).get("format") != "tela_av_latent_v1":
            return {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {"w": w * 16, "h": h * 16, "frames": 1 if t == 1 else (t - 2) // 5 * 17 + 5, "audio": "audio" in head}


def h3_global_flags(s: "Settings") -> list[str]:
    """tela 0.5.22 engine options from Settings, shared by render and serve (H3 only)."""
    f: list[str] = []
    vd = str(s.get("vae_dec") or "int8")
    if vd != "int8":
        f += ["--quant", f"vae-video-dec={vd}"]
    tq = str(s.get("text_quant") or "auto")
    te = Path(str(s.get("text_encoder") or "")).name.lower()
    kind = "nvfp4" if "nvfp4" in te else "w4a8" if re.search(r"int4|w4a8", te) else ""
    if tq != "auto" and not (kind and not tq.startswith(kind)):      # a 4-bit file has its own precision, tela reads it from the file
        f += ["--quant", f"text={tq}"]
    f += memory_flags(s)
    gl = str(s.get("gpu_limit") or "100").strip().rstrip("%")
    if gl.isdigit() and 10 <= int(gl) < 100:
        f += ["--gpu-limit", gl]
    if str(s.get("residency") or "auto") in ("keep", "park"):
        f += ["--residency", s["residency"]]
    if str(s.get("refiner_residency") or "auto") == "host":
        f += ["--refiner-residency", "host"]
    sr = str(s.get("spark_reblock") or "auto")
    if sr in ("on", "off"):
        f += ["--spark-reblock-reuse", sr]
    return f


def build_plan(*a, **k) -> dict[str, Any]:
    plan = _build_plan(*a, **k)
    pr, req = plan["profile"], plan["req"]
    s = a[2] if len(a) > 2 else k["s"]
    if pr.get("no_spark"):                      # Ideogram: none of the H3 engine options
        return plan
    g = h3_global_flags(s)
    if str(s.get("vae_dec") or "int8") != "int8":
        req["quant"] = [q for q in req.get("quant", []) if not q.startswith("vae-video-dec=")]
    if str(s.get("spark_reblock") or "auto") == "auto" and "window_frames" in req:
        steps = int(req.get("steps") or 0)
        kn = str(req.get("knots") or "") or next((o.split("=", 1)[1] for o in req.get("options", [])
                                                if o.startswith("knots=")), "")
        if kn:
            steps = len(kn.split(",")) - 1
        if 0 < steps <= 4:                      # tela docs: 4-step + windows → reuse on can drop the subject
            g += ["--spark-reblock-reuse", "off"]
    _short_warmup(req)
    sp = str(s.get("spectral") or "off")
    if sp in ("on", "speed") and _spectral_ok(plan, k.get("mode") or a[0]):
        g += ["--spectral", sp]
        pr["force_render"] = True               # per-request flag; tela serve reads it from JSON only
    pr["globals"] = g
    return plan


def seam_of(v: dict, auto: str = "warmup:4:5") -> str:
    """--window-blend: average, or warmup:<steps one after the other>:<frames carried over, 5 … overlap>. `auto`: what the mode uses by itself."""
    x = str(v.get("seam") or "").strip().lower()
    if x in ("", "auto"):
        return auto
    m = re.fullmatch(r"warmup(?::(\d+))?(?::(\d+))?", x)
    if x != "average" and not (m and int(m[1] or 4) >= 1 and 5 <= int(m[2] or 5) <= 22):
        raise JobError("err_seam")
    return x if x == "average" else f"warmup:{int(m[1] or 4)}:{int(m[2] or 5)}"


def _short_warmup(req: dict) -> None:
    """warmup:4 on a 4-step schedule leaves no blended tail: tela docs use warmup:2:5 there."""
    if req.get("window_blend") != "warmup:4:5":
        return
    kn = str(req.get("knots") or "") or next((o.split("=", 1)[1] for o in req.get("options", [])
                                            if o.startswith("knots=")), "")
    steps = len(kn.split(",")) - 1 if kn else int(req.get("steps") or 0)
    if 0 < steps <= 4:
        req["window_blend"] = "warmup:2:5"


SPECTRAL_SAMPLERS = {"lcm", "euler", "piflow", "res_multistep", "dpmpp_2m"}


def _spectral_ok(plan: dict, mode: str) -> bool:
    """tela 0.5.23 --spectral cannot be combined with windows, remake, dub, extend, guidance, slg, canvas / mask,
    ControlNet, latent upscaler or denoise < 1, and needs one of five samplers."""
    r = plan["req"]
    if MODES.get(mode, {}).get("remake") or any(r.get(k) for k in (
            "window_frames", "dub", "extend", "guidance", "slg", "controlnet", "latent_upscaler", "canvas", "mask")):
        return False
    if r.get("sampler") and str(r["sampler"]) not in SPECTRAL_SAMPLERS:
        return False
    return not any(str(o).startswith(("denoise=", "keyframe-until=")) for o in r.get("options", []))


def remake_window(choice: Any, frames: int, mp: float = 0.57) -> int:
    """Viggle context window in frames, 0 = one pass. auto = one pass up to 15 s (362 frames), then
    226 frames (9.4 s), or 141 (5.9 s) above 0.75 MP to keep each window's VRAM in check."""
    c = str(choice or "auto")
    n = _grid_up(frames)
    if c == "auto":
        return (141 if mp > 0.75 else 226) if n > 362 else 0
    return int(c) if c.isdigit() and n > int(c) else 0


def window_count(frames: int, win: int, overlap: int = 22) -> int:
    """Number of tela windows (same arithmetic as plan_windows: 17 frames = 5 latent steps)."""
    lat = lambda f: (f - 5) // 17 * 5 + 2  # noqa: E731
    total, w = lat(_grid_up(frames)), lat(win)
    if not win or total <= w:
        return 1
    stride = (w - max(5, round(overlap * 5 / 17)) + 2) // 5 * 5
    return len(range(0, total - w, stride)) + 1


def _build_plan(mode: str, v: dict[str, Any], s: Settings, out_path: Path, seed: int) -> dict[str, Any]:
    """Validate a form and turn it into {profile, req}.

    profile = what tela loads at start (checkpoint, LoRAs) -> changing it restarts `tela serve`.
    req     = the per-job JSON for POST /render (also turned into `tela render` flags).
    """
    if not str(v.get("prompt") or "").strip() and not MODES[mode].get("remake"):
        raise JobError("err_prompt")
    spec = MODES[mode]
    if spec.get("magi"):
        from . import magi2
        return magi2.plan(v, s, out_path, seed, next((p for p in PRESETS[mode] if p["id"] == v.get("preset")), PRESETS[mode][0]))
    ck = v.get("checkpoint") or ""
    if not Path(ck).is_file():
        raise JobError("err_ckpt")
    models = scan_models(s)
    preset = next((p for p in PRESETS[mode] if p["id"] == v.get("preset")), PRESETS[mode][0])
    A = lambda p: ascii_path(p, s)  # noqa: E731

    lowbit = bool(re.search(r"int4|w4a8|w4a4|nvfp4", Path(ck).name, re.I))
    loras = lora_stack(preset, v, models["loras"], lowbit)
    if any("=" in m for _, _, m in loras):
        need_tela(s, (0, 6, 3))

    req: dict[str, Any] = {"prompt": str(v["prompt"]).strip(), "seed": seed}
    if preset.get("sampler"):
        req["sampler"] = preset["sampler"]
    if "cfg" in preset:
        req["cfg"] = float(preset["cfg"])
    if mode == "img" and int(v.get("img_steps") or 6) != 6:        # a number typed in the steps field always counts
        req["steps"] = max(1, int(v["img_steps"]))
    elif preset.get("steps"):
        req["steps"] = int(preset["steps"])
    elif preset["id"] == "custom" and mode == "img":
        req["steps"] = max(1, int(v.get("img_steps") or 6))
    if preset.get("preset"):
        req["preset"] = preset["preset"]
    opts = []
    if preset.get("knots"):
        opts.append("knots=" + preset["knots"])
    if preset.get("shift"):
        opts.append("shift=" + preset["shift"])
    if opts:
        req["options"] = opts

    prep = None
    if spec.get("ideogram"):
        task = str(v.get("task") or "t2i")
        pics = list(v.get("pics") or [])
        if task not in ("t2i", "sheet") and not pics:      # t2i / character sheet also work from text alone
            raise JobError("err_ideo_refs")
        if task == "inpaint" and not (v.get("ideo_mask") and Path(v["ideo_mask"]).is_file()):
            raise JobError("err_ideo_mask")
        if task in ("outfit",) and len(pics) < 2:
            raise JobError("err_ideo_outfit")
        if len(pics) > 3:
            raise JobError("err_ideo_max")
        ia = ideo_assets(s)
        if not ia["vae"]:
            raise JobError("err_ideo_vae")
        if not ia["te"]:
            raise JobError("err_ideo_te")
        ratio, mp = str(v.get("ratio") or "auto"), float(v.get("ideo_mp") or 1)
        snap = str(v.get("snapback") or "auto")
        local = task in ("edit", "outfit", "sheet")
        if snap == "auto":
            snap = "on" if local else "off"
        req = {"prompt": req["prompt"], "seed": seed, "steps": int(v.get("steps") or 12),
               "quant": ["dit=int8", "text=int8"]}
        if ratio != "auto":
            req["size"] = ideo_size(ratio, mp)
        elif not pics:
            req["size"] = ideo_size("2:1" if task == "sheet" else "1:1", mp)
        # auto with references: no --size → tela sizes from ref[0] (needed for pixel-exact --snapback)
        if task == "inpaint":                  # tela 0.5.24 native masked inpainting: first picture = canvas
            fe = int(v.get("ideo_feather") or 0)
            req["canvas"] = A(pics[0])
            req["mask"] = A(v["ideo_mask"]) + (f":feather={fe}" if fe else "")
            req["options"] = [f"denoise={float(v.get('ideo_denoise') or 0.9):g}"]
            req.pop("size", None)
            pics = pics[1:]
        if pics:
            req["refs"] = [A(p) for p in pics]
            req["snapback"] = snap
        req["out"] = str(out_path)
        profile = {"no_lora": True, "no_spark": True, "checkpoint": A(ck), "loras": loras, "spark": "",
                   "vram_budget": str(s.get("vram_budget") or "auto"), "text_encoder": "",
                   "extra": [], "models": A(str(models_dir(s)))}
        return {"profile": profile, "req": req, "prep": None, "chain_upscale": ""}
    if spec.get("remake"):
        # Mirrors Tela-H3-Studio v0.4.8: the guide is re-encoded first (center crop to the output size, 24 fps),
        # then: render --quant dit=… --quant vae-video-dec=int8 --remake on [--pins … --keyframe-until …]
        #        --spark on --sampler euler --cfg 1.0 --knots <swap|edit> [--refmod …] --ref guide[:mp] --ref pics…
        #        --size WxH --audio … --crf … --pix-fmt yuv420p --seed … --prompt @utf8.txt -o …
        guide = v.get("guide") or ""
        if not guide or not Path(guide).is_file():
            raise JobError("err_remake_guide")
        pics = v.get("pics") or []
        rms = refmod_specs(v.get("refmods") or [], v.get("refmod_strength", 1.0), s)
        edit = v.get("variant") == "edit"
        auto_frame = edit and not pics and not rms
        if not pics and not rms and not edit:
            raise JobError("err_remake_pics")
        # tela: "remake mode requires at least one reference image". edit with no picture → the first frame of
        # the (cropped) guide is extracted at run time and passed as an unpinned reference; the prompt does the edit
        # swap / edit need their own checkpoint: follow the variant if the other one was left selected
        want, other = ("edit", "swap") if edit else ("swap", "edit")
        name = Path(ck).name
        if other in name.lower() and want not in name.lower():
            sib = Path(ck).with_name(re.sub(other, want, name, flags=re.I))
            if not sib.is_file():
                raise JobError("err_remake_ckpt_" + want)
            ck = str(sib)
        meta = probe_video(guide, s)
        start = max(0.0, float(v.get("start") or 0))
        if meta["duration"] and start >= meta["duration"]:
            start = 0.0
        secs = float(v.get("seconds") or 0) or max(0.0, (meta["duration"] or probe_duration(guide, s)) - start)
        if not secs:
            raise JobError("err_remake_seconds")
        ratio = v.get("ratio") or "auto"
        if ratio == "auto":
            ratio = nearest_aspect(meta["w"], meta["h"])
        size = VIDEO_SIZE_MAP.get(str(v.get("out_mp") or "0.57"), VIDEO_SIZE_MAP["0.57"])[ratio]
        tw, th = (int(x) for x in size.split("x"))
        frames = max(1, round(secs * FPS))
        pins = [x for x in re.split(r"[\s,，]+", str(v.get("pins") or "").strip().lower()) if x]
        if pins and auto_frame:
            # the auto first-frame reference is the guide's own frame: pinning it would lock the unedited look,
            # so pins only apply to pictures you add yourself
            pins = []
        if pins:
            if not all(x.isdigit() or x == "none" for x in pins):
                raise JobError("err_pins_format")
            if len(pins) != len(pics):
                raise JobError(f"err_pins_count:{len(pins)}:{len(pics)}")
            if any(x.isdigit() and int(x) >= frames for x in pins):
                raise JobError(f"err_pins_range:{frames}")
        gm = str(v.get("guide_mp") or "auto")
        out_mp = tw * th / 1e6
        if gm == "auto":
            gm = "" if (pins or out_mp <= 0.45) else "0.28"
        elif gm == "1:1":
            gm = ""
        audio = v.get("audio") or "auto"
        if audio == "auto":
            audio = "forced" if meta["has_audio"] or not meta["w"] else "generate"
        if not str(v.get("prompt") or "").strip() and edit:
            raise JobError("err_prompt")
        text = str(v.get("prompt") or "").strip()
        if not edit and not is_complete_prompt(text):      # short description → swap template
            text = swap_prompt_template(text, char_type=v.get("char_type") or "realistic",
                                        style=v.get("prompt_style") or "concise", keep_audio=(audio == "forced"),
                                        extra_count=max(0, len(pics) - 1))
        req["prompt"] = text
        gdir = DATA / "guides"
        gdir.mkdir(parents=True, exist_ok=True)
        gfile = gdir / f"guide_{out_path.stem}_{int(time.time() * 1000) % 10**8}.mp4"
        prep = {"src": guide, "dst": str(gfile), "w": tw, "h": th, "start": start, "seconds": secs,
                "blur": v.get("blur") or "none"}
        if auto_frame:
            prep["frame0"] = str(gfile.with_suffix(".png"))
        g = str(gfile)                       # made ASCII-safe after ffmpeg has written it (see Queue._prep_guide)
        req.update(frames=frames, size=size, audio=audio, crf=int(s.get("crf") or 16), cfg=1.0, sampler="euler")
        req["refs"] = [f"{g}:{gm}mp" if gm else g] + [A(p) for p in pics] + ([prep["frame0"]] if auto_frame else [])
        req["refmods"] = rms
        opts = ["remake=on", "knots=" + (K_REMAKE_EDIT if edit else K_REMAKE_SWAP)]
        # long guides: tela slices the guide, its sound and the target per window and repeats the one prompt in each
        win = remake_window(v.get("window"), frames, out_mp)
        if win:
            # edit invents content the guide does not have → sequential warm-up carries it over the seams;
            # swap follows the guide closely → tela's own default for guided clips
            req.update(window_frames=win, window_overlap=22, window_blend=seam_of(v, "warmup:4:5" if edit else "average"))
        if pins and win:
            opts += ["pins=" + ",".join(pins), "keyframe-until=0"]      # > 0 is refused with windows
        elif pins:
            ku = max(0.0, min(1.0, float(v.get("keyframe_until") if v.get("keyframe_until") not in ("", None) else 0.9)))
            opts += ["pins=" + ",".join(pins), f"keyframe-until={ku:g}"]
        req["options"] = opts
        req["pix_fmt"] = "yuv420p"
        q = "nvfp4" if "nvfp4" in Path(ck).name.lower() else ("w4a8" if "int4" in Path(ck).name.lower() else "int8")
        req["quant"] = [f"dit={q}", "vae-video-dec=int8"]
    elif spec.get("dub"):
        video = v.get("dub_video") or ""
        if not video or not Path(video).is_file():
            raise JobError("err_dub_video")
        req["dub"] = A(video)
        audio = "generate"
        if v.get("dub_lock"):
            rng = str(v.get("dub_lock_range") or "").strip()
            if not re.fullmatch(r"\d+(\.\d+)?(s|ms)-\d+(\.\d+)?(s|ms)", rng):
                raise JobError("err_dub_range")         # a full lock would just copy the audio: tela rejects it
            audio = A(v["dub_lock"]) + ":" + rng
        req["audio"] = audio
    elif spec.get("image"):
        req.update(size=image_size(v["ratio"], float(v["mp"])), frames=1, audio="none")
        if v.get("canvas_pic"):                                # sharpen a cut-out in place, framing locked (sheet details)
            req["canvas"] = A(v["canvas_pic"])
            req["options"] = [*req.get("options", []), f"denoise={float(v.get('canvas_denoise') or 0.4):g}"]
        if v.get("pics"):
            req["refs"] = [A(p) for p in v["pics"]]
        rms = refmod_specs(v.get("refmods") or [], v.get("refmod_strength", 1.0), s)
        if rms:
            req["refmods"] = rms
    else:
        frames = form_frames(v, s) if mode == "ref" else frames_for(float(v.get("seconds") or 5))
        req["frames"] = frames
        ratio = v.get("ratio") or "16:9"
        if ratio != "auto":
            req["size"] = video_size(ratio, int(v.get("side") or 736))
        elif not v.get("extend"):                   # with --extend and no size tela inherits the clip geometry
            srcs = [v.get("first"), v.get("last")] if mode == "fl" else [v.get("video"), *(v.get("pics") or [])]
            if any(srcs) or mode == "ref":
                req["size"] = auto_size([x for x in srcs if x], int(v.get("side") or 736), s)
        audio = v.get("audio") or "generate"
        if mode == "fl":
            if not (v.get("first") or v.get("last")):
                raise JobError("err_fl_need")
            if v.get("first"):
                req["first_frame"] = A(v["first"])
            if v.get("last"):
                req["last_frame"] = A(v["last"])
        if mode == "ref":
            pics, video = v.get("pics") or [], v.get("video") or ""
            rms = refmod_specs(v.get("refmods") or [], v.get("refmod_strength", 1.0), s)
            if v.get("first_pic"):                            # drama: the picture of the shot opens the clip
                req["first_frame"] = A(v["first_pic"])
            if not pics and not video and not rms and not v.get("first_pic") and not v.get("drama"):
                raise JobError("err_ref_need")
            if rms:
                req["refmods"] = rms
            ps = str(v.get("pic_size") or "auto")
            suf = "" if ps == "auto" else ":" + ps
            win = v.get("pic_windows") or []                  # MV: the windows that see this picture, tela notation
            req["refs"] = [A(p) + suf + (f":w{win[i]}" if i < len(win) and win[i] else "") for i, p in enumerate(pics)] + ([A(video)] if video else []) \
                + ([A(v["audio_file"])] if v.get("audio_file") else []) \
                + [A(p) + ":prompt" for p in (v.get("prompt_refs") or [])]
            # forced needs a real soundtrack: tela refuses a silent clip up front
            silent = bool(video) and not v.get("audio_file") and (lambda m: m["w"] and not m["has_audio"])(probe_video(video, s))
            if audio == "forced" and (silent or not (video or v.get("audio_file"))):
                audio = "generate"                      # no original sound to keep
        req["audio"] = audio
        req["crf"] = int(s.get("crf") or 12)
        win = str(v.get("window") or "off")
        if win in ("True", "true", "1"):
            win = "141"                                   # older saved setups had a checkbox
        if win not in ("off", "False", "false", "0", "") and frames > int(win):
            guided = mode == "ref" and bool(v.get("video"))
            # official tela long-video recipes: overlap 22; warmup:4:5 (0-history samplers) or average for guided swaps
            req.update(window_frames=int(win), window_overlap=22, cfg=1.0,
                       window_blend=seam_of(v, "average" if guided else "warmup:4:5"))
        if frames > 651 and "window_frames" not in req and not spec.get("dub"):
            raise JobError("err_need_window")          # one pass above ~27 s does not fit; tela long video = windows
        if v.get("control") or v.get("controlnet"):
            if not (v.get("control") and v.get("controlnet")):
                raise JobError("err_cn_pair")
            if "window_frames" in req:
                raise JobError("err_cn_window")
            if re.search(r"int4|nvfp4|w4a8", Path(ck).name, re.I):
                raise JobError("err_cn_quant")
            st = [float(v.get(k) if v.get(k) not in ("", None) else d) for k, d in
                  (("cn_strength", 1.0), ("cn_start", 0.0), ("cn_end", 1.0))]
            if is_unpruned(ck):
                raise JobError("err_cn_unpruned")
            req["controlnet"] = A(v["controlnet"]) + ":" + ":".join(f"{x:g}" for x in st)
            req["control"] = A(v["control"])
        if v.get("extend"):
            if not Path(v["extend"]).is_file():
                raise JobError("err_ext_file")
            lat = Path(v["extend"]).suffix.lower() == ".safetensors"
            if lat:                                   # lossless: tela uses the latent as is, so the size must match
                need_tela(s, (0, 6, 0))
                info = latent_info(v["extend"])
                if not info:
                    raise JobError("err_ext_latent")
                req["size"] = f"{info['w']}x{info['h']}"
            ext = A(v["extend"])
            n = int(v.get("extend_frames") or 0)
            if lat and n <= 0 and not v.get("extend_soft"):
                n = min(39, info["frames"])            # a locked picture + sound prefix must be 39 + 51k frames
            if n > 0:
                ext += f":{n}"
            if int(v.get("extend_at") or 0):
                ext += f":at={int(v['extend_at'])}"
            # tela takes the FIRST n frames of a video unless told otherwise: continuing needs the last ones
            side = str(v.get("extend_from") or "auto")
            if side == "auto" and not lat and int(v.get("extend_frames") or 0) > 0 \
                    and int(v.get("extend_at") or 0) >= 0 and tela_known_at_least(s, (0, 6, 0)):
                side = "tail"
            if side in ("tail", "head"):
                need_tela(s, (0, 6, 0))
                ext += ":" + side
            if v.get("extend_noaudio"):
                ext += ":no-audio"
            if v.get("extend_soft"):
                ext += ":soft"
            req["extend"] = ext
    aug = min(0.5, max(0.0, float(v.get("prefix_aug") or 0)))
    if aug and (req.get("extend") or str(req.get("window_blend") or "").startswith(("warmup", "pin"))):
        need_tela(s, (0, 6, 0))
        req["prefix_noise_aug"] = aug
    if v.get("latent_out"):
        need_tela(s, (0, 6, 0))
        req["latent_out"] = True                      # render → .safetensors, then `tela decode` → .mp4
    if float(req.get("cfg", 1)) > 1:
        if not str(v.get("prompt_neg") or "").strip():
            raise JobError("err_need_neg")            # tela refuses --cfg > 1 without --prompt-neg
        req["prompt_neg"] = v["prompt_neg"]
    req["out"] = str(out_path)
    try:
        extra = shlex.split(s.get("extra_args") or "", posix=(os.name != "nt"))
    except ValueError:
        raise JobError("err_extra_args")
    extra = list(preset.get("extra", [])) + extra
    if preset.get("id") == "native25" and req.get("controlnet"):
        raise JobError("err_cn_stepcache")
    if preset.get("dwd"):                                   # pi-H3 DWD: INT8 base, single pass, no other LoRA
        if "int8" not in Path(ck).name.lower():
            raise JobError("err_pih3_int8")
        if "window_frames" in req:
            raise JobError("err_pih3_window")
        if loras:
            raise JobError("err_pih3_lora")
        dwd = find_lora(models["loras"], preset["dwd"])
        if not dwd:
            raise JobError("err_preset_lora:pi-H3 DWD adapter")
        extra = ["--dwd-adapter", A(dwd)] + extra
    # remake: no preset LoRA and no `--lora none` (as Studio); the user's own LoRAs (detail, skin, motion…) still apply
    profile = {"no_lora": bool(spec.get("remake")), "checkpoint": A(ck), "loras": loras, "spark": s.get("spark") or "on",
               "vram_budget": str(s.get("vram_budget") or "auto"), "text_encoder": s.get("text_encoder") or "",
               "extra": extra, "models": A(str(models_dir(s))), "force_render": bool(preset.get("render") or req.get("latent_out") or req.get("prefix_noise_aug"))}
    if v.get("dials"):
        ds = float(v.get("dial_strength") if v.get("dial_strength") not in ("", None) else 1.0)
        req["dials"] = [A(d) + f":{ds:g}" + (":hold" if v.get("dial_hold") and i == 0 else "")
                        if (abs(ds - 1) > 1e-9 or (v.get("dial_hold") and i == 0)) else A(d)
                        for i, d in enumerate(v["dials"])]
    g, slg = str(v.get("guidance") or "off"), str(v.get("slg") or "").strip()
    if g != "off" or (slg and slg.lower() not in ("off", "none")):
        if float(req.get("cfg", 1)) <= 1:
            raise JobError("err_guid_cfg")
        if "window_frames" in req:
            raise JobError("err_guid_window")
        if g != "off":
            req["guidance"] = g
        if slg and slg.lower() not in ("off", "none"):
            if req.get("controlnet"):
                raise JobError("err_slg_cn")
            req["slg"] = slg
    lu = str(v.get("latent_up") or "off")
    dn = f"{min(1.0, max(0.05, float(v.get('latent_denoise') or 0.35))):g}"
    if lu == "refine" and not spec.get("remake"):
        # tela 0.5.26: same-size in-place refine pass (none:denoise=d); also works with windows
        req["latent_upscaler"] = f"none:denoise={dn}"
        lu = "off"
    if lu == "refvsr" and not spec.get("remake"):
        # tela 0.5.24 TaoMate-RefVSR: spatial-residual upsampler (auto-detected) + its adapter LoRA, 2K output
        if "window_frames" in req:
            raise JobError("err_lu_window")
        f = find_latent_upscaler("refvsr", s)
        if not f:
            raise JobError("err_lu_missing_refvsr")
        ad = find_lora(scan_models(s).get("loras", []), r"re:refvsr||taomate")
        if not ad:
            raise JobError("err_refvsr_lora")
        if not any(Path(x[0]).name == Path(ad).name for x in profile["loras"] or []):
            profile["loras"] = list(profile["loras"] or []) + [(A(ad), 1.0, "")]
            profile["no_lora"] = False
        req["latent_upscaler"] = f"{A(f)}:{v.get('latent_scale') or 'x2'}"
        lu = "off"
    if lu != "off" and not spec.get("remake") and "window_frames" in req:
        # tela 0.5.26: the S1+S2 split is refused with windows → upscale + :denoise refine instead
        f = find_latent_upscaler(lu, s)
        if not f:
            raise JobError("err_lu_missing_" + ("lms" if lu == "lms" else "3d"))
        req["latent_upscaler"] = f"{A(f)}:denoise={dn}:{v.get('latent_scale') or 'x2'}"
        lu = "off"
    if lu != "off" and not spec.get("remake"):
        if req.get("extend") and not req["extend"].endswith(":soft"):
            raise JobError("err_ext_lu")              # locked mask-bridge --extend: SelfLift only with :soft
        f = find_latent_upscaler(lu, s)
        if not f:
            raise JobError("err_lu_missing_" + ("lms" if lu == "lms" else "3d"))
        total = (len(str(req["options_knots"]).split(",")) - 1) if req.get("options_knots") else 0
        for o in req.get("options", []):
            if o.startswith("knots="):
                total = len(o[6:].split(",")) - 1
        if req.get("knots"):
            total = len(str(req["knots"]).split(",")) - 1
        total = total or int(req.get("steps") or 0) or 6
        s1, s2 = _split_latent_steps(total)
        req["latent_upscaler"] = f"{A(f)}:{s1}+{s2}:{v.get('latent_scale') or 'x2'}"
    if req.get("latent_upscaler") and req.get("controlnet"):
        raise JobError("err_cn_lu")
    if req.get("latent_upscaler") and req.get("extend"):
        if not req["extend"].endswith(":soft"):
            raise JobError("err_ext_lu")
        if ".safetensors:" in req["extend"].lower() and not req["latent_upscaler"].startswith("none:"):
            raise JobError("err_ext_latent_lu")       # a latent clip cannot change size between the two stages
    up = str(v.get("upscaler") or "off").strip()
    chain = ""
    if up and up != "off":
        still = int(req.get("frames") or 0) == 1 or mode == "img"
        if up.lower().startswith("seedvr2") and not still:
            resolve_upscaler(up, s)
            chain = up          # own job afterwards: long clips are split there, and the finished render stays on disk
        elif req.get("latent_upscaler") or req.get("latent_out"):
            chain = up          # tela refuses both in one run: pixel upscale runs as a second job afterwards
        else:
            req["upscaler"] = resolve_upscaler(up, s)[0]
    return {"profile": profile, "req": req, "prep": prep, "chain_upscale": chain}


LORA_FAMILIES = (("pi_h3", r"pi[_-]?h3|dwd"), ("anyflow2", r"anyflow"), ("lightx2v", r"lightx2v|fl2v_turbo|ref2v_turbo|turbo_8step"),
                 ("pika", r"pika"))
FAMILY_PRESET = {"anyflow2": "anyflow2", "lightx2v": "lightx2v8", "pika": "pika6", "pi_h3": "pih3"}


def lora_family(name: str) -> str:
    """Distillation family of a LoRA / adapter file name (Studio's inferLoraFamily); '' = ordinary style LoRA."""
    n = Path(str(name)).name.lower()
    return next((fam for fam, pat in LORA_FAMILIES if re.search(pat, n)), "")


def lora_gate(text: str) -> str:
    """tela 0.6.3 LoRA conditions, typed as `sigma=0.76..1.0 blocks=0..41` → `sigma=0.76..1.0:blocks=0..41`."""
    out = {}
    for part in re.split(r"[\s:;]+", str(text or "").strip().lower()):
        if not part:
            continue
        m = re.fullmatch(r"sigma=(\d*\.?\d+)\.\.(\d*\.?\d+)", part)
        if m and "sigma" not in out and float(m[1]) <= float(m[2]) <= 1:
            out["sigma"] = part
            continue
        m = re.fullmatch(r"blocks=((?:\d+(?:\.\.\d+)?)(?:,\d+(?:\.\.\d+)?)*)", part)
        rng = [[int(x) for x in p.split("..")] for p in m[1].split(",")] if m else []
        if not m or "blocks" in out or any(r[0] > r[-1] for r in rng):
            raise JobError("err_lora_gate")
        out["blocks"] = part
    return ":".join(out[k] for k in ("sigma", "blocks") if k in out)


def lora_stack(preset: dict, v: dict, available: list[str], lowbit: bool) -> list[list]:
    """Preset LoRAs first, then the user's list. Same file twice → the user's row wins (strength/mode).
    Pre-quantized INT4/NVFP4 checkpoints only accept branch mode, so fold is turned into branch there."""
    user = v.get("loras")
    if user is None and v.get("lora"):                       # single-LoRA forms from older versions
        user = [[v["lora"], v.get("lora_strength", 1.0), "auto"]]
    stack: list[list] = []
    for want in preset.get("loras", []):
        hit = find_lora(available, want)
        if not hit:
            raise JobError("err_preset_lora:" + want)
        stack.append([hit, 1.0, "auto"])
    for item in user or []:
        file, st, mode = (list(item) + [1.0, "auto"])[:3]
        if not file:
            continue
        try:
            st = float(st)                       # no range limit: some LoRAs are meant for ±10 or more
        except (TypeError, ValueError):
            raise JobError("err_lora_strength")
        # mode = "branch" or "branch:sigma=…:blocks=…"; the same file may appear twice with different conditions
        mode, _, gate = str(mode or "auto").partition(":")
        gate = lora_gate(gate)
        if (gate and mode == "ref") or ("sigma=" in gate and mode == "fold"):
            raise JobError("err_lora_gate_mode")
        if "sigma=" in gate:
            mode = "branch"
        stack = [x for x in stack if Path(x[0]).name.lower() != Path(file).name.lower()
                 or (gate and ":" in x[2] and x[2].partition(":")[2] != gate)]
        stack.append([file, round(st, 3), f"{mode}:{gate}" if gate else mode])
    fams = {lora_family(f) for f, _, _ in stack} - {""}
    if len(fams) > 1:                           # two acceleration LoRAs fight over the sampling schedule
        raise JobError("err_two_distill:" + " + ".join(sorted(fams)))
    out = []
    for file, st, mode in stack:
        mode, _, gate = mode.partition(":")
        if mode == "auto":
            mode = "branch" if lowbit else ""
        elif lowbit and mode == "fold":
            mode = "branch"
        out.append([file, st, ":".join(x for x in (mode, gate) if x)])
    return out


def _profile_flags(pr: dict[str, Any]) -> list[str]:
    f = ["--models", pr["models"], "--checkpoint", pr["checkpoint"], *pr.get("globals", [])]
    if not pr.get("no_lora"):
        f += ["--lora", "none"]                                   # none = clear tela's presets
    for file, st, m in pr["loras"] or []:
        f += ["--lora", f"{file}:{st:g}" + (f":{m}" if m else "")]
    if pr["text_encoder"]:
        f += ["--text-encoder", pr["text_encoder"]]
    if not pr.get("no_spark"):
        f += ["--spark", pr["spark"]]
    if pr["vram_budget"] != "auto":
        f += ["--vram-budget", pr["vram_budget"]]
    return f + list(pr["extra"])


EMBED_LIMIT = 26000        # Windows caps a command line at 32767 characters; the rest is headroom for ffmpeg's own flags


def embed_too_long(cmd: list[str], prompt: str, out: str) -> bool:
    """--metadata embed passes the whole prompt + options to ffmpeg as ONE command-line argument
    (-metadata comment=<json>). A long multi-window prompt overflows the Windows limit, ffmpeg cannot start
    and the finished render is lost (CreateProcessW win32 error 206). PNG etc. are written without ffmpeg."""
    if os.name != "nt" or Path(out).suffix.lower() == ".png":
        return False
    blob = json.dumps({"prompt": prompt, "options": cmd}, ensure_ascii=False)
    return len(subprocess.list2cmdline([blob]).encode("utf-16-le")) // 2 > EMBED_LIMIT


_ERR_LINE = re.compile(r"^tela:(?!\s*warning)|error|failed|cannot|invalid|not found|requires", re.I)


def failure_text(rc: int, tail: list[str], hud: list[str]) -> str:
    """Readable job error: the real error lines first, then the end of the log, then the preview status rows."""
    errs = list(dict.fromkeys(t for t in tail if _ERR_LINE.search(t)))[-6:]
    code = f"exit {rc}" + (f" (0x{rc & 0xFFFFFFFF:08X})" if rc < 0 or rc > 255 else "")
    parts = [f"tela {code}"] + errs
    if any("win32 error 206" in t for t in errs):
        parts.append("→ Windows 命令列過長：提示詞太長，無法寫進影片中繼資料。設定 → 輸出中繼資料 請改 sidecar 或 none。")
    if not errs:
        parts.append("（tela 沒有輸出錯誤訊息；可在設定關閉即時預覽再試一次，會顯示完整訊息）")
    rest = [t for t in tail if t not in errs][-12:]
    if rest:
        parts += ["", "--- log ---"] + rest
    if hud:
        parts += ["", "--- preview ---"] + hud[-6:]
    return "\n".join(parts)


def render_command(plan: dict[str, Any], s: Settings) -> list[str]:
    """One-shot `tela render` (reloads the model every job)."""
    r, pr = plan["req"], plan["profile"]
    cmd = [tela_exe(s), "render", *_profile_flags(pr)]
    for q in r.get("quant", []):
        cmd += ["--quant", q]
    for k in ("size", "frames", "audio", "crf", "sampler", "cfg", "steps", "window_frames", "window_overlap",
              "window_blend", "prefix_noise_aug", "seed"):
        if k in r:
            val = f"{r[k]:g}" if isinstance(r[k], float) else str(r[k])
            cmd += ["--" + k.replace("_", "-"), val]
    for o in r.get("options", []):
        k, _, val = o.partition("=")
        cmd += ["--" + k, val]
    for rm in r.get("refmods", []):
        cmd += ["--refmod", rm]
    for ref in r.get("refs", []):
        cmd += ["--ref", ref]
    if r.get("pix_fmt"):
        cmd += ["--pix-fmt", r["pix_fmt"]]
    if r.get("upscaler"):
        cmd += ["--upscaler", r["upscaler"]]
    if r.get("latent_upscaler"):
        cmd += ["--latent-upscaler", r["latent_upscaler"]]
    for k in ("canvas", "mask"):
        if r.get(k):
            cmd += ["--" + k, r[k]]
    if r.get("controlnet"):
        cmd += ["--controlnet", r["controlnet"], "--control", r["control"]]
    for d in r.get("dials", []):
        cmd += ["--dial", d]
    for k in ("first_frame", "last_frame"):
        if r.get(k):
            cmd += ["--" + k.replace("_", "-"), r[k]]
    if r.get("prompt_neg"):
        cmd += ["--prompt-neg", r["prompt_neg"]]
    for k in ("dub", "extend", "guidance", "slg", "snapback"):
        if r.get(k):
            cmd += ["--" + k, r[k]]
    lat = latent_path(r["out"]) if r.get("latent_out") else ""
    cmd += [] if lat or pr.get("magi") else video_flags(s, r)      # MAGI-2 has its settings in its own tab
    cg = "off" if pr.get("magi") else str(s.get("cuda_graph") or "off")
    if cg in ("on", "auto"):
        cmd += ["--cuda-graph", cg]
    md = str(s.get("metadata") or "embed")
    if md not in ("sidecar", "none") and not lat and embed_too_long(cmd, r["prompt"], r["out"]):
        md = "sidecar"
    if md in ("sidecar", "none"):
        cmd += ["--metadata", md]
    if lat:
        cmd += ["--decode", "off"]
    return cmd + ["--prompt", "@" + prompt_file(r["prompt"], s), "-o", lat or r["out"]]


def latent_path(out: str) -> str:
    return str(Path(out).with_suffix(".safetensors"))


def decode_command(segs: list[str], out: str, s: Settings) -> list[str]:
    """tela 0.6.0 `tela decode a.safetensors b.safetensors[:overlap=N] -o out.mp4|out.safetensors`."""
    cmd = [tela_exe(s), "decode", *segs, "--models", ascii_path(str(models_dir(s)), s), *memory_flags(s)]
    if str(s.get("vram_budget") or "auto") != "auto":
        cmd += ["--vram-budget", str(s["vram_budget"])]
    if out.lower().endswith(".mp4"):
        vd = str(s.get("vae_dec") or "int8")
        if vd != "int8":
            cmd += ["--quant", f"vae-video-dec={vd}"]
        cmd += ["--crf", str(int(s.get("crf") or 12)), *video_flags(s)]
    return cmd + ["-o", out]


API_KEYS = ("t8_api_base", "t8_api_model", "t8_api_key", "t8_api_extra")


def api_profiles(s: "Settings") -> list[dict]:
    """Named LLM API sets (local llama_on_demand, GPT, Gemini, Claude…). Migrates the single old set once."""
    profs = [p for p in (s.get("api_profiles") or []) if isinstance(p, dict) and p.get("name")]
    if not profs:
        profs = [{"name": "預設", **{k: s.get(k, "") or "" for k in API_KEYS}}]
        s["api_profiles"] = profs
        s["api_active"] = "預設"
    return profs


def api_active(s: "Settings") -> str:
    names = [p["name"] for p in api_profiles(s)]
    return s.get("api_active") if s.get("api_active") in names else names[0]


def api_use(s: "Settings", name: str) -> None:
    """Switch the active API set: its values go into t8_api_* (read by every 優化提示詞 / T8 call)."""
    p = next((p for p in api_profiles(s) if p["name"] == name), None)
    if p is None:
        return
    s["api_active"] = name
    for k in API_KEYS:
        s[k] = p.get(k, "") or ""


def api_store(s: "Settings", name: str, values: dict) -> None:
    """Save values into the named set (created when new) and make it active."""
    profs = api_profiles(s)
    p = next((p for p in profs if p["name"] == name), None)
    if p is None:
        p = {"name": name}
        profs.append(p)
    p.update({k: str(values.get(k, "") or "").strip() for k in API_KEYS})
    s["api_profiles"] = profs
    api_use(s, name)


def tela_at_least(exe: str, ver: tuple) -> bool:
    v = _tela_version(exe)
    try:
        return tuple(int(x) for x in v.split(".")) >= ver
    except ValueError:
        return False


def video_flags(s: "Settings", r: dict | None = None) -> list[str]:
    """tela 0.5.24 H.264 encoder: --video-codec libx264 | h264_nvenc | auto, --video-preset … (.mp4 output only)."""
    if r is not None and not str(r.get("out") or "").lower().endswith(".mp4"):
        return []
    f = []
    vc = str(s.get("video_codec") or "libx264")
    if vc in ("h264_nvenc", "auto"):
        f += ["--video-codec", vc]
    vp = str(s.get("video_preset") or "").strip()
    if vp:
        f += ["--video-preset", vp]
    return f


def prompt_file(text: str, s: "Settings | None" = None) -> str:
    """Prompt → UTF-8 text file (named by content) for `--prompt @file`: no Chinese, quotes or newlines ever go
    through the Windows command line / ANSI code page."""
    import hashlib as _h
    d = DATA / "prompts"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"p_{_h.sha1(text.encode('utf-8')).hexdigest()[:16]}.txt"
    if not f.is_file():
        f.write_text(text, encoding="utf-8")
    return ascii_path(str(f), s) if (s is not None and os.name == "nt") else str(f)


def build_command(mode, v, s, out_path, seed) -> list[str]:
    return render_command(build_plan(mode, v, s, out_path, seed), s)


# ---------------------------------------------------------------- tela serve (models stay loaded between jobs)

_SERVE_HELP: dict[str, str] = {}


def serve_supports(exe: str, flag: str) -> bool:
    """Does this tela.exe's `serve --help` mention flag? (cached per exe + mtime)"""
    try:
        key = f"{exe}|{Path(exe).stat().st_mtime}"
    except OSError:
        key = exe
    if key not in _SERVE_HELP:
        try:
            _SERVE_HELP[key] = run_tela([exe, "serve", "--help"], timeout=30)
        except Exception:  # noqa: BLE001
            _SERVE_HELP[key] = ""
    return flag in _SERVE_HELP[key]


LEGACY_FLAG = "--allow-legacy-render"


def _free_port(pref: int) -> int:
    import socket
    for port in (pref, 0):
        with socket.socket() as so:
            try:
                so.bind(("127.0.0.1", port))
                return so.getsockname()[1]
            except OSError:
                continue
    return pref


def _read_lines(stream, emit: Callable[[str], None]) -> None:
    buf = b""
    while True:
        ch = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
        if not ch:
            break
        buf += ch
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for raw in parts:
            line = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw.decode("utf-8", "replace")).strip()
            if line:
                emit(line)


# ---------------------------------------------------------------- live preview (separate window process)

PREVIEW_FILE = DATA / "preview" / "current.json"
PREVIEW_LAST: dict = {}
_PREVIEW_PROC: list = [None]
_QUEUE: list = [None]


def tela_pid() -> int:
    """PID of the tela.exe running the current job (one-shot render or tela serve), 0 if none."""
    q = _QUEUE[0]
    if q is None or not q.current:
        return 0
    for p in (q.proc, getattr(q.serve, "proc", None)):
        if p is not None and p.poll() is None:
            return p.pid
    return 0


def write_preview(d: dict) -> None:
    """Latest preview frame for preview_window.pyw (atomic replace; the window polls it)."""
    PREVIEW_LAST.clear()
    PREVIEW_LAST.update(d)
    try:
        PREVIEW_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PREVIEW_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(d, t=time.time(), pid=tela_pid() if d.get("state") == "running" else 0),
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(PREVIEW_FILE)
    except OSError:
        pass


def open_preview_window() -> None:
    """Start the preview window as its own process (a crash or a slow redraw there never touches the panel)."""
    p = _PREVIEW_PROC[0]
    if p is not None and p.poll() is None:
        return
    script = ROOT / "preview_window.pyw"
    if not script.is_file():
        return
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    try:
        _PREVIEW_PROC[0] = subprocess.Popen([exe, str(script), str(PREVIEW_FILE), str(os.getpid())], cwd=str(ROOT), creationflags=NOWIN)
    except OSError:
        pass


class LiveClip:
    """tela 0.6.4 --preview-out: after every step a small mp4 of the whole film so far (up to 48 frames, 512 px).
    Its frames go as one sheet to the preview window, which plays them instead of the picture made of characters."""
    COLS, ROWS = 8, 6

    def __init__(self, job: dict, s: "Settings") -> None:
        folder = Path(os.environ.get("TEMP") or "/tmp") / "h3panel_out"
        folder.mkdir(parents=True, exist_ok=True)
        self.job, self.s, self.path, self.n = job, s, folder / f"live_{job['id']}.mp4", 0
        self.seen, self.end = 0.0, threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def possible(mode: str, cmd: list[str], s: "Settings") -> bool:
        import importlib.util
        return (tela_known_at_least(s, (0, 6, 4)) and not MODES.get(mode, {}).get("image") and "--preview-out" not in cmd
                and bool(_ff_tool("ffmpeg", s)) and importlib.util.find_spec("PIL") is not None)

    def _run(self) -> None:
        while not self.end.wait(0.5):
            self._look()

    def _look(self) -> None:
        try:
            m = self.path.stat().st_mtime
            if m == self.seen:
                return
            info, n = probe_video(str(self.path), self.s), count_frames(str(self.path), self.s)
            sheet = PREVIEW_FILE.parent / f"live_{self.n % 2}.jpg"      # two names: the window may still be reading the last one
            sheet.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run([_ff_tool("ffmpeg", self.s), "-y", "-v", "error", "-i", str(self.path), "-vf", f"tile={self.COLS}x{self.ROWS}",
                                "-frames:v", "1", "-q:v", "3", str(sheet)], capture_output=True, creationflags=NOWIN)
            if r.returncode == 0 and n:
                self.seen, self.n = m, self.n + 1
                self.job["_live"] = {"sheet": str(sheet), "v": self.n, "cols": self.COLS, "rows": self.ROWS, "n": min(n, self.COLS * self.ROWS),
                                     "fps": round(n / info["duration"], 2) if info.get("duration") else 6}
                if PREVIEW_LAST.get("id") == self.job["id"]:
                    write_preview({**PREVIEW_LAST, **live_info(self.job)})
        except Exception:  # noqa: BLE001 - not there yet or being replaced; a preview never fails the job
            pass

    def close(self) -> None:
        self.end.set()
        self.thread.join(5)
        self._look()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def live_info(job: dict) -> dict:
    """For the preview window: this job sends a moving picture of this shape, so its place is kept free from the start."""
    if not job.get("_clip"):
        return {}
    rq = job["plan"]["req"]
    m = re.fullmatch(r"(\d+)x(\d+)", str((rq.get("info") or {}).get("size") or rq.get("size") or ""))
    return {"live": True, "aspect": [int(m[1]), int(m[2])] if m else [], **({"clip": job["_live"]} if job.get("_live") else {})}


def _read_hud(stream, emit: Callable[[str], None], job: dict) -> None:
    """tela --preview output: picture rows → preview file; other lines → log; \r progress → log every 2 s."""
    import codecs
    from .hud import HudScreen
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    last = [0.0]
    title = f"{job['mode']} · {Path(job.get('out', '')).name}"

    def status(line: str) -> None:
        if time.time() - last[0] >= 2:
            last[0] = time.time()
            emit(line)

    seen: set[str] = set()
    last_rows: list[str] = []

    def frame(rows: list[str]) -> None:
        last_rows[:] = rows
        live = live_info(job)
        write_preview({"id": job["id"], "title": title, "rows": rows, "state": "running", **live})
        for r in rows:                                   # errors printed inside the HUD must still reach the log
            t = plain(r).strip()
            if t and t not in seen and re.search(r"error|failed|tela:|requires|not found|cannot|invalid", t, re.I):
                seen.add(t)
                emit(t)

    from .hud import plain
    scr = HudScreen(emit, frame, status, interval=0.25)
    while True:
        chunk = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
        if not chunk:
            break
        scr.feed(dec.decode(chunk))
    scr.feed(dec.decode(b"", final=True))
    scr.close()
    job["_hud_text"] = [t for t in (plain(r).replace("▀", "").strip() for r in last_rows) if t]


def _api_error(res, code=None) -> str:
    if isinstance(res, dict):
        e = res.get("error", res)
        if isinstance(e, dict):
            return str(e.get("message") or e)
        return str(e)
    if isinstance(res, (bytes, bytearray)):
        return f"HTTP {code}: {res[:300].decode('utf-8', 'replace')}"
    return str(res)


def acp_unencodable(text: str) -> list[str]:
    """Characters the Windows ANSI code page (Big5 = cp950 on zh-TW) cannot represent."""
    if os.name != "nt":
        return []
    try:
        import ctypes
        enc = f"cp{ctypes.windll.kernel32.GetACP()}"
        "".encode(enc)
    except Exception:  # noqa: BLE001
        return []
    bad = []
    for ch in dict.fromkeys(text):
        try:
            ch.encode(enc)
        except UnicodeEncodeError:
            bad.append(ch)
    return bad


class TelaServe:
    def __init__(self, s: Settings, log: Callable[[str], None]) -> None:
        self.s, self.log = s, log
        self.proc: subprocess.Popen | None = None
        self.profile: dict | None = None
        self.native_idle = False
        self.port = 0
        self.lock = threading.RLock()
        self.last_used = time.time()
        from collections import deque
        self.tail: deque = deque(maxlen=80)
        self.exit_code: int | None = None
        self.force_legacy = False
        self.no_v1 = False                 # this tela has no /v1/videos
        self.version = ""                  # read from serve's own startup banner          # set when /render answered "legacy POST /render is disabled"

    def _log(self, line: str) -> None:
        self.tail.append(line)
        m = re.search(r"\btela\b.*?\bv(\d+\.\d+\.\d+)", line)      # ". : = +### sfumato - tela v0.5.18 ready in 17.5 s"
        if m:
            self.version = m.group(1)
        self.log(line)

    def tail_text(self, n: int = 20) -> str:
        return "\n".join(list(self.tail)[-n:])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def health(self) -> dict:
        import urllib.request
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=2) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def ensure(self, profile: dict, cancelled: Callable[[], bool]) -> None:
        """Start (or restart) serve when the loaded profile differs; block until /health says ready."""
        with self.lock:
            if self.alive() and self.profile == profile:
                return
            self.stop()
            self.port = _free_port(int(self.s.get("tela_port") or 8765))
            exe = tela_exe(self.s)
            cmd = [exe, "serve", *_profile_flags(profile), *video_flags(self.s), "--preview", "off",
                   "--listen", f"127.0.0.1:{self.port}"]
            # tela 0.5.26: native idle unload frees VRAM and reloads on the next request (no restart)
            self.native_idle = False
            try:
                mins = float(self.s.get("serve_idle_min") or 0)
            except (TypeError, ValueError):
                mins = 0
            if mins > 0 and tela_at_least(exe, (0, 5, 26)):
                cmd += ["--idle-unload-seconds", str(int(mins * 60))]
                self.native_idle = True
            # tela 0.5.18+ disables the POST /render endpoint unless asked; older versions do not know the flag
            if self.force_legacy or serve_supports(exe, LEGACY_FLAG):
                cmd.append(LEGACY_FLAG)
            self.log("$ " + command_preview(cmd))
            exe = Path(cmd[0])
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         creationflags=TELA_FLAGS, cwd=str(exe.parent) if exe.is_file() else None,
                                         env=tela_env())
            self.profile = profile
            self.tail.clear()
            self.exit_code = None
            threading.Thread(target=_read_lines, args=(self.proc.stdout, self._log), daemon=True).start()
        t0 = time.time()
        while time.time() - t0 < 900:
            if cancelled():
                self.stop()
                raise JobError("cancelled")
            if not self.alive():
                self.exit_code = self.proc.poll() if self.proc else None
                self.profile = None
                time.sleep(0.5)                       # let the reader catch the last lines
                raise JobError(f"err_serve_exit\n(exit {self.exit_code})\n{self.tail_text()}")
            if self.health().get("ready"):
                return
            time.sleep(1)
        self.stop()
        raise JobError("err_serve_timeout")

    def _http(self, method: str, path: str, body: dict | None = None, timeout: float = 30):
        """→ (status, parsed json or raw bytes, headers)"""
        import urllib.error
        import urllib.request
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        rq = urllib.request.Request(self.url + path, data=data, method=method,
                                    headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with urllib.request.urlopen(rq, timeout=timeout) as r:
                raw, code, hdr = r.read(), r.status, dict(r.headers)
        except urllib.error.HTTPError as e:
            raw, code, hdr = e.read(), e.code, dict(e.headers or {})
        if "json" in (hdr.get("Content-Type") or hdr.get("content-type") or "") or raw[:1] in (b"{", b"["):
            try:
                return code, json.loads(raw.decode("utf-8", "replace")), hdr
            except ValueError:
                pass
        return code, raw, hdr

    def render_v1(self, req: dict, cancelled: Callable[[], bool], progress: Callable[[int], None],
                  critical: tuple = ()) -> dict | None:
        """tela ≥ 0.5.18: POST /v1/videos (async) → poll GET /v1/videos/{id} → download /content if needed.
        Returns None when this tela has no /v1/videos (caller falls back to legacy /render)."""
        import re
        body = {k: v for k, v in req.items() if k != "out"}     # the server never writes to our paths over HTTP
        self.v1_dropped = []
        for _ in range(12):
            try:
                code, res, _ = self._http("POST", "/v1/videos", body)
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            m = re.search(r"'([\w-]+)' is not allowed", _api_error(res, code)) if code >= 400 else None
            if not m or m.group(1) not in body:
                break
            if m.group(1) in critical:                            # e.g. remake/knots: dropping would change the video
                return {"ok": False, "needs_cli": True, "error": f"/v1/videos refuses '{m.group(1)}'"}
            body.pop(m.group(1))                                  # field this tela refuses over HTTP: drop and retry
            self.v1_dropped.append(m.group(1))
            self._log(f"— /v1/videos refuses '{m.group(1)}', retrying without it —")
        if code in (404, 405) or (isinstance(res, dict) and (res.get("error") or {}).get("code") == "not_found"
                                  and "videos" in json.dumps(res)):
            return None
        if not isinstance(res, dict) or not res.get("id"):
            return {"ok": False, "error": _api_error(res, code)}
        vid, t0, last_p, last_beat, proc = res["id"], time.time(), -1, time.time(), self.proc
        while True:
            if cancelled():
                try:
                    self._http("DELETE", f"/v1/videos/{vid}", timeout=5)
                except Exception:  # noqa: BLE001
                    pass
                return {"ok": False, "error": "cancelled"}
            if proc is not None and proc.poll() is not None:
                self.exit_code = proc.returncode
                time.sleep(0.5)
                return {"ok": False, "error": f"tela serve exited during render (exit {proc.returncode})"}
            try:
                code, st, _ = self._http("GET", f"/v1/videos/{vid}", timeout=10)
            except Exception:  # noqa: BLE001
                time.sleep(1)
                continue
            st = st if isinstance(st, dict) else {}
            status = str(st.get("status") or "").lower()
            p = st.get("progress")
            if isinstance(p, (int, float)) and int(p) != last_p:
                last_p = int(p)
                progress(last_p)
            elif time.time() - last_beat >= 15:
                last_beat = time.time()
                self._log(f"… {status or 'rendering'} {int(time.time() - t0)} s")
            if status in ("completed", "succeeded", "done", "finished"):
                break
            if status in ("failed", "error", "cancelled", "canceled"):
                return {"ok": False, "error": _api_error(st.get("error") or st, code), "job": st}
            time.sleep(1)
        out = Path(req["out"])
        if True:                                                 # always download the result to our path
            code, body, _ = self._http("GET", f"/v1/videos/{vid}/content", timeout=600)
            if code == 200 and isinstance(body, (bytes, bytearray)) and body:
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(body)
        try:
            self._http("DELETE", f"/v1/videos/{vid}", timeout=10)    # drop the server-side copy
        except Exception:  # noqa: BLE001
            pass
        self.last_used = time.time()
        return {"ok": out.is_file(), **{k: v for k, v in st.items() if k not in ("object",)},
                **({"dropped_fields": self.v1_dropped} if self.v1_dropped else {}),
                **({} if out.is_file() else {"error": "finished but no output file"})}

    def render(self, req: dict, cancelled: Callable[[], bool] = lambda: False) -> dict:
        """POST /render. Watches the serve process meanwhile: if tela exits mid-render, report its exit code
        and last output instead of waiting forever; prints a heartbeat so a silent render is visibly alive."""
        import urllib.error
        import urllib.request
        data = json.dumps(req, ensure_ascii=False).encode("utf-8")
        rq = urllib.request.Request(self.url + "/render", data=data, method="POST",
                                    headers={"Content-Type": "application/json"})
        box: dict[str, Any] = {}

        def post():
            try:
                with urllib.request.urlopen(rq, timeout=None) as r:
                    raw = r.read().decode("utf-8", "replace")
                box["res"] = json.loads(raw) if raw.strip() else {"ok": False, "error": "empty response"}
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace")
                try:
                    box["res"] = json.loads(raw)
                except Exception:  # noqa: BLE001
                    box["res"] = {"ok": False, "error": f"HTTP {e.code} {raw[:500]}"}
            except Exception as e:  # noqa: BLE001
                box["res"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

        th = threading.Thread(target=post, daemon=True)
        th.start()
        t0, last_beat, proc = time.time(), time.time(), self.proc
        while th.is_alive():
            th.join(1.0)
            if cancelled():
                break
            if proc is not None and proc.poll() is not None:
                self.exit_code = proc.returncode
                th.join(2.0)
                time.sleep(0.5)
                box["res"] = {"ok": False, "error": f"tela serve exited during render (exit {proc.returncode})"}
                break
            if time.time() - last_beat >= 15:
                last_beat = time.time()
                self._log(f"… rendering {int(time.time() - t0)} s (tela serve alive)")
        self.last_used = time.time()
        res = box.get("res") or {"ok": False, "error": "cancelled" if cancelled() else "no response"}
        if not res.get("ok"):
            res["tail"] = self.tail_text()
        return res

    def free_vram(self) -> dict:
        import urllib.request
        if not self.alive():
            return {"ok": False, "error": "not running"}
        try:
            rq = urllib.request.Request(self.url + "/free", data=b"{}", method="POST",
                                        headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(rq, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def stop(self) -> None:
        with self.lock:
            p, self.proc, self.profile = self.proc, None, None
            if p and p.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NOWIN)
                else:
                    p.terminate()
                    try:
                        p.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        p.kill()


# ---------------------------------------------------------------- queue

class Queue:
    """Serial job runner. engine=serve keeps tela loaded between jobs; engine=render runs one process per job.
    Callbacks run on worker threads; the UI must marshal them to its own thread."""

    def __init__(self, settings: Settings, on_event: Callable[[str, dict], None]) -> None:
        self.s = settings
        self.on_event = on_event
        self.jobs: list[dict] = []
        self.current: dict | None = None
        self.proc: subprocess.Popen | None = None
        self.cond = threading.Condition()
        self.history: list[dict] = load_json(HISTORY_FILE, [])
        self.serve = TelaServe(settings, self._serve_log)
        _QUEUE[0] = self
        import atexit
        atexit.register(self.serve.stop)          # never leave tela serve holding VRAM, even after a crash
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._idle_watch, daemon=True).start()

    def engine(self) -> str:
        return "render" if self.s.get("engine") == "render" else "serve"

    # ---- submit / cancel
    def submit(self, mode: str, values: dict[str, Any]) -> list[str]:
        count = int(values.get("count") or 1) if MODES[mode].get("image") else 1
        base_seed = int(values.get("seed") if values.get("seed") not in ("", None) else -1)
        ids = []
        for i in range(count):
            # tela treats seed 0 as "random", so 0 is random here too and a drawn seed is never 0
            seed = (int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF or 1) if base_seed <= 0 else base_seed + i
            ext = ".png" if MODES[mode].get("image") else (".wav" if mode == "dub" and values.get("dub_wav") else ".mp4")
            preview = is_preview(values)
            day = TEMP / "sheets" if preview else output_dir(self.s) / time.strftime("%Y%m%d")
            day.mkdir(parents=True, exist_ok=True)
            out = self._free_name(day / f"{'temp' if preview else mode}_{time.strftime('%H%M%S')}_{seed}{ext}")
            if values.get("save_as"):                         # drama: named after the line, in the folder of the project
                Path(values["save_as"]).parent.mkdir(parents=True, exist_ok=True)
                out = self._free_name(Path(values["save_as"]))
            render_to = out
            if os.name == "nt" and not str(out).isascii():       # tela cannot write non-ASCII paths
                tmp = Path(os.environ.get("TEMP", str(ROOT))) / "h3panel_out"
                tmp.mkdir(parents=True, exist_ok=True)
                render_to = tmp / out.name
            plan = build_plan(mode, values, self.s, render_to, seed)     # raises JobError before queueing
            job = {"id": uuid.uuid4().hex[:8], "mode": mode, "values": dict(values), "seed": seed, "plan": plan,
                   "cmd": render_command(plan, self.s), "out": str(out), "render_to": str(render_to),
                   "status": "queued", "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            with self.cond:
                self.jobs.append(job)
                self.cond.notify()
            ids.append(job["id"])
            self.on_event("queued", job)
        return ids

    def submit_upscale(self, src: str, spec: str, extra: list[str] | None = None, save_as: str = "", note: dict | None = None) -> str:
        """Standalone upscale: tela render -i <video|image> --upscaler <spec> -o <out>  (FPS + audio kept).
        `note`: more job values, for the tab that goes on with the result."""
        p = Path(src)
        if not p.is_file():
            raise JobError("err_upscale_src")
        image = p.suffix.lower() in EXT["image"]
        day = output_dir(self.s) / time.strftime("%Y%m%d")
        day.mkdir(parents=True, exist_ok=True)
        tag = re.sub(r"[^\w.-]+", "_", spec.split(":")[0])
        out = self._free_name(day / f"{p.stem}_{tag}_{time.strftime('%H%M%S')}{'.png' if image else '.mp4'}")
        if save_as:
            Path(save_as).parent.mkdir(parents=True, exist_ok=True)
            out = self._free_name(Path(save_as))
        render_to = out
        if os.name == "nt" and not str(out).isascii():
            tmp = Path(os.environ.get("TEMP", str(ROOT))) / "h3panel_out"
            tmp.mkdir(parents=True, exist_ok=True)
            render_to = tmp / out.name
        full, flags = resolve_upscaler(spec, self.s)
        cmd = [tela_exe(self.s), "render", *flags, "-i", ascii_path(str(p), self.s), "--upscaler", full, *(extra or []),
               "-o", str(render_to)]
        plan = {"profile": {"checkpoint": "", "loras": []}, "req": {"upscaler": spec, "input": str(p),
                                                                   "frames": 1 if image else 0}}
        job = {"id": uuid.uuid4().hex[:8], "mode": "upscale", "seed": 0, "plan": plan, "cmd": cmd,
               "values": {"prompt": f"{spec}  ←  {p.name}", "input": str(p), "upscaler": spec, **(note or {})},
               "out": str(out), "render_to": str(render_to), "status": "queued",
               "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        with self.cond:
            self.jobs.append(job)
            self.cond.notify()
        self.on_event("queued", job)
        return job["id"]

    def _free_name(self, out: Path) -> Path:
        """tela never overwrites: an existing -o becomes name_00001.mp4 and the panel would miss it. Keep names unique
        (also against queued jobs), including the .safetensors twin."""
        with self.cond:
            taken = {j["out"] for j in [*self.jobs, *([self.current] if self.current else [])]}
        p, n = out, 1
        while str(p) in taken or p.exists() or (p.suffix == ".mp4" and p.with_suffix(".safetensors").exists()):
            n += 1
            p = out.with_name(f"{out.stem}_{n}{out.suffix}")
        return p

    def submit_decode(self, files: list[str], overlap: str = "auto", latent: bool = False) -> str:
        """Stitch 1..64 latent segments (shared frames removed) and decode them once, or join to a new latent."""
        need_tela(self.s, (0, 6, 0))
        infos = [latent_info(f) for f in files]
        if not files or len(files) > 64 or not all(infos):
            raise JobError("err_dec_files")
        if len({(i["w"], i["h"]) for i in infos}) > 1:
            raise JobError("err_dec_size")
        if len({i["audio"] for i in infos}) > 1:
            raise JobError("err_dec_audio")
        ov = str(overlap or "auto").strip().lower()
        if ov != "auto" and (not ov.isdigit() or int(ov) < 5 or (int(ov) - 5) % 17):
            raise JobError("err_dec_overlap")
        day = output_dir(self.s) / time.strftime("%Y%m%d")
        day.mkdir(parents=True, exist_ok=True)
        out = self._free_name(day / f"join{len(files)}_{time.strftime('%H%M%S')}{'.safetensors' if latent else '.mp4'}")
        render_to = out
        if os.name == "nt" and not str(out).isascii():
            tmp = Path(os.environ.get("TEMP", str(ROOT))) / "h3panel_out"
            tmp.mkdir(parents=True, exist_ok=True)
            render_to = tmp / out.name
        segs = [ascii_path(str(f), self.s) for f in files]
        if ov != "auto":
            segs = [segs[0]] + [x + f":overlap={ov}" for x in segs[1:]]
        cmd = decode_command(segs, str(render_to), self.s)
        job = {"id": uuid.uuid4().hex[:8], "mode": "decode", "seed": 0, "cmd": cmd,
               "plan": {"profile": {"checkpoint": "", "loras": []}, "req": {"frames": 0}},
               "values": {"prompt": "  +  ".join(Path(f).name for f in files), "files": list(files), "overlap": ov,
                          "latent": latent},
               "out": str(out), "render_to": str(render_to), "status": "queued",
               "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        with self.cond:
            self.jobs.append(job)
            self.cond.notify()
        self.on_event("queued", job)
        return job["id"]

    def move(self, ids, step: int) -> bool:
        """Move waiting jobs one place up (-1) or down (+1), keeping a multi-selection together. The running job stays."""
        ids, moved = set(ids), False
        with self.cond:
            q = self.jobs
            for i in (range(1, len(q)) if step < 0 else range(len(q) - 2, -1, -1)):
                k = i + (-1 if step < 0 else 1)
                if q[i]["id"] in ids and q[k]["id"] not in ids:
                    q[i], q[k] = q[k], q[i]
                    moved = True
        return moved

    def cancel(self, jid: str) -> None:
        with self.cond:
            for j in self.jobs:
                if j["id"] == jid:
                    self.jobs.remove(j)
                    j["status"] = "cancelled"
                    self.on_event("removed", j)
                    return
            if self.current and self.current["id"] == jid:
                self._abort_current()

    def free_vram(self) -> str:
        """→ locale key of the result."""
        if self.current:
            return "vram_busy"
        if not self.serve.alive():
            return "vram_nothing"
        if tela_at_least(tela_exe(self.s), (0, 5, 26)):
            code, _, _ = self.serve._http("POST", "/free", {}, timeout=60)
            if 200 <= code < 300:
                return "vram_freed"
        self.serve.stop()
        return "vram_stopped"

    def stop_current(self) -> bool:
        """Kill the tela.exe of the running job right now (the queued jobs keep waiting)."""
        with self.cond:
            if not self.current:
                return False
            self._abort_current()
            return True

    def cancel_all(self) -> None:
        with self.cond:
            for j in self.jobs:
                j["status"] = "cancelled"
                self.on_event("removed", j)
            self.jobs.clear()
            if self.current:
                self._abort_current()

    def _abort_current(self) -> None:
        self.current["cancel"] = True
        p = self.proc
        if p and p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NOWIN)
            else:
                p.kill()
        if self.engine() == "serve":
            self.serve.stop()             # tela serve has no per-job cancel; stopping it aborts the render

    def release(self) -> None:
        """Unload tela serve (frees VRAM). Refused while a job runs."""
        if not self.current:
            self.serve.stop()
            self.on_event("serve", {"state": "stopped"})

    def shutdown(self) -> None:
        self.cancel_all()
        self.serve.stop()

    # ---- serve helpers
    def _serve_log(self, line: str) -> None:
        cur = self.current
        self.on_event("log", {"id": cur["id"] if cur else "", "line": line})

    def _idle_watch(self) -> None:
        """Stop tela serve after N idle minutes so the GPU is free for other programs (0 = keep loaded)."""
        while True:
            time.sleep(20)
            try:
                mins = float(self.s.get("serve_idle_min") or 0)
            except (TypeError, ValueError):
                mins = 0
            if mins > 0 and self.serve.alive() and not self.current and not self.jobs and not self.serve.native_idle \
                    and time.time() - self.serve.last_used > mins * 60:
                self.serve.stop()
                self.on_event("serve", {"state": "stopped_idle"})

    # ---- worker
    def _run_serve(self, job: dict) -> None:
        if self.serve.alive() and self.serve.profile != job["plan"]["profile"]:
            self.on_event("log", {"id": job["id"], "line": "— profile changed, restarting tela serve —"})
        job["stage"] = "loading"
        self.on_event("stage", job)
        self.serve.ensure(job["plan"]["profile"], lambda: bool(job.get("cancel")))
        job["stage"] = "rendering"
        self.on_event("stage", job)
        cancelled = lambda: bool(job.get("cancel"))  # noqa: E731

        def progress(p: int) -> None:
            job["progress"] = p
            self.on_event("stage", job)

        res = None
        r = job["plan"]["req"]
        local_files = bool(r.get("refs") or r.get("first_frame") or r.get("last_frame"))
        # /v1/videos refuses local file paths ("not allowed over HTTP for 'refs'"): jobs with pictures,
        # guide videos or first/last frames keep using POST /render, which reads them from disk.
        if not MODES[job["mode"]].get("image") and not self.serve.no_v1 and not local_files:
            crit = ("preset", "knots", "options", "pins", "refs") if job["mode"] == "remake" else ()
            res = self.serve.render_v1(job["plan"]["req"], cancelled, progress, crit)
            if res and res.get("needs_cli"):
                self.on_event("log", {"id": job["id"], "line": f"— {res['error']}: running this job with tela render —"})
                self.serve.stop()
                self._run_cli(job)
                job["engine"] = "render(cli)"
                return
            if res is None:
                self.serve.no_v1 = True
                self.on_event("log", {"id": job["id"], "line": "— no /v1/videos in this tela, using /render —"})
        if res is None:
            res = self.serve.render(job["plan"]["req"], cancelled)
        if res and not res.get("ok") and "not allowed over HTTP" in json.dumps(res) and not job.get("cancel"):
            self.on_event("log", {"id": job["id"], "line": "— /v1/videos refused a local path, using /render —"})
            res = self.serve.render(job["plan"]["req"], cancelled)
        if not res.get("ok") and "allow-legacy-render" in json.dumps(res) and not self.serve.force_legacy:
            # this tela needs --allow-legacy-render but its --help did not say so: restart serve with it, retry once
            self.on_event("log", {"id": job["id"], "line": "— tela needs --allow-legacy-render, restarting serve —"})
            self.serve.force_legacy = True
            self.serve.stop()
            job["stage"] = "loading"
            self.on_event("stage", job)
            self.serve.ensure(job["plan"]["profile"], lambda: bool(job.get("cancel")))
            job["stage"] = "rendering"
            self.on_event("stage", job)
            res = self.serve.render(job["plan"]["req"], lambda: bool(job.get("cancel")))
        job["result"] = {k: v for k, v in res.items() if k != "tail"}
        if not res.get("ok") and not job.get("cancel") and CODEPAGE_ERR in json.dumps(res, ensure_ascii=False):
            # tela turned some text into the Windows ANSI code page (Big5) and failed. Name the characters, then
            # retry once the way Tela H3 Studio does: one-shot `tela render` with the prompt in a UTF-8 file.
            r = job["plan"]["req"]
            bad = acp_unencodable(r.get("prompt", "") + r.get("prompt_neg", ""))
            note = ("prompt characters not in the system code page: " + " ".join(bad[:40])) if bad else \
                   "no prompt character is outside the system code page; a path or option may be the cause"
            self.on_event("log", {"id": job["id"], "line": "— " + note + " —"})
            self.on_event("log", {"id": job["id"], "line": "— retrying with tela render --prompt @file —"})
            job["codepage_note"] = note
            self.serve.stop()                       # free the GPU for the one-shot render
            job.pop("error", None)
            self._run_cli(job)
            job["engine"] = "render(@file)"
            if job.get("error"):
                job["error"] = note + "\n\n" + job["error"]
            return
        if not res.get("ok") and not job.get("cancel"):
            msg = str(res.get("error") or "") or json.dumps({k: v for k, v in res.items() if k != "tail"}, ensure_ascii=False)
            job["error"] = msg + ("\n\n--- tela ---\n" + res["tail"] if res.get("tail") else "")

    def _run_cli(self, job: dict) -> None:
        tail: list[str] = []

        def emit(line: str) -> None:
            tail.append(line)
            del tail[:-40]
            self.on_event("log", {"id": job["id"], "line": line})

        job["stage"] = "rendering"
        self.on_event("stage", job)
        cmd = list(job["cmd"])
        if job["plan"].get("prep"):
            g = self._prep_guide(job, emit)
            if not g:
                if not job.get("cancel"):
                    job["error"] = "ffmpeg: guide video preprocessing failed\n" + "\n".join(tail[-6:])
                return
            pp = job["plan"]["prep"]
            if pp.get("frame0"):
                f0 = self._grab_frame0(pp, emit)
                if not f0:
                    job["error"] = "ffmpeg: could not extract the first frame\n" + "\n".join(tail[-6:])
                    return
                cmd = [f0 if c == pp["frame0"] else c for c in cmd]
            cmd = [c.replace(pp["dst"], g) for c in cmd]
            # tela needs a 17k+5 frame count: the guide was tail-padded to it in _prep_guide, render that,
            # and the output is trimmed back to the real length afterwards (no frames lost, audio stays in sync)
            if pp.get("grid") and "--frames" in cmd:
                cmd[cmd.index("--frames") + 1] = str(pp["grid"])
            job["stage"] = "rendering"
            self.on_event("stage", job)
        pdir = DATA / "prompts"
        pdir.mkdir(parents=True, exist_ok=True)
        for flag in ("--prompt",):                  # @file is documented for --prompt only
            if flag in cmd and not cmd[cmd.index(flag) + 1].startswith("@"):
                i = cmd.index(flag) + 1
                f = pdir / f"{job['id']}{flag.replace('--', '_')}.txt"
                f.write_text(cmd[i], encoding="utf-8")
                cmd[i] = "@" + ascii_path(str(f), self.s)
        if "--metadata" in cmd and str(self.s.get("metadata") or "embed") not in ("sidecar", "none"):
            emit("— 提示詞過長，中繼資料改存同名 .json（寫進影片會超過 Windows 命令列上限）—")
        if job["mode"] == "upscale":
            self._up_preview(job, "載入中…")
            if self._upscale_in_parts(job, cmd, emit, tail):
                self._up_preview(job, "", final=True)
                return
            self._up_preview(job, "放大中（整支一次處理）")
        exe = Path(cmd[0])
        rq = job["plan"]["req"]
        if job["mode"] == "remake" and rq.get("window_frames"):
            emit(f"— 長片分窗：{rq['frames']} 幀 → {window_count(rq['frames'], rq['window_frames'])} 窗 × "
                 f"{rq['window_frames']} 幀，每窗同一段提示詞、同一個 seed（{rq.get('seed')}）、同一解析度 {rq['size']} —")
        env = tela_env()
        pmode = str(self.s.get("preview", "on"))
        pmode = "on" if pmode in ("True", "true") else pmode
        live = None
        preview = pmode not in ("off", "False", "false", "") and len(cmd) > 1 and cmd[1] == "render"
        if job["mode"] == "upscale":
            preview = False           # tela sends no picture here, and its preview screen can swallow the error message
        if preview:
            if "--preview" not in cmd:
                fps = str(self.s.get("preview_fps") or "").strip()
                cmd[2:2] = ["--preview", pmode + (f":fps={fps}" if fps and pmode != "linear" else "")]
            if LiveClip.possible(job["mode"], cmd, self.s):
                live = LiveClip(job, self.s)
                cmd[2:2] = ["--preview-out", str(live.path)]
                job["_clip"] = True
            env.pop("NO_COLOR", None)
            env.update(TELA_PREVIEW_PROTO="ansi", TERM="xterm-256color")
            write_preview({"id": job["id"], "title": f"{job['mode']} · {Path(job['out']).name}", "rows": [],
                           "state": "running", **live_info(job)})
            open_preview_window()
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=TELA_FLAGS,
                                     stdin=subprocess.DEVNULL, env=env,
                                     cwd=str(exe.parent) if exe.is_file() else None)
        if job["mode"] == "upscale" and PREVIEW_LAST.get("id") == job["id"]:
            write_preview(dict(PREVIEW_LAST))                  # now with the PID, for the Stop button
        if preview:
            if live:
                live.thread.start()
            _read_hud(self.proc.stdout, emit, job)
        else:
            _read_lines(self.proc.stdout, emit)
        rc = self.proc.wait()
        self.proc = None
        if live:
            live.close()
        if rc == 0 and rq.get("latent_out") and not job.get("cancel"):
            job["stage"] = "decoding"
            self.on_event("stage", job)
            emit("— tela decode：潛空間 → mp4（.safetensors 會保留，可無損續接）—")
            self.proc = subprocess.Popen(decode_command([latent_path(rq["out"])], rq["out"], self.s),
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=TELA_FLAGS,
                                         stdin=subprocess.DEVNULL, env=tela_env(),
                                         cwd=str(exe.parent) if exe.is_file() else None)
            _read_lines(self.proc.stdout, emit)
            rc = self.proc.wait()
            self.proc = None
        if rc != 0 and not job.get("cancel"):
            hud_txt = [t for t in job.pop("_hud_text", []) if t not in tail]
            job["error"] = failure_text(rc, tail, hud_txt)
            for t in job["error"].splitlines():
                if t.strip() and t not in tail:
                    self.on_event("log", {"id": job["id"], "line": t})
        if job["mode"] == "upscale":
            if rc == 0 and not job.get("cancel"):
                self._up_compare(job, job["render_to"])
            self._up_preview(job, "", final=True)
        if preview:
            write_preview({"id": job["id"], "title": f"{job['mode']} · {Path(job['out']).name}",
                           "rows": PREVIEW_LAST.get("rows", []), "state": "cancelled" if job.get("cancel") else ("failed" if rc else "done"),
                           **live_info(job),
                           "out": job.get("out", "")})
        if job["plan"].get("prep") and rc == 0 and not job.get("cancel"):
            self._trim_output(job, emit)
        if job["plan"].get("prep"):
            Path(job["plan"]["prep"]["dst"]).unlink(missing_ok=True)      # temporary cropped guide
            if job["plan"]["prep"].get("frame0"):
                Path(job["plan"]["prep"]["frame0"]).unlink(missing_ok=True)

    def _grab_frame0(self, pp: dict, emit) -> str:
        """First frame of the cropped guide → PNG (reference for a Viggle edit without pictures)."""
        ff = _ff_tool("ffmpeg", self.s)
        r = subprocess.run([ff, "-y", "-v", "error", "-i", pp["dst"], "-frames:v", "1", pp["frame0"]],
                           capture_output=True, text=True, creationflags=NOWIN)
        if r.returncode != 0 or not Path(pp["frame0"]).is_file():
            emit(r.stderr.strip()[-400:])
            return ""
        emit("— edit: first frame of the guide used as reference —")
        return ascii_path(pp["frame0"], self.s) if os.name == "nt" else pp["frame0"]

    def _prep_guide(self, job: dict, emit) -> str:
        """ffmpeg: centre-crop the guide to the output size at 24 fps (optional blur)."""
        pp = job["plan"]["prep"]
        ff = _ff_tool("ffmpeg", self.s)
        if not ff:
            emit("ffmpeg not found (PATH or next to tela.exe)")
            return ""
        w, h = pp["w"], pp["h"]
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
        part = {"full_body": (0.70, 0.80, 0.08), "face": (0.50, 0.40, 0.06)}.get(pp.get("blur"))
        if part:                                              # hide the performer: blur a centred box (width, height, top)
            pw, ph, top = part
            vf += (f",split[base][copy];[copy]crop=iw*{pw}:ih*{ph}:(iw-ow)/2:ih*{top},gblur=sigma=24[soft];"
                   f"[base][soft]overlay=(W-w)/2:H*{top}")
        t = (["-ss", f"{pp['start']:.2f}"] if pp.get("start") else []) + ["-t", f"{pp['seconds'] + 0.1:.2f}"]
        job["stage"] = "preparing"
        self.on_event("stage", job)
        emit(f"— ffmpeg: crop guide to {w}x{h} @ 24 fps —")
        Path(pp["dst"]).parent.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen([ff, "-y", "-hide_banner", "-loglevel", "error", *t, "-i", pp["src"], "-r", "24",
                                      "-vf", vf, "-c:v", "libx264", "-crf", "18", "-c:a", "aac", "-b:a", "192k", pp["dst"]],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=NOWIN)
        _read_lines(self.proc.stdout, emit)
        rc = self.proc.wait()
        self.proc = None
        if rc != 0 or not Path(pp["dst"]).is_file() or job.get("cancel"):
            return ""
        n = count_frames(pp["dst"], self.s)
        want = round(float(pp["seconds"]) * FPS)
        real = min(n, want) if n else want
        grid = _grid_up(real)
        pp["real"], pp["grid"] = real, grid
        if n and n < grid:
            emit(f"— guide {n} frames → padded to {grid} (tela 17k+5), output trimmed back to {real} —")
            tmp = Path(pp["dst"]).with_name(Path(pp["dst"]).stem + "_pad.mp4")
            r = subprocess.run([ff, "-y", "-v", "error", "-i", pp["dst"],
                                "-vf", f"tpad=stop_mode=clone:stop={grid - n}", "-af", "apad",
                                "-frames:v", str(grid), "-t", f"{grid / FPS:.4f}",
                                "-c:v", "libx264", "-crf", "16", "-c:a", "aac", "-b:a", "192k", str(tmp)],
                               capture_output=True, text=True, creationflags=NOWIN)
            if r.returncode != 0 or not tmp.is_file():
                emit((r.stderr or "")[-400:])
                return ""
            tmp.replace(pp["dst"])
        elif n and n > grid:
            pp["grid"] = grid                       # tela simply uses the first `grid` frames
        return ascii_path(pp["dst"], self.s) if os.name == "nt" else pp["dst"]

    def _up_preview(self, job: dict, status: str, final: bool = False) -> None:
        """Preview window for upscale jobs. tela sends progress numbers only, so the panel shows the source picture
        first and then a 1:1 before / after crop of the latest finished part."""
        if str(self.s.get("preview", "on")) in ("off", "False", "false", ""):
            return
        img = PREVIEW_FILE.parent / f"upscale_{job['id']}.png"
        if not final and not job.get("_pv"):
            job["_pv"] = True
            for old in PREVIEW_FILE.parent.glob("upscale_*.png"):
                old.unlink(missing_ok=True)
            img.parent.mkdir(parents=True, exist_ok=True)
            src = str(job["plan"]["req"].get("input") or "")
            self._grab([*self._at(src, 0.5), "-vf", "scale=w='min(iw,960)':h='min(ih,720)':force_original_aspect_ratio=decrease"], img)
            open_preview_window()
        if final and not status and job.get("_cmp"):
            status = "左：原片　右：放大後（實際像素局部）"
        state = "running" if not final else "cancelled" if job.get("cancel") else "failed" if job.get("error") else "done"
        write_preview({"id": job["id"], "title": f"放大 · {Path(job['out']).name}", "rows": [status] if status else [],
                       "image": str(img) if img.is_file() else "", "started": job.get("started"), "state": state,
                       "out": job.get("out", "")})

    def _at(self, path: str, pos: float) -> list[str]:
        return ["-ss", f"{probe_duration(path, self.s) * pos:.3f}", "-i", path]

    def _grab(self, args: list[str], img: Path) -> None:
        """One picture through ffmpeg; a preview must never fail the job."""
        ff = _ff_tool("ffmpeg", self.s)
        tmp = img.with_name("tmp_" + img.name)
        try:
            r = subprocess.run([ff, "-y", "-v", "error", *args, "-frames:v", "1", str(tmp)], capture_output=True,
                               stdin=subprocess.DEVNULL, creationflags=NOWIN, timeout=60)
            if r.returncode == 0 and tmp.is_file():
                tmp.replace(img)
        except (OSError, subprocess.SubprocessError):
            pass

    def _up_compare(self, job: dict, up: str, src: str = "") -> None:
        """Left: source enlarged with bicubic, right: tela's result; same spot, real output pixels."""
        if not job.get("_pv"):
            return
        src = src or str(job["plan"]["req"].get("input") or "")
        d = probe_video(up, self.s)
        if not d.get("w"):
            return
        job["_cmp"] = True
        w, h = min(d["w"], 480) // 2 * 2, min(d["h"], 640) // 2 * 2
        crop = f"crop={w}:{h}:(iw-{w})/2:(ih-{h})*0.35"
        self._grab([*self._at(src, 0.5), *self._at(up, 0.5), "-filter_complex",
                    f"[0:v]scale={d['w']}:{d['h']}:flags=bicubic,{crop},setsar=1,format=rgb24[a];"
                    f"[1:v]{crop},setsar=1,format=rgb24,pad=iw+4:ih:4:0:color=0xffd34d[b];[a][b]hstack"],
                   PREVIEW_FILE.parent / f"upscale_{job['id']}.png")

    def _step(self, cmd: list[str], emit, cwd: str | None = None) -> int:
        """Run one tela / ffmpeg step of a job; cancel kills it."""
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=TELA_FLAGS,
                                     stdin=subprocess.DEVNULL, env=tela_env(), cwd=cwd)
        if PREVIEW_LAST.get("image") and PREVIEW_LAST.get("state") == "running":
            write_preview(dict(PREVIEW_LAST))                  # now with the PID, for the Stop button
        _read_lines(self.proc.stdout, emit)
        rc = self.proc.wait()
        self.proc = None
        return rc

    def _upscale_in_parts(self, job: dict, cmd: list[str], emit, tail: list[str]) -> bool:
        """SeedVR2 keeps the whole clip in host RAM (about 18 bytes per output pixel and frame). When that does not
        fit: upscale overlapping parts one by one, cross-fade them together, then add the original sound.
        False = not needed, run the normal single pass."""
        spec = str(job["plan"]["req"].get("upscaler") or "")
        src = str(job["plan"]["req"].get("input") or "")
        if not spec.lower().startswith("seedvr2") or Path(src).suffix.lower() in EXT["image"]:
            return False
        info, total = probe_video(src, self.s), count_frames(src, self.s)
        ff, ram = _ff_tool("ffmpeg", self.s), free_ram()
        if not (ff and ram and total > 1 and info.get("w") and info.get("h")):
            return False
        m = re.search(r":x([\d.]+)", spec)
        k = float(m.group(1)) if m else 2.0
        per = 18 * info["w"] * info["h"] * k * k
        gb = 2**30
        budget = max(0.0, (ram - 6 * gb) * 0.85)            # tela keeps 4 GiB free itself; the rest is for its buffers
        if total * per <= budget:
            return False
        cap = min(241, int(budget / per))
        fps = self._fps_text(src)
        work = DATA / "upscale" / job["id"]
        exe = Path(cmd[0])
        i_src, i_spec, i_out = cmd.index("-i") + 1, cmd.index("--upscaler") + 1, cmd.index("-o") + 1
        if ":seed=" not in cmd[i_spec]:
            cmd[i_spec] += ":seed=42"                        # same noise in every part
        try:
            while True:
                parts = plan_segments(total, cap)
                if not parts:
                    job["error"] = (f"主記憶體不足：整支需要約 {total * per / gb:.0f} GB，目前可用 {ram / gb:.0f} GB，切段後仍放不下。\n"
                                    "請關閉其他程式、改用較小的影片或較低倍率，或改用 relayvsr。")
                    return True
                emit(f"— 主記憶體：整支約需 {total * per / gb:.0f} GB，可用 {ram / gb:.0f} GB → 自動切成 {len(parts)} 段，"
                     f"每段 {parts[0][1]} 幀（約 {parts[0][1] * per / gb:.0f} GB），再接合 —")
                shutil.rmtree(work, ignore_errors=True)
                work.mkdir(parents=True, exist_ok=True)
                outs, retry = [], False
                for n, (a, length) in enumerate(parts):
                    if job.get("cancel"):
                        return True
                    emit(f"— 第 {n + 1}/{len(parts)} 段：第 {a}–{a + length - 1} 幀 —")
                    self._up_preview(job, f"第 {n + 1}/{len(parts)} 段放大中" + (f"　左：原片　右：放大後（第 {n} 段）" if n else ""))
                    cut, up = work / f"in_{n}.mp4", work / f"up_{n}.mp4"
                    rc = self._step([ff, "-y", "-v", "error", "-i", src, "-an", "-sn", "-vf",
                                     f"trim=start_frame={a}:end_frame={a + length},setpts=N/({fps})/TB", "-r", fps,
                                     "-c:v", "libx264", "-preset", "ultrafast", "-crf", "1", "-pix_fmt", "yuv420p", str(cut)], emit)
                    if rc or not cut.is_file():
                        job["error"] = job.get("error") or "ffmpeg：切段失敗\n" + "\n".join(tail[-6:])
                        return True
                    c = list(cmd)
                    c[i_src], c[i_out] = ascii_path(str(cut), self.s), ascii_path(str(work), self.s) + os.sep + up.name
                    del tail[:]
                    rc = self._step([*c[:2], "--crf", "6", *c[2:]], emit, str(exe.parent) if exe.is_file() else None)
                    if rc == 0 and up.is_file() and not job.get("cancel"):
                        self._up_compare(job, str(up), str(cut))
                    cut.unlink(missing_ok=True)
                    if job.get("cancel"):
                        return True
                    if rc or not up.is_file():
                        if any("host RAM" in t for t in tail) and parts[0][1] > 33:
                            cap = max(33, parts[0][1] * 2 // 3)        # other programs took memory meanwhile
                            retry = True
                            break
                        job["error"] = failure_text(rc, tail, [])
                        return True
                    outs.append(up)
                if not retry:
                    break
                emit("— 記憶體仍不足，改用較短的分段重新開始 —")
            emit("— 接合分段並加回原本的聲音 —")
            self._up_preview(job, "接合分段中…　左：原片　右：放大後")
            num, _, den = fps.partition("/")
            rate = int(num) / int(den)
            chain, last = [f"[{n}:v]setpts=N/({fps})/TB,fps={fps},settb=AVTB[p{n}]" for n in range(len(outs))], "[p0]"
            for n in range(1, len(outs)):
                shared = parts[n - 1][0] + parts[n - 1][1] - parts[n][0]
                chain.append(f"{last}[p{n}]xfade=transition=fade:duration={shared / rate:.6f}:offset={parts[n][0] / rate:.6f}[x{n}]")
                last = f"[x{n}]"
            args = [ff, "-y", "-v", "error"]
            for p in outs:
                args += ["-i", str(p)]
            out = Path(job["render_to"])
            rc = self._step([*args, "-i", src, "-filter_complex", ";".join(chain), "-map", last, "-map", f"{len(outs)}:a?",
                             "-frames:v", str(total), "-c:v", "libx264", "-preset", "medium", "-crf",
                             str(int(self.s.get("crf") or 12)), "-pix_fmt", "yuv420p", "-c:a", "copy",
                             "-map_metadata", str(len(outs)), "-movflags", "+faststart", str(out)], emit)
            if (rc or not out.is_file()) and not job.get("cancel"):
                out.unlink(missing_ok=True)
                job["error"] = "ffmpeg：接合失敗\n" + "\n".join(tail[-6:])
            return True
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _fps_text(self, src: str) -> str:
        """Frame rate as ffprobe's fraction ("24/1", "30000/1001")."""
        r = subprocess.run([_ff_tool("ffprobe", self.s), "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=avg_frame_rate", "-of", "csv=p=0", src], capture_output=True, text=True, creationflags=NOWIN)
        t = (r.stdout or "").strip().strip(",")
        return t if re.fullmatch(r"[1-9]\d*/[1-9]\d*", t) else "24/1"

    def _trim_output(self, job: dict, emit) -> None:
        """Cut a padded render back to the guide's real frame count (exact duration of the source clip)."""
        pp = job["plan"].get("prep") or {}
        real, grid = pp.get("real"), pp.get("grid")
        out = Path(job["render_to"])
        if not real or not grid or real >= grid or not out.is_file() or out.suffix.lower() != ".mp4":
            return
        ff = _ff_tool("ffmpeg", self.s)
        tmp = out.with_name(out.stem + "_trim.mp4")
        r = subprocess.run([ff, "-y", "-v", "error", "-i", str(out), "-frames:v", str(real), "-t", f"{real / FPS:.4f}",
                            "-c:v", "libx264", "-crf", str(int(self.s.get("crf") or 12)), "-preset", "medium",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(tmp)],
                           capture_output=True, text=True, creationflags=NOWIN)
        if r.returncode == 0 and tmp.is_file():
            tmp.replace(out)
            emit(f"— output trimmed to {real} frames ({real / FPS:.2f} s) —")
        else:
            tmp.unlink(missing_ok=True)
            emit("— trim failed, keeping the padded output — " + (r.stderr or "")[-300:])

    def _worker(self) -> None:
        while True:
            with self.cond:
                while not self.jobs:
                    self.cond.wait()
                job = self.jobs.pop(0)
                self.current = job
            job["status"] = "running"
            job["started"] = time.time()
            # Viggle remake is a `tela render` feature (as in Tela-H3-Studio): never send it to tela serve
            # remake, standalone upscale and chained --upscaler run as one-shot `tela render`
            job["engine"] = ("render" if MODES[job["mode"]].get("remake") or MODES[job["mode"]].get("upscale")
                             or MODES[job["mode"]].get("ideogram")
                             or job["plan"]["profile"].get("force_render")
                             or any(job["plan"]["req"].get(k) for k in ("upscaler", "controlnet", "dials",
                                                                         "window_frames", "latent_upscaler", "dub",
                                                                         "extend", "guidance", "slg"))
                             else self.engine())
            if job["engine"] == "render" and self.serve.alive():
                self.on_event("log", {"id": job["id"], "line": "— this job runs with tela render; unloading tela serve —"})
                self.serve.stop()             # free VRAM for the one-shot render
            self.on_event("started", job)
            try:
                if job["engine"] == "serve":
                    self._run_serve(job)
                else:
                    self._run_cli(job)
                out = Path(job["out"])
                if job["render_to"] != job["out"]:
                    if Path(job["render_to"]).is_file():
                        shutil.move(job["render_to"], out)
                    for ext in (".json", ".safetensors"):       # --metadata sidecar, kept latent
                        side = Path(job["render_to"]).with_suffix(ext)
                        if side.is_file() and side != Path(job["render_to"]):
                            shutil.move(str(side), out.with_suffix(ext))
                if job.get("cancel"):
                    job["status"] = "cancelled"
                elif out.is_file() and not job.get("error"):
                    job["status"] = "done"
                    if job["plan"].get("chain_upscale"):          # SelfLift first, then pixel upscale (pass 2)
                        try:
                            self.submit_upscale(str(out), job["plan"]["chain_upscale"])
                            self.on_event("log", {"id": job["id"], "line": "— pass 2: --upscaler "
                                                  + job["plan"]["chain_upscale"] + " queued —"})
                        except JobError as e:
                            self.on_event("log", {"id": job["id"], "line": f"— pass 2 (--upscaler) not queued: {e} —"})
                    try:
                        meta = write_meta(job, self.s, self.serve)
                        if str(self.s.get("prompt_txt") or "on") == "on":
                            write_prompt_txt(out, load_json(meta, {}))
                    except Exception as e:  # noqa: BLE001 - a meta file must never fail the render
                        self.on_event("log", {"id": job["id"], "line": f"meta.json / txt not written: {e}"})
                else:
                    job["status"] = "error"
                    job["error"] = job.get("error") or "no output file"
            except JobError as e:
                job["status"] = "cancelled" if job.get("cancel") else "error"
                job["error"] = str(e)
            except FileNotFoundError:
                job["status"], job["error"] = "error", f"tela.exe not found: {job['cmd'][0]}"
            except Exception as e:  # noqa: BLE001
                job["status"], job["error"] = "error", str(e)
            job["elapsed"] = round(time.time() - job["started"], 1)
            with self.cond:
                self.current = None
            if job["status"] == "cancelled" and not job.get("error"):
                job["error"] = "cancelled\n\n--- tela ---\n" + self.serve.tail_text() if job.get("engine") == "serve" else "cancelled"
            if True:
                rec = {k: job.get(k) for k in ("id", "mode", "values", "seed", "out", "status", "error", "created",
                                               "elapsed", "engine")}
                self.history.insert(0, rec)
                del self.history[500:]
                save_json(HISTORY_FILE, self.history)
            self.on_event("finished", job)


def known_tela_version(exe: str) -> str:
    """Version if already looked up (the window title does that at start); never starts tela, so it is UI-safe."""
    try:
        return _VERSION.get(f"{exe}|{Path(exe).stat().st_mtime}", "")
    except OSError:
        return ""


def tela_known_at_least(s: "Settings", ver: tuple) -> bool:
    v = known_tela_version(tela_exe(s))
    return bool(v) and tuple(int(x) for x in v.split(".")) >= ver


def _tela_version(exe: str) -> str:
    """tela has no --version; `tela doctor` prints "sfumato - tela doctor  v0.5.18". Cached per exe + mtime."""
    try:
        key = f"{exe}|{Path(exe).stat().st_mtime}"
    except OSError:
        key = exe
    if key not in _VERSION:
        try:
            text = run_tela([exe, "doctor"], timeout=60)
        except Exception:  # noqa: BLE001
            text = ""
        m = re.search(r"\btela\b.*?\bv(\d+\.\d+\.\d+)", text)
        _VERSION[key] = m.group(1) if m else ""
    return _VERSION[key]


_VERSION: dict[str, str] = {}


def job_tab(job: dict) -> str:
    """The tab a job was made in: MV and Drama render in the multi-ref mode."""
    v = job.get("values") or {}
    return "mv" if v.get("mv_run") else "drama" if v.get("drama") or v.get("drama_up") else job.get("mode") or ""


def job_label(job: dict, t) -> str:
    tab, mode = job_tab(job), job.get("mode") or ""
    return t("tab_" + tab) + (" · " + t("tab_" + mode) if mode == "upscale" and tab != mode else "")


def job_text(job: dict) -> str:
    """The prompt column: an MV or Drama job begins with its song or its lines, their prompts all begin alike."""
    v = job.get("values") or {}
    mj, lines = v.get("mv_job") or {}, v.get("drama") or []
    head = Path(mj["song"].replace("\\", "/")).stem + (f" · {mj['light']}" if mj.get("light") not in (None, "", "off") else "") if mj.get("song") else ""
    if lines:
        head = lines[0] + (f" – {lines[-1]}" if len(lines) > 1 else "")
    return ((head + "  |  " if head else "") + str(v.get("prompt") or ""))[:160].replace("\n", " ")


def film_meta(clips: list[str], dst: Path, **more) -> None:
    """meta.json for a finished film (subtitles burned in, clips joined), taken from the render(s) it was made of."""
    metas = [m for m in (load_json(Path(c).with_suffix(".meta.json"), None) for c in clips) if m]
    if not metas:
        return
    out = {**metas[0], "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "made_of": [Path(c).name for c in clips],
           "elapsed_s": round(sum(float(m.get("elapsed_s") or 0) for m in metas), 1)}
    if len(clips) > 1:                                         # every clip has its own seed and prompt
        out.update(seed=None, prompt="", params={k: x for k, x in (out.get("params") or {}).items() if k != "seed"})
        out.pop("tela", None)
        req = (metas[0].get("tela") or {}).get("render_request") or {}
        out["tela"] = {"render_request": {k: req[k] for k in ("window_frames", "window_overlap", "window_blend", "sampler", "options", "size") if k in req}}
    save_json(Path(dst).with_suffix(".meta.json"), {**out, **more})


def write_meta(job: dict, s: Settings, serve: "TelaServe | None" = None) -> Path:
    """<output>.meta.json next to the video/image: everything needed to know and repeat this render.
    Top-level keys follow Tela Studio's meta format (checkpoint / lora / lora2 / size / seconds / frames / prompt),
    so tools such as tela_model_tag.py read it too."""
    plan, v = job["plan"], job["values"]
    req, prof = plan["req"], plan["profile"]
    out = Path(job["out"])
    if job["mode"] in ("upscale", "decode"):
        meta = {"kind": "image" if out.suffix.lower() == ".png" else "video", "mode": job["mode"],
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "app": "H3 Panel", "panel_version": PANEL_VERSION,
                "tela_version": _tela_version(tela_exe(s)), "engine": "render",
                "elapsed_s": round(time.time() - job.get("started", time.time()), 1),
                "input": v.get("input"), "upscaler": v.get("upscaler"),
                "tela": {"render_command": job.get("cmd")}, "result": job.get("result") or {}}
        dst = out.with_name(out.stem + ".meta.json")
        save_json(dst, meta)
        return dst
    loras = [{"file": f, "strength": st, "mode": m or "auto"} for f, st, m in prof["loras"]]
    frames = int(req.get("frames") or 1)
    meta = {
        "kind": "image" if MODES[job["mode"]].get("image") else "video",
        "mode": job["mode"],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app": "H3 Panel",
        "panel_version": PANEL_VERSION,
        "tela_version": (serve.version if serve is not None and job.get("engine") == "serve" and serve.version
                         else _tela_version(tela_exe(s))),
        "engine": job.get("engine"),
        "elapsed_s": round(time.time() - job.get("started", time.time()), 1),
        "checkpoint": Path(v.get("checkpoint") or prof["checkpoint"]).name,
        "lora": Path(loras[0]["file"]).name if loras else "",
        "lora2": Path(loras[1]["file"]).name if len(loras) > 1 else "",
        "loras": loras,
        "size": req.get("size", "auto"),
        "seconds": round(frames / FPS, 3) if frames > 1 else 0,
        "frames": frames,
        "seed": job["seed"],
        "prompt": req.get("prompt", ""),
        "prompt_neg": req.get("prompt_neg", ""),
        "params": {                                   # the form as filled in (load back with 載回表單)
            **{k: val for k, val in v.items() if k not in ("prompt", "form")},
            "preset": v.get("preset"), "seed": job["seed"],
            "lora_strength": loras[0]["strength"] if loras else None,
            "lora2_strength": loras[1]["strength"] if len(loras) > 1 else None,
        },
        "tela": {                                     # exactly what tela received
            "serve_args": _profile_flags(prof),
            "render_request": req,
            "render_command": render_command(plan, s) if job.get("engine") == "render" else None,
            "settings": {k: s.get(k) for k in ("spark", "vram_budget", "text_encoder", "crf", "extra_args")},
        },
        "result": job.get("result") or {},          # tela timings: wall_ms, dit_ms, decode_ms, width, height…
    }
    meta.update(req.get("info") or {})              # MAGI-2: size by name, 25 / 12.5 fps
    dst = out.with_name(out.stem + ".meta.json")
    save_json(dst, meta)
    return dst


def write_prompt_txt(out: Path, meta: dict) -> Path | None:
    """<output>.txt to share: model, LoRA strengths, seed, then the full prompt. File names only, no local paths."""
    def name(p: Any) -> str:
        p = str(p or "")
        if "~" in p:                                           # 8.3 short name (Chinese path) -> the real file name
            try:
                p = str(Path(p).resolve())
            except OSError:
                pass
        return Path(p).name

    dst = out.with_suffix(".txt")
    if meta.get("mode") in ("upscale", "decode"):              # the prompt belongs to the source clip: carry its list over
        src = Path(str(meta.get("input") or "")).with_suffix(".txt")
        if not meta.get("input") or not src.is_file():
            return None
        text = src.read_text(encoding="utf-8-sig")
        if meta.get("upscaler"):
            text = f"Upscaler: {name(meta['upscaler'])}\n" + text
    else:
        if not str(meta.get("prompt") or "").strip():
            return None
        L = [f"Model: {name(meta.get('checkpoint'))}"]
        L += [f"LoRA: {name(x['file'])}  strength {float(x['strength']):g}" for x in meta.get("loras") or []] or ["LoRA: -"]
        L.append(f"Seed: {meta.get('seed')}")
        L.append(f"Size: {meta.get('size')}" + (f"  {meta['frames']} frames / {meta['seconds']:g} s"
                                                 if (meta.get("frames") or 1) > 1 else ""))
        L += ["", "Prompt:", str(meta["prompt"]).strip()]
        if str(meta.get("prompt_neg") or "").strip():
            L += ["", "Negative prompt:", str(meta["prompt_neg"]).strip()]
        text = "\n".join(L) + "\n"
    dst.write_text(text, encoding="utf-8-sig")                 # BOM: every Windows editor shows Chinese correctly
    return dst


def command_preview(cmd: list[str]) -> str:
    return subprocess.list2cmdline(cmd) if os.name == "nt" else " ".join(shlex.quote(c) for c in cmd)


def plugins() -> list[Path]:
    PLUGINS.mkdir(exist_ok=True)
    return sorted(p for p in PLUGINS.iterdir() if p.suffix.lower() in (".py", ".pyw", ".bat"))
