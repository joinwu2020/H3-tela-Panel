# -*- coding: utf-8 -*-
"""Names of the main colours of the subject in a reference picture (plain backdrop left out). Photos with a real background give nothing:
a wrong list repaints the subject (a white cat on a dark floor came out as a brown tabby)."""
from __future__ import annotations

import colorsys
from collections import Counter

import numpy as np
from PIL import Image, ImageOps


def _name(r: float, g: float, b: float) -> str:
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    h *= 360
    if v < 0.16:
        return "black"
    if s < 0.14:
        return "white" if v > 0.86 else "silver grey" if v > 0.55 else "dark grey"
    if h < 12 or h >= 345:
        base = "red"
    elif h < 40:
        return "brown" if v < 0.6 else "beige" if s < 0.35 else "orange"
    elif h < 68:
        return "olive" if v < 0.45 else "cream" if s < 0.3 else "gold" if v < 0.82 or h < 48 else "yellow"
    elif h < 165:
        base = "green"
    elif h < 195:
        base = "teal"
    elif h < 255:
        base = "blue"
    elif h < 290:
        base = "purple"
    else:
        return "pink" if v > 0.6 and s < 0.6 else "magenta"
    return ("dark " if v < 0.45 else "light " if s < 0.38 and v > 0.75 else "") + base


def main_colours(path: str, count: int = 4) -> list[str]:
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                im.thumbnail((160, 160))
                a = np.asarray(im)
                keep = a[..., 3] > 128
                px = a[..., :3].astype(float)
            else:
                im = im.convert("RGB")
                im.thumbnail((160, 160))
                px = np.asarray(im).astype(float)
                keep = np.ones(px.shape[:2], bool)
    except (OSError, ValueError):
        return []
    h, w = keep.shape
    if keep.all():                                             # opaque: drop what looks like the picture's border
        edge = np.concatenate([px[: max(2, h // 12)].reshape(-1, 3), px[:, : max(2, w // 12)].reshape(-1, 3),
                               px[:, -max(2, w // 12):].reshape(-1, 3)])
        near = np.abs(edge - np.median(edge, axis=0)).max(1) < 40
        if near.mean() < 0.8:
            return []                                          # a room, a street…: floor and furniture are not the subject
        q, n = np.unique((edge // 24).astype(int), axis=0, return_counts=True)
        for c in q[n > 0.06 * len(edge)]:
            keep &= np.abs(px - (c * 24 + 12)).max(2) > 26
        if keep.mean() < 0.03:
            keep[:] = True
    yy, xx = np.mgrid[0:h, 0:w]
    weight = np.exp(-(((xx / w - 0.5) / 0.35) ** 2 + ((yy / h - 0.5) / 0.45) ** 2))      # the middle counts most
    total: Counter = Counter()
    for (r, g, b), k in zip(px[keep], weight[keep]):
        total[_name(r, g, b)] += k
    all_ = sum(total.values()) or 1
    grey = {"black", "white", "silver grey", "dark grey"}
    share = {n: v / all_ * (1 if n in grey else 2.2) for n, v in total.items()}          # accents matter more than their area
    return [n for n, v in sorted(share.items(), key=lambda x: -x[1]) if v > 0.06][:count]


def of(paths: list[str]) -> str:
    """'red, gold, white' for the first reference pictures."""
    seen: list[str] = []
    for p in paths[:2]:
        seen += [c for c in main_colours(p) if c not in seen]
    return ", ".join(seen[:5])
