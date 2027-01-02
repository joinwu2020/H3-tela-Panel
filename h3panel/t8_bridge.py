# -*- coding: utf-8 -*-
"""Prompt enhancement through the T8 ComfyUI node (comfyui-minimax-h3-prompt-enhancer-T8), without ComfyUI.

Same approach as T8 Prompt Studio's t8_boot.py: install tiny ComfyUI stand-ins, then import the node's
modules from its folder and call MiniMaxH3PromptEnhancer / MiniMaxH3ImagePromptEnhancer directly.
The node code is read from your node folder at run time (never copied), so `git pull` there updates it.

LLM source: any OpenAI-compatible URL (llama_on_demand plugin for local GGUF, LM Studio, NVIDIA…).
Local model loading / unloading is configured in llama_on_demand, not here.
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
    _BOOTED["dir"] = node_dir
    return _MODS



def _install_extra_body() -> None:
    """Merge Settings → extra request JSON into every chat request the node sends (API mode)."""
    import requests
    if getattr(requests.Session.request, "_h3panel", False):
        return
    orig = requests.Session.request

    def request(self, method, url, *args, **kwargs):
        extra = _CUR.get("_extra_body")
        body = kwargs.get("json")
        if str(method).upper() == "POST" and isinstance(body, dict) and "messages" in body:
            merged = dict(body)
            if is_local_url(url):
                # local llama.cpp (llama_on_demand…): a thinking model (Qwen3/4) otherwise spends the whole budget
                # in <think> and the node gets "LLM output was interrupted: length"; also give the answer room
                merged.setdefault("chat_template_kwargs", {"enable_thinking": False})
                if "max_tokens" not in merged and "max_completion_tokens" not in merged:
                    merged["max_tokens"] = 16384
            for k, v in (extra or {}).items():
                merged[k] = {**merged[k], **v} if isinstance(v, dict) and isinstance(merged.get(k), dict) else v
            kwargs["json"] = merged
        return orig(self, method, url, *args, **kwargs)

    request._h3panel = True
    requests.Session.request = request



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
    base = str(s.get("t8_api_base") or "").strip()
    if not base:
        raise T8Error("t8_no_api")
    return {"api_mode": h3.OPENAI_API_MODE, "openai_base_url": chat_url(base), "custom_model": s.get("t8_api_model") or "",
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
    "Look at the picture of a character who is going to appear in a video. Answer with one JSON object and nothing else:\n"
    '{"look": "...", "kind": "...", "sheet": true or false}\n'
    "look: about 30 English words that would let someone recognise the character: apparent age and sex, hair or headgear, "
    "clothes from top to bottom with their colours, things worn or carried, build. For a drawn or modelled figure, also "
    "its proportions and the way it is rendered. Leave out the backdrop and any tag in angle brackets.\n"
    "kind: realistic for a photographed person, anime for a drawing, cartoon_3d for a modelled cartoon or mascot.\n"
    "sheet: true when the picture shows the same character more than once, from different sides.")
_TARGET_SYS = (
    "The picture is a contact sheet of a video, in time order. One performer in it is going to be exchanged. "
    "Answer with one JSON object and nothing else:\n"
    '{"who": "..."}\n'
    "who: a few English words, starting without the / a / an, that tell this performer apart from the others by "
    "clothing, colour or place in the frame. Use an empty string when there is only one person.")


def _json_reply(text: str) -> dict:
    import json as _json
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return _json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def _guide_strip(values: dict[str, Any], s: dict) -> str:
    """Time-ordered contact sheet of the guide (1 / 6 / 9 / 12 frames) → JPEG."""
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
    stamps = [start + dur * (i + 0.5) / n for i in range(n)]              # the middle of n equal parts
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


def _yes(x: Any) -> bool:
    return str(x).strip().lower() in ("true", "yes", "1")


def _kind(answer: dict, values: dict[str, Any]) -> str:
    from . import core as _core
    kind = str(answer.get("kind") or values.get("char_type") or "").lower()
    return kind if kind in _core.KIND_OF_FIGURE else "realistic"


def _swap_prompt(values: dict[str, Any], brief: str, s: dict) -> str:
    """The vision model looks at the guide frames (WHO is replaced) and at the
    character picture (WHO replaces them), then both answers go into the swap template. RefMod-only: the notes
    you typed describe the new character."""
    from . import core as _core
    pics = [p for p in (values.get("pics") or []) if Path(p).is_file()]
    strip = _guide_strip(values, s)

    def work(chat) -> str:
        if values.get("prompt_style") == "h3_6section" and (pics or strip):
            return _six_swap(values, brief, s, pics, strip, chat)
        role = _json_reply(chat(_ROLE_SYS, "Who is this?", [pics[0]])) if pics else {}
        target = _json_reply(chat(_TARGET_SYS, "Which performer is exchanged?", [strip])) if strip else {}
        audio = values.get("audio") or "auto"
        return _core.swap_prompt_template(
            "; ".join(x for x in (str(role.get("look") or "").strip(), brief) if x),
            char_type=_kind(role, values), style=values.get("prompt_style") or "concise",
            keep_audio=audio in ("auto", "forced"), extra_count=max(0, len(pics) - 1),
            target_desc=re.sub(r"^(the|a|an)\s+", "", str(target.get("who") or "").strip(), flags=re.I),
            turnaround=_yes(role.get("sheet")))

    try:
        with _LOCK:
            return work(lambda system, user, images=(): _chat_direct(system, user, s, list(images)))
    finally:
        if strip:
            Path(strip).unlink(missing_ok=True)


# ---------------- Viggle swap, six H3 sections: one look at the picture(s) and the contact sheet, then plain assembly
_SIX_SYS = (
    "You prepare a character exchange in a video. You see {n} picture(s) of the new character and, as the last image, a "
    "contact sheet of <Video 1> read row by row in time order. Answer with one JSON object and nothing else:\n"
    '{{"look": "", "kind": "", "sheet": false, "who": "", "medium": "", "place": "", '
    '"shots": [{{"view": "", "move": "", "act": "", "heard": ""}}], "ambience": "", "music": ""}}\n'
    "All values in English.\n"
    "look: about 30 words on face, hair, clothes and accessories, taken from the first picture alone.\n"
    "kind: realistic, anime or cartoon_3d. sheet: true when the first picture shows several views of one character.\n"
    "who: a few words for the performer to exchange when several people are on screen, otherwise empty.\n"
    "medium: how the video looks as a medium, for example live-action film. place: its location and light.\n"
    "shots: one entry per camera shot, four at most. view = shot size and angle, move = camera movement, act = what the "
    "performer does and when, heard = sounds of that moment. Say only 'the performer' in act: the old performer's face and "
    "clothes are going to disappear.\n"
    "ambience: the background sound in a few words. music: background music you are told about, otherwise N/A.")
_OLD_LOOK = re.compile(r"\b(?:mannequin|dummy|original (?:actor|performer)|source (?:actor|performer))\b|假人|白模|灰模|原演員|原演员", re.I)


def _line(value: Any) -> str:
    """One tidy phrase without the sentences that talk about the old performer or a stand-in figure."""
    kept = [x for x in re.split(r"(?<=[.!?。！？])\s+", " ".join(str(value or "").split())) if not _OLD_LOOK.search(x)]
    return " ".join(kept).strip().rstrip(".,;:")


def compose_six_section(an: dict, pic_count: int, *, keep_audio: bool = True, char_type: str = "realistic",
                        turnaround: bool = False, note: str = "") -> str:
    """The six-section swap prompt with the shots the vision model saw: the template of core.swap_prompt_template,
    its general description replaced by one entry per shot."""
    from . import core as _core
    base = _core.swap_prompt_template(_line(an.get("look")), char_type=char_type, style="h3_6section", keep_audio=keep_audio,
                                      extra_count=pic_count - 1, turnaround=turnaround, target_desc=_line(an.get("who")))
    before, rest = base.split("detailed_description:\n")
    general, after = rest.split("\n\noverall_soundscape:\n")
    sound, _ = after.split("\n\nnon_diegetic_music:\n")
    shots = [x for x in an.get("shots") or [] if isinstance(x, dict)][:4]
    lines = []
    for i, sh in enumerate(shots, 1):
        act = re.sub(r"\bthe performer\b", "<Subject 1>", _line(sh.get("act")), flags=re.I)
        said = [_line(sh.get("view")), _line(sh.get("move")), act or "<Subject 1> repeats the performance of <Video 1>", _line(sh.get("heard"))]
        lines.append(f"[Shot {i}] " + " ".join(f"{x[0].upper()}{x[1:]}." for x in said if x))
    if not lines:
        lines = [general]
    opening = [f"The look is {_line(an.get('medium'))}." if _line(an.get("medium")) else "",
               f"The place: {_line(an.get('place'))}." if _line(an.get("place")) else "",
               f"{' '.join(note.split()).rstrip('.')}." if (note or "").strip() else ""]
    lines[0] = " ".join([lines[0], *(x for x in opening if x)])
    if len(shots) > 1:
        before = before.replace("(throughout [Shot 1])", f"(throughout [Shot 1] to [Shot {len(shots)}])")
    music = _line(an.get("music"))
    heard = _line(an.get("ambience"))
    if heard:
        sound = f"{sound} {heard[0].upper()}{heard[1:]}."
    return (before + "detailed_description:\n" + "\n".join(lines) + "\n\noverall_soundscape:\n" + sound
            + "\n\nnon_diegetic_music:\n" + (music if music and not re.match(r"n\s*/?\s*a\b|none\b", music, re.I) else "N/A"))


def _six_swap(values: dict[str, Any], brief: str, s: dict, pics: list[str], strip: str, chat) -> str:
    pics = pics[:7]
    an = _json_reply(chat(_SIX_SYS.format(n=len(pics)), f"Wishes of the user: {brief}" if brief else "Please fill in the object.",
                          pics + ([strip] if strip else [])))
    return compose_six_section(an, max(1, len(pics)), keep_audio=(values.get("audio") or "auto") in ("auto", "forced"),
                               char_type=_kind(an, values), turnaround=_yes(an.get("sheet")), note=brief)


# ---------------- H3-Image: one caption of a finished still
def h3_image_system_prompt(values: dict[str, Any], lang: str = "") -> str:
    pics = [p for p in (values.get("pics") or []) if p]
    if values.get("canvas") or values.get("mask"):
        job = ("Part of an existing picture is repainted. Say what the marked area looks like when it is done, and let its "
               "perspective, light, colour and grain match the surroundings.")
    elif pics:
        names = ", ".join(f"<Picture {i}>" for i in range(1, len(pics) + 1))
        job = (f"The user attached {names}. Name the picture wherever something is taken from it, and use only these names. "
               "A sheet with several views stands for one character, who appears once.")
    else:
        job = "There is no attached picture. Work the user's idea out into 60 to 180 words, more for a poster or a sheet full of text."
    ratio = str(values.get("ratio") or "").strip()
    rules = [
        "Write as if the picture already existed and you were describing it to someone who has to paint it: flowing, concrete prose about one image, not orders.",
        "Scene with people: who they are, which way they face as seen from the camera, pose, what the hands touch, cloth and other materials, the place, where the light comes from, lens and depth.",
        "Poster, sheet, interface or packaging: go through the layout in reading order, with title, main image, small texts, colours and the areas left free.",
        "Lettering the user asks for goes in quotation marks, letter for letter, with its position.",
        "Keep the number of figures and left, right, front and back as the user gave them.",
        "Say what is there instead of what is missing. Leave out praise such as 'masterpiece' or '8k' and leave out pixel sizes.",
    ]
    if ratio and ratio.lower() not in ("auto", "custom"):
        rules.append(f"The arrangement has to suit a {ratio} format; the numbers stay out of the text.")
    rules.append("Answer in the language of the user's notes; quoted lettering stays as it is."
                 + (f" Without notes, answer in {lang}." if lang else ""))
    rules.append("Return the caption alone, as plain text in one piece, without headings, JSON or remarks.")
    return "You write picture captions for the image model MiniMax-H3-Image.\n" + job + "\n" + "\n".join(f"- {x}" for x in rules)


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


def _edit_paragraph(text: str) -> str:
    """Viggle edit answer → one clean paragraph (drops fences, headers and the old text the model echoed back)."""
    t = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    hit = next((p for p in paras if p.lstrip().startswith("Edit <Video 1>")), None)
    if hit is not None:                                   # the answer itself; anything after it is echo
        return " ".join(hit.split())
    head = re.compile(r"(?im)^(subject_definitions|summary|retention_analysis|detailed_description|"
                      r"overall_soundscape|non_diegetic_music|integrated_multimodal_description)\s*:")
    keep = [p for p in paras if not head.search(p)]
    return " ".join(" ".join(keep).split())


def remake_system_prompt(values: dict[str, Any]) -> str:
    """Rules for rewriting a Viggle Remake prompt (swap or edit) from the user's notes."""
    from . import core as _core
    pics = values.get("pics") or []
    more = " and ".join(f"<Picture {i}>" for i in range(2, len(pics) + 1))
    if values.get("variant") == "edit":
        rules = ["Write a single English paragraph of 50 to 120 words that begins with 'Edit <Video 1>:'.",
                 "First say precisely what is altered. Then say that the people, their movement and timing, the camera, the "
                 "framing, the light and the place remain those of <Video 1>, apart from what the user wants altered.",
                 "The notes may be an older prompt with headings such as subject_definitions: or summary:. Take only the "
                 "wish out of it and use fresh sentences of your own."]
        if pics:
            rules.append("The altered part follows <Picture 1> exactly; refer to the picture instead of describing it."
                         + (f" Further details of it are in {more}." if more else ""))
        rules += ["Describe what is to be seen, in positive terms.", "Return the paragraph alone, as plain text."]
        return "You turn a user's notes into the prompt of a video edit with Viggle Remake.\n" + "\n".join(f"- {x}" for x in rules)
    noun, traits = _core.KIND_OF_FIGURE.get(values.get("char_type") or "", _core.KIND_OF_FIGURE["realistic"])
    rules = [f"The {noun} in <Picture 1> takes the part of the leading performer of <Video 1>; {traits} come from <Picture 1>.",
             "Movement, timing, place, light and camera are those of <Video 1>."]
    if more:
        rules.append(f"Further details of the character are in {more}.")
    if values.get("prompt_style") == "h3_6section":
        rules.append("Use the English six-section layout of MiniMax-H3 Ref2VA, each heading on a line of its own followed by a "
                     "colon: subject_definitions, summary, retention_analysis, detailed_description, overall_soundscape, "
                     "non_diegetic_music. The new character is <Subject 1>.")
    else:
        rules.append("Write a single English paragraph that begins with 'Swap the leading performer of <Video 1> for'.")
    rules.append("Return the prompt alone, as plain text.")
    return "You turn a user's notes into the prompt of a character swap with Viggle Remake.\n" + "\n".join(f"- {x}" for x in rules)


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


