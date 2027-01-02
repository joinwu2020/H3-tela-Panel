# -*- coding: utf-8 -*-
"""Live preview of `tela render --preview on`.

With TELA_PREVIEW_PROTO=ansi, tela draws a small truecolor picture of the current frame (half blocks ▀ with
24-bit foreground = upper pixel, background = lower pixel) plus status rows, and redraws it in place with
cursor-up sequences. HudScreen is a tiny terminal emulator for exactly that output: it keeps the redrawn rows
as the current preview frame and passes every other line on as an ordinary log line.

Also: segments(row) splits one row into (text, fg, bg) runs for drawing in a Tk Text widget.
"""
from __future__ import annotations

import re
import time
from typing import Callable

_CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")
_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_PALETTE16 = ["#1e293b", "#ef4444", "#22c55e", "#eab308", "#3b82f6", "#a855f7", "#06b6d4", "#e2e8f0",
              "#64748b", "#f87171", "#4ade80", "#facc15", "#60a5fa", "#c084fc", "#22d3ee", "#ffffff"]


def plain(text: str) -> str:
    return _CSI.sub("", text)


def hud_text(rows: list[str]) -> list[str]:
    """The status texts beside the picture, in their colours."""
    out = []
    for r in rows:
        r = r.replace("▀", "")
        if plain(r).strip():
            m = re.match(r"(?:\x1b\[[0-9;]*m|\s)*", r)
            out.append("".join(re.findall(r"\x1b\[[0-9;]*m", m[0])[-2:]) + r[m.end():])
    return out


class HudScreen:
    def __init__(self, on_log: Callable[[str], None], on_frame: Callable[[list[str]], None],
                 on_status: Callable[[str], None] | None = None, interval: float = 0.15) -> None:
        self.on_log, self.on_frame, self.on_status = on_log, on_frame, on_status or (lambda s: None)
        self.interval = interval
        self.hud = False
        self.rows: list[str] = []
        self.cur = 0
        self.buf = ""          # text written on the current row since the last \r / \n / cursor move
        self.esc = ""          # partial escape sequence
        self.dirty = False
        self.last = 0.0

    # -- output
    def _emit(self, force: bool = False) -> None:
        if self.dirty and (force or time.monotonic() - self.last >= self.interval):
            self.last = time.monotonic()
            self.dirty = False
            self.on_frame(list(self.rows))

    def _commit(self, newline: bool) -> None:
        text = self.buf
        self.buf = ""
        if self.hud:
            if text or newline:
                while len(self.rows) <= self.cur:
                    self.rows.append("")
                if text:
                    self.rows[self.cur] = text
                    self.dirty = True
            if newline:
                self.cur += 1
            return
        line = plain(text).strip()
        if newline:
            if line:
                self.on_log(line)
        elif line:
            self.on_status(line)          # \r progress line (overwritten in place)

    def _enter(self) -> None:
        self.hud, self.rows, self.cur, self.dirty = True, [], 0, False

    def _leave(self) -> None:
        self._commit(False)
        self._emit(force=True)
        self.hud = False

    # -- input
    def feed(self, text: str) -> None:
        for ch in text:
            if self.esc:
                self.esc += ch
                if len(self.esc) == 2 and ch != "[":
                    self.esc = ""                       # not a CSI sequence: drop it
                    continue
                if len(self.esc) > 2 and ("@" <= ch <= "~"):
                    self._csi(self.esc)
                    self.esc = ""
                elif len(self.esc) > 32:
                    self.esc = ""
                continue
            if ch == "\x1b":
                self.esc = ch
            elif ch == "\r":
                self._commit(False)
            elif ch == "\n":
                self._commit(True)
                self._emit()
            else:
                self.buf += ch

    def _csi(self, seq: str) -> None:
        m = _CSI.fullmatch(seq)
        if not m:
            return
        arg, cmd = m.group(1), m.group(2)
        if cmd == "m":                                   # colours stay in the row text
            self.buf += seq
        elif arg == "?25" and cmd == "l":
            self._commit(False)
            self._enter()
        elif arg == "?25" and cmd == "h":
            self._leave()
        elif cmd in "AF":                                # cursor up = the picture is redrawn in place
            self._commit(False)
            if not self.hud:
                self._enter()
                self.cur = 0
            else:
                self.cur = max(0, self.cur - int(arg or 1))
        elif cmd in "BE" and self.hud:
            self._commit(False)
            self.cur += int(arg or 1)
        elif cmd == "H" and self.hud:
            self._commit(False)
            self.cur = 0
        # K (erase line), J, etc.: nothing to keep

    def close(self) -> None:
        if self.buf:
            self._commit(True)
        self._emit(force=True)


def _c256(n: int) -> str:
    if n < 16:
        return _PALETTE16[n]
    if n >= 232:
        v = 8 + (n - 232) * 10
        return f"#{v:02x}{v:02x}{v:02x}"
    n -= 16
    cv = [0 if x == 0 else 55 + x * 40 for x in (n // 36, (n % 36) // 6, n % 6)]
    return "#%02x%02x%02x" % tuple(cv)


def segments(row: str) -> list[tuple[str, str, str]]:
    """[(text, fg, bg)] for one row; colours as #rrggbb or ''."""
    out: list[tuple[str, str, str]] = []
    fg = bg = ""
    pos = 0
    for m in _SGR.finditer(row):
        if m.start() > pos:
            out.append((plain(row[pos:m.start()]), fg, bg))
        pos = m.end()
        p = [int(x) if x else 0 for x in (m.group(1) or "0").split(";")]
        i = 0
        while i < len(p):
            c = p[i]
            if c == 0:
                fg = bg = ""
            elif c == 39:
                fg = ""
            elif c == 49:
                bg = ""
            elif 30 <= c <= 37:
                fg = _PALETTE16[c - 30]
            elif 90 <= c <= 97:
                fg = _PALETTE16[c - 82]
            elif 40 <= c <= 47:
                bg = _PALETTE16[c - 40]
            elif 100 <= c <= 107:
                bg = _PALETTE16[c - 92]
            elif c in (38, 48) and i + 1 < len(p):
                if p[i + 1] == 2 and i + 4 < len(p):
                    col = "#%02x%02x%02x" % tuple(max(0, min(255, x)) for x in p[i + 2:i + 5])
                    i += 4
                elif p[i + 1] == 5 and i + 2 < len(p):
                    col = _c256(p[i + 2])
                    i += 2
                else:
                    col = ""
                if c == 38:
                    fg = col
                else:
                    bg = col
            i += 1
    if pos < len(row):
        out.append((plain(row[pos:]), fg, bg))
    return [s for s in out if s[0]]
