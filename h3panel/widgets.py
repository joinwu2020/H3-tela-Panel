# -*- coding: utf-8 -*-
"""Shared Tk helpers: drag & drop (tkinterdnd2, optional), copy/paste menus, file pickers, mode form."""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from . import core


class FilterCombo(ttk.Combobox):
    """Model / LoRA picker: type in the box and the list under it filters live (case-insensitive, several words =
    all must match). The list is drawn inside the same window (no popup window), so the keyboard focus never
    leaves the box. ↑↓ move, Enter / click picks, Esc closes. The ▼ arrow also shows only the filtered entries."""

    def __init__(self, master, values=(), free_text: bool = False, **kw):
        kw["state"] = "normal"
        kw.pop("postcommand", None)
        super().__init__(master, values=list(values), **kw)
        self._all = list(values)
        self._free = free_text
        self._last = self.get()
        self._lb: tk.Listbox | None = None
        self._hits: list[str] = []
        self.bind("<KeyRelease>", self._on_key, add="+")
        self.bind("<Down>", self._down, add="+")
        self.bind("<Up>", self._up, add="+")
        self.bind("<Return>", self._enter, add="+")
        self.bind("<KP_Enter>", self._enter, add="+")
        self.bind("<Escape>", lambda e: self._close(), add="+")
        self.bind("<FocusOut>", lambda e: self.after(200, self._focus_out), add="+")
        self.bind("<<ComboboxSelected>>", lambda e: self._remember(), add="+")
        self.bind("<Destroy>", lambda e: self._close(), add="+")

    # ---- list handling -------------------------------------------------------------------------------------------
    def set_all(self, values) -> None:
        self._all = list(values)
        ttk.Combobox.configure(self, values=self._all)

    def __setitem__(self, key, value):
        if key == "values":
            self.set_all(value)
        else:
            super().__setitem__(key, value)

    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self.set_all(kw.pop("values"))
            if not kw and not cnf:
                return None
        return super().configure(cnf, **kw)

    config = configure

    def current(self, newindex=None):
        if newindex is None:
            v = self.get()
            return self._all.index(v) if v in self._all else -1
        self.set(self._all[newindex])
        self._remember()
        return None

    def _remember(self) -> None:
        self._last = self.get()
        self._close()

    def _filter(self, text: str) -> list[str]:
        words = text.lower().split()
        if not words:
            return list(self._all)
        return [v for v in self._all if all(w in v.lower() for w in words)]

    # ---- keyboard ------------------------------------------------------------------------------------------------
    _NAV = {"Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "ISO_Left_Tab", "Shift_L", "Shift_R",
            "Control_L", "Control_R", "Alt_L", "Alt_R", "Left", "Right", "Home", "End"}

    def _on_key(self, e):
        if e.keysym in self._NAV:
            return None
        hits = self._filter(self.get())
        ttk.Combobox.configure(self, values=hits)     # the ▼ list shows the same filtered entries
        self._show(hits)
        return None

    def _down(self, e):
        if self._lb is None:
            hits = self._filter(self.get())
            ttk.Combobox.configure(self, values=hits)
            self._show(hits)
            return "break"
        self._step(1)
        return "break"

    def _up(self, e):
        if self._lb is None:
            return None
        self._step(-1)
        return "break"

    def _step(self, d: int) -> None:
        lb = self._lb
        n = lb.size()
        if not n:
            return
        cur = lb.curselection()
        i = (cur[0] + d) if cur else (0 if d > 0 else n - 1)
        i = max(0, min(n - 1, i))
        lb.selection_clear(0, "end")
        lb.selection_set(i)
        lb.activate(i)
        lb.see(i)

    def _enter(self, e):
        if self._lb is not None:
            cur = self._lb.curselection()
            if cur:
                self._choose(self._hits[cur[0]])
            elif len(self._hits) >= 1:
                self._choose(self._hits[0])
            return "break"
        return None

    def _choose(self, value: str) -> None:
        self._close()
        self.set(value)
        self.icursor("end")
        self._last = value
        ttk.Combobox.configure(self, values=self._all)
        self.event_generate("<<ComboboxSelected>>")

    # ---- the in-window list --------------------------------------------------------------------------------------
    def _show(self, hits: list[str]) -> None:
        self._hits = hits
        if not hits:
            self._close()
            return
        top = self.winfo_toplevel()
        if self._lb is None:
            self._lb = tk.Listbox(top, takefocus=0, activestyle="none", exportselection=False,
                                  relief="solid", borderwidth=1, highlightthickness=0)
            self._lb.bind("<ButtonPress-1>", self._click)
            self._lb.bind("<MouseWheel>", lambda e: (self._lb.yview_scroll(-1 if e.delta > 0 else 1, "units"),
                                                     "break")[1])
            self._lb.bind("<Button-4>", lambda e: (self._lb.yview_scroll(-1, "units"), "break")[1])
            self._lb.bind("<Button-5>", lambda e: (self._lb.yview_scroll(1, "units"), "break")[1])
        lb = self._lb
        lb.delete(0, "end")
        for h in hits:
            lb.insert("end", h)
        lb.configure(height=min(12, len(hits)))
        self.update_idletasks()
        x = self.winfo_rootx() - top.winfo_rootx()
        y = self.winfo_rooty() - top.winfo_rooty() + self.winfo_height()
        w = max(self.winfo_width(), 360)
        w = min(w, max(120, top.winfo_width() - x))
        rows = min(12, len(hits))
        h = rows * (lb.winfo_reqheight() // max(1, int(lb.cget("height")))) + 2
        if y + h > top.winfo_height():                 # no room below: open upwards
            y = max(0, self.winfo_rooty() - top.winfo_rooty() - h)
        lb.place(x=x, y=y, width=w, height=h)
        lb.lift()

    def _click(self, e):
        i = self._lb.nearest(e.y)
        if 0 <= i < len(self._hits):
            self._choose(self._hits[i])
        return "break"

    def _close(self) -> None:
        if self._lb is not None:
            try:
                self._lb.destroy()
            except tk.TclError:
                pass
            self._lb = None

    def _focus_out(self) -> None:
        try:
            if self.focus_get() is self:
                return
        except (KeyError, tk.TclError):
            pass
        self._close()
        ttk.Combobox.configure(self, values=self._all)
        if not self._free and self.get() not in self._all:
            self.set(self._last)


try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
    HAS_DND = True
except Exception:  # noqa: BLE001
    DND_FILES, TkinterDnD, HAS_DND = None, None, False



def make_root() -> tk.Tk:
    return TkinterDnD.Tk() if HAS_DND else tk.Tk()


# ---------------------------------------------------------------- clipboard: right-click menu + shortcuts

def _event_widget_ops(w: tk.Widget, t: Callable[[str], str]) -> tk.Menu:
    m = tk.Menu(w, tearoff=0)
    m.add_command(label=t("cut"), command=lambda: w.event_generate("<<Cut>>"))
    m.add_command(label=t("copy"), command=lambda: w.event_generate("<<Copy>>"))
    m.add_command(label=t("paste"), command=lambda: w.event_generate("<<Paste>>"))
    m.add_separator()
    m.add_command(label=t("select_all"), command=lambda: select_all(w))
    return m


def select_all(w: tk.Widget) -> str:
    if isinstance(w, tk.Text):
        w.tag_add("sel", "1.0", "end-1c")
        w.mark_set("insert", "end-1c")
    else:
        w.select_range(0, "end")
        w.icursor("end")
    return "break"


def enable_clipboard(root: tk.Tk, t: Callable[[str], str]) -> None:
    """Right-click menu for every Entry/Text, and Ctrl+A/C/V/X that also work with a Chinese IME or keyboard layout."""
    def popup(e):
        w = e.widget
        if isinstance(w, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox, ttk.Spinbox)):
            w.focus_set()
            _event_widget_ops(w, t).tk_popup(e.x_root, e.y_root)

    for cls in ("Entry", "TEntry", "Text", "TCombobox", "TSpinbox"):
        root.bind_class(cls, "<Button-3>", popup, add="+")
        root.bind_class(cls, "<Control-a>", lambda e: select_all(e.widget))
        root.bind_class(cls, "<Control-A>", lambda e: select_all(e.widget))

    # keycode-based fallback: Ctrl+C/V/X stop working when the keysym is not latin (IME active)
    codes = {67: "<<Copy>>", 86: "<<Paste>>", 88: "<<Cut>>", 65: "select_all"}

    def on_ctrl(e):
        if not (e.state & 0x4) or e.keysym.lower() in ("c", "v", "x", "a"):
            return None
        ev = codes.get(e.keycode)
        if not ev:
            return None
        if ev == "select_all":
            return select_all(e.widget)
        e.widget.event_generate(ev)
        return "break"

    for cls in ("Entry", "TEntry", "Text", "TCombobox", "TSpinbox"):
        root.bind_class(cls, "<KeyPress>", on_ctrl, add="+")


