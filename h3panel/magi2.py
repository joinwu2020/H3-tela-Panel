# -*- coding: utf-8 -*-
"""MAGI-2 482B (tela 0.6.4): which files it needs, the render flags, and its prompt rules.
Flags follow docs/cli.md and skills/tela/models/magi2.md of tela, prompts docs/MAGI2_PROMPT_GUIDE.md."""
from __future__ import annotations

import io
import json
import os
import pickle
import re
import struct
import time
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import core

GUIDE_URL = "https://raw.githubusercontent.com/sfumato-ai/tela/main/docs/MAGI2_PROMPT_GUIDE.md"
INDEX = "model.safetensors.index.json"
SIZES = {"540p": {"16:9": "896x512", "9:16": "512x896", "4:3": "832x624", "3:4": "624x832", "1:1": "720x720", "21:9": "1120x480"},
         "720p": {"16:9": "1280x720", "9:16": "720x1280", "4:3": "1120x832", "3:4": "832x1120", "1:1": "960x960", "21:9": "1472x640"}}


# ---------------------------------------------------------------- files
def _walk(root: Path, depth: int = 4):
    """Files below root, a few folders deep (the user may point at a whole drive)."""
    if not root.is_dir():
        return
    base = len(root.parts)
    for d, dirs, files in os.walk(root):
        here = Path(d)
        dirs[:] = [] if len(here.parts) - base >= depth else sorted(x for x in dirs if not x.startswith((".", "$")))
        for f in sorted(files):
            yield here / f


def home(own: str = "") -> list[Path]:
    """MAGI-2 lives on its own: the folder chosen in the tab, or tela's standard place. The H3 model folder is not read."""
    if own:
        return [Path(own)]
    t = Path(os.environ.get("TELA_MODELS") or Path.home() / ".tela" / "models")
    return [t / "magi2", *(t / x for x in ("diffusion_models", "text_encoders", "vae", "loras"))]


def _files(own: str) -> list[Path]:
    return list(dict.fromkeys(p for r in home(own) for p in _walk(r)))


def models(own: str = "") -> list[str]:
    """Index files of the MAGI-2 checkpoints (41 parts in one folder; tela's own ones carry the audio statistics)."""
    return [str(p) for p in _files(own) if p.name == INDEX and (p.parent / "audio_latent_stats.safetensors").is_file()]


def loras(own: str = "") -> dict[str, str]:
    """Name shown → file: MAGI-2 LoRAs in the same folder."""
    return {p.name: str(p) for p in _files(own) if p.suffix == ".safetensors" and re.search(r"lora|dmd", "/".join(p.parts[-2:]), re.I)}


def model_name(index: str) -> str:
    """The folder says which checkpoint it is; tela's guide calls it just "ckpt"."""
    d = Path(index).parent
    if d.name.lower() in ("ckpt", "checkpoint", "model", "base"):
        kind = str(core.load_json(d / "config.json", {}) or "").lower()
        return "MAGI-2 " + ("EXL3" if "exl3" in kind else "NVFP4" if "nvfp4" in kind else d.parent.name)
    return d.name


def _find(files: list[Path], pat: str) -> str:
    return next((str(p) for p in files if re.search(pat, p.as_posix(), re.I)), "")


def companions(own: str = "") -> dict[str, str]:
    files = _files(own)
    return {"te": _find(files, r"/qwen3[._]?5[^/]*27b[^/]*\.safetensors$") or _find(files, r"/qwen3[._]?5[^/]*27b[^/]*\.gguf$"),
            "tok": _find(files, r"qwen3[._]?5[^/]*(/[^/]*)?tokenizer\.json$"),
            "turbo": _find(files, r"turbo[^/]*vae[^/]*\.safetensors$") or _find(files, r"turbo[^/]*vae[^/]*/model\.safetensors$"),
            "wan": _find(files, r"/wan_?2[._]2_vae[^/]*\.safetensors$"),
            "ear": _find(files, r"/ear_vae[^/]*\.safetensors$"), "ear_pyt": _find(files, r"/ear_vae[^/]*\.pyt$")}


WANTED = {"te": "qwen3.5_27b_w4a8_int.safetensors", "tok": "Qwen3.5-27B / tokenizer.json", "turbo": "turbo-vaed / model.safetensors",
          "wan": "wan2.2_vae.safetensors", "ear": "ear_vae_44k.safetensors (.pyt)"}


