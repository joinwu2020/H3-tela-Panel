# -*- coding: utf-8 -*-
"""Prompt enhancement through the T8 ComfyUI node (comfyui-minimax-h3-prompt-enhancer-T8), without ComfyUI.

Same approach as T8 Prompt Studio's t8_boot.py: install tiny ComfyUI stand-ins, then import the node's
modules from its folder and call MiniMaxH3PromptEnhancer / MiniMaxH3ImagePromptEnhancer directly.
The node code is read from your node folder at run time (never copied), so `git pull` there updates it.

LLM source (Settings → 提示詞優化):
  api   : any OpenAI-compatible URL (LM Studio, llama-server, llama_on_demand, NVIDIA…)
  local : the node's own local GGUF mode (it starts llama-server itself and unloads it after the run)
"""
from __future__ import annotations

import importlib
import inspect
import re
import subprocess
import os
import sys
import threading
import types
from pathlib import Path
from typing import Any

NODE_NAME = "comfyui-minimax-h3-prompt-enhancer-T8"
PKG = "t8node"
_LOCK = threading.Lock()          # the node's local GGUF runtime is single-instance
_MODS: dict[str, Any] = {}
_BOOTED: dict[str, str] = {}
_CUR: dict[str, Any] = {}         # settings of the current call (read by the runtime patch)


class T8Error(RuntimeError):
    pass


# ---------------------------------------------------------------- locate the node

def find_node_dir(s: dict) -> str:
    if s.get("t8_node_dir") and (Path(s["t8_node_dir"]) / "nodes.py").is_file():
        return s["t8_node_dir"]
    cands = []
    md = s.get("models_dir")
    if md:
        cands.append(Path(md).parent / "custom_nodes" / NODE_NAME)              # ComfyUI/models → ComfyUI/custom_nodes
    home = Path.home()
    cands += [home / "Documents" / "comfy" / "ComfyUI" / "custom_nodes" / NODE_NAME,
              home / "Documents" / "ComfyUI" / "custom_nodes" / NODE_NAME]
    return next((str(c) for c in cands if (c / "nodes.py").is_file()), "")


# ---------------------------------------------------------------- ComfyUI stand-ins (from T8 Prompt Studio)

class _Descriptor:
    def __init__(self, identifier=None, display_name=None, **kwargs):
        self.id, self.display_name, self.kwargs = identifier, display_name, kwargs


class _TypeFactory:
    @classmethod
    def Input(cls, identifier=None, display_name=None, **kwargs):
        return _Descriptor(identifier, display_name, **kwargs)

    @classmethod
    def Output(cls, display_name=None, **kwargs):
        return _Descriptor(None, display_name, **kwargs)


def _io_type(name):
    return type(name, (), {"Input": _TypeFactory.Input, "Output": _TypeFactory.Output})


class _NodeOutput(tuple):
    def __new__(cls, *values, ui=None, **kwargs):
        obj = tuple.__new__(cls, values)
        obj.ui = ui or {}
        return obj


class _IOMeta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        t = _io_type(name)
        setattr(cls, name, t)
        return t


class _IO(metaclass=_IOMeta):
    ComfyNode = object
    NodeOutput = _NodeOutput
    Schema = staticmethod(lambda **kwargs: types.SimpleNamespace(**kwargs))
    Custom = staticmethod(lambda *_a, **_k: _io_type("CustomType"))
    Autogrow = type("Autogrow", (), {"Input": _TypeFactory.Input,
                                     "TemplatePrefix": staticmethod(lambda **kw: kw),
                                     "TemplateNames": staticmethod(lambda **kw: kw)})
    Hidden = types.SimpleNamespace(unique_id="unique_id", prompt="prompt", extra_pnginfo="extra_pnginfo")


def _install_stubs(node_dir: Path, models_dir: Path) -> None:
    comfy_api = types.ModuleType("comfy_api")
    latest = types.ModuleType("comfy_api.latest")
    latest.io, latest.ComfyExtension, latest.VideoFromFile = _IO, object, None
    comfy_api.latest = latest
    sys.modules.setdefault("comfy_api", comfy_api)
    sys.modules.setdefault("comfy_api.latest", latest)

    comfy = types.ModuleType("comfy")
    mm = types.ModuleType("comfy.model_management")
    mm.throw_exception_if_processing_interrupted = lambda: None
    mm.get_free_memory = lambda *a, **k: 1 << 40
    mm.unload_all_models = lambda *a, **k: None
    mm.soft_empty_cache = lambda *a, **k: None
    mm.interrupt_processing = False
    comfy.model_management = mm
    sys.modules.setdefault("comfy", comfy)
    sys.modules.setdefault("comfy.model_management", mm)

    fp = types.ModuleType("folder_paths")
    fp.models_dir = str(models_dir)
    fp.folder_names_and_paths = {}
    fp.supported_pt_extensions = {".gguf", ".safetensors"}

    def get_folder_paths(name):
        entry = fp.folder_names_and_paths.get(name)
        return list(entry[0]) if entry else [str(Path(fp.models_dir) / name)]

    fp.get_folder_paths = get_folder_paths
    fp.get_filename_list = lambda name: sorted(
        p.name for d in get_folder_paths(name) if Path(d).is_dir() for p in Path(d).iterdir() if p.is_file())
    fp.get_full_path = lambda name, fn: next(
        (str(Path(d) / fn) for d in get_folder_paths(name) if (Path(d) / fn).is_file()), None)
    fp.get_output_directory = lambda: str(node_dir / "output")
    fp.get_temp_directory = lambda: str(node_dir / "temp")
    fp.get_user_directory = lambda: str(node_dir / "user")
    sys.modules.setdefault("folder_paths", fp)

    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(instance=None)
    sys.modules.setdefault("server", server)


def _boot(s: dict) -> dict[str, Any]:
    node_dir = find_node_dir(s)
    if not node_dir:
        raise T8Error("t8_not_found")
    if _BOOTED.get("dir") == node_dir:
        return _MODS
    if _BOOTED:
        raise T8Error("t8_restart")              # node folder changed after loading: needs a restart
    nd = Path(node_dir)
    _install_stubs(nd, Path(s.get("models_dir") or nd))
    pkg = types.ModuleType(PKG)
    pkg.__path__, pkg.__file__ = [str(nd)], str(nd / "__init__.py")
    sys.modules[PKG] = pkg
    load = lambda name: importlib.import_module(f"{PKG}.{name}")  # noqa: E731
    _MODS["h3"] = load("nodes")
    try:
        _MODS["h3i"] = load("h3_image")
        _MODS["h3i_c"] = load("h3_image_contract")
    except Exception:  # noqa: BLE001 - node older than 1.41
        _MODS["h3i"] = _MODS["h3i_c"] = None
    _patch_local_runtime(load, s)
    _BOOTED["dir"] = node_dir
    return _MODS


