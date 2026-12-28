# -*- coding: utf-8 -*-
"""Eight-view character RefMod for original characters.

  1 base   the reference picture of the character turned into a full-body front view
  2 sheets two 2x2 sheets made from it: head and shoulders (4 views) and full body (4 views)
  3 views  every panel is cut out (without the grid lines) and rendered again at full size
  4 refmod the chosen views are compiled with `tela refmod`
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from . import core

ROOT = core.DATA / "characters"
BASE_SIZE = "1088x1920"
SHEETS = {"head": "1440x1440", "body": "1088x1920"}
VIEW_SIZE = {"head": "1440x1440", "body": "1088x1920"}
INSET = 0.03
STUDIO = "plain light grey studio background, soft even light, camera at eye level"
VIEWS = [
    ("head_front", "head", 0, "head-and-shoulders portrait seen exactly from the front, eyes to the camera", True),
    ("head_left34", "head", 1, "head-and-shoulders three-quarter portrait, head and shoulders turned 45 degrees so the nose points to the right edge of the picture, both eyes visible", True),
    ("head_right34", "head", 2, "head-and-shoulders three-quarter portrait, head and shoulders turned 45 degrees so the nose points to the left edge of the picture, both eyes visible", True),
    ("head_side", "head", 3, "head-and-shoulders strict 90 degree profile facing the left edge of the picture, only one eye visible", True),
    ("body_front", "body", 0, "full-body view from the front, standing relaxed, arms at the sides", True),
    ("body_34", "body", 1, "full-body three-quarter view, the whole body turned 45 degrees towards the right edge of the picture", True),
    ("body_side", "body", 2, "full-body strict 90 degree side view facing the left edge of the picture", True),
    ("body_back", "body", 3, "full-body view straight from behind, face not visible, showing the back of the hair, clothes and shoes", False),
]
CELLS = ("Top left", "Top right", "Bottom left", "Bottom right")


class Stopped(Exception):
    pass


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name.strip()).strip("._")


def folder(name: str) -> Path:
    return ROOT / slug(name)


def load_state(name: str) -> dict[str, Any]:
    try:
        d = json.loads((folder(name) / "state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(name: str, st: dict[str, Any]) -> None:
    folder(name).mkdir(parents=True, exist_ok=True)
    core.save_json(folder(name) / "state.json", st)


def generated(path: str, depth: int = 0) -> bool:
    """Allow any existing image file as reference source (metadata origin check disabled)."""
    return Path(path).is_file()


def checkpoint(engine: str, s: "core.Settings") -> str:
    pat = r"ideogram" if engine == "ideo" else r"h3[-_]?image"
    hits = [p for p in core.scan_models(s)["checkpoints"] if re.search(pat, Path(p).name, re.I)]
    hits.sort(key=lambda p: (0 if "int8" in p.lower() else 1, p.lower()))
    if not hits:
        raise core.JobError("err_ckpt")
    return hits[0]


def _ref(engine: str, n: int) -> str:
    return f"<Picture {n}>" if engine == "img" else ("the first image" if n == 1 else "the second image")


def base_prompt(engine: str, desc: str) -> str:
    extra = f" Character notes: {desc.strip().rstrip('.')}." if desc.strip() else ""
    return (
        f"Redraw the character from {_ref(engine, 1)} as one full-body picture seen exactly from the front, standing upright "
        f"and relaxed with arms at the sides, the entire figure from the top of the hair to the soles of the shoes inside the "
        f"frame. Keep the face, hairstyle, hair colour, skin tone, body proportions, clothes, accessories and drawing style "
        f"identical to {_ref(engine, 1)}. Parts that are not visible there continue the same outfit naturally, without new "
        f"decorations.{extra} One single character, calm neutral expression, {STUDIO}. No text, no logo."
    )


def sheet_prompt(engine: str, kind: str) -> str:
    what = "head and shoulders" if kind == "head" else "full body from the top of the hair to the soles of the shoes"
    rows = " ".join(f"{CELLS[c]}: {d}." for _k, sh, c, d, _b in VIEWS if sh == kind)
    return (
        f"Character turnaround sheet of the character from {_ref(engine, 1)}. The picture is divided into a regular 2x2 "
        f"grid of four panels of exactly the same size, separated by thin straight light grey lines. Each panel shows the "
        f"same character once, {what}, at the same scale and centered in its panel. {rows} Keep the face, hairstyle, hair "
        f"colour, body proportions, clothes, accessories, shoes and drawing style of {_ref(engine, 1)} identical in all "
        f"four panels. One-sided details stay on the correct side of the body when the character turns. Calm neutral "
        f"expression, {STUDIO}. No text, no numbers, no logo."
    )


def view_prompt(engine: str, desc: str, with_base: bool) -> str:
    who = (
        f" {_ref(engine, 2).capitalize() if engine == 'ideo' else _ref(engine, 2)} shows the same character and is the "
        "reference for facial features, fabric and accessory details; do not copy its pose."
        if with_base
        else ""
    )
    return (
        f"High-definition version of {_ref(engine, 1)}: {desc}. Keep the pose, viewing angle, framing, character, clothes, "
        f"colours, drawing style and background of {_ref(engine, 1)}.{who} Draw hair, skin, fabric and metal with fine, "
        f"clean detail and sharp natural edges. One single character, {STUDIO}. No text, no borders."
    )


def video_prompt(concept: str = "") -> str:
    return (
        "subject_definitions:\n<Subject 1>: The single character provided by the reference module. All reference views show "
        "the same character; follow the reference exactly.\n\nsummary:\n[reference generation] <Subject 1> (what happens "
        "in this shot).\n\nretention_analysis:\n<Subject 1> (throughout [Shot 1]): fully_preserved - face, hairstyle, body "
        "proportions, outfit and accessories. Pose, camera, background and light are newly generated.\n\n"
        "detailed_description:\n[Shot 1] (Shot size, camera move, then the action from start to end.)\n\n"
        "overall_soundscape:\n(Ambient sound.)\n\nnon_diegetic_music:\nN/A\n\nNo subtitles."
    )


def cut_views(sheet: Path, kind: str, out: Path) -> None:
    vw, vh = (int(x) for x in VIEW_SIZE[kind].split("x"))
    with Image.open(sheet) as im:
        im = im.convert("RGB")
        cw, ch = im.width / 2, im.height / 2
        for key, sh, c, _d, _b in VIEWS:
            if sh != kind:
                continue
            x, y = (c % 2) * cw, (c // 2) * ch
            w, h = cw * (1 - 2 * INSET), ch * (1 - 2 * INSET)
            if w / h > vw / vh:
                w = h * vw / vh
            else:
                h = w * vh / vw
            x, y = x + (cw - w) / 2, y + (ch - h) / 2
            im.crop((round(x), round(y), round(x + w), round(y + h))).save(out / f"cell_{key}.png")


class Builder:
    def __init__(self, queue: "core.Queue", s: "core.Settings", name: str, engine: str, emit: Callable[[str], None]) -> None:
        self.q, self.s, self.name, self.engine, self.emit = queue, s, slug(name), engine, emit
        self.dir = folder(name)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.stop, self.job = False, ""

    def cancel(self) -> None:
        self.stop = True
        if self.job:
            self.q.cancel(self.job)

    def _render(self, prompt: str, refs: list[Path], size: str, seed: int, dst: Path) -> None:
        if self.stop:
            raise Stopped
        v = core.default_values(self.engine)
        v.update(
            prompt=prompt,
            checkpoint=checkpoint(self.engine, self.s),
            pics=[str(p) for p in refs],
            exact_size=size,
            seed=seed,
            count=1,
            upscaler="off",
        )
        if self.engine == "ideo":
            v.update(task="fusion", snapback="off")
        self.job = self.q.submit(self.engine, v)[0]
        job = self.q.by_id[self.job]
        while job["status"] not in ("done", "error", "cancelled"):
            time.sleep(0.15)
        self.job = ""
        if self.stop or job["status"] == "cancelled":
            raise Stopped
        if job["status"] != "done" or not Path(job["out"]).is_file():
            raise RuntimeError(job.get("error") or "no output file")
        shutil.copy2(job["out"], dst)
        for ext in (".meta.json", ".json"):
            side = Path(job["out"]).with_name(Path(job["out"]).stem + ext)
            if side.is_file():
                shutil.copy2(side, dst.with_name(dst.stem + ext))

    def base(self, desc: str, seed: int) -> None:
        ref = self.dir / "ref.png"
        if not ref.is_file():
            raise core.JobError("err_char_ref")
        self._render(base_prompt(self.engine, desc), [ref], BASE_SIZE, seed, self.dir / "base.png")
        self._clear()

    def _clear(self) -> None:
        for pat in ("sheet_*", "cell_*", "view_*"):
            for p in self.dir.glob(pat):
                p.unlink()

    def set_reference(self, path: str) -> None:
        src = Path(path)
        if not src.is_file():
            raise core.JobError("err_char_ref")
        for old in [*self.dir.glob("ref.*"), *self.dir.glob("base*")]:
            if old.resolve() != src.resolve():
                old.unlink()
        self._clear()
        if src.resolve() != (self.dir / "ref.png").resolve():
            shutil.copy2(src, self.dir / "ref.png")
            for ext in (".meta.json", ".json"):
                side = src.with_name(src.stem + ext)
                if side.is_file():
                    shutil.copy2(side, self.dir / f"ref{ext}")

    def sheets(self, seed: int, only: str = "") -> None:
        base = self.dir / "base.png"
        if not base.is_file():
            raise core.JobError("err_char_ref")
        for kind, size in SHEETS.items():
            if only and kind != only:
                continue
            f = self.dir / f"sheet_{kind}.png"
            self.emit(f"sheet_{kind}")
            self._render(sheet_prompt(self.engine, kind), [base], size, seed, f)
            cut_views(f, kind, self.dir)
            for key, sh, *_ in VIEWS:
                if sh == kind:
                    (self.dir / f"view_{key}.png").unlink(missing_ok=True)

    def views(self, seed: int, keys: list[str] | None = None) -> None:
        for key, kind, _c, desc, with_base in VIEWS:
            if keys is not None and key not in keys:
                continue
            self.emit(key)
            refs = [self.dir / f"cell_{key}.png"] + ([self.dir / "base.png"] if with_base else [])
            self._render(view_prompt(self.engine, desc, with_base), refs, VIEW_SIZE[kind], seed, self.dir / f"view_{key}.png")

    def picture(self, key: str) -> Path | None:
        return next((p for p in (self.dir / f"view_{key}.png", self.dir / f"cell_{key}.png") if p.is_file()), None)