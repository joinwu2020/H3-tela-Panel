# -*- coding: utf-8 -*-
"""Multi-view character sheet templates for the image and Ideogram tabs, with a preview of the single panels.

The character is described in words; the template adds the layout as a fixed paragraph, so applying another one replaces it
and a finished picture is recognised by its own prompt and cut with the matching geometry.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageOps

from . import core
from .region_pick import cut_out
from .refmod_view import Gallery  # noqa: F401 - used by the image tabs

# kind = "<category>|<5 or 7>|<side or top>": one large view plus 4 or 6 small ones, every panel with the same proportions.
# side: large view left, small ones in two columns right.  top (wide subjects): large view above, small ones below.
SUBJECT = {"suit": "masked suit hero", "mech": "robot", "beast": "animal", "bird": "bird",
           "dino2": "two-legged dinosaur", "dino4": "four-legged dinosaur", "object": "object", "open": "container with a door or lid", "vehicle": "vehicle",
           "weapon": "weapon", "scene": "place", "ring": "surrounding place"}                # not a person: a reference picture may be used
SETS = {                                                       # first = the large view, the front (weapon: its flat side); the first five are the 5-view sheet
    "person": ["portrait", "body_front", "body_34", "body_side", "body_back", "head_34", "head_side"],
    "face": ["portrait", "face_smile", "face_laugh", "face_talk", "face_angry", "face_sad", "face_surprised"],
    "suit": ["suit_helmet", "suit_front", "suit_34", "suit_side", "suit_back", "suit_helmet_side", "suit_belt"],
    "mech": ["mech_full", "mech_half_front", "mech_half_left", "mech_half_right", "mech_half_back", "mech_full_side",
             "mech_full_back"],
    "beast": ["pet_face", "pet_stand_side", "pet_sit_front", "pet_back", "pet_face_side", "pet_face_34", "pet_lie"],
    "bird": ["pet_face", "bird_side", "bird_spread", "bird_back", "pet_face_side", "pet_face_34", "bird_fly"],
    "dino2": ["dino_front", "dino_side", "dino_back", "dino_head", "dino_34", "dino_head_front", "dino_feet"],
    "dino4": ["dino_front", "dino_side", "dino_back", "dino_head", "dino_34", "dino_head_front", "dino_feet"],
    "object": ["obj_front", "obj_side", "obj_back", "obj_34", "obj_detail", "obj_top", "obj_side2"],
    "open": ["obj_front", "obj_side", "obj_back", "obj_34", "door_open", "door_open_front", "door_handle"],
    "vehicle": ["obj_front", "obj_side", "obj_back", "car_34_front", "obj_top", "car_34_rear", "obj_detail"],
    "weapon": ["wpn_left", "wpn_right", "obj_34", "wpn_end", "wpn_grip", "obj_top", "wpn_rear"],
    "ring": ["rg_front", "rg_right", "rg_back", "rg_left", "rg_top", "rg_front_right", "rg_front_left"],
    "scene": ["sc_wide", "sc_left", "sc_right", "sc_reverse", "sc_detail", "sc_middle", "sc_high"],
}
COUNTS = (7, 5)
SHAPES = {"wide": 16 / 9, "square": 1.0, "tall": 9 / 16}       # proportions of one panel
AUTO = {"dino2": "wide", "dino4": "wide", "suit": "person", "mech": "person", "vehicle": "wide", "weapon": "wide", "scene": "wide", "ring": "wide"}
PLACES = ("scene", "ring")
LIVING = ("beast", "bird", "dino2", "dino4")
_STUDIO = "Only the backdrop is light grey, a seamless studio backdrop with soft even light; the subject keeps its full colours. "
VIEW = {"head_front": "head and shoulders, front view", "head_34": "head and shoulders, three-quarter view", "head_side": "head and shoulders, strict side profile facing left",
        "portrait": "large portrait from the chest up, front view, calm expression", "face_smile": "head and shoulders from the front, gentle smile",
        "face_laugh": "head and shoulders from the front, laughing", "face_talk": "head and shoulders from the front, speaking with open mouth",
        "body_front": "full body from the top of the hair to the shoes, front view", "body_34": "full body from the top of the hair to the shoes, three-quarter view turned right",
        "body_side": "full body from the top of the hair to the shoes, strict side view facing left", "body_back": "full body from the top of the hair to the shoes, straight back view",
        "pet_face": "the head, front view", "pet_face_34": "the head, three-quarter view", "pet_face_side": "the head, strict side profile facing left",
        "pet_stand_side": "the whole animal standing on four legs, strict side view facing left", "pet_sit_front": "the whole animal sitting, front view, front paws visible",
        "pet_back": "the whole animal from behind, whole tail visible", "bird_side": "the whole bird standing with folded wings, strict side view facing left",
        "bird_spread": "the whole bird from the front with both wings fully spread", "bird_back": "the whole bird from behind with folded wings and tail feathers visible",
        "obj_front": "complete, front view", "obj_side": "complete, strict side view", "obj_back": "complete, view from behind", "obj_34": "complete, three-quarter view from slightly above",
        "obj_top": "complete, top-down view", "obj_detail": "close-up of the most characteristic detail", "door_open": "door or lid wide open, three-quarter view, inside visible",
        "door_handle": "close-up of the handle, hinges and lock", "car_34_front": "complete, three-quarter front view", "car_34_rear": "complete, three-quarter rear view",
        "wpn_left": "full length, strict left side view", "wpn_right": "full length, strict right side view", "wpn_end": "view from the front end",
        "wpn_grip": "close-up of the grip and surface decoration", "sc_wide": "wide establishing view", "sc_left": "view from the left side", "sc_right": "view from the right side",
        "sc_reverse": "view in the opposite direction", "sc_middle": "eye-level view from the middle", "sc_detail": "close view of the most characteristic part",
        "face_angry": "head and shoulders from the front, angry", "face_sad": "head and shoulders from the front, sad",
        "face_surprised": "head and shoulders from the front, surprised", "pet_lie": "the whole animal lying down, relaxed, side view",
        "bird_fly": "the whole bird in flight, side view", "obj_side2": "complete, strict view from the other side",
        "door_open_front": "door or lid wide open, front view, inside visible", "wpn_rear": "view from the rear end",
        "sc_high": "high view from above",
        "rg_front": "looking straight ahead, 0 degrees", "rg_right": "turned 90 degrees to the right, what lies on the right side",
        "rg_back": "turned 180 degrees, what lies behind", "rg_left": "turned 90 degrees to the left, what lies on the left side",
        "rg_top": "the whole place seen from high above, showing where everything stands",
        "rg_front_right": "turned 45 degrees to the right, the corner between ahead and right",
        "rg_front_left": "turned 45 degrees to the left, the corner between ahead and left",
        "dino_side": "the whole dinosaur from the snout to the tip of the tail, strict side view facing left",
        "dino_head": "close shot of the head and neck, strict side profile facing left, mouth slightly open",
        "dino_front": "the whole dinosaur, front view", "dino_back": "the whole dinosaur from behind, tail towards the camera",
        "dino_34": "the whole dinosaur, three-quarter front view", "dino_head_front": "close shot of the head, front view",
        "dino_feet": "close shot of the feet and claws",
        "suit_helmet": "close shot of the full-face helmet and chest armour, front view",
        "suit_front": "the whole hero from the top of the helmet to the boots, front view",
        "suit_34": "the whole hero from the top of the helmet to the boots, three-quarter view",
        "suit_side": "the whole hero from the top of the helmet to the boots, strict side view",
        "suit_back": "the whole hero from the top of the helmet to the boots, back view",
        "suit_helmet_side": "close shot of the full-face helmet, strict side profile",
        "suit_belt": "close shot of the belt, its buckle and the lower chest armour",
        "mech_full": "the whole robot from the top of the head to the feet, standing, front view",
        "mech_half_front": "close waist-up shot, front view, head, shoulders and chest fill the whole picture and the waist touches the bottom edge", "mech_half_left": "close waist-up shot, strict left side view, head, shoulders and chest fill the whole picture and the waist touches the bottom edge",
        "mech_half_right": "close waist-up shot, strict right side view, head, shoulders and chest fill the whole picture and the waist touches the bottom edge", "mech_half_back": "close waist-up shot, back view, head, shoulders and chest fill the whole picture and the waist touches the bottom edge",
        "mech_full_side": "the whole robot from the top of the head to the feet, strict side view",
        "mech_full_back": "the whole robot from the top of the head to the feet, back view"}
_STYLE = ("Exactly the paint colours, colour areas, surface finish and drawing style of the subject, whether cartoon, anime, painted or "
          "realistic, identical in every panel. ")
# style -> (name in the first line, what every panel must look like, drawn = flat background instead of a photo studio)
STYLES = {
    "auto": ("", _STYLE, False),
    "anime": ("2D Japanese anime cel shading", "Clean uniform ink outlines, flat saturated colours, two-tone cel shadows, crisp coloured "
              "highlights, a hand-drawn 2D animation look in every panel. ", True),
    "donghua": ("stylized 3D Chinese donghua animation", "Stylized 3D animation render with smooth simplified surfaces, clear colours, "
                "delicate rim light and refined ornaments, the look of a 3D animated series in every panel. ", False),
    "cartoon": ("bold Western cartoon", "Thick outlines, simple rounded shapes, bright flat colours, a playful cartoon drawing in every "
                "panel. ", True),
    "ink": ("Chinese ink and colour painting", "Brush outlines of varying width, soft ink washes, restrained mineral colours, a "
            "traditional hand-painted look in every panel. ", True),
    "game": ("high-end game concept art render", "Detailed 3D game character render with clear materials, rich colours and precise "
             "edges in every panel. ", False),
    "cyber": ("cyberpunk concept art render", "Cyberpunk design in every panel: worn high-tech materials, dark glossy surfaces, exposed "
              "cables and circuit details, thin glowing neon lines in cyan and magenta as accents. ", False),
    "code": ("dark green-tinted techno thriller film still", "Cool techno thriller look in every panel: sleek black leather, latex and "
             "matte metal, minimal sharp silhouettes, subtle green light on the edges, restrained dark colours with green accents. ", False),
    "real": ("realistic photograph", "Realistic photograph with natural materials, true colours and fine surface detail in every "
             "panel. ", False),
}
_FLAT = "Only the backdrop is plain flat light grey; the subject keeps its full colours. "
_BODY = {
    "person": "The same character, face, hairstyle, hair colour, clothes and accessories in every panel; one-sided details stay on the "
              "correct side of the body. Relaxed standing pose, arms at the sides. ",
    "face": "The same character, face, hairstyle, hair colour and clothes in every panel, only the expression changes. ",
    "suit": "The same masked suit hero in every panel: slim athletic human proportions, a closed full-face helmet with the same visor, eye "
            "shapes and crest, a tight body suit with fitted armour pieces, the same belt, gloves, boots, emblem and scarf if there is one. "
            "The same colour areas and lines in every panel; one-sided parts stay on the correct side. Neutral standing pose, arms slightly "
            "away from the body, same scale in the whole-body pictures. ",
    "mech": "The same robot in every panel with the same head, armour shape, markings, lights, backpack and weapons; parts of one side "
            "stay on the correct side. Neutral pose, arms slightly away from the body, same scale in the waist-up pictures. ",
    "beast": "Natural anatomy of a four-legged animal with four legs and one tail. The same animal in every panel with the same head shape, "
             "muzzle length, ear size, eye colour, body build and fur length. The coat is the coat of this very animal over the whole "
             "body, including the parts hidden in the reference: a plain single-coloured coat stays plain and single-coloured from "
             "head to tail, a patterned coat keeps its own pattern on the correct side. It wears only what it wears in the reference. ",
    "bird": "Natural anatomy of a bird with two wings, two legs, a beak and tail feathers. The same bird in every panel with the same head "
            "and beak shape, eye colour and build. The plumage is that of this very bird over the whole body: plain feathers stay plain, "
            "patterned feathers keep their own pattern. ",
    "dino2": "The dinosaur stands on two strong hind legs only, the two small arms are held free in front of the chest, body level, "
             "long tail held straight behind as a counterweight. ",
    "dino4": "The dinosaur stands on four sturdy pillar-like legs, all four feet on the floor, long tail behind the body. ",
    "ring": "The same quiet empty surrounding place in every panel, a full 360 degree look around. The camera stands on one spot in the "
            "middle at eye level with a 90 degree wide lens and only turns; the picture from above is the one exception. Neighbouring "
            "directions continue each other: the right edge of the view ahead meets the left edge of the view to the right, and so on "
            "around the circle. Same architecture, layout, objects, materials, horizon height, time of day and light direction. ",
    "scene": "The same quiet empty place in every panel with the same architecture, layout, objects, materials, time of day and light. ",
}
_THING = ("The same single {} in every panel, standing alone, with the same shape, proportions, materials, "
          "colours, decoration and wear. ")


def cat(kind: str) -> str:
    return kind.split("|")[0]


def names(kind: str) -> list[str]:
    c, n, _ = kind.split("|")
    return SETS[c][:int(n)]


def kind_of(category: str, count: int, shape: str = "auto") -> str:
    return f"{category}|{count}|{'top' if _shape(category, shape) == 'wide' else 'side'}"


def _shape(category: str, shape: str) -> str:
    if custom(shape):
        return "wide" if custom(shape) > 1.3 else "custom"      # wide subjects: large view on top
    if category in ("person", "face"):
        return category                                        # always the same: a head and a standing body fit 2:3, a face 1:1
    return shape if shape in SHAPES else AUTO.get(category, "square")


def custom(shape: str) -> float:
    """Proportions of one panel typed by the user ("4:3"), 0 for the named outlines."""
    return 0.0 if shape == "auto" or shape in SHAPES else core.ratio_value(shape)


def ratio(category: str, count: int, shape: str = "auto") -> str:
    """Canvas on which all panels get the proportions of the subject."""
    p = custom(shape) or {"person": 2 / 3, "face": 1.0, **SHAPES}[_shape(category, shape)]
    k = {("side", 5): 2, ("side", 7): 5 / 3, ("top", 5): 1 / 2, ("top", 7): 3 / 5}[(kind_of(category, count, shape).split("|")[2], count)]
    return f"{p * k:.2f}:1"


def layout(kind: str, style: str = "auto", colours: str = "") -> str:
    c, n, place = kind.split("|")
    big, *small = (VIEW[v] for v in names(kind))
    cols, rows = _grid(kind)
    word = {2: "two", 3: "three"}
    where = ("one large picture on the left", "right") if place == "side" else ("one large picture on top", "bottom")
    size = ("half" if n == "5" else "three fifths") + (" of the width" if place == "side" else " of the height")
    text = (f"Layout: a sheet with {where[0]}, taking {size}, and a regular table of {word[cols]} equal columns and {word[rows]} equal "
            f"rows of small pictures on the {'right' if place == 'side' else 'bottom'}. Large picture: {big}. Small pictures, row by row "
            "from left to right: " + "; ".join(small) + ". ")
    if c.startswith("dino"):
        text += (f"The same {SUBJECT[c]} in every panel with the same head shape, neck, crest, horns, plates, skin texture, colours and "
                 "pattern, natural prehistoric anatomy; markings stay on the correct side of the body. ")
    text += _BODY.get(c) or _THING.format(SUBJECT[c])
    if c == "open":
        text += "Its door or lid is closed; it is open only in the pictures described as open. "
    _, look, drawn = STYLES[style]
    text += (f"Main colours of the subject in every panel: {colours}. " if colours else "") + look
    return (text + ("" if c in PLACES else _FLAT if drawn else _STUDIO) + "Thin straight white lines between the pictures, everything stays inside its "
            "picture. Every picture shows the subject alone, clean and plain.")


def _grid(kind: str) -> tuple[int, int]:
    _, n, place = kind.split("|")
    return (2, 2) if n == "5" else (2, 3) if place == "side" else (3, 2)


_HEAD = re.compile(r"^(Character design sheet of one original character|Reference sheet of one [\w -]+?"
                   r"( from the reference pictures? <Picture 1>[^:]*?)?)(, drawn as [^:]*?)?(, main colours [^:]*)?:\s*")


def _flat(prompt: str) -> str:
    return " ".join(str(prompt).split())


_PART = re.compile(r"Layout: a sheet with one large picture on (the left|top), taking (half|three fifths) .*?"
                   r"(Clean plain pictures without captions\.|Every picture shows the subject alone, clean and plain\.|$)")


def layout_of(prompt: str) -> str:
    """Kind of the template inside a prompt; reads geometry and subject, so sheets made with older wordings still open."""
    m = _PART.search(_flat(prompt))
    if not m:
        return ""
    t = m[0]
    c = next((k for k, w in SUBJECT.items() if re.search(rf"The same (single |quiet empty )?{w} in every panel", t)), "")
    c = c or ("face" if "only the expression changes" in t else "person")
    return f"{c}|{5 if m[2] == 'half' else 7}|{'side' if m[1] == 'the left' else 'top'}"


def strip(prompt: str) -> str:
    """The description without a template around it."""
    if not layout_of(prompt):
        return str(prompt).strip()
    text = _HEAD.sub("", _PART.sub("", _flat(prompt)).strip()).strip()
    return text[:-1] if text.endswith(".") else text           # the full stop added by build()


def style_of(prompt: str) -> str:
    flat = _flat(prompt)
    return next((k for k, (_, look, _d) in STYLES.items() if look.strip() in flat), "auto")


def colours_of(prompt: str) -> str:
    m = re.search(r"Main colours of the subject in every panel: (.*?)\. ", _flat(prompt))
    return m[1] if m else ""


def build(kind: str, desc: str, pics: int = 0, style: str = "auto", colours: str = "") -> str:
    """The prompt of a sheet. Animals, objects and places may come from reference pictures; people come from words only."""
    text, look = strip(desc).rstrip(". "), STYLES[style][0]
    if cat(kind) in SUBJECT:
        head = f"Reference sheet of one {SUBJECT[cat(kind)]}"
        if pics:
            head += (" from the reference pictures <Picture 1>" + "".join(f", <Picture {i}>" for i in range(2, pics + 1))
                     if pics > 1 else " from the reference picture <Picture 1>") + ", follow the reference " + (
                "design and colours exactly" if look else "exactly")
    else:
        head = "Character design sheet of one original character"
    if look:
        head += f", drawn as {look}"
    colours = re.sub(r"[:.。：\s]+", " ", colours).strip()
    if colours:
        head += f", main colours {colours}"
    return f"{head}: {text + '.' if text else ''}\n\n{layout(kind, style, colours)}"


def usable(rec: dict) -> str:
    """Kind of a finished history entry that was made with a template (people: from a description only), else ''."""
    v = rec.get("values") or {}
    if rec.get("status") != "done" or not Path(rec.get("out") or "").is_file():
        return ""
    kind = layout_of(v.get("prompt", ""))
    return kind if kind and (cat(kind) in SUBJECT or not (v.get("pics") or v.get("refmods"))) else ""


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


CUT = 2                                                        # raise when the cutting gets better


def _split(gray: np.ndarray, pos: float, reach: float = 0.14, default: int = -1) -> int:
    """Where two pictures really meet. The model often draws wide white gutters far from the asked place, so look for the nearest
    one first; then for a thin line close to `pos`; else `default` or the nominal place."""
    w = gray.shape[1]
    a, b = max(0, int((pos - reach) * w)), min(w, int((pos + reach) * w) + 1)
    white = np.percentile(gray[::max(1, len(gray) // 500), a:b], 10, axis=0) >= 236      # 500 samples per column are plenty
    runs, start = [], None
    for i, on in enumerate([*white, False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if max(2, 0.001 * w) <= i - start <= 0.09 * w:     # wider = a white backdrop, not a gutter
                runs.append(a + (start + i) // 2)
            start = None
    if runs:
        return min(runs, key=lambda x: abs(x - pos * w))
    x = _line(gray, pos, 0.05)
    return default if default >= 0 and x == round(pos * w) else x


def _inner(im: Image.Image) -> Image.Image:
    """Without the white gutters (and what lies beyond them) when the drawn pictures are not exactly on the nominal grid."""
    for axis in (0, 1, 0):
        step = max(1, (im.height if axis == 0 else im.width) // 600)
        a = np.asarray(im)[::step] if axis == 0 else np.asarray(im)[:, ::step]
        a = a.min(2)
        white = (a >= 243).mean(axis) > 0.975                   # columns, then rows
        n = len(white)
        hit = np.flatnonzero(white)
        left, right = hit[hit < n * 0.3], hit[hit > n * 0.7]
        x0, x1 = (int(left[-1]) + 1 if len(left) else 0), (int(right[0]) if len(right) else n)
        if (x0 or x1 < n) and white[int(n * 0.35):int(n * 0.65)].mean() < 0.2:
            x0, x1 = x0 + (2 if x0 else 0), x1 - (2 if x1 < n else 0)
            im = im.crop((x0, 0, x1, im.height) if axis == 0 else (0, x0, im.width, x1))
    return im


def upper_half(im: Image.Image, force: bool = False) -> Image.Image:
    """Waist-up part of a figure on a plain background. A picture that already is waist-up (the figure runs into the bottom edge)
    comes back unchanged unless forced."""
    a = np.asarray(im.convert("RGB"), dtype=np.int16)
    h, w = a.shape[:2]
    k = max(2, w // 40)
    bg = np.median(np.concatenate([a[: h // 3, :k].reshape(-1, 3), a[: h // 3, -k:].reshape(-1, 3)]), axis=0)
    fig = np.abs(a - bg).max(2) > 45                            # soft floor shadows stay below this
    rows = np.flatnonzero(fig.mean(1) > 0.02)
    if not len(rows):
        return im
    top, end = int(rows[0]), int(rows[-1])
    wide = np.flatnonzero(fig.mean(0) > 0.02)
    lanky = len(wide) and (end - top) > 1.6 * (wide[-1] - wide[0])    # legs included, even when the feet touch the edge
    if not force and not lanky and (end > h * 0.985 or end - top < h * 0.4):
        return im
    cut_y = top + round((end - top) * 0.5)
    cols = np.flatnonzero(fig[top:cut_y].mean(0) > 0.02)
    if not len(cols):
        return im
    m = round((cut_y - top) * 0.05)
    return im.crop((max(0, int(cols[0]) - m), max(0, top - m), min(w, int(cols[-1]) + m), cut_y))


def order_of(prompt: str) -> list[str]:
    """Views in the order this sheet was asked for, so sheets made with another order still get the right names."""
    kind = layout_of(prompt)
    want, flat = names(kind), _flat(prompt)
    m = re.search(r"Large picture: (.*?)\. Small pictures, row by row from left to right: (.*?)\. ", flat)
    back = {VIEW[v]: v for v in SETS[cat(kind)]}
    got = [back.get(x) for x in [m[1], *m[2].split("; ")]] if m else []
    return got if len(got) == len(want) and all(got) and len(set(got)) == len(got) else want


def cut(path: str, kind: str, out: Path, order: list[str] | None = None) -> list[str]:
    """Panels of a sheet as PNG files, the large one first, without the separating lines."""
    with Image.open(path) as im:
        im = im.convert("RGB")
    g = np.asarray(im.convert("L"), dtype=np.float32)
    h, w = g.shape
    cols, rows = _grid(kind)
    b = 0.5 if kind.split("|")[1] == "5" else 0.6
    if kind.endswith("side"):
        x0, y0 = _split(g, b), 0
        boxes = [(0, 0, x0, h)]
    else:
        x0, y0 = 0, _split(g.T, b)
        boxes = [(0, 0, w, y0)]
    r = g[y0:, x0:]
    reach = 0.14 if max(cols, rows) == 2 else 0.12
    ys = [0, *(_split(r.T, k / rows, reach) for k in range(1, rows)), h - y0]
    common = [_split(r, k / cols, reach) for k in range(1, cols)]
    for j in range(rows):                                      # every row may have its own column widths
        row = r[ys[j]:ys[j + 1]]
        xs = [0, *(_split(row, k / cols, reach, common[k - 1]) for k in range(1, cols)), w - x0]
        boxes += [(x0 + xs[i], y0 + ys[j], x0 + xs[i + 1], y0 + ys[j + 1]) for i in range(cols)]
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    m = max(3, round(max(w, h) * 0.004))
    files = []
    for name, (x1, y1, x2, y2) in zip(order or names(kind), boxes):
        f = out / f"{name}.png"
        part = _inner(im.crop((x1 + m, y1 + m, x2 - m, y2 - m)))
        (upper_half(part) if name.startswith("mech_half") else part).save(f, compress_level=1)
        files.append(str(f))
    return files


def folder(rec: dict) -> Path:
    stem = Path(rec["out"]).stem
    for old in (core.DATA / "sheets" / stem, core.TEMP / "views" / stem):      # cut by an earlier version, maybe adjusted
        if old.is_dir():
            return old
    return core.TEMP / "views" / (stem if stem.startswith("temp_") else f"temp_{stem}")


# ---- one finished sheet: its views, what the user chose, replacements
def title(rec: dict) -> str:
    return (rec.get("values") or {}).get("sheet_name") or Path(rec["out"]).stem


def state(rec: dict) -> dict:
    return core.load_json(folder(rec) / "state.json", {})


def set_state(rec: dict, **kw) -> None:
    folder(rec).mkdir(parents=True, exist_ok=True)
    core.save_json(folder(rec) / "state.json", {**state(rec), **kw})


def views(rec: dict) -> list[Path]:
    """The single views; cut once, then kept, so replaced views survive."""
    kind, out = usable(rec), folder(rec)
    files = [out / f"{n}.png" for n in names(kind)]
    st = state(rec)
    stale = st.get("cut") != CUT and not st.get("built") and not st.get("off") and not st.get("extra") and not (out / "_old").is_dir()
    if stale or not all(f.is_file() for f in files):           # sheets cut by an older version are cut again, unless adjusted
        cut(rec["out"], kind, out, order_of(rec["values"]["prompt"]))
        set_state(rec, cut=CUT)
    return files + [f for f in (out / f"{x}.png" for x in st.get("extra") or []) if f.is_file()]


def chosen(rec: dict) -> list[Path]:
    off = state(rec).get("off") or []
    return [f for f in views(rec) if f.stem not in off]


def backup(rec: dict, view: str) -> Path:
    return folder(rec) / "_old" / f"{view}.png"


def put(rec: dict, view: str, src: str, drawn: bool = False) -> None:
    """Replace one view, keep the previous picture, take the view back into the selection."""
    views(rec)
    dst, old = folder(rec) / f"{view}.png", backup(rec, view)
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    if drawn and view.startswith("mech_half"):
        im = upper_half(im)
    old.parent.mkdir(exist_ok=True)
    dst.replace(old)
    im.save(dst)
    set_state(rec, off=[n for n in state(rec).get("off") or [] if n != view], built="")


def crop_upper(rec: dict, view: str) -> None:
    f = folder(rec) / f"{view}.png"
    with Image.open(f) as im:
        im = upper_half(im.convert("RGB"), force=True)
    tmp = folder(rec) / "_upper.tmp"
    im.save(tmp, "PNG")
    put(rec, view, str(tmp))
    tmp.unlink(missing_ok=True)


def undo(rec: dict, view: str) -> None:
    dst, old = folder(rec) / f"{view}.png", backup(rec, view)
    tmp = old.with_suffix(".tmp")
    dst.replace(tmp)
    old.replace(dst)
    tmp.replace(old)
    set_state(rec, built="")


def single(rec: dict, view: str) -> tuple[str, list[str], str]:
    """(prompt, references, ratio) to draw one view again: user pictures first, then the other accepted views."""
    kind = usable(rec)
    files = views(rec)
    with Image.open(files[names(kind).index(view)]) as im:
        shape = "1:1" if view.startswith("mech_half") else f"{im.width}:{im.height}"
    pics = [p for p in rec["values"].get("pics") or [] if Path(p).is_file()][:2]
    pics += [str(f) for f in chosen(rec) if f.stem != view][:4 - len(pics)]
    look, sentence, drawn = STYLES[style_of(rec["values"]["prompt"])]
    what = SUBJECT.get(cat(kind), "character")
    desc = strip(rec["values"]["prompt"]).rstrip(". ")
    refs = ", ".join(f"<Picture {i}>" for i in range(1, len(pics) + 1))
    text = f"The same {what} as in {refs}, follow the references exactly. " if refs else f"One {what}. "
    paint = colours_of(rec["values"]["prompt"])
    text += f"One single picture: {VIEW[view]}. " + (f"Main colours: {paint}. " if paint else "") + (
        f"Drawn as {look}. " if look else "") + sentence.replace(", identical in every panel", "").replace(" in every panel", "") + (desc + ". " if desc else "")
    text += "Same architecture, objects and light." if cat(kind) in PLACES else "Same shape and details, centred. " + (_FLAT if drawn else _STUDIO)
    return text.strip(), pics, shape


# ---- a part of a picture chosen with the rectangle
DETAIL = ("obj_detail", "sc_detail", "door_handle", "wpn_grip", "suit_belt", "dino_feet")      # views that show a detail anyway


def view_label(t: Callable[..., str], view: str) -> str:
    return t("sv_part", n=view[5:]) if view.startswith("part_") else t("sv_" + view)


def region(rec: dict, src: str, box: tuple) -> str:
    """The chosen part of a picture, pixel for pixel, as a file beside the views."""
    with Image.open(src) as im:
        im = cut_out(ImageOps.exif_transpose(im).convert("RGB"), box)
    out = folder(rec) / "_part" / f"{Path(src).stem}_{int(time.time() * 1000)}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return str(out)


def add_part(rec: dict, src: str) -> str:
    """One more view next to the ones of the template; returns its name."""
    views(rec)
    extra = state(rec).get("extra") or []
    name = f"part_{max([int(x[5:]) for x in extra] or [0]) + 1}"
    with Image.open(src) as im:
        im.convert("RGB").save(folder(rec) / f"{name}.png")
    set_state(rec, extra=[*extra, name], built="")
    return name


def drop_part(rec: dict, name: str) -> None:
    st = state(rec)
    set_state(rec, extra=[x for x in st.get("extra") or [] if x != name], off=[x for x in st.get("off") or [] if x != name], built="")
    (folder(rec) / f"{name}.png").unlink(missing_ok=True)
    backup(rec, name).unlink(missing_ok=True)


def sharpen_job(rec: dict, part: str) -> dict:
    """Form values that redraw a cut-out in place: the enlarged cut-out is the canvas and is only partly re-noised, so the framing
    cannot move (a cut-out used as reference picture made the model choose its own framing)."""
    with Image.open(part) as im:
        im = im.convert("RGB")
        k = max((1e6 / (im.width * im.height)) ** 0.5, min(4.0, (4e6 / (im.width * im.height)) ** 0.5))
        w, h = (max(256, round(x * k / 32) * 32) for x in im.size)
        big = Path(part).with_name(Path(part).stem + "_canvas.png")
        im.resize((w, h), Image.LANCZOS).save(big, compress_level=1)
    look, sentence, _ = STYLES[style_of(rec["values"]["prompt"])]
    text = ("The same picture in high resolution with unchanged framing, position, shapes and colours: crisp edges, clean surfaces and "
            "fine natural detail. " + (f"Drawn as {look}. " if look else "")
            + sentence.replace(", identical in every panel", "").replace(" in every panel", ""))
    return {"prompt": text.strip(), "pics": [], "refmods": [], "ratio": f"{w}x{h}", "canvas_pic": str(big), "canvas_denoise": 0.35 if k <= 2 else 0.45}


def same_picture(a: str, b: str) -> bool:
    """Whether a redrawn part still shows the chosen part (same layout of light and dark)."""
    v = []
    for p in (a, b):
        with Image.open(p) as im:
            x = np.asarray(im.convert("L").resize((24, 24), Image.BOX), dtype=np.float32)
        v.append(x - x.mean())
    n = float(np.sqrt((v[0] ** 2).sum() * (v[1] ** 2).sum()))
    return n < 24 * 24 * 4 or float((v[0] * v[1]).sum()) / n > 0.8            # nearly flat pictures cannot be compared


def tiles(rec: dict, label: Callable[..., str]) -> list[dict]:
    """Gallery items of a finished sheet."""
    items, off = [], state(rec).get("off") or []
    for f in views(rec):
        with Image.open(f) as im:
            im = im.convert("RGB")
            im.thumbnail((560, 560), Image.LANCZOS)
        items.append({"caption": view_label(label, f.stem), "frames": [im], "path": str(f), "view": f.stem, "off": f.stem in off})
    return items


def read_list(path: str) -> list[tuple[str, str]]:
    """name,description per line (comma, full-width comma, tab or |). A header without description words is not special."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp950", "replace")
    rows = []
    for line in text.splitlines():
        m = re.match(r'\s*"?([^,，\t|]+?)"?\s*[,，\t|]\s*(.+)', line)
        if m and m[2].strip(' "'):
            rows.append((m[1].strip(), m[2].strip().strip('"')))
    return rows