def _patch_local_runtime(load, s: dict) -> None:
    """Let the node's local GGUF mode use the llama-server chosen in Settings (as T8 Prompt Studio does)."""
    try:
        rt = load("local_qwen_standalone_runtime")
    except Exception:  # noqa: BLE001
        return
    orig = rt.available_runtime_specs

    def with_custom():
        specs, warnings = orig()
        p = str(_CUR.get("t8_llama_server") or "").strip().strip('"')
        if p:
            exe = Path(p)
            if exe.is_dir():
                exe = next((exe / n for n in ("llama-server.exe", "llama-server") if (exe / n).is_file()), exe)
            if exe.is_file():
                custom = rt.RuntimeSpec(executable=exe.resolve(), library_dirs=(exe.resolve().parent,),
                                        backend="llama.cpp (H3 Panel)", source="H3 Panel")
                specs = [custom, *[x for x in specs if getattr(x, "executable", None) != custom.executable]]
            else:
                warnings = [*warnings, f"llama-server not found: {exe}"]
        return specs, warnings

    def no_python_runtime():
        # llama-cpp-python is often half-installed (missing llama.dll) and its import raises RuntimeError,
        # which the node does not catch. H3 Panel always uses llama-server instead.
        raise rt.LocalQwenRuntimeError("llama-cpp-python fallback disabled by H3 Panel; set llama-server in Settings.")

    rt.load_python_runtime_spec = no_python_runtime
    rt.available_runtime_specs = with_custom

    # extra llama-server arguments (e.g. Qwen4-35B-A3B: -ot per_layer_token_embd=CPU --fit on)
    server_cls = getattr(rt, "LlamaServer", None)
    if server_cls is not None and hasattr(server_cls, "_start_arguments"):
        orig_args = server_cls._start_arguments

        def start_arguments(self):
            import shlex
            base = orig_args(self)
            extra = shlex.split(str(_CUR.get("t8_llama_args") or ""), posix=(os.name != "nt"))
            locked = {"--model", "-m", "--alias", "-a", "--api-key", "--host", "--port", "--mmproj", "-mm"}
            extra = [t.strip('"') for t in extra if t.split("=", 1)[0] not in locked]
            flags = {t.split("=", 1)[0] for t in extra if t.startswith("-")} - {"-ot", "--override-tensor"}
            out, i = [base[0]], 1
            while i < len(base):                      # a flag given in extra replaces the node's own value
                has_val = i + 1 < len(base) and not base[i + 1].startswith("-")
                if base[i].startswith("-") and base[i] in flags:
                    i += 2 if has_val else 1
                    continue
                out.append(base[i])
                i += 1
            return out + extra

        server_cls._start_arguments = start_arguments


def _install_extra_body() -> None:
    """Merge Settings → extra request JSON into every chat request the node sends (API mode)."""
    import requests
    if getattr(requests.Session.request, "_h3panel", False):
        return
    orig = requests.Session.request

    def request(self, method, url, *args, **kwargs):
        extra = _CUR.get("_extra_body")
        body = kwargs.get("json")
        if extra and str(method).upper() == "POST" and isinstance(body, dict) and "messages" in body:
            merged = dict(body)
            for k, v in extra.items():
                merged[k] = {**merged[k], **v} if isinstance(v, dict) and isinstance(merged.get(k), dict) else v
            kwargs["json"] = merged
        return orig(self, method, url, *args, **kwargs)

    request._h3panel = True
    requests.Session.request = request


def _llama_server_ok(s: dict) -> bool:
    import shutil
    p = str(s.get("t8_llama_server") or "").strip().strip('"')
    if p:
        exe = Path(p)
        return exe.is_file() or any((exe / n).is_file() for n in ("llama-server.exe", "llama-server"))
    return bool(shutil.which("llama-server"))


# ---------------------------------------------------------------- inputs

def _image(path: str):
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0


def _refs(paths: list[str], limit: int):
    arrs = [_image(p) for p in paths[:limit] if p and Path(p).is_file()]
    return {f"reference_image_{i}": a for i, a in enumerate(arrs)} or None


def _provider(s: dict, mods: dict) -> dict[str, Any]:
    h3 = mods["h3"]
    if s.get("t8_source") == "local":
        if not s.get("t8_local_model"):
            raise T8Error("t8_no_gguf")
        if not _llama_server_ok(s):
            raise T8Error("t8_no_llama_server")
        kw = {"api_mode": getattr(h3, "LOCAL_QWEN_API_MODE", "本地 GGUF（llama.cpp / Qwen，离线）"),
              "local_model": s["t8_local_model"]}            # node default unloads llama-server after the run
        if s.get("t8_local_mmproj"):
            kw["local_mmproj"] = s["t8_local_mmproj"]
        return kw
    base = str(s.get("t8_api_base") or "").strip()
    if not base:
        raise T8Error("t8_no_api")
    return {"api_mode": h3.OPENAI_API_MODE, "openai_base_url": base, "custom_model": s.get("t8_api_model") or "",
            "api_key": s.get("t8_api_key") or "sk-local"}     # T8 refuses an empty key; local servers ignore it


def _call(fn, **kw):
    """Pass only the arguments this node version knows (node updates may rename or drop some)."""
    params = inspect.signature(fn).parameters
    if not any(p.kind is p.VAR_KEYWORD for p in params.values()):
        kw = {k: v for k, v in kw.items() if k in params}
    return fn(**kw)


# ---------------------------------------------------------------- public API

VIDEO_TASK = {"t2v": "T2VA", "ref": "Ref2VA"}


_ROLE_SYS = (
    "You help fill in a character-swap form for a video generation model. The image is the reference of the NEW "
    "character that will replace a person in a video. Return STRICT JSON only, no markdown fences, no commentary. Keys:\n"
    '- "role_desc": concise English description (20-40 words) of the visible traits that distinguish this character: '
    "gender and age impression, hair or headwear, every clothing layer with its color, notable accessories, body type. "
    "For cartoons, mascots or anime also give proportions and rendering style. Only describe what is visible; do not "
    "describe the background; do not write tags like <Picture 1>.\n"
    '- "char_type": "realistic", "cartoon_3d" or "anime".\n'
    '- "is_turnaround": true only if the image is a multi-view character sheet showing the same character several times.')
_TARGET_SYS = (
    "You help fill in a character-swap form. The image shows frames from the SOURCE video where ONE person will be "
    "replaced. Return STRICT JSON only, no markdown fences, no commentary. Keys:\n"
    '- "target_desc": an English phrase, without a leading article, singling out the person to replace (clothing, '
    'colors, position). If only one person appears, return "".\n'
    '- "shot_note": one short sentence naming who you picked.')


def _json_reply(text: str) -> dict:
    import json as _json
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return _json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def _guide_strip(values: dict[str, Any], s: dict) -> str:
    """Time-ordered contact sheet of the guide (1 / 6 / 9 / 12 frames, Studio _video_frames_to_data_uri) → JPEG."""
    from . import core as _core
    import subprocess
    import time as _t
    guide = values.get("guide") or ""
    ff = _core._ff_tool("ffmpeg", None) or ""
    if not guide or not Path(guide).is_file() or not ff:
        return ""
    meta = _core.probe_video(guide)
    start = float(values.get("start") or 0)
    dur = float(values.get("seconds") or 0) or max(0.0, (meta["duration"] or 0) - start)
    n = 1 if dur <= 1.5 else (6 if dur <= 5 else (9 if dur <= 15 else 12))
    stamps = [start + max(0.0, dur * (0.02 + 0.96 * i / max(1, n - 1))) for i in range(n)] if n > 1 else [start]
    cols = 3 if n <= 9 else 4
    portrait = meta["h"] > meta["w"]
    cw, ch = ((288, 512) if cols == 3 else (216, 384)) if portrait else ((448, 252) if cols == 3 else (352, 198))
    fit = f"scale={cw}:{ch}:force_original_aspect_ratio=decrease,pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    ins: list[str] = []
    for t in stamps:
        ins += ["-ss", f"{t:.2f}", "-i", guide]
    graph = "".join(f"[{i}:v]{fit}[f{i}];" for i in range(n)) + "".join(f"[f{i}]" for i in range(n))
    if n > 1:
        lay = "|".join(f"{(i % cols) * cw}_{(i // cols) * ch}" for i in range(n))
        graph += f"xstack=inputs={n}:layout={lay}:fill=0x141414"
    else:
        graph = f"[0:v]{fit}"
    out = _core.DATA / "frames" / f"_llm_{int(_t.time() * 1000)}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([ff, "-y", "-v", "error", *ins, "-filter_complex", graph, "-q:v", "4", "-frames:v", "1", str(out)],
                       capture_output=True, timeout=60, creationflags=_core.NOWIN)
    return str(out) if r.returncode == 0 and out.is_file() else ""


