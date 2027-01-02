# -*- coding: utf-8 -*-
"""Main window: loads every tabs/tab_*.py, owns settings, i18n and the job queue."""
from __future__ import annotations

import json
import importlib.util
import queue as _q
import tkinter as tk
import threading
import traceback
from pathlib import Path
from tkinter import messagebox, ttk

from . import core, widgets

TABS_DIR = core.ROOT / "tabs"


def f_scroll(mod) -> bool:
    """Tabs with their own scrolling (settings, queue) opt out with SCROLL = False."""
    return getattr(mod, "SCROLL", Path(getattr(mod, "__file__", "")).stem not in ("tab_settings", "tab_queue"))


class App:
    BAR_TABS = ("tab_queue", "tab_settings")    # opened with the buttons at the bottom, no place in the row of tabs

    def __init__(self) -> None:
        core.ensure_utf8_console()          # before any tela process starts
        self.settings = core.Settings()
        self.t = core.I18n(self.settings.get("language") or "zh-TW")
        self.root = widgets.make_root()
        self.root.title(f'{self.t("app_title")}  v{core.PANEL_VERSION}')
        self.refresh_title()
        widgets.INITIAL_DIR["path"] = self.settings.get("input_dir") or ""
        try:
            widgets.REFMOD_DIR["path"] = str(core.models_dir(self.settings) / "refmods")
        except Exception:  # noqa: BLE001
            pass
        self.root.geometry(self.settings.get("geometry") or "1180x860")
        self.root.minsize(900, 640)
        self._style()
        widgets.enable_clipboard(self.root, self.t)
        self.events: _q.Queue = _q.Queue()
        self.listeners: list = []
        self.queue = core.Queue(self.settings, lambda kind, job: self.events.put((kind, job)))

        # fixed bottom: status line + one shared action bar (never pushed away by folds or long forms)
        self.statusbar = ttk.Label(self.root, anchor="w", padding=(8, 3))
        self.statusbar.pack(side="bottom", fill="x")
        self._build_actionbar()
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._tab_changed(), add="+")
        self.tabs = []
        self._last_tab = ""
        self._load_tabs()
        self._tab_changed()
        self._drag: dict | None = None                         # tabs are put in order with the mouse
        self.nb.bind("<ButtonPress-1>", self._tab_press, add="+")
        self.nb.bind("<B1-Motion>", self._tab_drag, add="+")
        self.nb.bind("<ButtonRelease-1>", self._tab_drop, add="+")
        self.nb.bind("<Button-3>", self._tab_menu, add="+")
        if not widgets.HAS_DND:
            self.status(self.t("no_dnd"))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(100, self._pump)

    def _style(self) -> None:
        st = ttk.Style(self.root)
        if "vista" in st.theme_names():
            st.theme_use("vista")
        st.configure("Accent.TButton", font=("Microsoft JhengHei UI", 10, "bold"))
        self.root.option_add("*Font", ("Microsoft JhengHei UI", 10))

    # ---- tab plugins: tabs/tab_*.py with ORDER, title_key, build(parent, app)
    def _load_tabs(self) -> None:
        mods = []
        for f in sorted(TABS_DIR.glob("tab_*.py")):
            try:
                spec = importlib.util.spec_from_file_location(f"h3tabs.{f.stem}", f)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mods.append(mod)
            except Exception:  # noqa: BLE001
                messagebox.showerror(self.t("app_title"), f"{f.name}\n\n{traceback.format_exc()[-1500:]}")
        mods.sort(key=lambda m: (self._stem(m) in self.BAR_TABS, getattr(m, "ORDER", 99)))
        self.tab_default = [self._stem(m) for m in mods]
        self.tab_names = self._my_order(self.tab_default, self.settings.get("tab_order") or [])
        self.tab_names.sort(key=lambda x: x in self.BAR_TABS)
        for mod in sorted(mods, key=lambda m: self.tab_names.index(self._stem(m))):
            frame = ttk.Frame(self.nb)
            host = frame
            if f_scroll(mod):                         # long forms scroll; the bottom action bar stays fixed
                sf = widgets.ScrollFrame(frame)
                sf.pack(fill="both", expand=True)
                host = sf.inner
            try:
                obj = mod.build(host, self)
            except Exception:  # noqa: BLE001
                ttk.Label(frame, text=traceback.format_exc(), foreground="red", justify="left").pack(anchor="nw")
                obj = None
            self.nb.add(frame, text=self.t(getattr(mod, "TITLE_KEY", mod.__name__)))
            self.tabs.append(obj)

    # ---- queue and settings: buttons at the bottom; their tab is in the row only while it is open
    def _tab_changed(self) -> None:
        now = self.nb.select()
        for name, path in zip(self.tab_names, self.nb.tabs()):
            if name not in self.BAR_TABS:
                if path == now:
                    self._last_tab = path
            elif path != now:
                self.nb.hide(path)
        self._actions_state()
        from .widgets import refit
        self.root.after(200, lambda: refit(self.current_tab()))     # hints take fewer lines once the width is known

    def open_bar_tab(self, name: str) -> None:
        """Open the page; the same button again goes back to the tab you came from."""
        path = self.nb.tabs()[self.tab_names.index(name)]
        self.nb.select(self._last_tab if self.nb.select() == path and self._last_tab else path)

    # ---- order of the tabs: drag them; right click: back to the default
    @staticmethod
    def _stem(mod) -> str:
        return Path(getattr(mod, "__file__", mod.__name__)).stem

    @staticmethod
    def _my_order(default: list[str], mine: list[str]) -> list[str]:
        """The saved order; a tab that is new since then goes behind its default neighbour."""
        out = [x for x in dict.fromkeys(mine) if x in default]
        for i, x in enumerate(default):
            if x not in out:
                out.insert(out.index(default[i - 1]) + 1 if i else 0, x)
        return out

    def _tab_at(self, x: int, y: int) -> int | None:
        try:
            return self.nb.index(f"@{x},{y}") if self.nb.identify(x, y) else None
        except tk.TclError:
            return None

    def _move_tab(self, a: int, b: int) -> None:
        self.nb.insert(b, self.nb.tabs()[a])
        for row in (self.tabs, self.tab_names):                # both follow the notebook, other code looks tabs up by position
            row.insert(b, row.pop(a))

    def _tab_press(self, e) -> None:
        i = self._tab_at(e.x, e.y)
        self._drag = None if i is None else {"i": i, "x": e.x, "y": e.y, "last": e.x, "on": False, "moved": False}

    def _tab_drag(self, e) -> None:
        d = self._drag
        if not d:
            return
        if not d["on"]:
            if abs(e.x - d["x"]) < 10:
                return
            d["on"] = True
            self.nb.configure(cursor="sb_h_double_arrow")
        way, d["last"] = e.x - d["last"], e.x
        j = self._tab_at(e.x, d["y"])
        # only in the direction of the mouse: a wide neighbour would otherwise jump to and fro under the pointer
        if j is not None and ((j > d["i"] and way > 0) or (j < d["i"] and way < 0)):
            self._move_tab(d["i"], j)
            d["i"], d["moved"] = j, True

    def _tab_drop(self, _e) -> None:
        d, self._drag = self._drag, None
        if not d or not d["on"]:
            return
        self.nb.configure(cursor="")
        if d["moved"]:
            self.settings["tab_order"] = list(self.tab_names)
            self.settings.save()
            self.status(self.t("tab_moved"))

    def _tab_menu(self, e) -> None:
        if self._tab_at(e.x, e.y) is None:
            return
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=self.t("tab_reset"), command=self.reset_tabs)
        m.tk_popup(e.x_root, e.y_root)

    def reset_tabs(self) -> None:
        for i, name in enumerate(self.tab_default):
            j = self.tab_names.index(name)
            if j != i:
                self._move_tab(j, i)
        self.settings["tab_order"] = []
        self.settings.save()

    # ---- events from the queue thread -> UI thread
    def on_event(self, fn) -> None:
        self.listeners.append(fn)

    def call_soon(self, fn) -> None:
        """Run fn on the UI thread (safe to call from worker threads)."""
        self.events.put(("call", fn))

    def _pump(self) -> None:
        try:
            for _ in range(200):
                kind, job = self.events.get_nowait()
                if kind == "call":
                    try:
                        job()
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                    continue
                for fn in self.listeners:
                    try:
                        fn(kind, job)
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                if kind == "finished":
                    key = {"done": "job_done", "error": "job_error"}.get(job["status"])
                    if key:
                        self.status(self.t(key, mode=core.job_label(job, self.t), sec=job.get("elapsed", 0)))
        except _q.Empty:
            pass
        self._preview_stop()
        self.root.after(150, self._pump)

    def _build_actionbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(6, 6, 6, 2))
        bar.pack(side="bottom", fill="x")
        ttk.Separator(self.root).pack(side="bottom", fill="x")
        for name, side, gap in (("tab_settings", "left", (0, 6)), ("tab_queue", "right", (6, 0))):      # the two corners
            ttk.Button(bar, text=self.t(name), command=lambda n=name: self.open_bar_tab(n)).pack(side=side, padx=gap)
        self.act_reset = ttk.Button(bar, text=self.t("reset_form"), command=lambda: self._tab_call("reset"))
        self.act_reset.pack(side="left")
        ttk.Label(bar, text="　" + self.t("api_profile")).pack(side="left")
        self.api_var = tk.StringVar(value=core.api_active(self.settings))
        self.api_box = ttk.Combobox(bar, textvariable=self.api_var, state="readonly", width=14,
                                    values=[p["name"] for p in core.api_profiles(self.settings)])
        self.api_box.pack(side="left", padx=4)
        self.api_box.bind("<<ComboboxSelected>>", lambda e: self.switch_api(self.api_var.get()))
        self.act_submit = ttk.Button(bar, text=self.t("submit"), style="Accent.TButton",
                                     command=lambda: self._tab_call("submit"))
        self.act_submit.pack(side="right")
        self.act_stop = widgets.stop_button(bar, self)
        self.act_stop.pack(side="right", padx=(0, 6))
        ttk.Button(bar, text=self.t("free_vram"), command=self.free_vram).pack(side="right", padx=(0, 6))
        self.act_cmd = ttk.Button(bar, text=self.t("show_cmd"), command=lambda: self._tab_call("show_cmd"))
        self.act_cmd.pack(side="right", padx=(0, 6))

    def switch_api(self, name: str) -> None:
        core.api_use(self.settings, name)
        self.settings.save()
        self.api_changed()
        self.status(self.t("api_switched", name=name, url=self.settings.get("t8_api_base") or "-"))

    def api_changed(self) -> None:
        """API sets changed (Settings page or the bottom switcher): refresh every place that shows them."""
        self.api_box["values"] = [p["name"] for p in core.api_profiles(self.settings)]
        self.api_var.set(core.api_active(self.settings))
        for tab in self.tabs:
            if hasattr(tab, "on_api_changed"):
                tab.on_api_changed()

    def current_tab(self):
        try:
            return self.tabs[self.nb.index("current")]
        except (tk.TclError, IndexError, AttributeError):
            return None

    def _tab_call(self, name: str) -> None:
        fn = getattr(self.current_tab(), name, None)
        if callable(fn):
            fn()

    def _actions_state(self) -> None:
        tab = self.current_tab()
        for btn, name in ((self.act_reset, "reset"), (self.act_submit, "submit"), (self.act_cmd, "show_cmd")):
            btn.configure(state="normal" if callable(getattr(tab, name, None)) else "disabled")

    def free_vram(self) -> None:
        """Release GPU memory now: tela serve ≥ 0.5.26 → POST /free (process stays, reloads on next job);
        older tela → stop serve. Refused while a job runs."""
        def work() -> None:
            try:
                key = self.queue.free_vram()
            except Exception as e:  # noqa: BLE001
                err = f"{self.t('vram_free_err')} {e}"
                self.root.after(0, lambda: self.status(err))
                return
            self.root.after(0, lambda: self.status(self.t(key)))
        threading.Thread(target=work, daemon=True).start()

    def refresh_title(self) -> None:
        """Title: H3 Panel version + tela version (tela doctor runs in the background, cached per exe)."""
        base = f'{self.t("app_title")}  v{core.PANEL_VERSION}'
        self._title_gen = gen = getattr(self, "_title_gen", 0) + 1

        def work() -> None:
            try:
                exe = core.tela_exe(self.settings)
                ver = core._tela_version(exe) if exe else ""
            except Exception:  # noqa: BLE001
                ver = ""
            txt = f"{base}  ·  tela v{ver}" if ver else f"{base}  ·  tela ?"
            try:
                self.root.after(0, lambda: gen == self._title_gen and self.root.title(txt))
            except (RuntimeError, tk.TclError):
                pass

        threading.Thread(target=work, daemon=True).start()

    def _preview_stop(self) -> None:
        """Stop button in the live preview window (own process) → data/preview/stop.json → cancel that job."""
        f = core.PREVIEW_FILE.parent / "stop.json"
        if not f.is_file():
            return
        try:
            jid = str(json.loads(f.read_text(encoding="utf-8")).get("id") or "")
        except (OSError, ValueError):
            jid = ""
        f.unlink(missing_ok=True)
        cur = self.queue.current
        if cur and (not jid or cur["id"] == jid):
            self.queue.stop_current()             # marks the job cancelled (the window already killed tela.exe)
            self.status(self.t("pv_stopped"))

    def status(self, text: str) -> None:
        self.statusbar.configure(text=text)

    def show_text(self, title: str, text: str) -> None:
        w = tk.Toplevel(self.root)
        w.title(title)
        w.geometry("900x360")
        tx = tk.Text(w, wrap="word", font=("Consolas", 10))
        tx.pack(fill="both", expand=True)
        tx.insert("1.0", text)
        ttk.Button(w, text=self.t("copy"), command=lambda: (self.root.clipboard_clear(),
                                                             self.root.clipboard_append(text))).pack(pady=4)

    def on_close(self) -> None:
        if self.queue.current and not messagebox.askyesno(self.t("app_title"), self.t("confirm_quit_running")):
            return
        for obj in self.tabs:
            if hasattr(obj, "save_state"):
                try:
                    obj.save_state()
                except Exception:  # noqa: BLE001
                    pass
        self.queue.shutdown()
        self.settings["geometry"] = self.root.geometry()
        self.settings.save()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
