# -*- coding: utf-8 -*-
"""Who and where in the music video: characters (man / woman / animal), sets and the windows they belong to.

v["cast"] = [[picture, kind]] (one entry without picture: a singer made of RefMods only), v["sets"] = [[picture, windows]]; windows is a text such as "1-8, 20", empty = automatic.
A row (window) may name its characters itself: row["who"] = "" automatic, a picture path, or ALL.
Characters come first, then the sets, in one count: number N is <Subject N> and <Picture N>.
"""
from __future__ import annotations

import re

KINDS = ["", "man", "woman", "animal"]
ALL = "*"
# 男: / (女) / 【合】, or a character by number 1: / 男1: / 動物2:, at the start of a line of the lyrics; it counts until the next mark
MARK = re.compile(r"^\s*[\[(（【]?\s*(男女|男聲|男声|女聲|女声|合唱|男|女|合|齊|齐|man|woman|male|female|both|all|m|f|(?:角色|男|女|動物|动物)?[1-9])\s*"
                  r"(?:[\])）】]\s*[:：]?|[:：](?!\d))\s*", re.I)
_MARKS = {"man": ("男", "男聲", "男声", "man", "male", "m"), "woman": ("女", "女聲", "女声", "woman", "female", "f")}


def people(v: dict) -> list[list[str]]:
    """The characters with a picture. Character N is <Subject N> and <Picture N> in every window."""
    return [[*c, ""][:2] for c in v.get("cast") or [] if c[0]]


def bare(v: dict) -> str:
    """Kind of a singer that only comes from RefMods."""
    return next(([*c, ""][1] for c in v.get("cast") or [] if not c[0]), "")


_INK = {"man": ["FFB030", "D8D040"], "woman": ["B469FF", "FF80C0"], "animal": ["78D25A", "3C9BFF"], "": ["FFB030", "B469FF"]}


def inks(v: dict) -> dict[str, str]:
    """Colour (BGR) of the sung words per character number: men blue / teal, women pink / violet, animals green / orange."""
    out, count = {}, {}
    for i, (_, kind) in enumerate(people(v), 1):
        n = count[kind] = count.get(kind, -1) + 1
        out[str(i)] = _INK.get(kind, _INK[""])[n % 2]
    return out


def voice(cast: list, kind: str) -> int | None:
    """The character who sings the marked lines: 1 is the first one, 男 and 女 go by the kind. When nobody has this kind (two cats, say) the first one that is
    free takes 男 and the next one 女."""
    if kind.isdigit():
        return int(kind) - 1 if int(kind) <= len(cast) else None
    for i, c in enumerate(cast):
        if c[1] == kind:
            return i
    other = {"man": "woman", "woman": "man"}[kind]
    free = [i for i, c in enumerate(cast) if c[1] != other]
    if len(cast) < 2 or not free:
        return None
    return free[0] if kind == "man" or len(free) < len(cast) else free[1]


def mark_of(text: str) -> tuple[str, str]:
    """("man" / "woman" / "all" / "1" … "9" / "", the line without the mark)."""
    m = MARK.match(text)
    if not m:
        return "", text
    word = m[1].lower()
    if word[-1].isdigit():
        return word[-1], text[m.end():]
    return next((k for k, words in _MARKS.items() if word in words), "all"), text[m.end():]


def parse(spec: str) -> list[int]:
    """"1-8, 20" → [0 … 7, 19]; anything that is not a number or a range is left out."""
    out: set[int] = set()
    for a, b in re.findall(r"(\d+)(?:\s*[-~–—～至到]\s*(\d+))?", str(spec or "")):
        lo, hi = int(a), int(b or a)
        out.update(range(max(1, min(lo, hi)) - 1, min(9999, max(lo, hi))))
    return sorted(out)


def spec_of(windows, first: int = 1, sep: str = ", ") -> str:
    """The reverse of parse; first=0 and sep="," is how tela writes it."""
    out, run = [], []
    for n in [*sorted(set(windows)), None]:
        if run and n != run[-1] + 1 if n is not None else run:
            out.append(str(run[0] + first) if len(run) == 1 else f"{run[0] + first}-{run[-1] + first}")
            run = []
        if n is not None:
            run.append(n)
    return sep.join(out)