# ---------------------------------------------------------------- drag & drop

def parse_drop(root: tk.Misc, data: str) -> list[str]:
    try:
        return [p for p in root.tk.splitlist(data) if p]
    except tk.TclError:
        return [data]


def enable_drop(widget: tk.Widget, on_files: Callable[[list[str]], None]) -> None:
    if not HAS_DND:
        return
    widget.drop_target_register(DND_FILES)
    widget.dnd_bind("<<Drop>>", lambda e: on_files(parse_drop(widget, e.data)))


def enable_text_drop(text: tk.Text) -> None:
    """Dropping a .txt/.md onto a prompt box inserts its contents; other files insert the path."""
    def on_files(paths):
        for p in paths:
            fp = Path(p)
            if fp.suffix.lower() in (".txt", ".md") and fp.is_file():
                text.insert("insert", fp.read_text(encoding="utf-8-sig", errors="replace"))
            else:
                text.insert("insert", p)
    enable_drop(text, on_files)


def open_path(p: str) -> None:
    if not p:
        return
    if os.name == "nt":
        os.startfile(p)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", p])


def reveal(p: str) -> None:
    if os.name == "nt" and Path(p).exists():
        subprocess.Popen(["explorer", "/select,", str(Path(p))])
    else:
        open_path(str(Path(p).parent))


# ---------------------------------------------------------------- file inputs

INITIAL_DIR = {"path": ""}      # set from Settings → input_dir


REFMOD_DIR = {"path": ""}       # models/refmods (set by the app)


def _initial(kind: str = "") -> dict:
    sub = {"refmod": "refmods", "cnet": "model_patches", "dial": "dials"}.get(kind)
    d = str(Path(REFMOD_DIR["path"]).parent / sub) if sub and REFMOD_DIR["path"] else INITIAL_DIR["path"]
    if sub and not Path(d).is_dir():
        d = INITIAL_DIR["path"]
    return {"initialdir": d} if d and Path(d).is_dir() else {}


MODEL_KINDS = {"refmod": "refmods", "cnet": "model_patches", "dial": "dials"}


class ScrollFrame(ttk.Frame):
    """Vertical scroll container for a tab: the content fills the height when it fits (the prompt box can grow)
    and scrolls when a fold makes it taller than the window. Mouse wheel scrolls unless the pointer is over a
    widget that scrolls by itself (text, list)."""

    def __init__(self, master, **kw) -> None:
        super().__init__(master, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self._fit())
        self.canvas.bind("<Configure>", lambda e: self._fit())
        self.canvas.bind_all("<MouseWheel>", self._wheel, add="+")
        self.canvas.bind_all("<Button-4>", self._wheel, add="+")
        self.canvas.bind_all("<Button-5>", self._wheel, add="+")
        self._shown = False

    def _fit(self) -> None:
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        need = self.inner.winfo_reqheight()
        self.canvas.itemconfigure(self.win, width=cw, height=max(need, ch))
        self.canvas.configure(scrollregion=(0, 0, cw, max(need, ch)))
        over = need > ch + 1
        if over != self._shown:
            (self.vsb.pack(side="right", fill="y", before=self.canvas) if over else self.vsb.pack_forget())
            self._shown = over
        if not over:
            self.canvas.yview_moveto(0)

    def _wheel(self, e) -> None:
        if not self._shown or not self.winfo_ismapped():
            return
        w = e.widget
        try:
            if not str(w).startswith(str(self)) or w.winfo_class() in ("Text", "Listbox", "TCombobox", "Canvas") \
                    and w is not self.canvas:
                return
        except (AttributeError, tk.TclError):
            return
        step = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
        self.canvas.yview_scroll(step * 3, "units")


def refit(w) -> None:
    """After a fold opened or closed inside a ScrollFrame: Tk reports no size change there because the frame has a fixed
    height, so without this the prompt box is squeezed away instead of the page getting a scroll bar."""
    while w is not None and not isinstance(w, ScrollFrame):
        w = w.master
    if w is not None:
        w.after_idle(lambda: (w.update_idletasks(), w._fit()))


def stop_button(master, app) -> ttk.Button:
    """'■ Stop tela' for every tab: kills the running tela.exe at once (queued jobs keep waiting).
    Enabled only while a job runs."""
    btn = ttk.Button(master, text="■ " + app.t("stop_tela"), state="disabled")

    def stop() -> None:
        if app.queue.stop_current():
            app.status(app.t("tela_stopped"))
        btn.configure(state="disabled")

    def poll() -> None:
        try:
            btn.configure(state="normal" if app.queue.current else "disabled")
            btn.after(400, poll)
        except tk.TclError:
            pass

    btn.configure(command=stop)
    btn.after(400, poll)
    return btn


