# -*- coding: utf-8 -*-
"""The positive prompt stored inside a generated picture: tela, A1111 / Forge ("parameters") and ComfyUI ("prompt" graph)."""
from __future__ import annotations

import json
import re

from PIL import Image

_SKIP = re.compile(r"neg|name|sampler|scheduler|filename|image|ckpt|lora|vae|clip_name|device|type|mode", re.I)
_TEXT = ("prompt", "text", "string", "value", "text_g", "text_l", "t5xxl", "positive")


def _is_link(v, graph) -> bool:
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] in graph


def _texts(graph: dict, node: str, seen: set) -> list[str]:
    """Prompt-like strings reachable from a node, nearest first; never follows a negative input."""
    if node in seen or node not in graph:
        return []
    seen.add(node)
    inp, out = graph[node].get("inputs") or {}, []
    for k, v in inp.items():
        if isinstance(v, str) and v.strip() and not _SKIP.search(k) and (k.lower() in _TEXT or len(v) > 40):
            out.append(v.strip())
    for k, v in inp.items():
        if _is_link(v, graph) and not re.search(r"neg|^vae$|^clip$|^model$|latent|^image|pixels", k, re.I):
            out += _texts(graph, v[0], seen)
    return out


def _comfy(graph: dict) -> str:
    starts = []
    for n in graph.values():                                   # what the sampler / guider calls positive
        for k in ("positive", "conditioning"):
            v = (n.get("inputs") or {}).get(k)
            if _is_link(v, graph) and re.search(r"sampler|guider", str(n.get("class_type")), re.I):
                starts.append(v[0])
    starts += [i for i, n in graph.items() if re.search(r"TextEncode|ImageConditioning", str(n.get("class_type")))]
    for s in starts:
        found = _texts(graph, s, set())
        if found:
            return max(found, key=len)
    return ""


def read(path: str) -> str:
    try:
        with Image.open(path) as im:
            info = {k: v for k, v in im.info.items() if isinstance(v, str)}
            exif = im.getexif().get_ifd(0x8769).get(0x9286)    # A1111 writes JPG / WebP into the EXIF user comment
    except (OSError, ValueError, SyntaxError):
        return ""
    if isinstance(exif, bytes) and exif:
        head, body = exif[:8], exif[8:]
        info.setdefault("parameters", body.decode("utf-16-be" if head.startswith(b"UNICODE") else "utf-8", "ignore"))
    for v in info.values():                                    # tela: {"prompt": "...", "options": [...]}
        try:
            j = json.loads(v)
        except ValueError:
            continue
        if isinstance(j, dict) and isinstance(j.get("prompt"), str) and j["prompt"].strip():
            return j["prompt"].strip()
    try:
        g = json.loads(info.get("prompt") or "")
        if isinstance(g, dict):
            text = _comfy({k: n for k, n in g.items() if isinstance(n, dict)})
            if text:
                return text
    except ValueError:
        pass
    p = info.get("parameters") or ""
    return re.split(r"\n\s*Negative prompt:|\n\s*Steps: ", p)[0].strip()
