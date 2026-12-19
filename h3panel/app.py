# -*- coding: utf-8 -*-
"""Main window: loads every tabs/tab_*.py, owns settings, i18n and the job queue."""
from __future__ import annotations

import json
import importlib.util
import queue as _q
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import messagebox, ttk

from . import core, widgets

TABS_DIR = core.ROOT / "tabs"


class App:
    def __init__(self) -> None:
        core.ensure_utf8_console()          # before any tela process starts
        self.settings = core.Settings()
        self.t = core.I18n(self.settings.get("language") or "zh-TW")
        self.root = widgets.make_root()
        self.root.title(f'{self.t("app_title")}  v{core.PANEL_VERSION}')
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

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        self.statusbar = ttk.Label(self.root, anchor="w", padding=(8, 3))
        self.statusbar.pack(fill="x")
        self.tabs = []
        self._load_tabs()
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
        for mod in sorted(mods, key=lambda m: getattr(m, "ORDER", 99)):
            frame = ttk.Frame(self.nb)
            try:
                obj = mod.build(frame, self)
            except Exception:  # noqa: BLE001
                ttk.Label(frame, text=traceback.format_exc(), foreground="red", justify="left").pack(anchor="nw")
                obj = None
            self.nb.add(frame, text=self.t(getattr(mod, "TITLE_KEY", mod.__name__)))
            self.tabs.append(obj)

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
                        self.status(self.t(key, mode=self.t("tab_" + job["mode"]), sec=job.get("elapsed", 0)))
        except _q.Empty:
            pass
        self._preview_stop()
        self.root.after(150, self._pump)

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