def chat_url(base: str) -> str:
    """OpenAI-compatible chat URL from what the user typed, for http and https alike:
      http://127.0.0.1:1235               → …/v1/chat/completions      (llama_on_demand, LM Studio, llama-server)
      https://api.openai.com/v1           → …/v1/chat/completions      (GPT)
      https://api.anthropic.com/v1        → …/v1/chat/completions      (Claude, OpenAI-compatible endpoint)
      https://generativelanguage.googleapis.com/v1beta/openai → …/v1beta/openai/chat/completions (Gemini)
      a full …/chat/completions URL is kept as is."""
    from urllib.parse import urlsplit, urlunsplit
    b = str(base or "").strip().rstrip("/")
    u = urlsplit(b)
    if u.scheme.lower() not in ("http", "https") or not u.netloc:
        raise T8Error("t8_bad_url")
    path = u.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path = (path or "/v1") + "/chat/completions"
    return urlunsplit((u.scheme.lower(), u.netloc, path, u.query, ""))


def is_local_url(url: str) -> bool:
    """127.x / localhost / LAN (10.x, 192.168.x, 172.16-31.x) / *.local → a local server (llama_on_demand…)."""
    from urllib.parse import urlsplit
    host = (urlsplit(str(url or "")).hostname or "").lower()
    if lod_is_local(host) or host.endswith(".local") or host.startswith(("10.", "192.168.")):
        return True
    parts = host.split(".")
    return len(parts) == 4 and parts[0] == "172" and parts[1].isdigit() and 16 <= int(parts[1]) <= 31