def model_files(kind: str) -> dict[str, str]:
    """name → path of the model files of one kind under models_dir (RefMods, ControlNets, Dials)."""
    sub = MODEL_KINDS.get(kind)
    if not sub or not REFMOD_DIR["path"]:
        return {}
    root = Path(REFMOD_DIR["path"]).parent / sub
    exts = core.EXT.get(kind, (".safetensors",))
    out: dict[str, str] = {}
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() in exts:
                out.setdefault(str(p.relative_to(root)), str(p))
    return out


def model_picker(master, kind: str, on_pick: Callable[[str], None], textvariable=None) -> "FilterCombo":
    """One shared type-to-filter picker for every model folder (refreshes its list each time it gets focus)."""
    cb = FilterCombo(master, textvariable=textvariable, free_text=True)
    files: dict[str, str] = {}

    def refresh(e=None):
        files.clear()
        files.update(model_files(kind))
        cb.set_all(list(files))

    def picked(e=None):
        name = cb.get()
        if name in files:
            on_pick(files[name])

    cb.bind("<FocusIn>", refresh, add="+")
    cb.bind("<<ComboboxSelected>>", picked, add="+")
    refresh()
    return cb


def _types(kind: str, t) -> list[tuple[str, str]]:
    exts = core.EXT.get(kind, ())
    return [(t("kind_" + kind), " ".join("*" + e for e in exts)), (t("all_files"), "*.*")]


class FileList(ttk.Frame):
    """Multiple files (e.g. <Picture 1>…). Drop files, add, remove, reorder."""

    def __init__(self, master, kind: str, t, on_change: Callable[[], None] | None = None) -> None:
        super().__init__(master)
        self.kind, self.t, self.on_change = kind, t, on_change
        self.paths: list[str] = []
        self.lb = tk.Listbox(self, height=4, activestyle="none", selectmode="extended")
        self.lb.grid(row=0, column=0, rowspan=5, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)                # spare height goes to the list, buttons stay on top
        for i, (key, fn) in enumerate((("add", self.add), ("remove", self.remove), ("up", lambda: self.move(-1)),
                                       ("down", lambda: self.move(1)))):
            ttk.Button(self, text=t(key), width=6, command=fn).grid(row=i, column=1, sticky="ew", padx=(4, 0))
        self.columnconfigure(0, weight=1)
        self.lb.bind("<Delete>", lambda e: self.remove())
        self.lb.bind("<Double-Button-1>", lambda e: self._open())
        if kind in MODEL_KINDS:                       # model folder: type a keyword to add (same picker everywhere)
            def add_one(p: str) -> None:
                self.extend([p])
                self.after(1, lambda: quick.set(""))
            quick = model_picker(self, kind, add_one)
            quick.configure(width=66)
            quick.grid(row=5, column=0, columnspan=2, sticky="w", pady=(3, 0))
        enable_drop(self.lb, self.extend)
        self._render()

    def _ok(self, p: str) -> bool:
        return Path(p).suffix.lower() in core.EXT.get(self.kind, ()) and Path(p).is_file()

    def extend(self, paths: list[str]) -> None:
        for p in paths:
            if self._ok(p) and p not in self.paths:
                self.paths.append(p)
        self._render()

    def add(self) -> None:
        self.extend(list(filedialog.askopenfilenames(filetypes=_types(self.kind, self.t), **_initial(self.kind))))

    def remove(self) -> None:
        for i in reversed(self.lb.curselection()):
            del self.paths[i]
        self._render()

    def move(self, d: int) -> None:
        sel = self.lb.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + d
        if 0 <= j < len(self.paths):
            self.paths[i], self.paths[j] = self.paths[j], self.paths[i]
            self._render()
            self.lb.selection_set(j)

    def _open(self) -> None:
        sel = self.lb.curselection()
        if sel:
            open_path(self.paths[sel[0]])

    def _render(self) -> None:
        self.lb.delete(0, "end")
        if not self.paths:
            self.lb.insert("end", self.t("drop_here"))
            self.lb.itemconfigure(0, foreground="#999")
        for i, p in enumerate(self.paths, 1):
            self.lb.insert("end", f"<Picture {i}>  {Path(p).name}" if self.kind == "image" else Path(p).name)
        if self.on_change:
            self.on_change()

    def get(self) -> list[str]:
        return list(self.paths)

    def set(self, paths) -> None:
        self.paths = [p for p in (paths or []) if Path(p).is_file()]
        self._render()


class FileField(ttk.Frame):
    """One file. Drop onto the entry, or browse."""

    def __init__(self, master, kind: str, t) -> None:
        super().__init__(master)
        self.kind, self.t = kind, t
        self.var = tk.StringVar()
        if kind in MODEL_KINDS:                       # model folder: type to filter (same picker as LoRA / checkpoint)
            e = model_picker(self, kind, self.var.set, textvariable=self.var)
        else:
            e = ttk.Entry(self, textvariable=self.var)
        e.pack(side="left", fill="x", expand=True)
        ttk.Button(self, text="…", width=3, command=self.browse).pack(side="left", padx=(4, 0))
        ttk.Button(self, text="✕", width=3, command=lambda: self.var.set("")).pack(side="left")
        enable_drop(e, lambda ps: self.var.set(ps[0].strip()) if ps else None)

    def browse(self) -> None:
        p = filedialog.askopenfilename(filetypes=_types(self.kind, self.t), **_initial(self.kind))
        if p:
            self.var.set(p)

    def get(self) -> str:
        return self.var.get().strip().strip('"')

    def set(self, v) -> None:
        self.var.set(v or "")