class _Tensors(pickle.Unpickler):
    """Reads the tensor list of a PyTorch file and nothing else: no other class can be created."""
    KINDS = {"FloatStorage": ("F32", 4), "HalfStorage": ("F16", 2), "BFloat16Storage": ("BF16", 2)}

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            return OrderedDict
        if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
            return lambda st, off, shape, stride, *_: (st, off, tuple(shape), tuple(stride))
        if module == "torch" and name in self.KINDS:
            return self.KINDS[name]
        raise pickle.UnpicklingError(f"{module}.{name}")

    def persistent_load(self, pid):
        return pid[1], pid[2]                                  # (dtype, size), key of the data


def convert_ear(src: str) -> str:
    """EAR-VAE is published as a PyTorch file, tela reads safetensors only: same tensors, written next to it once."""
    dst = Path(src).with_suffix(".safetensors")
    with zipfile.ZipFile(src) as z:
        top = next(n for n in z.namelist() if n.endswith("/data.pkl"))[:-len("data.pkl")]
        state = _Tensors(io.BytesIO(z.read(top + "data.pkl"))).load()
        head, at, parts = {}, 0, []
        for name, (((kind, width), key), off, shape, stride) in state.items():
            n, want = 1, []
            for x in reversed(shape):
                want.insert(0, n)
                n *= x
            if any(a != b for a, b, x in zip(stride, want, shape) if x > 1):
                raise ValueError(f"{name}: layout")
            head[name] = {"dtype": kind, "shape": list(shape), "data_offsets": [at, at + n * width]}
            parts.append((key, off * width, n * width))
            at += n * width
        blob = json.dumps(head).encode()
        blob += b" " * (-len(blob) % 8)
        tmp = dst.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            f.write(struct.pack("<Q", len(blob)) + blob)
            for key, a, n in parts:
                data = z.read(f"{top}data/{key}")
                if len(data) < a + n:
                    raise ValueError("size")
                f.write(data[a:a + n])
        tmp.replace(dst)
    return str(dst)


# ---------------------------------------------------------------- the job
def plan(v: dict[str, Any], s, out_path: Path, seed: int, preset: dict) -> dict[str, Any]:
    core.need_tela(s, (0, 6, 4))
    index, own = v.get("checkpoint") or "", v.get("magi_dir") or ""
    if not Path(index).is_file():
        raise core.JobError("err_magi_ckpt")
    text = str(v["prompt"]).strip()
    if text.startswith("{"):
        try:
            json.loads(text)
        except ValueError as e:
            raise core.JobError("err_magi_json:" + str(e).replace(":", " ")) from None
    pics = [p for p in v.get("pics") or [] if p]
    for n in {int(x) for x in re.findall(r"(?i)(?:@image|@figure|figure_)(\d+)", text)}:
        if n > len(pics):
            raise core.JobError(f"err_magi_figure:{n}:{len(pics)}")
    c = companions(own)
    if not c["ear"] and c["ear_pyt"]:
        try:
            c["ear"] = convert_ear(c["ear_pyt"])
        except Exception as e:  # noqa: BLE001
            raise core.JobError("err_magi_ear:" + f"{type(e).__name__} {e}".replace(":", " ")) from None
    if pics and c["te"].endswith(".gguf") and not any(Path(c["te"]).parent.glob("mmproj*.gguf")):
        raise core.JobError("err_magi_files:" + WANTED["te"] + " / mmproj-BF16.gguf")      # text only without it
    gone = [WANTED[k] for k in ("te", "tok", "turbo", "ear", *(["wan"] if pics else [])) if not c[k] and not (k == "tok" and c["te"].endswith(".gguf"))]
    if gone:
        raise core.JobError("err_magi_files:" + "|".join(gone))
    A = lambda p: core.ascii_path(p, s)  # noqa: E731
    folder = A(str(Path(index).parent))                        # the parts lie next to the index: the folder is shortened, not the file
    if os.name == "nt" and not folder.isascii():
        raise core.JobError("err_magi_path")
    have = loras(own)
    stack = []
    for name, st, mode in core.lora_stack(preset, v, list(have), False):
        if not have.get(name):
            raise core.JobError("err_magi_lora:" + name)
        stack.append([A(have[name]), st, mode])
    res, ratio, fps = str(v.get("magi_res") or "720p"), str(v.get("ratio") or "9:16"), float(v.get("magi_fps") or 25)
    sec = float(v.get("seconds") or 5)
    extra = ["--dit-config", folder + os.sep + "config.json"] if (Path(index).parent / "config.json").is_file() else []
    extra += ["--text-encoder", A(c["te"])] + (["--tokenizer", A(c["tok"])] if c["tok"] else [])
    extra += (["--video-vae", A(c["wan"])] if pics else []) + ["--turbo-vae", A(c["turbo"]), "--audio-vae", A(c["ear"]),
                                                             "--audio-latent-stats", folder + os.sep + "audio_latent_stats.safetensors", "--spark", "on"]
    ram = str(v.get("magi_ram") or "auto").strip().lower()
    req = {"prompt": text, "seed": seed, "sampler": preset["sampler"], "steps": int(preset["steps"]), "crf": int(v.get("magi_crf") or 12),
           "options": [f"resolution={res}", f"aspect-ratio={ratio}", f"fps={fps:g}", f"seconds={sec:g}", "shift=7", "audio-shift=3"],
           "refs": [A(p) for p in pics], "out": str(out_path),
           "info": {"checkpoint": model_name(index), "size": SIZES[res][ratio], "seconds": sec, "fps": fps, "frames": round(sec * fps)}}
    profile = {"no_lora": True, "no_spark": True, "force_render": True, "magi": True, "checkpoint": folder + os.sep + INDEX, "loras": stack, "spark": "on",
               "vram_budget": str(v.get("magi_vram") or "auto").strip().lower(), "text_encoder": "",
               "extra": extra + (["--ram-budget", ram] if ram not in ("", "auto") else []), "models": A(str(home(own)[0]))}
    return {"profile": profile, "req": req, "prep": None, "chain_upscale": ""}


