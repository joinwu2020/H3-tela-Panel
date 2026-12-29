# -*- coding: utf-8 -*-
"""Multi-view character sheet templates for the image and Ideogram tabs, with a preview of the single panels.

The character is described in words; the template adds the layout as a fixed paragraph, so applying another one replaces it
and a finished picture is recognised by its own prompt and cut with the matching geometry.
"""
from __future__ import annotations

import re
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
_GRID = "Layout: 16:9 sheet, a regular table of three equal columns and two equal rows. "
_LINES = ("Thin straight white lines between the panels, everything stays inside its panel. Clean plain picture without captions.")
_STUDIO = "Light grey seamless studio background, soft even light. "


def _pet(what: str, top: str, bottom: str, body: str) -> str:
    return (_GRID + f"Top row, the head of the {what}, from left to right: {top}. Bottom row, the whole {what}, from left to right: "
            f"{bottom}. {body} The same {what} in every panel with the same colours, markings, eye colour and body shape; markings stay "
            f"on the correct side of the body. Every panel shows only the {what} itself, camera at its height. " + _STUDIO + _LINES)


def _prop(what: str, top: str, bottom: str) -> str:
    return (_GRID + f"The same single {what} in every panel, complete and centred, standing alone as a product photograph. Top row "
            f"from left to right: {top}. Bottom row from left to right: {bottom}. Same shape, proportions, materials, colours, "
            f"decoration and wear in every panel, same scale in the full views. " + _STUDIO + _LINES)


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
    "beast6": _pet("animal", "front view, three-quarter view, strict side profile facing left with muzzle and ears clearly visible",
                   "standing on all four legs in strict side view facing left, sitting in front view with the front paws visible, "
                   "back view with the whole tail visible",
                   "Natural anatomy of a four-legged animal with four legs and one tail."),
    "bird6": _pet("bird", "front view, three-quarter view, strict side profile facing left with the beak clearly visible",
                  "standing in strict side view facing left with folded wings, front view with both wings fully spread, back view "
                  "with folded wings and the tail feathers visible",
                  "Natural anatomy of a bird with two wings, two legs, a beak and tail feathers."),
    "object6": _prop("object", "front view, strict side view, back view",
                     "three-quarter view from slightly above, top-down view, close-up of the most characteristic detail"),
    "chest6": _prop("chest", "closed in front view, closed in strict side view, closed in back view",
                    "closed in three-quarter view from slightly above, lid wide open in three-quarter view with the inside visible, "
                    "close-up of the lock and fittings"),
    "vehicle6": _prop("vehicle", "front view, strict side view facing left, rear view",
                      "three-quarter front view, three-quarter rear view, top-down view"),
    "weapon6": _prop("weapon", "strict left side view at full length, strict right side view at full length, view from the front end",
                     "three-quarter view at full length, top-down view at full length, close-up of the grip and surface decoration"),
    "scene6": (_GRID + "The same quiet empty place in every panel, seen from different camera positions. Top row from left to right: wide "
               "establishing view, view from the left side, view from the right side. Bottom row from left to right: view in the "
               "opposite direction, eye-level view from the middle, close view of the most characteristic part. Same architecture, "
               "layout, objects, materials, time of day and light in every panel. " + _LINES),
}
# not a person: a reference picture may be used
SUBJECT = {"beast6": "animal", "bird6": "bird", "object6": "object", "chest6": "chest", "vehicle6": "vehicle", "weapon6": "weapon",
           "scene6": "place"}
NAMES = {"views8": ["head_front", "head_34_right", "head_34_left", "head_side", "body_front", "body_34", "body_side", "body_back"],
         "views7": ["portrait", "face_smile", "face_laugh", "face_talk", "body_front", "body_side", "body_back"],
         "beast6": ["pet_face", "pet_face_34", "pet_face_side", "pet_stand_side", "pet_sit_front", "pet_back"],
         "bird6": ["pet_face", "pet_face_34", "pet_face_side", "bird_side", "bird_spread", "bird_back"],
         "object6": ["obj_front", "obj_side", "obj_back", "obj_34", "obj_top", "obj_detail"],
         "chest6": ["obj_front", "obj_side", "obj_back", "obj_34", "chest_open", "chest_lock"],
         "vehicle6": ["obj_front", "obj_side", "obj_back", "car_34_front", "car_34_rear", "obj_top"],
         "weapon6": ["wpn_left", "wpn_right", "wpn_end", "obj_34", "obj_top", "wpn_grip"],
         "scene6": ["sc_wide", "sc_left", "sc_right", "sc_reverse", "sc_middle", "sc_detail"]}
_HEAD = re.compile(r"^(Character design sheet of one original character|Reference sheet of one \w+"
                   r"( from the reference pictures? <Picture 1>[^:]*)?):\s*")


def layout_of(prompt: str) -> str:
    flat = " ".join(str(prompt).split())
    return next((k for k, t in LAYOUTS.items() if t in flat), "")


def strip(prompt: str) -> str:
    """The character description without a template around it."""
    flat = " ".join(str(prompt).split())
    k = layout_of(flat)
    if not k:
        return str(prompt).strip()
    text = _HEAD.sub("", flat.replace(LAYOUTS[k], "").strip()).strip()
    return "" if text == "." else text


def build(layout: str, desc: str, pics: int = 0) -> str:
    """The prompt of a sheet. Animals, objects and places may come from reference pictures; people come from words only."""
    text = strip(desc).rstrip(". ")
    if layout not in SUBJECT:
        return f"Character design sheet of one original character: {text}.\n\n{LAYOUTS[layout]}"
    head = f"Reference sheet of one {SUBJECT[layout]}"
    if pics:
        head += (" from the reference pictures <Picture 1>" + "".join(f", <Picture {i}>" for i in range(2, pics + 1))
                 if pics > 1 else " from the reference picture <Picture 1>") + ", follow the reference exactly"
    return f"{head}: {text + '.' if text else ''}\n\n{LAYOUTS[layout]}"


def usable(rec: dict) -> str:
    """Layout of a finished history entry that was made with a template (people: from a description only), else ''."""
    v = rec.get("values") or {}
    if rec.get("status") != "done" or not Path(rec.get("out") or "").is_file():
        return ""
    kind = layout_of(v.get("prompt", ""))
    return kind if kind in SUBJECT or not v.get("pics") else ""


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
    elif layout in SUBJECT:
        y = _line(g.T, 1 / 2, 0.05)
        xs = [0, *(_line(g, k / 3, 0.04) for k in (1, 2)), w]
        boxes = [(xs[i], a, xs[i + 1], b) for a, b in ((0, y), (y, h)) for i in range(3)]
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