class LoraList(ttk.Frame):
    """Any number of LoRAs: file / strength (any value) / mode. Rows apply in order after the preset's LoRAs."""

    MODES = ["auto", "fold", "branch", "ref"]

    def __init__(self, master, t, on_pick=None) -> None:
        super().__init__(master)
        self.t = t
        self.on_pick = on_pick
        self.rows: list[dict] = []
        self.files: list[str] = []
        self.body = ttk.Frame(self)
        self.body.pack(fill="x")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(2, 0))
        ttk.Button(bar, text=self.t("lora_add"), command=lambda: self.add_row()).pack(side="left")
        ttk.Label(bar, text=self.t("lora_hint"), foreground="#888", wraplength=760, justify="left").pack(side="left", padx=8)

    def set_files(self, files: list[str]) -> None:
        self.files = files
        for r in self.rows:
            r["box"]["values"] = files

    def add_row(self, file: str = "", strength: float = 1.0, mode: str = "auto") -> None:
        f = ttk.Frame(self.body)
        f.pack(fill="x", pady=1)
        row = {"frame": f, "file": tk.StringVar(value=file), "st": tk.StringVar(value=f"{float(strength):g}"),
               "mode": tk.StringVar(value=mode if mode in self.MODES else "auto")}
        row["box"] = FilterCombo(f, textvariable=row["file"], values=self.files, width=66)
        row["box"].pack(side="left")
        row["box"].bind("<<ComboboxSelected>>", lambda e: self.on_pick and self.on_pick(row))
        ttk.Label(f, text=self.t("f_lora_strength")).pack(side="left", padx=(6, 2))
        ttk.Spinbox(f, textvariable=row["st"], from_=-1000, to=1000, increment=0.05, width=7).pack(side="left")
        ttk.Combobox(f, textvariable=row["mode"], values=self.MODES, state="readonly", width=7).pack(side="left", padx=4)
        ttk.Button(f, text="↑", width=2, command=lambda: self._move(row, -1)).pack(side="left")
        ttk.Button(f, text="✕", width=2, command=lambda: self._remove(row)).pack(side="left")
        self.rows.append(row)

    def _remove(self, row) -> None:
        row["frame"].destroy()
        self.rows.remove(row)

    def _move(self, row, d) -> None:
        i = self.rows.index(row)
        j = i + d
        if 0 <= j < len(self.rows):
            vals = self.get()
            vals[i], vals[j] = vals[j], vals[i]
            self.set(vals)

    def get(self) -> list[list]:
        out = []
        for r in self.rows:
            if not r["file"].get():
                continue
            try:
                st = float(r["st"].get())
            except ValueError:
                st = 1.0
            out.append([r["file"].get(), round(st, 3), r["mode"].get()])
        return out

    def set(self, items) -> None:
        for r in list(self.rows):
            self._remove(r)
        for it in items or []:
            self.add_row(*(list(it) + [1.0, "auto"])[:3])


# ---------------------------------------------------------------- generic mode form (used by every generation tab)