# ---------------------------------------------------------------- prompts
def _part(text: str, head: str) -> str:
    """One chapter of the guide, up to the next heading of the same or a higher level."""
    m = re.search(rf"(?m)^(#+) {re.escape(head)}.*$", text, re.I)
    if not m:
        return ""
    rest = text[m.end():]
    fence, at = False, 0
    for line in rest.splitlines(True):
        if line.startswith("```"):
            fence = not fence
        h = re.match(r"(#+) ", line)
        if h and not fence and len(h[1]) <= len(m[1]):
            break
        at += len(line)
    return (m[0] + rest[:at]).strip()


def guide(as_json: bool) -> str:
    """The chapters of tela's guide that matter for a prompt. Fetched when needed, kept in data/ for a week, as the H3 guide."""
    import requests
    kept = core.DATA / "guides" / "tela-magi2.md"
    if not kept.is_file() or time.time() - kept.stat().st_mtime > 7 * 86400:
        try:
            r = requests.get(GUIDE_URL, timeout=20)
            r.raise_for_status()
            text = r.content.decode("utf-8")
            if "global_layer" not in text:
                raise ValueError("not the guide")
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text(text, encoding="utf-8")
        except (requests.RequestException, OSError, ValueError):
            pass
    if not kept.is_file():
        return SHORT
    text = kept.read_text(encoding="utf-8")
    parts = [_part(text, "Special characters, aliases"), _part(text, "4. Lens"), _part(text, "Task 5" if as_json else "Task 2"),
             "" if as_json else _part(text, "Task 3")]
    return "\n\n".join(re.sub(r"(?s)```bash.*?```", "", p).strip() for p in parts if p) or SHORT


SHORT = """A reference picture is called @Image1, @Image2 … in the prompt.
JSON has two parts: global_layer (context, description, aesthetics, audio_baseline, video_metadata, lighting_baseline, environment_baseline,
alive_subjects_static, camera_cinematography) and dynamic_layer with timeline_segments; each segment has segment_basic_info
(timestamp_range, segment_description) and audio (dialogue_lines with timestamp, speaker, text, delivery; ambience_deltas).
Plain text has four parts: [Reference assets], [Core concept], [Shot progression], [Sound].
One steady shot or one simple camera move in five seconds. Give the lens and the distance. Say how close the microphone is and what the room sounds like."""
SECTIONS = ("[Reference assets]", "[Core concept]", "[Shot progression]", "[Sound]")


def wants_json(v: dict) -> bool:
    """tela: structured JSON from text alone, the four sections when there are reference pictures."""
    f = str(v.get("magi_format") or "auto")
    return f == "json" or (f == "auto" and not [p for p in v.get("pics") or [] if p])