def _swap_prompt(values: dict[str, Any], brief: str, s: dict) -> str:
    """Tela-H3-Studio v0.4.8 swap flow: the vision model looks at the guide frames (WHO is replaced) and at the
    character picture (WHO replaces them), then both answers go into the swap template. RefMod-only: the notes
    you typed describe the new character."""
    from . import core as _core
    pics = [p for p in (values.get("pics") or []) if Path(p).is_file()]
    if s.get("t8_source") == "local":
        mm = _find_gguf(s.get("t8_local_mmproj") or "", s)
        if not (mm and Path(mm).is_file()):
            raise T8Error("t8_need_mmproj")      # the swap analysis has to look at pictures
    strip = _guide_strip(values, s)

    def work(chat) -> str:
        if values.get("prompt_style") == "h3_6section" and (pics or strip):
            return _six_swap(values, brief, s, pics, strip, chat)
        role, target = {}, {}
        if pics:
            role = _json_reply(chat(_ROLE_SYS, "Describe the character in this reference image.", [pics[0]]))
        if strip:
            target = _json_reply(chat(_TARGET_SYS, "Who in these source-video frames should be replaced?", [strip]))
        desc = str(role.get("role_desc") or "").strip()
        if brief:
            desc = f"{desc}; {brief}" if desc else brief
        ct = str(role.get("char_type") or values.get("char_type") or "realistic").lower()
        tgt = re.sub(r"^(the|a|an)\s+", "", str(target.get("target_desc") or "").strip(), flags=re.I)
        audio = values.get("audio") or "auto"
        return _core.swap_prompt_template(
            desc, char_type=ct if ct in ("realistic", "anime", "cartoon_3d") else "realistic",
            style=values.get("prompt_style") or "concise", keep_audio=audio in ("auto", "forced"),
            extra_count=max(0, len(pics) - 1), target_desc=tgt,
            turnaround=str(role.get("is_turnaround")).lower() in ("true", "1", "yes"))

    try:
        with _LOCK:
            if s.get("t8_source") == "local":
                return _local_session(s, True, work)
            return work(lambda system, user, images=(): _chat_direct(system, user, s, list(images)))
    finally:
        if strip:
            Path(strip).unlink(missing_ok=True)


# ---------------- Viggle swap, H3 6-section: one structured look at picture(s) + guide grid, then the prompt is
# assembled in code (Tela-H3-Studio comfy_llm run_swap_watch_prompt / _compose_six_section)
_SIX_SYS = (
    "You analyze character-swap assets for MiniMax-H3 Ref2VA and return STRICT JSON only (no markdown fences).\n"
    "Images supplied: <Picture 1..{n}> = replacement character and extra detail references; the last image = <Video 1> "
    "sampled frame grid (time order left to right, top to bottom).\n"
    "Describe character appearance ONLY from <Picture 1>, and never describe the original source performer's appearance "
    "or clothing inside scene / shots. Use positive wording only.\n"
    "Return JSON with keys:\n"
    '- "char_type": "realistic" | "cartoon_3d" | "anime"\n'
    '- "is_turnaround": boolean (true only if <Picture 1> is a multi-view turnaround sheet)\n'
    '- "target_desc": short phrase identifying who to replace in multi-person shots, or "" for solo shots\n'
    '- "style": concise visual look phrase (e.g. "live-action photorealistic footage")\n'
    '- "scene": setting and lighting description of <Video 1>\n'
    '- "cast": [{{"pic": 1, "desc": "25-40 word English description of visible face, hair, outfit and accessories in <Picture 1>"}}] (ONLY pic=1)\n'
    '- "shots": [{{"framing": "...", "camera": "...", "action": "motion and timing in <Video 1> without naming original performer traits", "sound": "..."}}]\n'
    '- "soundscape": concise ambient sound description\n'
    '- "music": "N/A"')
_PERF_LEAK = re.compile(r"\b(?:mannequin|dummy|white model|gr[ae]y model|original performer|source actor)\b|白模|灰模|假人|木偶|原演员|原演員", re.I)


def _scrub(text: str) -> str:
    parts = re.split(r"(?<=[.!?。！？])\s+", (text or "").strip())
    return " ".join(p.strip() for p in parts if p.strip() and not _PERF_LEAK.search(p)).strip()


def _inline(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".,;:")
    return (t[0].lower() + t[1:]) if len(t) > 1 and t[0].isupper() and not t[:2].isupper() else t