def _chat_direct(system: str, user: str, s: dict, images: list[str] | None = None) -> str:
    """Plain OpenAI-compatible chat call to the T8 API settings (base / model / key / extra JSON)."""
    import json as _json
    import urllib.request
    base = str(s.get("t8_api_base") or "").strip().rstrip("/")
    if not base:
        raise T8Error("t8_no_api")
    lod_ensure(base)                    # llama_on_demand plugin: start it if it is the target and not running
    url = chat_url(base)
    local = is_local_url(url)
    key = str(s.get("t8_api_key") or "").strip()
    if not key and not local:
        raise T8Error("t8_need_key")                 # GPT / Gemini / Claude… always need a key
    model = str(s.get("t8_api_model") or "").strip()
    if not model and not local:
        raise T8Error("t8_need_model")
    body = {"model": model, "temperature": 0.35, "max_tokens": 8192,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": _user_content(user, images or [])}]}
    if local:      # llama.cpp only: Qwen3/4 thinking otherwise spends the whole budget in <think> (cloud APIs reject it)
        body["chat_template_kwargs"] = {"enable_thinking": False}
    from urllib.parse import urlsplit
    if urlsplit(url).hostname == "api.openai.com" and re.match(r"^(?:gpt-[5-9]|o[1-9])", model):
        body["max_completion_tokens"] = body.pop("max_tokens")         # GPT-5 / o-series
        body.pop("temperature", None)
    raw = str(s.get("t8_api_extra") or "").strip()
    if raw:
        try:
            body.update(_json.loads(raw))
        except ValueError:
            raise T8Error("t8_bad_extra")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + (key or "sk-local")}
    if "anthropic.com" in url:
        headers["x-api-key"] = key
    import urllib.error
    data: dict = {}
    for _ in range(4):        # adapt once per option the provider rejects
        rq = urllib.request.Request(url, data=_json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
                                    headers=headers)
        try:
            with urllib.request.urlopen(rq, timeout=900) as r:
                data = _json.loads(r.read().decode("utf-8", "replace"))
            break
        except urllib.error.HTTPError as e:          # show the server's reason, not just "400 Bad Request"
            detail = e.read().decode("utf-8", "replace")[:1500]
            low = detail.lower()
            if e.code in (400, 422):
                if "max_tokens" in body and "max_completion_tokens" in low:
                    body["max_completion_tokens"] = body.pop("max_tokens")
                    continue
                if "temperature" in body and "temperature" in low:
                    body.pop("temperature")
                    continue
                if "chat_template_kwargs" in body and any(w in low for w in ("chat_template_kwargs", "unrecognized",
                                                                              "unknown", "extra")):
                    body.pop("chat_template_kwargs")
                    continue
            raise T8Error("t8_http_error", f"HTTP {e.code} {url}\n{detail}") from None
        except urllib.error.URLError as e:
            raise T8Error("t8_http_error", f"{url}\n{e.reason}") from None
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
    """official = always tela's guide; t8 = always the T8 node; auto = official when the clip uses windows."""
    eng = str(s.get("t8_engine") or "auto")
    if eng == "official" or (mode == "fl" and eng != "t8"):   # first / last frame: tela's own keyframe format
        return True
    # auto without a T8 node installed → plain API with tela's MiniMax-H3 guide (T8 is optional)
    return eng == "auto" and not find_node_dir(s)


