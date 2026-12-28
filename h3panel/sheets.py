# -*- coding: utf-8 -*-
"""Multi-view character sheet templates for the image and Ideogram tabs, with a preview of the single panels.

The character is described in words; the template adds the layout as a fixed paragraph, so applying another one replaces it
and a finished picture is recognised by its own prompt and cut with the matching geometry.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from . import core
from .refmod_view import Gallery  # noqa: F401 - used by the image tabs

_COMMON = ("Light grey seamless studio background, soft even light, level camera at eye height, thin straight white lines "
           "between the panels, nothing overlaps a line. The same character, face, hairstyle, hair colour, clothes, accessories "
           "and drawing style in every panel; one-sided details stay on the correct side of the body when the character turns. "
           "No text, no numbers, no logo.")
LAYOUTS = {
    "views8": ("Layout: 16:9 sheet, a regular table of four equal columns and two rows. Top row, one third of the height: four "
               "head-and-shoulders portraits, from left to right front view, three-quarter view with the nose pointing right, "
               "three-quarter view with the nose pointing left, strict side profile facing left. Bottom row, two thirds of the "
               "height: four full-body views from the top of the hair to the shoes, from left to right front, three-quarter "
               "view turned right, strict side view facing left, straight back view with the face not visible. Relaxed standing "
               "pose, arms at the sides, same scale and same floor line in all full-body views. " + _COMMON),
    "views7": ("Layout: 16:9 sheet. Left 40 percent of the width: one large portrait from the chest up, front view, calm "
               "expression, full height of the sheet. Right 60 percent: a table of three equal columns and two rows. Top row, "
               "one third of the height: three head-and-shoulders portraits from the front, from left to right gentle smile, "
               "laughing, speaking with open mouth. Bottom row, two thirds of the height: three full-body views from the top of "
               "the hair to the shoes, from left to right front, strict side view, straight back view. Relaxed standing pose, "
               "same scale and same floor line in all full-body views. " + _COMMON),
}
NAMES = {"views8": ["head_front", "head_34_right", "head_34_left", "head_side", "body_front", "body_34", "body_side", "body_back"],
         "views7": ["portrait", "face_smile", "face_laugh", "face_talk", "body_front", "body_side", "body_back"]}


def layout_of(prompt: str) -> str:
    flat = " ".join(str(prompt).split())
    return next((k for k, t in LAYOUTS.items() if t in flat), "")


def strip(prompt: str) -> str:
    """The character description without a template around it."""
    flat = " ".join(str(prompt).split())
    k = layout_of(flat)
    if not k:
        return str(prompt).strip()
    return flat.replace(LAYOUTS[k], "").strip().removeprefix("Character design sheet of one original character: ").strip()


def build(layout: str, desc: str) -> str:
    return f"Character design sheet of one original character: {strip(desc).rstrip('. ')}.\n\n{LAYOUTS[layout]}"


def usable(rec: dict) -> str:
    """Layout of a finished history entry that was made with a template from a description, else ''."""
    v = rec.get("values") or {}
    if rec.get("status") != "done" or v.get("pics") or not Path(rec.get("out") or "").is_file():
        return ""
    return layout_of(v.get("prompt", ""))


def _line(gray: np.ndarray, pos: float, span: float) -> int:
    """Separator column nearest to `pos` (0..1 of the width): a bright, even column; the nominal place if there is none."""
    w = gray.shape[1]
    a, b = max(1, int((pos - span) * w)), min(w - 1, int((pos + span) * w))
    part = gray[:, a:b]
    mean, dev = part.mean(0), part.std(0)
    score = mean - np.median(mean) - 1.5 * dev
    i = int(score.argmax())
    if mean[i] < np.median(mean) + 4 or dev[i] > 14:
        return round(pos * w)
    near = np.flatnonzero(score > score[i] - 3)                # middle of a line that is several pixels wide
    near = near[np.abs(near - i) <= 0.01 * w]
    return a + int(round(near.mean()))


def cut(path: str, layout: str, out: Path) -> list[str]:
    """Panels of a sheet as PNG files, in reading order, without the separating lines."""
    with Image.open(path) as im:
        im = im.convert("RGB")
    g = np.asarray(im.convert("L"), dtype=np.float32)
    h, w = g.shape
    boxes = []
    if layout == "views8":
        y = _line(g.T, 1 / 3, 0.05)
        xs = [0, *(_line(g, k / 4, 0.03) for k in (1, 2, 3)), w]
        boxes = [(xs[i], a, xs[i + 1], b) for a, b in ((0, y), (y, h)) for i in range(4)]
    else:
        x0 = _line(g, 0.4, 0.04)
        r = g[:, x0:]
        y = _line(r.T, 1 / 3, 0.05)
        xs = [x0, *(x0 + _line(r, k / 3, 0.04) for k in (1, 2)), w]
        boxes = [(0, 0, x0, h)] + [(xs[i], a, xs[i + 1], b) for a, b in ((0, y), (y, h)) for i in range(3)]
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    m = max(3, round(w * 0.004))
    files = []
    for name, (x1, y1, x2, y2) in zip(NAMES[layout], boxes):
        f = out / f"{name}.png"
        im.crop((x1 + m, y1 + m, x2 - m, y2 - m)).save(f)
        files.append(str(f))
    return files


def folder(rec: dict) -> Path:
    return core.DATA / "sheets" / Path(rec["out"]).stem


def tiles(rec: dict, label: Callable[[str], str]) -> list[dict]:
    """Gallery items of a finished sheet (cut once, then reused)."""
    kind, out = usable(rec), folder(rec)
    files = [out / f"{n}.png" for n in NAMES[kind]]
    if not all(f.is_file() for f in files):
        files = [Path(p) for p in cut(rec["out"], kind, out)]
    items = []
    for f in files:
        with Image.open(f) as im:
            im = im.convert("RGB")
            im.thumbnail((560, 560), Image.LANCZOS)
        items.append({"caption": label('sv_' + f.stem), "frames": [im], "path": str(f)})
    return items
