# -*- coding: utf-8 -*-
"""Lyrics (.lrc / .srt) → karaoke subtitles (.ass): two lines in turn, the words fill with colour as they are sung.

Word times of an enhanced LRC (<mm:ss.xx> before each word) are used as they are. An ordinary LRC or SRT only knows when a
line starts: the fill then runs evenly over the line, up to the next line, the end of the SRT entry or a pause in the voice.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import mv, mv_cast

STAMP = re.compile(r"<(\d+):(\d+(?:[.:]\d+)?)>")
TOKEN = re.compile(r"[A-Za-z0-9À-ɏ'’\-]+[^\w\s]*\s*|[^\s]\s*")       # a Latin word or a single character
SLOWEST = 0.9                                                             # seconds per character at most


def _close_up(text: str) -> str:
    """Lyrics written with a space after every Chinese character: without those spaces."""
    bare = STAMP.sub("", text)
    if len(re.findall(r"[\u3040-\u9fff] (?=[\u3040-\u9fff])", bare)) < 2 or re.search(r"[\u3040-\u9fff]{2}", bare):
        return text
    return re.sub(r"(?<=[\u3040-\u9fff]) (?=[\u3040-\u9fff])", "", text)


def _sec(a: str, b: str) -> float:
    return int(a) * 60 + float(b.replace(":", "."))


def tokens(text: str) -> list[tuple[str, float]]:
    """[(word or character, how long it is sung compared to the others)]; punctuation takes no time."""
    out = []
    for w in TOKEN.findall(text):
        core_ = re.sub(r"[\W_]", "", w)
        out.append((w, 0.0 if not core_ else 1.0 if not core_.isascii() else max(1.0, len(core_) / 3)))
    return out


def timed(path: str, rests: list, total: float) -> list[tuple[float, float, list[tuple[str, float]], str]]:
    """[(start, end, [(text, seconds)], who sings: man / woman / all / "")] of every line."""
    raw = mv.lyric_text(path)
    lines: list[tuple[float, float | None, str]] = []
    if Path(path).suffix.lower() == ".srt":
        for m in re.finditer(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)[^\n]*\n(.*?)(?=\r?\n\s*\r?\n|\Z)", raw, re.S):
            at = lambda i: int(m[i]) * 3600 + int(m[i + 1]) * 60 + int(m[i + 2]) + float("0." + m[i + 3])  # noqa: E731, B023
            lines.append((at(1), at(5), " ".join(re.sub(r"<[^>]*>|\{[^}]*\}", "", m[9]).split())))
    else:
        off = mv.lrc_offset(raw)
        for line in raw.splitlines():
            tags = re.findall(r"\[(\d+):(\d+(?:[.:]\d+)?)\]", line)
            words = re.sub(r"\[(?!男|女|合)[^\]]*\]", "", line).strip()
            first = _sec(*tags[0]) if tags else 0.0
            for a, b in tags:
                shift = _sec(a, b) - first - off                          # a repeated line: its word times move with it
                lines.append((max(0.0, _sec(a, b) - off), None, STAMP.sub(
                    lambda s, d=shift: f"<0:{max(0.0, _sec(s[1], s[2]) + d):.3f}>", words)))
    lines.sort(key=lambda x: x[0])
    out, who = [], ""
    for i, (a, b, text) in enumerate(lines):
        after = next((x[0] for x in lines[i + 1:] if x[0] > a + 0.05), total)      # an empty line ends the one before
        lead = STAMP.match(text)                                             # 男: may stand behind the first word time
        mark, rest = mv_cast.mark_of(text[lead.end():] if lead else text)
        who = mark or who
        text = _close_up((lead[0] if lead else "") + rest)
        plain = STAMP.sub("", text).strip()
        if not plain or a >= total:
            continue
        parts = tokens(plain)
        weight = sum(w for _, w in parts) or 1.0
        end = min(b or after, after, total, a + max(1.0, weight * SLOWEST))
        if b is None:
            end = min([end, *(x for x, _ in rests if a + max(0.6, weight * 0.12) < x < end)])
        stamps = [(_sec(m[1], m[2]), m.end()) for m in STAMP.finditer(text)]
        if stamps:
            cut = [(t, STAMP.split(text[p:])[0]) for t, p in stamps]
            ends = [t for t, _ in cut[1:]] + [max(end, cut[-1][0] + 0.2)]
            words = [(w, max(0.0, e - t)) for (t, w), e in zip(cut, ends) if w]
            if words:
                start = next(t for t, w in cut if w)
                lead = STAMP.split(text)[0]                               # words before the first stamp
                words = ([(lead, max(0.0, start - a))] if lead.strip() else []) + words
                start = a if lead.strip() else start
                out.append((start, start + sum(d for _, d in words), words, who))
                continue
        out.append((a, end, [(w, (end - a) * k / weight) for w, k in parts], who))
    return out


def _clock(t: float) -> str:
    c = max(0, round(t * 100))
    return f"{c // 360000}:{c // 6000 % 60:02d}:{c // 100 % 60:02d}.{c % 100:02d}"


def _wide(text: str) -> float:
    return sum(0.55 if ord(c) < 0x2E80 else 1.0 for c in text)


# colour of the sung words (BGR): blue, pink, gold; numbered characters: mv_cast.inks
VOICES = {"": "FFB030", "man": "FFB030", "woman": "B469FF", "all": "4AD2FF"}


def ass(lines: list, w: int, h: int, fill: bool = True, font: str = "Microsoft JhengHei", inks: dict | None = None) -> str:
    """fill: karaoke, two lines in turn; otherwise one plain line at a time."""
    size = round(min(w / 13, h / 11))
    edge, low = round(w * 0.05), round(h * 0.06)
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
            "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
    look = f"&H00202020,&H80000000,-1,0,0,0,100,100,0,0,1,{max(2, size // 14)},{max(1, size // 30)}"
    sung = "&H00FFB030" if fill else "&H00FFFFFF"                         # BGR: sky blue over white
    for name, align, up in (("A", 1 if fill else 2, low + (round(size * 1.35) if fill else 0)), ("B", 3, low)):
        head += f"Style: {name},{font},{size},{sung},&H00FFFFFF,{look},{align},{edge},{edge},{up},1\n"
    rows = ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    free, slot, gone = [0.0, 0.0], 0, -99.0
    ink = {**VOICES, **(inks or {})}
    for i, (a, b, words, who) in enumerate(lines):
        text = "".join(t for t, _ in words).strip()
        nxt = lines[i + 1][0] if i + 1 < len(lines) else b + 9
        fit = min(1.0, (w - 2 * edge) / size / max(1.0, _wide(text)))
        tag = (f"\\fs{int(size * fit)}" if fit < 1 else "") + (f"\\1c&H{ink.get(who, VOICES[""])}&" if who else "")
        clean = lambda t: t.replace("\\", "/").replace("{", "(").replace("}", ")")  # noqa: E731
        if not fill:
            rows.append(f"Dialogue: 0,{_clock(a)},{_clock(min(b + 0.3, max(b, nxt)))},A,,0,0,0,,{{{tag}}}{clean(text)}".replace("{}", ""))
            continue
        if a - gone > 4:                                                  # after an interlude: from the upper line again
            slot = 0
        show = max(0.0, free[slot], a - 3.0)
        end = b + 0.4
        cs = lambda t: round((t - show) * 100)  # noqa: E731
        body, t = f"{{{tag}\\k{cs(a)}}}", a
        for word, d in words:
            body += f"{{\\kf{max(0, cs(t + d) - cs(t))}}}{clean(word)}"
            t += d
        rows.append(f"Dialogue: 0,{_clock(show)},{_clock(end)},{'AB'[slot]},,0,0,0,,{body}")
        free[slot], gone, slot = end, b, 1 - slot
    return head + "\n".join(rows) + "\n"