def _h3_skill_prompt(mode: str, values: dict[str, Any], brief: str, s: dict) -> str:
    from . import h3_skill
    system, route, beats, eff = h3_skill.system_prompt(mode, values)
    if mode == "fl":
        pics = [p for p in (values.get("first"), values.get("last")) if p and Path(p).is_file()]
    else:
        pics = [p for p in (values.get("pics") or []) if p and Path(p).is_file()][:9]
    user = f"Notes:\n{brief}\n\nWrite the prompt."
    chat = lambda sy, u: _chat_direct(sy, u, s, pics)  # noqa: E731
    with _LOCK:
        text = h3_skill.clean(chat(system, user))
        errs = h3_skill.validate(text, route, beats, eff)
        if errs:                                     # one repair pass
            text2 = h3_skill.clean(chat(system, user + "\n\n" + text + "\n\n" + h3_skill.repair_note(errs, route, beats, eff)))
            if len(h3_skill.validate(text2, route, beats, eff)) < len(errs):
                text = text2
    return text


def enhance(mode: str, values: dict[str, Any], s: dict) -> str:
    """Enhance through the chosen engine; when the T8 node's LLM call is cut off (finish_reason=length, the old
    'LLM output was interrupted: length'), redo it once straight through the API with the official rules."""
    try:
        return _enhance(mode, values, s)
    except Exception as e:  # noqa: BLE001
        cut = type(e).__name__ == "ChatCompletionTruncatedError" or "interrupted: length" in str(e)
        if not cut or mode not in ("img", "t2v", "fl", "ref") or str(s.get("t8_engine") or "auto") == "official":
            raise
        return _enhance(mode, values, dict(s, t8_engine="official"))


