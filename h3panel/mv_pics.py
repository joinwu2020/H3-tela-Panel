# -*- coding: utf-8 -*-
"""Picture lists of the MV tab: one line per picture with a second column (kind of singer, or the windows of a set)."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from . import core, mv_cast
from .widgets import _initial, _types, enable_drop, open_path


class PicRows(ttk.Frame):
    """kind "cast": [[picture, man / woman / animal]]; kind "sets": [[picture, "1-8, 20"]]."""

    def __init__(self, master, kind: str, t) -> None:
        super().__init__(master)
        self.kind, self.t = kind, t
        self.rows: list[dict] = []
        self.bare: dict = {}                                    # cast without pictures: a singer made of RefMods only
        self.first = 1                                         # number of the first picture
        self.on_change = lambda: None
        self.picked = lambda: ""                               # windows selected in the list below, as text
        self.columnconfigure(0, weight=1)
        self.body = ttk.Frame(self)
        self.body.grid(row=0, column=0, sticky="ew")
        self.body.columnconfigure(1, weight=1)
        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew")
        ttk.Button(bar, text=t("add"), width=6, command=self.add).pack(side="left")
        hint = ttk.Label(bar, text=t("h_mv_" + kind), foreground="#888", justify="left")
        hint.pack(side="left", padx=8, fill="x", expand=True)
        bar.bind("<Configure>", lambda e: hint.configure(wraplength=max(200, e.width - 90)))
        self.empty = ttk.Label(self.body, text=t("drop_here"), foreground="#999")
        for w in (self, self.body, bar, hint, self.empty):
            enable_drop(w, self.extend)
        self.set([])

    # ---- data
    def get(self) -> list[list[str]]:
        rows = [[r["path"], r["var"].get().strip()] for r in self.rows]
        return rows or ([["", self.bare["var"].get()]] if self.kind == "cast" and self.bare["var"].get() else [])

    def set(self, items) -> None:
        items = [[*x, ""][:2] for x in items or []]
        self.rows = [self._new(*x) for x in items if x[0] and Path(x[0]).is_file()]
        self.bare = self._new(*next((x for x in items if not x[0]), ["", ""]))
        self._render()

    def _new(self, path: str, value: str = "") -> dict:
        r = {"path": path, "var": tk.StringVar(value=value)}
        r["var"].trace_add("write", lambda *_: (self._names(), self.on_change()))
        return r

    def extend(self, paths) -> None:
        have = [r["path"] for r in self.rows]
        for p in paths:
            p = str(p).strip()
            if Path(p).suffix.lower() in core.EXT["image"] and Path(p).is_file() and p not in have:
                self.rows.append(self._new(p))
                have.append(p)
        self._render()

    def add(self) -> None:
        self.extend(filedialog.askopenfilenames(filetypes=_types("image", self.t), **_initial("image")))

    def _remove(self, r: dict) -> None:
        self.rows.remove(r)
        self._render()

    def _up(self, r: dict) -> None:
        i = self.rows.index(r)
        if i:
            self.rows[i - 1], self.rows[i] = r, self.rows[i - 1]
            self._render()

    def _names(self) -> None:
        """In front of a line: 男1, 女2 … or 景1, 景2 … with the picture it is for the model."""
        if self.kind == "sets":
            for i, r in enumerate(self.rows, 1):
                if r.get("label") and r["label"].winfo_exists():
                    r["label"].configure(text=f"{self.t('mv_set')}{self.first + i - 1}  <Picture {self.first + i - 1}>")
        else:
            for i, r in enumerate(self.rows, 1):
                k = r["var"].get()
                if r.get("label") and r["label"].winfo_exists():
                    r["label"].configure(text=f"{self.t('mv_kind_' + k) if k else self.t('f_cast')}{i}  <Picture {i}>")

    # ---- lines
    def number_from(self, first: int) -> None:
        if first != self.first:
            self.first = first
            self._render(quiet=True)

    def _render(self, quiet: bool = False) -> None:
        for w in self.body.winfo_children():
            if w is not self.empty:
                w.destroy()
        if self.rows:
            self.empty.grid_remove()
        else:
            self.empty.grid(row=0, column=0, columnspan=7, sticky="w", pady=2)
        only = [self.bare] if self.kind == "cast" and not self.rows else []
        for i, r in enumerate(self.rows or only, 1 if only else 0):
            a = ttk.Label(self.body, text=f"<Picture {self.first + i}>" if r["path"] else self.t("mv_bare"))
            a.grid(row=i, column=0, sticky="w")
            r["label"] = a
            b = ttk.Label(self.body, text=Path(r["path"]).name if r["path"] else "", cursor="hand2" if r["path"] else "")
            b.grid(row=i, column=1, sticky="ew", padx=6)
            b.bind("<Double-Button-1>", lambda _e, p=r["path"]: open_path(p))
            for w in (a, b):
                enable_drop(w, self.extend)
            if self.kind == "cast":
                names = [self.t("mv_kind_" + (k or "none")) for k in mv_cast.KINDS]
                c = ttk.Combobox(self.body, state="readonly", values=names, width=12)
                c.current(mv_cast.KINDS.index(r["var"].get()) if r["var"].get() in mv_cast.KINDS else 0)
                c.bind("<<ComboboxSelected>>", lambda _e, c=c, r=r: r["var"].set(mv_cast.KINDS[c.current()]))
                c.grid(row=i, column=3, padx=2, pady=1)
                if not r["path"]:
                    continue
            else:
                ttk.Label(self.body, text=self.t("mv_windows")).grid(row=i, column=2)
                ttk.Entry(self.body, textvariable=r["var"], width=18).grid(row=i, column=3, padx=2, pady=1)
                ttk.Button(self.body, text=self.t("mv_take"), command=lambda r=r: r["var"].set(self.picked() or r["var"].get())).grid(row=i, column=4)
            ttk.Button(self.body, text="↑", width=3, command=lambda r=r: self._up(r)).grid(row=i, column=5, padx=(4, 0))
            ttk.Button(self.body, text="✕", width=3, command=lambda r=r: self._remove(r)).grid(row=i, column=6)
        self._names()
        if not quiet:
            self.on_change()