def compose_six_section(an: dict, pic_count: int, *, keep_audio: bool = True, char_type: str = "realistic",
                        turnaround: bool = False, note: str = "") -> str:
    """Official 6-section Ref2VA swap prompt from the structured analysis: <Picture 1> = the one new character,
    <Picture 2..> = extra details of that character (outfit, props, face angles)."""
    d1 = ""
    for c in an.get("cast") or []:
        if isinstance(c, dict) and str(c.get("pic")) == "1":
            d1 = _scrub(str(c.get("desc") or ""))
    d1 = (d1.rstrip(".") + ".") if d1 else "the character shown in <Picture 1>."
    style = _inline(_scrub(str(an.get("style") or ""))) or "the same visual style as <Video 1>"
    scene = _inline(str(an.get("scene") or ""))
    sound = _scrub(_inline(str(an.get("soundscape") or "")))
    music = re.sub(r"\s+", " ", str(an.get("music") or "").strip())
    music = "N/A" if not music or re.match(r"^n\s*/?\s*a\b", music, re.I) else _inline(music)
    prop = {"cartoon_3d": " Preserve original compact 3D cartoon head-to-body proportions.",
            "anime": " Keep authentic anime styling and proportions."}.get(char_type, "")
    turn = " Render only ONE unified character from the multi-view sheet." if turnaround else ""
    env = "scene, background, lighting, props, framing, lens and camera movement"
    out = ["subject_definitions:",
           f"<Subject 1> is the character from <Picture 1>. {d1} Appearance is decided by <Picture 1> alone: face, hair, "
           f"skin, body proportions, garments and accessories are rebuilt exclusively from <Picture 1> across every frame.{prop}{turn}"]
    for k in range(2, pic_count + 1):
        out.append(f"<Picture {k}> provides supplementary outfit, prop and detail references for <Subject 1>.")
    out.append("<Video 1> is the source reference video supplying motion and camera trajectory, in which the performer "
               "is replaced by <Subject 1> matching the reference image.")
    if keep_audio:
        out.append("<Audio 1> is the original audio track of <Video 1> reused continuously.")
    out += ["", "summary:",
            f"[video editing + reference generation{' + audio reuse' if keep_audio else ''}] The target video is an "
            "edited version of <Video 1>. Replace the source performer with <Subject 1> from frame 1 through the final "
            f"frame; the {env} follow <Video 1>.",
            "", "retention_analysis:",
            "<Subject 1> (every shot): fully_preserved - the face, hair, skin, body proportions, outfit and accessories from <Picture 1>.",
            f"<Video 1> ({env}): fully_preserved - layout, timing and motion trajectory follow <Video 1>."]
    if keep_audio:
        out.append("<Audio 1>: fully_copy - the original synchronized audio of <Video 1> is preserved intact.")
    stage = f"the setting follows {scene}" if scene else "the setting matches <Video 1>"
    out += ["", "detailed_description:",
            f"The target video features {style}. <Subject 1> appears from the opening frame onwards, consistent in wide "
            f"shots and close-ups alike; {stage}."]
    shots = [x for x in (an.get("shots") or []) if isinstance(x, dict)][:4] or [
        {"framing": "The same framing as <Video 1>", "camera": "matching camera movement",
         "action": "performing the action sequence from <Video 1>"}]
    note = " ".join((note or "").split())
    for i, sh in enumerate(shots, 1):
        segs = [str(sh.get("framing") or "").strip(), str(sh.get("camera") or "").strip(),
                _scrub(str(sh.get("action") or "").strip())]
        body = ". ".join(x.rstrip(".") for x in segs if x) or "The performance follows <Video 1>"
        snd = str(sh.get("sound") or "").strip()
        extra = f" Scene direction: {note.rstrip('.')}." if i == 1 and note else ""
        out.append(f"[Shot {i}] {body}.{extra}" + (f" {snd}" if snd else ""))
    if keep_audio:
        out.append("The synchronized original audio of <Audio 1> continues uninterrupted.")
    out += ["", "overall_soundscape:",
            sound or ("The original audio of <Audio 1> and natural room ambience match <Video 1>." if keep_audio
                      else "Natural physical motion sounds and ambient atmosphere."),
            "", "non_diegetic_music:", music]
    return "\n".join(out).strip()


def _six_swap(values: dict[str, Any], brief: str, s: dict, pics: list[str], strip: str, chat) -> str:
    imgs = pics[:7] + ([strip] if strip else [])
    user = ("Analyze the assets. " + (f"User notes / scene guidance: {brief}" if brief else "No notes."))
    an = _json_reply(chat(_SIX_SYS.format(n=max(1, len(pics[:7]))), user, imgs))
    ct = str(an.get("char_type") or values.get("char_type") or "realistic").lower()
    audio = values.get("audio") or "auto"
    return compose_six_section(an, max(1, len(pics[:7])), keep_audio=audio in ("auto", "forced"),
                               char_type=ct if ct in ("realistic", "anime", "cartoon_3d") else "realistic",
                               turnaround=str(an.get("is_turnaround")).lower() in ("true", "1", "yes"), note=brief)


# ---------------- H3-Image still prompts (Studio _build_h3_image_system_prompt + language rule)
def h3_image_system_prompt(values: dict[str, Any], lang: str = "") -> str:
    pics = [p for p in (values.get("pics") or []) if p]
    n = len(pics)
    tags = ", ".join(f"<Picture {i}>" for i in range(1, n + 1))
    parts = [
        "You are an expert still-image prompt engineer for sfumato-ai/tela MiniMax-H3-Image, following MiniMax-H3-Image-PE still-image caption principles.",
        "Describe ONE finished, visually inspectable still image in fluent, concrete prose rather than meta editing commands.",
        "For photographs, portraits, or depicted scenes: specify subject identity, explicit camera-relative orientation (front-facing, back-facing, left/right profile, front/rear three-quarter), readable pose and hand-to-object contact, garment fabric weave, environment, directional lighting, optical lens depth, and natural skin or material texture.",
        "For design or communication artifacts (posters, character cards, product sheets, infographics, UI screens, covers, packaging): organize reading-order layout slots (headline, hero visual, supporting callouts or labels, palette, intentional negative space) with concrete visible content.",
        "Preserve all requested visible text (Chinese, English, numbers, formulas, punctuation, casing) verbatim inside quotes and state where it sits on the surface.",
        "Respect exact requested subject count and left/right/depth spatial layout; use positive visual wording (avoid negative tokens such as no, never, or without under CFG=1.0).",
        "Avoid quality-tag spam such as 'masterpiece, 8k' and avoid writing raw pixel dimensions.",
    ]
    if values.get("canvas") or values.get("mask"):
        parts.append("Submode - still-image masked inpainting: describe the target completed appearance inside the masked "
                     "area so it blends seamlessly with surrounding perspective, lighting, color grading, and grain.")
    elif n:
        parts.append(f"Submode - reference-guided still generation: attached references are {tags}. Cite these exact "
                     "<Picture N> tags accurately and never invent unattached tags; if a reference is a multi-view "
                     "turnaround sheet, render only one unified character.")
    else:
        parts.append("Submode - text-to-image still generation: expand into a rich completed still-image caption (60-180 "
                     "words, or longer when detailing posters, infographics, or character sheets).")
    ratio = str(values.get("ratio") or "").strip()
    if ratio and ratio.lower() not in ("auto", "custom"):
        parts.append(f"Compose naturally for a {ratio} canvas without writing pixel dimensions into the caption.")
    parts.append("Language rule: write the caption in the SAME language as the user's notes (Chinese notes -> fluent "
                 "Chinese caption; English notes -> fluent English caption) without translating; keep quoted visible "
                 "text verbatim." + (f" With no notes, write in {lang}." if lang else ""))
    parts.append("STRICT OUTPUT: Output ONLY ONE plain-text still-image caption: no JSON, no Markdown fences, no "
                 "explanations, and never video section headers such as integrated_multimodal_description:, "
                 "overall_soundscape:, non_diegetic_music:, or subject_definitions:.")
    return " ".join(parts)


# ---------------- Dub (--dub: new soundtrack for an untouched video; tela v2v-edit.md example prompts)
DUB_SYS = (
    "You write the --prompt for MiniMax-H3 lossless video-to-audio dubbing (tela --dub). The video picture is locked; "
    "only a new synchronized soundtrack is generated. The attached image is a time-ordered frame grid of the video "
    "(left to right, top to bottom). Describe ONLY what should be heard, in sync with what is seen: ambient bed, "
    "physical foley tied to visible actions (footsteps, cloth, impacts, water, wind), and their timing. "
    "Dialogue ONLY when the user's notes give lines or ask for speech, in this exact format: "
    "(S1) says: <d>[Chinese] verbatim line</d> (or <d>[English] ...</d>), short lines, never translated. "
    "Music ONLY when the user asks for music / BGM / score; then name genre, instruments and mood. "
    "Write 1-4 concise English sentences of plain text: no section headers, no markdown, no visual description "
    "beyond what anchors a sound, positive wording only.")