def remap(spec: str, old: list, new: list) -> str:
    """The same part of the song after the windows have changed."""
    if not parse(spec):
        return spec
    # a frame belongs to the last window that has started
    owner = lambda rows, f: max((i for i, r in enumerate(rows) if r["a"] <= f), default=0)  # noqa: E731
    mine = set(parse(spec))
    keep = [i for i, r in enumerate(new) if owner(old, (r["a"] + (new[i + 1]["a"] if i + 1 < len(new) else r["b"])) / 2) in mine]
    if not keep:                                               # shorter than half of a new window
        keep = [owner(new, old[n]["a"]) for n in mine if n < len(old)]
    return spec_of(keep)


def sections(rows: list, parts: int) -> list[int]:
    """Section number of every window. A new section starts with a window without singer, which hides the change; a song
    without enough of them is divided evenly."""
    out, k = [], 0
    for n, r in enumerate(rows):
        if n and r["shot"] == "scene" and rows[n - 1]["shot"] != "scene":
            k += 1
        out.append(k)
    if k + 1 < parts:
        out = [n * parts // max(1, len(rows)) for n in range(len(rows))]
    return out


def places(rows: list, sets: list) -> list[int]:
    """Index of the set of every window (-1: no picture)."""
    if not sets:
        return [-1] * len(rows)
    fixed = {n: i for i, (_, spec) in reversed(list(enumerate(sets))) for n in parse(spec)}
    free = [i for i, (_, spec) in enumerate(sets) if not parse(spec)]
    out: list[int] = []
    part = sections(rows, len(free))
    for n in range(len(rows)):
        if n in fixed:
            out.append(fixed[n])
        elif free:
            out.append(free[part[n] % len(free)])
        else:                                                  # every set has its windows: the one before goes on
            out.append(out[-1] if out else fixed[min(fixed)] if fixed else 0)
    return out


def _marked(row: dict, sung: list, fps: float) -> str:
    """Mark with the most singing time in the window."""
    time: dict[str, float] = {}
    for x, y, *mark in sung:
        d = min(y, row["b"] / fps) - max(x, row["a"] / fps)
        if d > 0 and mark and mark[0]:
            time[mark[0]] = time.get(mark[0], 0) + d
    return max(time, key=time.get) if time else ""


def singers(rows: list, cast: list, sung: list, fps: float) -> list[list[int]]:
    """Indexes of the characters of every window; two at most, more faces melt together."""
    if not cast:
        return [[] for _ in rows]
    paths = [c[0] for c in cast]
    pair = [voice(cast, "man"), voice(cast, "woman")] if len(cast) > 1 else [0]
    pair = pair if None not in pair and pair[0] != pair[-1] else list(range(min(2, len(cast))))
    marks, part = any(len(x) > 2 and x[2] for x in sung), sections(rows, len(cast))
    out: list[list[int]] = []
    for n, r in enumerate(rows):
        who = r.get("who") or ""
        if who == ALL:
            out.append(pair)
        elif who in paths:
            out.append([paths.index(who)])
        elif marks:                                            # the lyrics say who sings
            mark = _marked(r, sung, fps)
            hit = voice(cast, mark) if mark and mark != "all" else None
            out.append(pair if mark == "all" else [hit] if hit is not None else out[-1] if out and not mark else [0])
        else:
            out.append([part[n] % len(cast)])
    return out


def from_old(v: dict) -> dict:
    """Forms saved when the first picture was the singer and the second one the place."""
    if "cast" in v or "pics" not in v:
        return v
    pics = list(v.get("pics") or [])
    kind = "animal" if v.get("singer_type") == "animal" else ""
    cast = [[p, kind] for p in pics[:1]] or ([["", kind]] if kind else [])
    return {**v, "cast": cast, "sets": [[p, ""] for p in pics[1:]]}