def system_prompt(v: dict[str, Any], language: str) -> str:
    n, as_json, sec = len([p for p in v.get("pics") or [] if p]), wants_json(v), float(v.get("seconds") or 5)
    lang = "Chinese, in the script of the user's notes" if language == "中文" else "English"
    rules = [f"The clip is {sec:g} s long, {v.get('ratio') or '9:16'}, one continuous shot unless the notes ask for cuts; all times lie between 0 and {sec:g} s and follow each other without a gap.",
             f"Descriptions are written in {lang}" + ("; the JSON keys stay English as in the guide." if as_json else "; the four headings stay English as in the guide."),
             "People speak only when the notes contain speech or ask for it. Speech keeps the user's language and wording, without a translation, "
             f"and fits the time: up to {int(sec * 4)} Chinese characters or {int(sec * 2.4)} English words in the whole clip. Name the speaker, the seconds, the tone "
             "and the accent if the notes give one.",
             "No music unless the notes ask for it: then write 'no music' in the sound part.",
             "The examples in the guide show the form only; people, places and lines come from the notes."]
    if n:
        rules += [f"{n} reference picture(s) are attached in order: " + ", ".join(f"@Image{i + 1}" for i in range(n)) + ". Every one of them is used, no other number appears.",
                  "Say what each picture is for (person, clothes, place, object) and that it is followed exactly. Do not retell what a person in it looks like.",
                  "If a picture is a character sheet or has a plain background, add that its background and standing pose are not copied."]
    else:
        rules.append("There are no reference pictures: describe the look of every person and place, and write no @Image, figure_N or ref_N.")
    form = ("One JSON object with exactly the two top-level keys global_layer and dynamic_layer, built like the example in the guide; leave out keys without content. "
            "Valid JSON only, no markdown, no comment." if as_json else
            ("These headings, each on its own line and in this order: " + ", ".join(SECTIONS) + ". " if n else
             "These headings, each on its own line and in this order: " + ", ".join(SECTIONS[1:]) + ". ") + "80 to 180 words in all. Plain text only, no markdown, no comment.")
    return (f"=== GUIDE OF tela FOR MAGI-2 ===\n{guide(as_json)}\n\n=== TASK ===\nTurn the user's notes into a finished MAGI-2 prompt.\n\n=== RULES ===\n"
            + "\n".join("- " + r for r in rules) + f"\n\n=== OUTPUT ===\n{form}")


def clean(text: str, as_json: bool) -> str:
    t = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    if as_json and "{" in t and "}" in t:
        t = t[t.index("{"):t.rindex("}") + 1]
        try:
            t = json.dumps(json.loads(t), ensure_ascii=False, indent=2)
        except ValueError:
            pass
    return t


def problems(t: str, v: dict[str, Any]) -> list[str]:
    errs, n = [], len([p for p in v.get("pics") or [] if p])
    if not t:
        return ["empty output"]
    if wants_json(v):
        try:
            d = json.loads(t)
            if not isinstance(d.get("global_layer"), dict) or not (d.get("dynamic_layer") or {}).get("timeline_segments"):
                errs.append("needs global_layer and dynamic_layer.timeline_segments")
        except (ValueError, AttributeError) as e:
            errs.append(f"is not valid JSON ({e})")
    else:
        errs += [f"heading {h} is missing" for h in SECTIONS[0 if n else 1:] if h not in t]
    if re.search(r"<Picture \d|<d>|\(S\d\)|subject_definitions|<\|", t):
        errs.append("contains MiniMax-H3 tags or control tokens")
    used = {int(x) for x in re.findall(r"(?i)(?:@image|@figure|figure_)(\d+)", t)}
    if used != set(range(1, n + 1)):
        errs.append(f"has to use exactly these pictures: {', '.join(f'@Image{i + 1}' for i in range(n)) or 'none'}")
    return errs


def enhance(v: dict[str, Any], brief: str, chat, language: str) -> str:
    """`chat(system, user)` → text. One more try when the form is wrong."""
    sy, as_json = system_prompt(v, language), wants_json(v)
    user = f"Notes:\n{brief}\n\nWrite the prompt."
    text = clean(chat(sy, user), as_json)
    errs = problems(text, v)
    if errs:
        again = clean(chat(sy, user + "\n\nYour last answer:\n" + text + "\n\nIt has to be corrected:\n" + "\n".join("- " + e for e in errs)
                           + "\n\nWrite the complete prompt again."), as_json)
        if len(problems(again, v)) < len(errs):
            text = again
    return text