def remake_system_prompt(values: dict[str, Any]) -> str:
    """Viggle Remake swap / edit rewrite rules (ported from Tela-H3-Studio v0.4.8 /api/polish-prompt)."""
    pics = values.get("pics") or []
    extra = (f"Reference additional details from {', '.join(f'<Picture {i}>' for i in range(2, len(pics) + 1))}. "
             if len(pics) > 1 else "")
    if values.get("variant") == "edit":
        return ("You are a video editing prompt engineer for Viggle Remake (sfumato-ai/tela). "
                f"{extra}Rewrite the user's video edit instruction into a clear, concise English instruction "
                "describing the exact visual edit while preserving camera motion, lighting consistency, and any "
                "<Picture N> / <Video 1> tags. Refer to the source as <Video 1>. State plainly what changes and what "
                "must stay exactly as in <Video 1> (the person's identity, face, makeup, hair, outfit, body motion and "
                "timing, camera movement) unless the user asks to change it. Output ONLY the prompt text with no markdown fences.")
    type_hint = {
        "cartoon_3d": "The character is a 3D cartoon/chibi mascot: preserve original head-to-body ratio and compact cartoon proportions. ",
        "anime": "The character is a stylized anime character: keep anime facial proportions, hair, outfit and shading. ",
    }.get(values.get("char_type"), "The character is a realistic human: keep concrete face, hair and clothing fabric traits. ")
    bg = "Preserve the scene background, camera motion, and lighting from <Video 1>."
    if values.get("prompt_style") == "h3_6section":
        return ("You are the official MiniMax-H3 Ref2VA character-swap prompt engineer. "
                "Rewrite into the exact 6-section English H3 Ref2VA format:\n"
                "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\noverall_soundscape:\nnon_diegetic_music:\n"
                f"{type_hint}{extra}Replace the main person with <Subject 1> from <Picture 1>. {bg} Output ONLY the prompt.")
    return ("You are the official prompt engineer for sfumato-ai/tela character swap. "
            f"{type_hint}{extra}Start with 'Replace the main person in <Video 1> with the character from <Picture 1>', "
            f"repeating the same actions. {bg} Output ONLY the prompt.")


_SMALL_CACHE: dict[str, str] = {}


def _small_image(p: str, side: int = 1024) -> str:
    """Big reference images blow past the LLM context (llama-server answers 400): send a ≤1024 px JPEG copy."""
    key = f"{p}|{Path(p).stat().st_mtime_ns}"
    if key in _SMALL_CACHE:
        return _SMALL_CACHE[key]
    out = p
    try:
        from . import core
        ff = core._ff_tool("ffmpeg", core.Settings())
        if ff:
            import hashlib
            import tempfile
            dst = Path(tempfile.gettempdir()) / f"h3p_llm_{hashlib.sha1(key.encode()).hexdigest()[:12]}.jpg"
            vf = f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease"
            r = subprocess.run([ff, "-y", "-v", "error", "-i", p, "-vf", vf, "-frames:v", "1", "-q:v", "3", str(dst)],
                               capture_output=True, timeout=60,
                               creationflags=0x08000000 if os.name == "nt" else 0)
            if r.returncode == 0 and dst.is_file():
                out = str(dst)
    except Exception:  # noqa: BLE001
        pass
    _SMALL_CACHE[key] = out
    return out


def _user_content(user: str, images: list[str]):
    """Text + optional pictures (<Picture N>) as OpenAI vision content."""
    if not images:
        return user
    import base64
    import mimetypes
    content = [{"type": "text", "text": user}]
    for i, p in enumerate(images, 1):
        p = _small_image(p)
        mime = mimetypes.guess_type(p)[0] or "image/png"
        b64 = base64.b64encode(Path(p).read_bytes()).decode()
        content += [{"type": "text", "text": f"<Picture {i}>:"},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]
    return content


def _find_gguf(name: str, s: dict) -> str:
    """Settings may hold a bare file name (the T8 node looks it up in ComfyUI/models/LLM): find the real file."""
    name = str(name or "").strip().strip('"')
    if not name or Path(name).is_file():
        return name
    roots = []
    if s.get("models_dir"):
        md = Path(s["models_dir"])
        roots += [md / "LLM", md / "llm", md]
    if s.get("t8_llama_server"):                    # …/ComfyUI/custom_nodes/<T8>/runtime/llama-xxx/llama-server.exe
        for up in Path(str(s["t8_llama_server"]).strip('"')).parents:
            if (up / "models" / "LLM").is_dir():
                roots.append(up / "models" / "LLM")
                break
    nd = find_node_dir(s)
    if nd:
        n = Path(nd)
        roots += [n.parent.parent / "models" / "LLM", n / "models", n]
    base = Path(name).name
    for r in roots:
        if (r / base).is_file():
            return str(r / base)
    for r in roots[:2]:
        if r.is_dir():
            hit = next(iter(r.rglob(base)), None)
            if hit:
                return str(hit)
    return name


def _local_chat(system: str, user: str, s: dict, images: list[str]) -> str:
    return _local_session(s, bool(images), lambda chat: chat(system, user, images))


def _local_session(s: dict, want_images: bool, work):
    """Start llama-server (Settings → T8 local GGUF / mmproj / extra args), ask once, then stop it
    (same on-demand behaviour as the T8 node, but with our own system prompt)."""
    import shlex
    import socket
    import subprocess
    import time
    import urllib.request
    if not s.get("t8_local_model"):
        raise T8Error("t8_no_gguf")
    p = str(s.get("t8_llama_server") or "").strip().strip('"')
    exe = Path(p) if p else None
    if exe is not None and exe.is_dir():
        exe = next((exe / n for n in ("llama-server.exe", "llama-server") if (exe / n).is_file()), None)
    if exe is None or not exe.is_file():
        import shutil
        w = shutil.which("llama-server")
        if not w:
            raise T8Error("t8_no_llama_server")
        exe = Path(w)
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    model = _find_gguf(s["t8_local_model"], s)
    if not Path(model).is_file():
        raise T8Error("t8_gguf_missing", model)
    mmproj = _find_gguf(s.get("t8_local_mmproj") or "", s)
    cmd = [str(exe), "-m", model, "--host", "127.0.0.1", "--port", str(port), "--alias", "h3panel"]
    use_img = bool(want_images and mmproj and Path(mmproj).is_file())
    if use_img:
        cmd += ["--mmproj", mmproj]
    extra = [t.strip('"') for t in shlex.split(str(s.get("t8_llama_args") or ""), posix=(os.name != "nt"))]
    given = {t.split("=", 1)[0] for t in extra if t.startswith("-")}
    # defaults like the T8 node's own launch: without -c llama-server reserves the model's full training
    # context (262k for Qwen) and dies out of memory at start
    for names, val in ((("-c", "--ctx-size"), ["-c", "32768"]), (("-ngl", "--n-gpu-layers", "--gpu-layers"), ["-ngl", "999"]),
                       (("--jinja", "--no-jinja"), ["--jinja"])):
        if not given & set(names):
            cmd += val
    cmd += extra
    flags = 0x08000000 if os.name == "nt" else 0
    from . import core as _core
    logf = _core.DATA / "llama_server_last.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    lf = open(logf, "w", encoding="utf-8", errors="replace")
    lf.write(" ".join(cmd) + "\n\n")
    lf.flush()
    env = dict(os.environ, PATH=str(exe.parent) + os.pathsep + os.environ.get("PATH", ""))
    proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=flags, cwd=str(exe.parent), env=env)
    try:
        t0 = time.time()
        while True:
            if proc.poll() is not None:
                lf.flush()
                tail = logf.read_text(encoding="utf-8", errors="replace").splitlines()
                raise T8Error("t8_llama_exit", "\n".join(tail[:1] + ["…"] + tail[-12:]))
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
                    if r.status == 200:
                        break
            except Exception:  # noqa: BLE001
                pass
            if time.time() - t0 > 900:
                raise T8Error("t8_llama_timeout")
            time.sleep(1)
        loc = dict(s, t8_api_base=f"http://127.0.0.1:{port}/v1", t8_api_model="h3panel", t8_api_key="sk-local")
        return work(lambda system, user, images=(): _chat_direct(system, user, loc, list(images) if use_img else []))
    finally:
        lf.close()
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            proc.kill()