class ModeForm(ttk.Frame):
    def __init__(self, master, app, mode: str) -> None:
        super().__init__(master, padding=8)
        self.app, self.mode, self.t = app, mode, app.t
        self.spec = core.MODES[mode]
        self.widgets: dict[str, Any] = {}
        self.columnconfigure(1, weight=1)
        self._build()
        self.load_state()
        if hasattr(self, "adv"):
            self._toggle_adv(init=True)                # summary of the loaded values
        if "variant" in self.widgets:                  # Viggle Remake: swap / edit picks the matching checkpoint
            self.widgets["variant"].trace_add("write", lambda *_: self._match_variant())

    # ---- build
    def _label(self, row: int, key: str, parent=None) -> None:
        ttk.Label(parent or self, text=self.t("f_" + key)).grid(row=row, column=0, sticky="nw", padx=(0, 8), pady=3)

    def _field(self, row: int, f: dict, parent=None) -> None:
        parent = parent or self
        key, typ = f["key"], f["type"]
        self._label(row, key, parent)
        if f.get("label"):                             # e.g. 參考圖（選填）on the text-to-image tabs
            parent.grid_slaves(row=row, column=0)[0].configure(text=self.t(f["label"]))
        hint_key = f"h_{self.mode}_{key}"
        hint = self.t(hint_key) if hint_key in self.t.base else ""

        def with_hint(make):
            """Fixed-size control with its grey hint right next to it (wraps instead of running off the window)."""
            box = ttk.Frame(parent)
            box.grid(row=row, column=1, columnspan=2, sticky="ew", pady=3)
            w = make(box)
            w.pack(side="left", anchor="n")
            if hint:
                lab = ttk.Label(box, text=hint, foreground="#888", justify="left", wraplength=700)
                lab.pack(side="left", padx=8, fill="x", expand=True, anchor="w")
                box.bind("<Configure>", lambda e, l=lab, ww=w: l.configure(
                    wraplength=max(200, e.width - ww.winfo_width() - 24)), add="+")
            return w
        if typ == "combo":
            var = tk.StringVar(value=str(f.get("default", "")))
            width = max(12, min(28, max((len(str(o)) for o in f.get("options", [])), default=12) + 2))
            with_hint(lambda b: ttk.Combobox(b, textvariable=var, values=f.get("options", []), state="readonly",
                                             width=width))
            self.widgets[key] = var
        elif typ in ("int", "float"):
            var = tk.StringVar(value=str(f.get("default", "")))
            inc = 1 if typ == "int" else 0.5
            with_hint(lambda b: ttk.Spinbox(b, textvariable=var, from_=f.get("min", 0), to=f.get("max", 9999),
                                            increment=inc, width=12))
            self.widgets[key] = var
        elif typ == "check":
            var = tk.BooleanVar(value=bool(f.get("default")))
            ttk.Checkbutton(parent, variable=var, text=self.t("f_" + key + "_hint")).grid(row=row, column=1, sticky="w")
            self.widgets[key] = var
        elif typ == "files":
            w = FileList(parent, f.get("kind", "image"), self.t)
            w.grid(row=row, column=1, sticky="ew", pady=3)
            self.widgets[key] = w
        elif typ == "file":
            w = FileField(parent, f.get("kind", "image"), self.t)
            w.grid(row=row, column=1, sticky="ew", pady=3)
            self.widgets[key] = w
        elif typ == "text":
            var = tk.StringVar()
            if hint:
                with_hint(lambda b: ttk.Entry(b, textvariable=var, width=40))
            else:
                ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", pady=3)
            self.widgets[key] = var

    def _build(self) -> None:
        r = 0
        # saved setups: whole form (prompt, files, model, LoRAs, sizes…) under a name
        self._label(r, "saved")
        sv = ttk.Frame(self)
        sv.grid(row=r, column=1, columnspan=2, sticky="ew", pady=(0, 6))
        self.saved_name = tk.StringVar()
        self.saved_box = ttk.Combobox(sv, textvariable=self.saved_name, width=36)
        self.saved_box.pack(side="left")
        self.saved_box.bind("<<ComboboxSelected>>", lambda e: self.load_saved())
        ttk.Button(sv, text=self.t("saved_load"), command=self.load_saved).pack(side="left", padx=(6, 0))
        ttk.Button(sv, text=self.t("saved_save"), command=self.save_saved).pack(side="left", padx=4)
        ttk.Button(sv, text=self.t("saved_delete"), command=self.delete_saved).pack(side="left")
        ttk.Label(sv, text=self.t("saved_hint"), foreground="#888", wraplength=560, justify="left").pack(side="left", padx=8)
        r += 1
        # model row
        self._label(r, "checkpoint")
        self.ckpt = tk.StringVar()
        cf = ttk.Frame(self)
        cf.grid(row=r, column=1, columnspan=2, sticky="w", pady=3)
        self.ckpt_box = FilterCombo(cf, textvariable=self.ckpt, width=72)
        self.ckpt_box.pack(side="left")
        ttk.Button(cf, text="↻", width=3, command=lambda: self.refresh_models(True)).pack(side="left", padx=(4, 0))
        r += 1
        self._label(r, "preset")
        self.preset = tk.StringVar()
        ids = [p["id"] for p in core.PRESETS[self.mode]]
        self.preset_box = ttk.Combobox(self, state="readonly", values=[self.t("preset_" + i) for i in ids],
                                       width=max(24, max(len(self.t("preset_" + i)) for i in ids) + 4))
        self.preset_box.grid(row=r, column=1, sticky="w", pady=3)
        self.preset_box.bind("<<ComboboxSelected>>", lambda e: (self.preset.set(ids[self.preset_box.current()]),
                                                                self._sync_preset_loras(),
                                                                self._match_preset_ckpt()))
        self._preset_ids = ids
        r += 1
        self._label(r, "lora")
        self.loras = LoraList(self, self.t, on_pick=self._lora_follow)
        self.loras.grid(row=r, column=1, columnspan=2, sticky="ew", pady=3)
        r += 1
        # materials stay visible; every other option sits in a fold-away box so the file lists and the prompt
        # get the room (open / closed is remembered per tab)
        adv_files = {"control", "controlnet", "dials", "prompt_refs", "extend", "dub_lock"}   # optional extras live in the fold too
        keep = lambda f: (f["type"] in ("files", "file") and f["key"] not in adv_files) \
            or f["key"] == "variant"  # noqa: E731  (swap / edit stays visible)
        mats = [f for f in self.spec["fields"] if keep(f)]
        opts = [f for f in self.spec["fields"] if not keep(f)]
        for f in mats:
            self._field(r, f)
            self.rowconfigure(r, weight=0)          # the prompt box takes the spare height, lists stay compact
            r += 1
        if opts:
            self.adv_open = tk.BooleanVar(value=bool(self.app.settings.get("fold_open_" + self.mode, False)))
            self.adv_btn = ttk.Button(self, command=self._toggle_adv, style="Toolbutton")
            self.adv_btn.grid(row=r, column=0, columnspan=3, sticky="w", pady=(4, 2))
            r += 1
            self.adv = ttk.Frame(self)
            self.adv.columnconfigure(1, weight=1)
            self.adv_row = r
            for i, f in enumerate(opts):
                self._field(i, f, self.adv)
            self._toggle_adv(init=True)
            r += 1
        self._label(r, "prompt")
        pf = ttk.Frame(self)
        pf.grid(row=r, column=1, columnspan=2, sticky="nsew", pady=3)
        self.prompt = tk.Text(pf, height=5, wrap="word", undo=True, font=("Microsoft JhengHei UI", 10))
        sb = ttk.Scrollbar(pf, command=self.prompt.yview)
        self.prompt.configure(yscrollcommand=sb.set)
        self.prompt.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        enable_text_drop(self.prompt)
        self.rowconfigure(r, weight=1)
        r += 1
        if self.mode in ("img", "ideo"):                 # multi-view character sheet templates
            from . import sheets
            sh = ttk.Frame(self)
            sh.grid(row=r, column=1, columnspan=2, sticky="ew", pady=(0, 4))
            ttk.Label(sh, text=self.t("sheet_tpl")).pack(side="left")
            self._sheet_ids = list(sheets.LAYOUTS)
            self.sheet_box = ttk.Combobox(sh, state="readonly", width=34, values=[self.t("sheet_" + k) for k in self._sheet_ids])
            self.sheet_box.current(0)
            self.sheet_box.pack(side="left", padx=6)
            ttk.Button(sh, text=self.t("sheet_apply"), command=self.apply_sheet).pack(side="left")
            ttk.Button(sh, text=self.t("pp_btn"), command=self.load_picture_prompt).pack(side="left", padx=(6, 0))
            self.sheet_msg = ttk.Label(sh, text=self.t("sheet_hint"), foreground="#888", wraplength=560, justify="left")
            self.sheet_msg.pack(side="left", padx=8)
            r += 1
            if self.mode == "img":                       # description -> H3 sheet -> single views -> RefMod
                oc = ttk.Frame(self)
                oc.grid(row=r, column=1, columnspan=2, sticky="ew", pady=(0, 4))
                ttk.Label(oc, text=self.t("oc_name")).pack(side="left")
                self.oc_name = ttk.Entry(oc, width=20)
                self.oc_name.pack(side="left", padx=6)
                ttk.Label(oc, text=self.t("oc_mp")).pack(side="left")
                self.oc_mp = ttk.Combobox(oc, state="readonly", width=4, values=core.MP_TIERS)
                self.oc_mp.set("8")
                self.oc_mp.pack(side="left", padx=6)
                ttk.Button(oc, text=self.t("oc_go"), command=self.one_click_refmod).pack(side="left")
                self.oc_msg = ttk.Label(oc, text=self.t("oc_hint"), foreground="#888", wraplength=520, justify="left")
                self.oc_msg.pack(side="left", padx=8)
                self.app.on_event(self._oc_event)
                r += 1
            pv = ttk.Frame(self)                         # single views of the latest sheet
            pv.grid(row=r, column=1, columnspan=2, sticky="nsew", pady=(0, 4))
            pb = ttk.Frame(pv)
            pb.pack(fill="x")
            self.sheet_btn = ttk.Button(pb, text=self.t("sheet_show"), command=self.toggle_sheet)
            self.sheet_btn.pack(side="left")
            self.sheet_info = ttk.Label(pb, text="", foreground="#06c")
            self.sheet_info.pack(side="left", padx=8)
            self.sheet_dir = ttk.Button(pb, text=self.t("sheet_folder"),
                                        command=lambda: open_path(str(sheets.folder(self._sheet_rec))))
            self.sheet_gal = sheets.Gallery(pv, lambda it: open_path(it["path"]))
            self.sheet_gal.cv.configure(height=380)
            self._sheet_rec = None
            self.app.on_event(lambda kind, job: kind == "finished" and job.get("mode") == self.mode
                              and sheets.usable(job) and self.show_sheet(job))
            r += 1
        ef = ttk.Frame(self)
        ef.grid(row=r, column=1, columnspan=2, sticky="ew")
        self.enh_btn = ttk.Button(ef, text=self.t("enhance"), command=self.enhance)
        self.enh_btn.pack(side="left")
        ttk.Button(ef, text=self.t("enhance_undo"), command=self.undo_enhance).pack(side="left", padx=6)
        self.enh_msg = ttk.Label(ef, text=self.t("enhance_hint"), foreground="#888", wraplength=760, justify="left")
        self.enh_msg.pack(side="left", padx=6)
        self._brief = None
        r += 1
        self._label(r, "prompt_neg")
        self.neg = tk.StringVar()
        ttk.Entry(self, textvariable=self.neg).grid(row=r, column=1, columnspan=2, sticky="ew", pady=3)
        r += 1
        self._label(r, "seed")
        self.seed = tk.StringVar(value="-1")
        sf = ttk.Frame(self)
        sf.grid(row=r, column=1, sticky="w")
        ttk.Spinbox(sf, textvariable=self.seed, from_=-1, to=2**31 - 1, width=14).pack(side="left")
        ttk.Label(sf, text=self.t("seed_hint"), foreground="#888").pack(side="left", padx=6)
        r += 1
        # 加入佇列 / 停止 / 釋放 VRAM / 顯示指令 live in the app's fixed bottom bar (shared by every tab)
        self.refresh_models()

    def _summary(self) -> str:
        """One-line summary of the folded options, e.g. 'auto · 0.57 · forced'."""
        bits = []
        for f in self.spec["fields"]:
            if f["type"] in ("files", "file") or f["key"] in ("variant",) or f["key"] not in self.widgets:
                continue
            try:
                v = self.widgets[f["key"]].get()
            except Exception:  # noqa: BLE001
                continue
            if f["type"] == "check":
                v = "✓" if v else ""
            if str(v).strip() not in ("", "0", "0.0"):
                bits.append(f"{self.t('f_' + f['key'])} {v}" if f["type"] in ("int", "float", "check", "text") else str(v))
        return " · ".join(bits)[:150]

    def _toggle_adv(self, init: bool = False) -> None:
        if not init:
            self.adv_open.set(not self.adv_open.get())
            self.app.settings["fold_open_" + self.mode] = self.adv_open.get()
            self.app.settings.save()
        if self.adv_open.get():
            self.adv.grid(row=self.adv_row, column=0, columnspan=3, sticky="ew")
            self.adv_btn.configure(text="▾ " + self.t("adv_options"))
        else:
            self.adv.grid_remove()
            self.adv_btn.configure(text="▸ " + self.t("adv_options") + "    " + self._summary())
        refit(self)

    # ---- models
    def refresh_models(self, force: bool = False) -> None:
        m = core.scan_models(self.app.settings, refresh=force)
        import re
        hint = re.compile(self.spec["ckpt_hint"], re.I)
        only = self.spec.get("ckpt_only")          # Ideogram tab lists Ideogram only; H3 tabs never list Ideogram
        m = dict(m, checkpoints=[p for p in m["checkpoints"]
                                 if bool(re.search(only or "ideogram", Path(p).name, re.I)) == bool(only)])
        variant = str(self.widgets["variant"].get()).lower() if "variant" in self.widgets else ""
        cks = sorted(m["checkpoints"], key=lambda p: (0 if hint.search(Path(p).name) else 1,
                                                       0 if variant and variant in Path(p).name.lower() else 1,
                                                       Path(p).name.lower()))
        self._ck_paths = cks
        self.ckpt_box["values"] = [Path(p).name for p in cks]
        self.loras.set_files(m["loras"])
        cur = getattr(self, "_want_ckpt", "")
        if cur in cks:
            self.ckpt_box.current(cks.index(cur))
        elif cks and not self.ckpt.get():
            self.ckpt_box.current(0)

    def _lora_follow(self, row) -> None:
        """Picking an acceleration LoRA switches to its sampling school (Studio alignSamplingForLora):
        AnyFlow2 → Euler 4 / shift 12/3, LightX2V → Euler 8 / 6/3, Pika → LCM 6, pi-H3 DWD → piflow 4."""
        fam = core.lora_family(row["file"].get())
        pid = core.FAMILY_PRESET.get(fam)
        ids = [p["id"] for p in core.PRESETS.get(self.mode, [])]
        if not pid or pid not in ids:
            return
        if fam == "pi_h3":                     # the DWD adapter is passed by the preset, not as a LoRA
            self.loras._remove(row)
        if self.preset.get() != pid:
            self.preset.set(pid)
            self.preset_box.current(ids.index(pid))
            self._sync_preset_loras(keep=row)
            self._match_preset_ckpt()
        self.app.status(self.t("lora_follow", name=self.t("preset_" + pid)))

    def _sync_preset_loras(self, keep=None) -> None:
        """The sampling preset owns the acceleration LoRA + steps + sampler: drop acceleration LoRAs of any other
        family from the user's list (style LoRAs stay). The checkpoint stays the user's choice."""
        pr = next((p for p in core.PRESETS.get(self.mode, []) if p["id"] == self.preset.get()), {})
        own = {k for k, v in core.FAMILY_PRESET.items() if v == pr.get("id")}
        dropped = []
        for r in list(self.loras.rows):
            fam = core.lora_family(r["file"].get())
            if r is not keep and ((fam and fam not in own) or pr.get("dwd")):     # pi-H3 DWD: no LoRA at all
                dropped.append(Path(r["file"].get()).name)
                self.loras._remove(r)
        if dropped:
            self.app.status(self.t("lora_dropped", name=", ".join(dropped)))

    def _match_preset_ckpt(self) -> None:
        """Each sampling school has its paired checkpoint (pi-H3 → FL2VA INT8, Pika → Ref2VA …): switch to it."""
        import re
        pr = next((p for p in core.PRESETS[self.mode] if p["id"] == self.preset.get()), {})
        pat = pr.get("ckpt") if pr.get("dwd") else None   # only pi-H3 DWD hard-requires a checkpoint (FL2VA INT8)
        if not pat or re.search(pat, Path(self.ckpt_path()).name, re.I):
            return
        for i, p in enumerate(getattr(self, "_ck_paths", [])):
            if re.search(pat, Path(p).name, re.I):
                self.ckpt_box.current(i)
                self.app.status(self.t("ckpt_follow_preset", name=Path(p).name))
                return
        self.app.status(self.t("ckpt_preset_missing"))

    def _match_variant(self) -> None:
        want = str(self.widgets["variant"].get() or "").lower()
        cur = Path(self.ckpt_path()).name.lower()
        if not want or want in cur:
            return
        for i, p in enumerate(self._ck_paths):
            name = Path(p).name.lower()
            if ("remake" in name or "viggle" in name) and want in name:
                self.ckpt_box.current(i)
                self.app.status(self.t("ckpt_follow_variant", name=Path(p).name))
                return

    def ckpt_path(self) -> str:
        i = self.ckpt_box.current()
        return self._ck_paths[i] if 0 <= i < len(self._ck_paths) else ""

    # ---- values
    def values(self) -> dict[str, Any]:
        v: dict[str, Any] = {"checkpoint": self.ckpt_path(), "preset": self.preset.get() or self._preset_ids[0],
                             "loras": self.loras.get(),
                             "prompt": self.prompt.get("1.0", "end").strip(), "prompt_neg": self.neg.get().strip(),
                             "seed": int(self._num(self.seed.get(), -1))}
        for f in self.spec["fields"]:
            w = self.widgets[f["key"]]
            if f["type"] in ("files", "file"):
                v[f["key"]] = w.get()
            elif f["type"] == "check":
                v[f["key"]] = bool(w.get())
            elif f["type"] in ("int", "float"):
                v[f["key"]] = self._num(w.get(), f.get("default", 0))
            else:
                v[f["key"]] = w.get()
        return v

    @staticmethod
    def _num(s, d):
        try:
            return float(s) if "." in str(s) or "e" in str(s).lower() else int(s)
        except (TypeError, ValueError):
            return d

    def set_values(self, v: dict[str, Any]) -> None:
        self._want_ckpt = v.get("checkpoint", "")
        if self._want_ckpt in getattr(self, "_ck_paths", []):
            self.ckpt_box.current(self._ck_paths.index(self._want_ckpt))
        pid = v.get("preset") or self._preset_ids[0]
        if pid in self._preset_ids:
            self.preset.set(pid)
            self.preset_box.current(self._preset_ids.index(pid))
        items = v.get("loras")
        if items is None and v.get("lora"):            # forms / history saved by the single-LoRA version
            items = [[v["lora"], v.get("lora_strength", 1.0), "auto"]]
        self.loras.set(items or [])
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", v.get("prompt", ""))
        self.neg.set(v.get("prompt_neg", ""))
        self.seed.set(str(v.get("seed", -1)))
        for f in self.spec["fields"]:
            if f["key"] in v:
                val = v[f["key"]]
                if f["type"] == "combo" and str(val) not in [str(o) for o in f["options"]]:
                    val = {"True": "141"}.get(str(val), f["default"])      # e.g. the old window checkbox
                self.widgets[f["key"]].set(val)

    # ---- saved setups (data/saved/<mode>.json)
    def _saved_file(self) -> Path:
        return core.DATA / "saved" / f"{self.mode}.json"

    def _saved(self) -> dict:
        return core.load_json(self._saved_file(), {})

    def refresh_saved(self) -> None:
        items = self._saved()
        self.saved_box["values"] = sorted(items, key=lambda k: items[k].get("_saved", ""), reverse=True)

    def save_saved(self) -> None:
        name = self.saved_name.get().strip()
        if not name:
            from tkinter import simpledialog
            name = (simpledialog.askstring(self.t("saved_save"), self.t("saved_ask_name"), parent=self) or "").strip()
            if not name:
                return
        items = self._saved()
        if name in items and not messagebox.askyesno(self.t("saved_save"), self.t("saved_overwrite", name=name), parent=self):
            return
        import time
        items[name] = dict(self.values(), _saved=time.strftime("%Y-%m-%d %H:%M"))
        core.save_json(self._saved_file(), items)
        self.saved_name.set(name)
        self.refresh_saved()
        self.app.status(self.t("saved_done", name=name))

    def load_saved(self) -> None:
        name = self.saved_name.get().strip()
        v = self._saved().get(name)
        if not v:
            return
        self.set_values(v)
        missing = [Path(p).name for k in ("pics", "first", "last", "video", "audio_file")
                   for p in ([v.get(k)] if isinstance(v.get(k), str) else (v.get(k) or [])) if p and not Path(p).is_file()]
        if v.get("checkpoint") and not Path(v["checkpoint"]).is_file():
            missing.insert(0, Path(v["checkpoint"]).name)
        if missing:
            messagebox.showwarning(self.t("saved_load"), self.t("saved_missing") + "\n" + "\n".join(missing), parent=self)
        self.app.status(self.t("saved_loaded", name=name))

    def delete_saved(self) -> None:
        name = self.saved_name.get().strip()
        items = self._saved()
        if name in items and messagebox.askyesno(self.t("saved_delete"), self.t("saved_confirm_delete", name=name), parent=self):
            del items[name]
            core.save_json(self._saved_file(), items)
            self.saved_name.set("")
            self.refresh_saved()

    def load_state(self) -> None:
        state = core.load_json(core.DATA / f"form_{self.mode}.json", None) or core.default_values(self.mode)
        self.set_values(state)
        self.refresh_saved()

    def save_state(self) -> None:
        core.save_json(core.DATA / f"form_{self.mode}.json", self.values())

    def reset(self) -> None:
        self.set_values(core.default_values(self.mode))

    # ---- actions
    def _err(self, e: Exception) -> None:
        msg = str(e)
        if msg.startswith("err_preset_lora:"):
            msg = self.t("err_preset_lora", name=msg.split(":", 1)[1])
        elif msg.startswith("err_two_distill:"):
            msg = self.t("err_two_distill", name=msg.split(":", 1)[1])
        elif msg.startswith("err_pins_count:"):
            _, n, m = msg.split(":")
            msg = self.t("err_pins_count", n=n, m=m)
        elif msg.startswith("err_pins_range:"):
            msg = self.t("err_pins_range", f=int(msg.split(":")[1]) - 1)
        else:
            msg = core.error_text(self.t, e)
        messagebox.showerror(self.t("app_title"), msg, parent=self)

    def apply_sheet(self) -> None:
        """Wrap the character description in the prompt box with the chosen multi-view layout; 16:9 at a large size."""
        from . import sheets
        def say(key, bad=False):
            self.sheet_msg.configure(text=self.t(key), foreground="#c00" if bad else "#080")
        kind, pics = self._sheet_ids[self.sheet_box.current()], self.widgets["pics"].get()
        desc = sheets.strip(self.prompt.get("1.0", "end"))
        bad = self._sheet_problem(kind, pics, desc)
        if bad:
            return say(bad, True)
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", sheets.build(kind, desc, len(pics)))
        self.widgets["ratio"].set("16:9")
        self.widgets["mp" if self.mode == "img" else "ideo_mp"].set("8" if self.mode == "img" else "4")
        if self.mode == "ideo":
            self.widgets["task"].set("t2i")
        self._toggle_adv(init=True)                    # refresh the summary of the folded options
        say("sheet_ready")

    def _sheet_problem(self, kind: str, pics: list, desc: str) -> str:
        """Locale key of what is missing: people are designed from words, animals / objects / places may use pictures."""
        from . import sheets
        if pics and (kind not in sheets.SUBJECT or self.mode != "img"):
            return "sheet_no_pics"
        return "" if desc or pics else "sheet_need_desc"

    def load_picture_prompt(self, path: str = "") -> None:
        """Fill the prompt box with the prompt stored in a ComfyUI / A1111 / tela picture (text only)."""
        from . import png_prompt
        path = path or filedialog.askopenfilename(filetypes=[("PNG / JPG / WebP", "*.png *.jpg *.jpeg *.webp"), ("*", "*.*")],
                                                  initialdir=INITIAL_DIR.get("path") or None)
        if not path:
            return
        text = png_prompt.read(path)
        if text:
            self.prompt.delete("1.0", "end")
            self.prompt.insert("1.0", text)
        self.sheet_msg.configure(text=self.t("pp_ok" if text else "pp_none", name=Path(path).name),
                                 foreground="#080" if text else "#c00")

    def one_click_refmod(self) -> None:
        """Queue one sheet with the model, LoRA and steps of this form; the worker cuts and bakes it when it is done."""
        from . import sheets
        v, desc = self.values(), sheets.strip(self.prompt.get("1.0", "end"))
        kind = self._sheet_ids[self.sheet_box.current()]
        bad = self._sheet_problem(kind, v["pics"], desc)
        if bad:
            return self.oc_msg.configure(text=self.t(bad), foreground="#c00")
        v.update(prompt=sheets.build(kind, desc, len(v["pics"])), ratio="16:9", mp=self.oc_mp.get(),
                 count=1, upscaler="off", auto_refmod=self.oc_name.get().strip())
        self.save_state()
        try:
            self.app.queue.submit(self.mode, v)
        except core.JobError as e:
            return self._err(e)
        self.oc_msg.configure(text=self.t("oc_queued", name=v["auto_refmod"] or "-"), foreground="#06c")

    def _oc_event(self, kind: str, job: dict) -> None:
        if kind != "finished" or (job.get("values") or {}).get("auto_refmod") is None:
            return
        if job.get("refmod"):
            self.oc_msg.configure(text=self.t("oc_done", name=Path(job["refmod"]).name), foreground="#080")
        else:
            err = job.get("refmod_error") or job.get("error") or job.get("status") or ""
            self.oc_msg.configure(text=self.t("oc_fail", err=str(err).strip()[:200]), foreground="#c00")

    def toggle_sheet(self) -> None:
        """Preview on / off; opening it shows the latest template picture of this tab."""
        from . import sheets
        if self.sheet_gal.winfo_manager():
            self.sheet_gal.pack_forget()
            self.sheet_dir.pack_forget()
            self.sheet_info.configure(text="")
            self.sheet_btn.configure(text=self.t("sheet_show"))
            refit(self)
            return
        rec = next((r for r in self.app.queue.history if r.get("mode") == self.mode and sheets.usable(r)), None)
        if rec:
            self.show_sheet(rec)
        else:
            self.sheet_info.configure(text=self.t("sheet_none"))

    def show_sheet(self, rec: dict) -> None:
        import threading
        from . import sheets
        self._sheet_rec = rec
        self.sheet_btn.configure(text=self.t("sheet_hide"))
        self.sheet_info.configure(text=Path(rec["out"]).name)
        self.sheet_dir.pack(side="right")
        self.sheet_gal.pack(fill="both", expand=True, pady=(4, 0))
        self.sheet_gal.show([], self.t("sheet_loading"))
        refit(self)

        def work():
            try:
                items, note = sheets.tiles(rec, self.t), ""
            except Exception as e:  # noqa: BLE001 - a preview must never disturb the form
                items, note = [], str(e)
            self.app.call_soon(lambda: self._sheet_rec is rec and self.sheet_gal.show(items, note))
        threading.Thread(target=work, daemon=True).start()

    def enhance(self) -> None:
        """Send the short prompt (+ reference images) to the T8 node; put the result back into the prompt box."""
        import threading
        from . import t8_bridge
        vals = self.values()
        if not vals["prompt"]:
            return self._err(core.JobError("err_prompt"))
        self.enh_btn.configure(state="disabled")
        self.enh_msg.configure(text=self.t("enhancing"), foreground="#06c")
        brief = self.prompt.get("1.0", "end-1c")

        def work():
            try:
                text = t8_bridge.enhance(self.mode, vals, dict(self.app.settings))
                self.app.call_soon(lambda: self._enhanced(brief, text, None))
            except Exception as e:  # noqa: BLE001
                self.app.call_soon(lambda e=e: self._enhanced(brief, "", e))
        threading.Thread(target=work, daemon=True).start()

    def _enhanced(self, brief: str, text: str, err) -> None:
        self.enh_btn.configure(state="normal")
        if err is not None or not text:
            args = getattr(err, "args", ()) if err else ()
            key = str(args[0]) if args else (str(err) if err else "enhance_empty")
            msg = self.t(key) if key in self.t.base else f"{type(err).__name__}: {err}"
            if key in self.t.base and len(args) > 1:            # e.g. llama-server log tail
                msg += "\n\n" + str(args[1])[-1500:]
            self.enh_msg.configure(text=self.t("enhance_failed"), foreground="#c00")
            messagebox.showerror(self.t("enhance"), msg, parent=self)
            return
        self._brief = brief
        self.prompt.edit_separator()
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", text)
        self.prompt.edit_separator()
        self.enh_msg.configure(text=self.t("enhance_done", n=len(text)), foreground="#080")

    def undo_enhance(self) -> None:
        if self._brief is not None:
            self.prompt.delete("1.0", "end")
            self.prompt.insert("1.0", self._brief)
            self._brief = None
            self.enh_msg.configure(text=self.t("enhance_hint"), foreground="#888")

    def show_cmd(self) -> None:
        s = self.app.settings
        try:
            v = self.values()
            seed = int(v.get("seed") if v.get("seed") not in ("", None) else -1)
            ext = ".png" if core.MODES[self.mode].get("image") else ".mp4"
            plan = core.build_plan(self.mode, v, s, core.output_dir(s) / f"{self.mode}_preview{ext}", max(0, seed))
        except core.JobError as e:
            return self._err(e)
        if self.app.queue.engine() == "serve":
            import json
            serve = [core.tela_exe(s), "serve", *core._profile_flags(plan["profile"]), "--preview", "off"]
            text = (self.t("cmd_serve_head") + "\n" + core.command_preview(serve) + "\n\n"
                    + self.t("cmd_serve_req") + "\n" + json.dumps(plan["req"], ensure_ascii=False, indent=2))
        else:
            text = core.command_preview(core.render_command(plan, s))
        notes = []
        if seed <= 0:
            notes.append(self.t("cmd_note_seed"))
        if v.get("audio") == "forced" and plan["req"].get("audio") == "generate":
            notes.append(self.t("cmd_note_audio"))
        if self.mode == "remake":
            rq = plan["req"]
            if rq.get("window_frames"):
                notes.append(self.t("cmd_note_window").format(
                    s=f"{rq['frames'] / core.FPS:.1f}", n=core.window_count(rq["frames"], rq["window_frames"]),
                    w=rq["window_frames"], z=rq["size"]))
                if any(o.startswith("pins=") for o in rq.get("options", [])):
                    notes.append(self.t("cmd_note_window_pins"))
        if notes:
            text += "\n\n" + "\n".join("※ " + n for n in notes)
        self.app.show_text(self.t("show_cmd"), text)

    def submit(self) -> None:
        self.save_state()
        try:
            n = self.app.queue.submit(self.mode, self.values())
        except core.JobError as e:
            return self._err(e)
        self.app.status(self.t("queued_n", n=len(n)))