def _enhance(mode: str, values: dict[str, Any], s: dict) -> str:
    """mode = img / t2v / fl / ref (the H3 Panel tabs). Returns the enhanced prompt text."""
    brief = str(values.get("prompt") or "").strip()
    if not brief:
        raise T8Error("err_prompt")
    lod_ensure(str(s.get("t8_api_base") or ""))      # T8 node / direct API may point at llama_on_demand
    if mode == "ideo":
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:3]
        user = f"Notes: {brief}\nWrite the prompt."
        with _LOCK:
            return _chat_direct(ideogram_system_prompt(values), user, s, pics)
    if mode == "magi2":
        from . import magi2
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:9]
        with _LOCK:
            return magi2.enhance(values, brief, lambda sy, u: _chat_direct(sy, u, s, pics), str(s.get("t8_language") or "中文"))
    if mode in ("t2v", "fl", "ref") and _use_h3_skill(mode, values, s):
        return _h3_skill_prompt(mode, values, brief, s)
    if mode == "img" and _use_h3_skill(mode, values, s):       # caption rules for H3-Image
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:9]
        lang = {"中文": "Traditional Chinese", "English": "English"}.get(str(s.get("t8_language") or ""), "")
        sysp = h3_image_system_prompt(values, lang)
        user = f"Notes: {brief}\nWrite the caption."
        with _LOCK:
            out = _chat_direct(sysp, user, s, pics)
        return re.sub(r"(?s)<think>.*?</think>|^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
    if mode == "dub":
        strip = _guide_strip({"guide": values.get("dub_video")}, s) if values.get("dub_video") else ""
        user = f"Notes: {brief}\nWrite the dubbing prompt."
        try:
            with _LOCK:
                imgs = [strip] if strip else []
                out = _chat_direct(DUB_SYS, user, s, imgs)
        finally:
            if strip:
                Path(strip).unlink(missing_ok=True)
        return re.sub(r"(?s)<think>.*?</think>|^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
    if mode == "remake" and values.get("variant", "swap") == "swap":
        return _swap_prompt(values, brief, s)
    if mode == "remake":
        # Viggle swap / edit: own system prompts, not the T8 node (T8 only knows generation tasks).
        pics = [p for p in (values.get("pics") or []) if Path(p).is_file()][:9]
        user = (f"User text (intent only; rewrite, do not copy):\n<<<\n{brief}\n>>>\nWrite the prompt."
                if values.get("variant") == "edit" else f"Notes: {brief}\nWrite the prompt.")
        with _LOCK:
            out = _chat_direct(remake_system_prompt(values), user, s, pics)
            if values.get("variant") == "edit":
                out = _edit_paragraph(out)
                if not out or re.search(r"(?im)^(subject_definitions|summary|retention_analysis|detailed_description)\s*:", out):
                    out = _edit_paragraph(_chat_direct(remake_system_prompt(values), user + (
                        "\nYour last answer kept the old format. Write ONE new paragraph starting with "
                        "'Edit <Video 1>:' and nothing else."), s, pics))
            return out
    with _LOCK:
        _CUR.clear()
        _CUR.update(s)
        _CUR["_extra_body"] = None
        raw = str(s.get("t8_api_extra") or "").strip()
        if raw and True:
            import json as _json
            try:
                val = _json.loads(raw)
            except ValueError:
                raise T8Error("t8_bad_extra")
            if not isinstance(val, dict):
                raise T8Error("t8_bad_extra")
            _CUR["_extra_body"] = val
            _install_extra_body()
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
                        task_type=c.EDIT if pics else c.T2I, 
                        aspect_ratio=values["ratio"] if values.get("ratio") in ("3:4", "4:3", "1:1", "9:16", "16:9") else "auto",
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
    total = core.form_frames(values)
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