# ---------------------------------------------------------------- llama_on_demand plugin (plugins/llama_on_demand)

def _lod_dir() -> Path:
    from . import core as _core
    return _core.PLUGINS / "llama_on_demand"


def lod_config() -> dict:
    import json as _json
    try:
        return _json.loads((_lod_dir() / "llama_on_demand.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"listen_port": 1235}


def lod_local_ips() -> list[str]:
    import socket
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
            so.connect(("192.168.255.255", 1))
            ips.append(so.getsockname()[0])
    except OSError:
        pass
    try:
        ips += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    return ips


def lod_is_local(host: str) -> bool:
    return host in ("localhost", "0.0.0.0", "::1") or host.startswith("127.") or host in lod_local_ips()


def lod_base(cfg: dict | None = None) -> str:
    """Address H3 Panel should call: loopback unless the plugin listens on one specific (LAN) IP."""
    cfg = cfg or lod_config()
    return f"http://127.0.0.1:{cfg.get('listen_port', 1235)}"   # the plugin always listens on loopback too


def lod_ensure(base: str, wait: float = 20) -> bool:
    """If `base` is the plugin's address and nothing answers there, start the plugin (no browser) and wait."""
    import re as _re
    import subprocess
    import sys
    import time as _t
    import urllib.request
    m = _re.match(r"https?://([^/:]+):(\d+)", base or "")
    script = _lod_dir() / "llama_on_demand.py"
    if not m or int(m.group(2)) != int(lod_config().get("listen_port", 1235)):
        return False
    host = m.group(1)
    url = f"http://{host}:{m.group(2)}/health"

    def up() -> bool:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return r.status == 200
        except Exception:  # noqa: BLE001
            return False

    if up():
        return True
    if not script.is_file() or not lod_is_local(host):
        return False                    # plugin on another LAN machine: start it there yourself
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[:-11] + "python.exe"
    if os.name == "nt":
        # Own minimized console window (like `start "llama_on_demand" /min ...`), so llama-server logs stay visible.
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7              # SW_SHOWMINNOACTIVE: minimized, does not steal focus
        subprocess.Popen([exe, str(script), "--no-browser"], cwd=str(script.parent),
                         creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si)
    else:
        subprocess.Popen([exe, str(script), "--no-browser"], cwd=str(script.parent),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = _t.time() + wait
    while _t.time() < end:
        if up():
            return True
        _t.sleep(0.5)
    return False


def _chat_direct(system: str, user: str, s: dict, images: list[str] | None = None) -> str:
    """Plain OpenAI-compatible chat call to the T8 API settings (base / model / key / extra JSON)."""
    import json as _json
    import urllib.request
    base = str(s.get("t8_api_base") or "").strip().rstrip("/")
    if not base:
        raise T8Error("t8_no_api")
    lod_ensure(base)                    # llama_on_demand plugin: start it if it is the target and not running
    url = base if base.endswith("/chat/completions") else (base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions"))
    body = {"model": s.get("t8_api_model") or "", "temperature": 0.35, "max_tokens": 8192,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": _user_content(user, images or [])}],
            # reasoning models (Qwen3/4 thinking) otherwise spend the whole budget in <think> and return empty content
            "chat_template_kwargs": {"enable_thinking": False}}
    raw = str(s.get("t8_api_extra") or "").strip()
    if raw:
        try:
            body.update(_json.loads(raw))
        except ValueError:
            raise T8Error("t8_bad_extra")
    rq = urllib.request.Request(url, data=_json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
                                headers={"Content-Type": "application/json",
                                         "Authorization": "Bearer " + (s.get("t8_api_key") or "sk-local")})
    import urllib.error
    try:
        with urllib.request.urlopen(rq, timeout=900) as r:
            data = _json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:              # show the server's reason, not just "400 Bad Request"
        detail = e.read().decode("utf-8", "replace")[:1500]
        raise T8Error("t8_http_error", f"HTTP {e.code} {url}\n{detail}") from None
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    raw_text = str(msg.get("content") or "")
    text = re.sub(r"(?s)<think>.*?</think>", "", raw_text)
    text = re.sub(r"(?s)^.*?</think>", "", text).strip()          # an unclosed/leading think block
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    if not text:
        why = ch.get("finish_reason") or "?"
        reason_len = len(str(msg.get("reasoning_content") or "")) + len(raw_text)
        raise T8Error("t8_empty_detail", f"finish_reason={why}, thinking/raw chars={reason_len}, "
                      f"max_tokens={body.get('max_tokens')}, usage={data.get('usage')}")
    return text


_IDEO_BASE = (
    "You write prompts for Ideogram 4.6 dev, a CFG-free text-to-image and image-editing model.\n"
    "Rules:\n"
    "{LANG}"
    "- Never write <Picture 1> tags or section templates. Refer to inputs by position: \"the first image\", "
    "\"the second image\", \"the third image\".\n"
    "- Any text that must appear in the image goes in double quotes, with placement, typeface weight and material "
    "(e.g. a clean black grotesque headline reading \"MILANO DESIGN WEEK\" across the top).\n"
    "- Describe only what should be in the final image: no negative phrasing like 'no blur' or 'avoid'.\n"
    "- Be concrete: subject, wardrobe, materials, lighting, lens / medium, composition. 60-140 words.\n"
)
_IDEO_TASK = {
    "inpaint": "Task: masked inpainting of the first image. Describe only what should appear inside the masked area "
               "(subject, material, pose, lighting that matches the surrounding photo); do not describe or change "
               "anything outside the mask.",
    "t2i": "Task: text-to-image. Write a vivid single-image description: subject, setting, composition, lighting, "
           "medium or lens, textures; put any visible copy in double quotes with its placement.",
    "edit": "Task: a LOCAL edit of the first image (background is locked pixel-exact afterwards). Start with a direct "
            "instruction (Replace / Change / Add / Remove ...), describe the new element precisely, then end with a "
            "sentence naming everything that stays completely unchanged (face, hair, pose, outfit, props, background).",
    "outfit": "Task: outfit transfer. The first image is the subject, the second image is the outfit. Say: Replace "
              "[current garment] on [subject] in the first image with [each garment named explicitly: top, bottom, "
              "footwear, accessories] from the second image. End with what stays completely unchanged (exact face, "
              "skin, hairstyle, jewelry, pose, props, background).",
    "sheet": "Task: update a multi-panel character turnaround sheet (first image) with the outfit from the second image. "
             "Name every garment, then describe each panel in order with strict views (Left panel: strict full-body "
             "front view facing forward. Center panel: strict full-body back view seen directly from behind, showing "
             "the back of each garment. Right panel: close-up front portrait ...). End: keep the sheet layout, "
             "backdrop and lighting identical to the first image.",
    "relight": "Task: global relight / scene change of the first image. Start with: Keep the exact same [subject, "
               "outfit, pose and framing] ..., but transform [scene] into [new setting, time, weather]; describe how "
               "the new light falls on the subject (rim light, reflections, color cast).",
    "fusion": "Task: multi-reference fusion. Say what is taken from each image (the person from the first image, the "
              "garment from the second image, the location from the third image) and write it as one natural "
              "photograph description with consistent lighting, perspective and lens.",
}


def ideogram_system_prompt(values: dict[str, Any]) -> str:
    task = str(values.get("task") or "t2i")
    n = len([p for p in (values.get("pics") or []) if p])
    lang = str(values.get("ideo_lang") or "en")
    rule = {
        "en": "- Output ONE prompt in natural, fluent English sentences only. No headings, lists, tags, JSON, markdown, "
              "or explanations. Translate any Chinese notes into English, including text that will appear in the image.\n",
        "en+zh": "- Output ONE prompt in natural, fluent English sentences only. No headings, lists, tags, JSON, markdown, "
                 "or explanations. Translate the notes into English, BUT keep every piece of text that must appear in "
                 "the image in Chinese (Traditional or Simplified exactly as the user wrote it) inside double quotes, "
                 "e.g. a bold brush-calligraphy headline reading \"青雲門\" across the top.\n",
        "zh": "- 只輸出一段提示詞，用自然流暢的中文句子（沿用使用者的繁體或簡體），不要標題、清單、標籤、JSON、markdown 或解釋。"
              "要出現在畫面上的文字一律放在雙引號內並註明位置、字體（如書法、黑體、宋體）與材質。"
              "參考圖稱為「第一張圖」「第二張圖」「第三張圖」。下列規則中的英文句型請改寫成對應的中文。\n",
    }.get(lang, "")
    return _IDEO_BASE.replace("{LANG}", rule) + _IDEO_TASK.get(task, _IDEO_TASK["t2i"]) + (f"\nThere are {n} input image(s), shown in order." if n else "")


def _use_h3_skill(mode: str, values: dict[str, Any], s: dict) -> bool:
    """official = always the MiniMax-H3 guide; t8 = always the T8 node; auto = official when the clip uses windows."""
    return str(s.get("t8_engine") or "auto") == "official"     # auto / t8 → T8 node (auto writes long clips per window)


def _h3_skill_prompt(mode: str, values: dict[str, Any], brief: str, s: dict) -> str:
    from . import h3_skill
    system, route, beats, eff = h3_skill.system_prompt(mode, values)
    if mode == "fl":
        pics = [p for p in (values.get("first"), values.get("last")) if p and Path(p).is_file()]
    else:
        pics = [p for p in (values.get("pics") or []) if p and Path(p).is_file()][:9]
    user = f"Notes:\n{brief}\n\nWrite the prompt."
    chat = (lambda sy, u: _local_chat(sy, u, s, pics)) if s.get("t8_source") == "local" \
        else (lambda sy, u: _chat_direct(sy, u, s, pics))
    with _LOCK:
        text = h3_skill.clean(chat(system, user))
        errs = h3_skill.validate(text, route, beats, eff)
        if errs:                                     # one repair pass, as the official loader does
            text2 = h3_skill.clean(chat(system, user + "\n\n" + text + "\n\n" + h3_skill.repair_note(errs, route, beats, eff)))
            if len(h3_skill.validate(text2, route, beats, eff)) < len(errs):
                text = text2
    return text


def enhance(mode: str, values: dict[str, Any], s: dict) -> str:
    """mode = img / t2v / fl / ref (the H3 Panel tabs). Returns the enhanced prompt text."""
    brief = str(values.get("prompt") or "").strip()
    if not brief:
        raise T8Error("err_prompt")
    if s.get("t8_source") != "local":
        lod_ensure(str(s.get("t8_api_base") or ""))      # T8 node / direct API may point at llama_on_demand
    if mode == "ideo":
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:3]
        user = f"Notes: {brief}\nWrite the prompt."
        with _LOCK:
            if s.get("t8_source") == "local":
                return _local_chat(ideogram_system_prompt(values), user, s, pics)
            return _chat_direct(ideogram_system_prompt(values), user, s, pics)
    if mode in ("t2v", "fl", "ref") and _use_h3_skill(mode, values, s):
        return _h3_skill_prompt(mode, values, brief, s)
    if mode == "img" and _use_h3_skill(mode, values, s):       # official: H3-Image caption rules (Studio)
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:9]
        lang = {"中文": "Traditional Chinese", "English": "English"}.get(str(s.get("t8_language") or ""), "")
        sysp = h3_image_system_prompt(values, lang)
        user = f"Notes: {brief}\nWrite the caption."
        with _LOCK:
            out = _local_chat(sysp, user, s, pics) if s.get("t8_source") == "local" else _chat_direct(sysp, user, s, pics)
        return re.sub(r"(?s)<think>.*?</think>|^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
    if mode == "dub":
        strip = _guide_strip({"guide": values.get("dub_video")}, s) if values.get("dub_video") else ""
        user = f"Notes: {brief}\nWrite the dubbing prompt."
        try:
            with _LOCK:
                imgs = [strip] if strip else []
                out = _local_chat(DUB_SYS, user, s, imgs) if s.get("t8_source") == "local" \
                    else _chat_direct(DUB_SYS, user, s, imgs)
        finally:
            if strip:
                Path(strip).unlink(missing_ok=True)
        return re.sub(r"(?s)<think>.*?</think>|^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
    if mode == "remake" and values.get("variant", "swap") == "swap":
        return _swap_prompt(values, brief, s)
    if mode == "remake":
        # Viggle swap / edit: Tela-H3-Studio v0.4.8 system prompts, not the T8 node (T8 only knows generation tasks).
        # API → straight call; local → on-demand llama-server with the same GGUF / mmproj / args.
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:9]
        user = f"Notes: {brief}\nWrite the prompt."
        with _LOCK:
            if s.get("t8_source") == "local":
                return _local_chat(remake_system_prompt(values), user, s, pics)
            return _chat_direct(remake_system_prompt(values), user, s, pics)
    with _LOCK:
        _CUR.clear()
        _CUR.update(s)
        _CUR["_extra_body"] = None
        raw = str(s.get("t8_api_extra") or "").strip()
        if raw and s.get("t8_source") != "local":
            import json as _json
            try:
                val = _json.loads(raw)
            except ValueError:
                raise T8Error("t8_bad_extra")
            if not isinstance(val, dict):
                raise T8Error("t8_bad_extra")
            _CUR["_extra_body"] = val
            _install_extra_body()
        mods = _boot(s)
        prov = _provider(s, mods)
        lang = s.get("t8_language") or "中文"
        seed = int(s.get("t8_seed") or 0)
        if mode == "img":
            h3i, c = mods["h3i"], mods["h3i_c"]
            if h3i is None:
                raise T8Error("t8_no_image")
            pics = values.get("pics") or []
            out = _call(h3i.MiniMaxH3ImagePromptEnhancer.execute, prompt=brief,
                        task_type=c.EDIT if pics else c.T2I, aspect_ratio=values.get("ratio") or "auto",
                        reference_images=_refs(pics, int(getattr(h3i, "MAX_IMAGES", 16))) if pics else None,
                        target_words=0, max_corrections=1, seed=seed, **prov)
            return str(tuple(out)[0]).strip()
        h3 = mods["h3"]
        labels = h3.TASK_TYPE_LABELS
        if mode == "fl":
            key = "FL2VA" if values.get("first") and values.get("last") else ("L2VA" if values.get("last") else "I2VA")
        else:
            key = VIDEO_TASK.get(mode, "T2VA")
        kw = dict(prompt=brief, task_type=labels.get(key, key), duration_seconds=max(1, round(float(values.get("seconds") or 5) or 5)),
                  rewrite_mode=s.get("t8_rewrite") or "balanced", description_word_target=0, output_language=lang, seed=seed)
        if mode == "fl":
            if values.get("first"):
                kw["first_frame"] = _image(values["first"])
            if values.get("last"):
                kw["last_frame"] = _image(values["last"])
        if mode == "remake":                       # Viggle Remake = reference generation on a guide video
            pics = values.get("pics") or []
            if pics:                               # T8's Ref2VA refuses to run without a picture
                kw["task_type"] = labels.get("Ref2VA", "Ref2VA")
                kw["reference_images"] = _refs(pics, 9)
            else:                                  # edit / RefMod-only swap: text rewrite with the same rules
                kw["task_type"] = labels.get("T2VA", "T2VA")
            kw["reference_context"] = remake_system_prompt(values)          # same rules as the API path
        if mode == "ref":
            kw["reference_images"] = _refs(values.get("pics") or [], 9)
            if values.get("video"):
                kw["reference_context"] = "<Video 1> 是動作參考影片 / motion reference video."
        if mode in ("t2v", "fl", "ref") and str(s.get("t8_engine") or "auto") == "auto":
            from . import h3_skill
            if h3_skill.plan_windows(values)[1] >= 2:
                return _t8_long(h3, kw, prov, values, brief, seed)
        out = _call(h3.MiniMaxH3PromptEnhancer.execute, **kw, **prov)
        return str(tuple(out)[0]).strip()


# ---------------------------------------------------------------- long video through the T8 node (as T8 Prompt Studio)
# One T8 call per tela context window, with the story so far + the previous window's end state, then joined with ||.
_LV_HEADERS = ("subject_definitions:", "summary:", "retention_analysis:", "detailed_description:",
               "overall_soundscape:", "non_diegetic_music:", "integrated_multimodal_description:")


def _lv_sections(text: str) -> tuple[dict, str]:
    text = re.sub(r"^```\w*\s*|\s*```$", "", (text or "").strip())
    pat = re.compile(r"^(%s)\s*" % "|".join(re.escape(h) for h in _LV_HEADERS), re.M)
    parts, out = pat.split(text), {}
    for i in range(1, len(parts) - 1, 2):
        out[parts[i].strip()] = parts[i + 1].strip()
    return out, text


def _lv_ts(frames: int) -> str:
    sec = frames / 24
    return f"{int(sec // 60):02d}:{sec % 60:04.1f}"


def _t8_long(h3, kw: dict, prov: dict, values: dict, brief: str, seed: int) -> str:
    from . import core
    total = core.frames_for(float(values.get("seconds") or 5))
    wf = int(str(values.get("window")) if str(values.get("window")).isdigit() else 141)
    stride = wf - 22
    n = 1 + -(-(total - wf) // stride)
    wins = [(min(i * stride, max(0, total - wf)), min(total, min(i * stride, max(0, total - wf)) + wf)) for i in range(n)]
    segs, summaries, subject_defs, last_tail = [], [], "", ""
    for i, (a, b) in enumerate(wins):
        memory = [f"part {j + 1} ({_lv_ts(wins[j][0])}–{_lv_ts(wins[j][1])}): {summaries[j]}" for j in range(len(summaries))][-6:]
        ctx = [f"[Instruction, do not copy into the output] Long single-take video split into {n} context windows of "
               f"{wf / 24:.1f} seconds for tela; you are writing part {i + 1} of {n} "
               f"(story time {_lv_ts(a)}–{_lv_ts(b)} of {_lv_ts(total)}). Write ONLY this part as a complete prompt with every "
               "section. Start the description with [Shot 1] (no timestamp); times inside this part start at 0. Never write "
               "window numbers, part numbers or time ranges like '@15-30s' in the prompt. 3–5 causal action beats, no "
               "resolution or aspect ratio, no hard cut to another scene."]
        if memory:
            ctx.append("Story so far (earlier windows, oldest first):\n" + "\n".join(memory))
        if last_tail:
            ctx.append("The previous window ended in this exact state; start this window from it "
                       "(pose, position, props, camera distance):\n" + last_tail)
        ctx.append("Dialogue, if any: about 2–3 words per second of this part, with (S1) and <d>[Language] ... </d>; "
                   "never split one sentence across parts.")
        if i > 0:
            ctx.append("Do not write any alignment / first-frame note line; start directly with the first section header.")
        ctx.append("End this window on a calm, stable state (not the peak of an action) so the 22-frame overlap blends cleanly."
                   if i < n - 1 else "This is the final window: bring the action to a natural ending.")
        hard = ""
        if subject_defs:
            hard = ("Copy this subject_definitions block verbatim, character for character, and list every subject even "
                    "if absent in this window:\n" + subject_defs)
        kwi = dict(kw, prompt=f"{brief}\n\n" + "\n\n".join(ctx), duration_seconds=max(1, round(wf / 24)),
                   seed=int(seed or 0) + i, constraints=hard)
        if i > 0:                                    # first / last frame only anchor the ends of the whole clip
            kwi.pop("first_frame", None)
        if i < n - 1:
            kwi.pop("last_frame", None)
        out = _call(h3.MiniMaxH3PromptEnhancer.execute, **kwi, **prov)
        text = str(tuple(out)[0] if isinstance(out, (tuple, list)) else out).strip()
        text = re.sub(r"(?im)^\s*(window|part)\s*\d+[^\n]*\n", "", text)
        secs, clean = _lv_sections(text)
        if i == 0:
            subject_defs = secs.get("subject_definitions:", "")
        elif subject_defs and "subject_definitions:" in secs:      # every window keeps window 1's definitions verbatim
            clean = re.sub(r"(^subject_definitions:\s*\n?)(.*?)(?=^summary:)", lambda m: m.group(1) + subject_defs + "\n\n",
                           clean, count=1, flags=re.M | re.S)
        if i > 0:                                    # alignment line stays in window 1 only
            m = re.search(r"^(%s)" % "|".join(re.escape(x) for x in _LV_HEADERS), clean, re.M)
            clean = clean[m.start():] if m else clean
        segs.append(clean)
        summaries.append((secs.get("summary:") or secs.get("integrated_multimodal_description:", "")[:400]).replace("\n", " "))
        desc = secs.get("detailed_description:") or secs.get("integrated_multimodal_description:") or clean
        last_tail = " ".join(re.split(r"(?<=[.!?。！？])\s+", desc.strip())[-2:])
    return "\n||\n".join(segs)


def node_info(s: dict) -> str:
    try:
        mods = _boot(s)
    except T8Error as e:
        return str(e)
    h3 = mods["h3"]
    ver = getattr(h3, "NODE_VERSION", "") or getattr(h3, "__version__", "")
    return f"T8: {_BOOTED['dir']} {ver}  (H3 Image: {'OK' if mods['h3i'] else '—'})"
